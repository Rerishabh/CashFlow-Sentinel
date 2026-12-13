from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.logging import get_logger
from app.models.financial import CreditNote, Dispute, Evidence, Invoice, Payment, Refund
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation, Investigation
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest

logger = get_logger(__name__)

RISK_RANK: dict[str, int] = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def _max_risk(*levels: str) -> str:
    return max(levels, key=lambda r: RISK_RANK.get(r, 1))


class CatalystValidationService:
    """Deterministic Catalyst validation layer (read-only over financial & approval state)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def run_validations(
        self,
        *,
        actor: User | None,
        decision_ids: list[str] | None = None,
    ) -> list[CatalystValidationResult]:
        """Validate target (or all) DecisionRecommendations and persist results + audit events."""
        stmt = select(DecisionRecommendation).order_by(DecisionRecommendation.id.asc())
        if decision_ids is not None:
            stmt = stmt.where(DecisionRecommendation.decision_id.in_(decision_ids))
        decisions = list(self.db.scalars(stmt).all())

        results: list[CatalystValidationResult] = []
        for decision in decisions:
            res = self._validate_single_decision(decision=decision, actor=actor)
            results.append(res)

        self.db.commit()
        for res in results:
            self.db.refresh(res)

        logger.info("CatalystValidationService validated %d decision(s).", len(results))
        return results

    def _validate_single_decision(
        self,
        *,
        decision: DecisionRecommendation,
        actor: User | None,
    ) -> CatalystValidationResult:
        findings: list[str] = []
        missing_items: list[str] = []
        hard_invalid = False
        needs_review = False
        risk_level = decision.risk_level if decision.risk_level in RISK_RANK else "medium"

        # 1. Recheck Approval Validity inside transaction
        approval = self.db.scalar(
            select(FinanceApproval)
            .where(
                FinanceApproval.decision_pk == decision.id,
                FinanceApproval.status == "active",
            )
            .order_by(FinanceApproval.id.desc())
        )
        prior_invalidated = self.db.scalar(
            select(FinanceApproval)
            .where(
                FinanceApproval.decision_pk == decision.id,
                FinanceApproval.status == "invalidated",
            )
            .limit(1)
        )

        finance_authorized = False
        approval_ref: str | None = approval.approval_reference if approval else None

        if decision.decision_status == "approved":
            if approval is None:
                hard_invalid = True
                risk_level = _max_risk(risk_level, "high")
                findings.append(
                    "Decision status is 'approved' but no active FinanceApproval record exists."
                )
            else:
                is_valid, reasons = ApprovalService(self.db).verify_approval_validity(
                    approval.approval_reference
                )
                if is_valid:
                    finance_authorized = True
                    findings.append(
                        f"Finance approval {approval.approval_reference} (v{approval.recommendation_version}) verified."
                    )
                else:
                    hard_invalid = True
                    risk_level = _max_risk(risk_level, "critical")
                    findings.extend(
                        f"Approval validity check failed: {r}" for r in reasons
                    )
        elif decision.decision_status == "pending_finance_review":
            needs_review = True
            risk_level = _max_risk(risk_level, "medium")
            findings.append(
                "Decision is pending Finance authorization and is not Finance-authorized."
            )
            if prior_invalidated is not None:
                findings.append(
                    f"Prior approval {prior_invalidated.approval_reference} was invalidated by a recommendation update."
                )
        elif decision.decision_status in {"rejected", "superseded"}:
            hard_invalid = True
            risk_level = _max_risk(risk_level, "high")
            findings.append(
                f"Decision status is '{decision.decision_status}' and cannot be validated for execution."
            )
        else:
            hard_invalid = True
            risk_level = _max_risk(risk_level, "high")
            findings.append(f"Unsupported decision status '{decision.decision_status}'.")

        # 2. Snapshot digest integrity check on DecisionRecommendation itself
        live_digest = compute_snapshot_digest(
            decision_id=decision.decision_id,
            recommendation_version=decision.recommendation_version,
            recommended_action=decision.recommended_action,
            estimated_amount_paise=decision.estimated_amount_paise,
            currency=decision.currency,
            supporting_detection_ids=list(decision.supporting_detection_ids),
            supporting_evidence=list(decision.supporting_evidence),
        )
        if decision.snapshot_digest != live_digest:
            hard_invalid = True
            finance_authorized = False
            risk_level = _max_risk(risk_level, "critical")
            findings.append("Recommendation snapshot_digest does not match live canonical fields.")

        # 3. Currency & integer paise consistency
        if decision.currency != "INR":
            hard_invalid = True
            risk_level = _max_risk(risk_level, "critical")
            findings.append(f"Unsupported currency '{decision.currency}'; expected 'INR'.")

        if decision.estimated_amount_paise is None:
            missing_items.append("Estimated amount in INR paise is unverified/unavailable (null).")
            if decision.recommended_action in {"refund_review", "credit_note_review"}:
                hard_invalid = True
                risk_level = _max_risk(risk_level, "high")
                findings.append(
                    f"Financial action '{decision.recommended_action}' cannot be VALID with an unverified/null amount."
                )
            else:
                needs_review = True
                risk_level = _max_risk(risk_level, "medium")
                findings.append("Estimated amount is unverified/unavailable; requires manual review.")
        elif decision.estimated_amount_paise < 0:
            hard_invalid = True
            risk_level = _max_risk(risk_level, "critical")
            findings.append("Estimated amount is negative.")

        if approval is not None and approval.approved_amount_paise != decision.estimated_amount_paise:
            hard_invalid = True
            finance_authorized = False
            risk_level = _max_risk(risk_level, "critical")
            findings.append(
                "Approved amount does not match current recommendation estimated_amount_paise."
            )

        # 4. Cross-entity consistency & conflicting records
        investigation = self.db.get(Investigation, decision.investigation_pk)
        if investigation is None:
            hard_invalid = True
            risk_level = _max_risk(risk_level, "critical")
            findings.append("Linked Investigation record is missing.")
        else:
            invoices = list(
                self.db.scalars(
                    select(Invoice)
                    .where(Invoice.invoice_number.in_(investigation.invoice_references or ["__NONE__"]))
                    .options(
                        selectinload(Invoice.customer),
                        selectinload(Invoice.payments),
                        selectinload(Invoice.disputes),
                        selectinload(Invoice.credit_notes),
                        selectinload(Invoice.refunds),
                        selectinload(Invoice.evidences),
                    )
                ).all()
            )

            for inv in invoices:
                if (
                    investigation.customer_reference
                    and inv.customer.customer_code != investigation.customer_reference
                ):
                    hard_invalid = True
                    risk_level = _max_risk(risk_level, "critical")
                    findings.append(
                        f"Cross-entity mismatch: Invoice {inv.invoice_number} belongs to "
                        f"{inv.customer.customer_code}, not {investigation.customer_reference}."
                    )

                for pay in inv.payments:
                    if pay.customer_id != inv.customer_id and decision.recommended_action != "payment_reconciliation":
                        hard_invalid = True
                        risk_level = _max_risk(risk_level, "critical")
                        findings.append(
                            f"Cross-entity mismatch: Payment {pay.payment_reference} customer_id "
                            f"differs from Invoice {inv.invoice_number}."
                        )

                for dsp in inv.disputes:
                    if dsp.customer_id != inv.customer_id:
                        hard_invalid = True
                        risk_level = _max_risk(risk_level, "critical")
                        findings.append(
                            f"Cross-entity mismatch: Dispute {dsp.dispute_reference} customer_id "
                            f"differs from Invoice {inv.invoice_number}."
                        )

                for cn in inv.credit_notes:
                    if cn.customer_id != inv.customer_id:
                        hard_invalid = True
                        risk_level = _max_risk(risk_level, "critical")
                        findings.append(
                            f"Cross-entity mismatch: CreditNote {cn.credit_note_reference} customer_id "
                            f"differs from Invoice {inv.invoice_number}."
                        )

                for ref in inv.refunds:
                    pay_obj = self.db.get(Payment, ref.payment_id)
                    if pay_obj is None or pay_obj.invoice_id != ref.invoice_id:
                        hard_invalid = True
                        risk_level = _max_risk(risk_level, "critical")
                        findings.append(
                            f"Cross-entity mismatch: Refund {ref.refund_reference} payment/invoice link is inconsistent."
                        )

                # Conflicting active financial records
                if decision.recommended_action == "credit_note_review":
                    issued_cns = [
                        cn.credit_note_reference
                        for cn in inv.credit_notes
                        if cn.status in {"approved", "issued"}
                    ]
                    if issued_cns:
                        hard_invalid = True
                        risk_level = _max_risk(risk_level, "high")
                        findings.append(
                            f"Conflicting approved/issued credit note(s) already exist on "
                            f"{inv.invoice_number}: {', '.join(issued_cns)}."
                        )

                if decision.recommended_action == "refund_review":
                    completed_refs = [
                        r.refund_reference for r in inv.refunds if r.status == "completed"
                    ]
                    if completed_refs:
                        needs_review = True
                        risk_level = _max_risk(risk_level, "high")
                        findings.append(
                            f"Existing completed refund(s) on {inv.invoice_number} "
                            f"({', '.join(completed_refs)}) require verification against excess balance."
                        )

            # 5. Evidence completeness & verification for credit_note_review
            if decision.recommended_action == "credit_note_review":
                ev_refs = list(investigation.evidence_references or [])
                db_evidences = (
                    list(
                        self.db.scalars(
                            select(Evidence).where(Evidence.evidence_reference.in_(ev_refs))
                        ).all()
                    )
                    if ev_refs
                    else []
                )
                if not db_evidences:
                    missing_items.append(
                        "No Evidence records found in database for credit-note review."
                    )
                    needs_review = True
                    risk_level = _max_risk(risk_level, "medium")
                elif not any(ev.verified for ev in db_evidences):
                    missing_items.append(
                        "Supporting Evidence records exist but none are verified."
                    )
                    needs_review = True
                    risk_level = _max_risk(risk_level, "medium")

        # Determine final outcome
        if hard_invalid:
            outcome = "INVALID"
            finance_authorized = False
        elif needs_review or not finance_authorized:
            outcome = "NEEDS_REVIEW"
        else:
            outcome = "VALID"

        if not findings:
            findings.append("All deterministic Catalyst checks passed.")

        supporting_ev = sorted(set(decision.supporting_evidence or []))

        # Idempotency without deleting history: check existing current result
        current_rows = list(
            self.db.scalars(
                select(CatalystValidationResult).where(
                    CatalystValidationResult.decision_pk == decision.id,
                    CatalystValidationResult.is_current.is_(True),
                )
            ).all()
        )
        for existing in current_rows:
            is_identical = (
                existing.recommendation_version == decision.recommendation_version
                and existing.snapshot_digest == decision.snapshot_digest
                and existing.approval_reference == approval_ref
                and existing.validation_outcome == outcome
                and existing.risk_level == risk_level
                and existing.finance_authorized == finance_authorized
                and existing.findings == findings
                and existing.missing_items == missing_items
                and existing.validated_amount_paise == decision.estimated_amount_paise
            )
            if is_identical:
                return existing
            existing.is_current = False

        val_row = CatalystValidationResult(
            validation_id=f"VAL-{uuid4().hex[:10].upper()}",
            decision_pk=decision.id,
            investigation_pk=decision.investigation_pk,
            approval_pk=approval.id if approval else None,
            decision_id=decision.decision_id,
            investigation_id=decision.investigation_id,
            approval_reference=approval_ref,
            recommendation_version=decision.recommendation_version,
            snapshot_digest=decision.snapshot_digest,
            validation_outcome=outcome,
            risk_level=risk_level,
            finance_authorized=finance_authorized,
            findings=findings,
            missing_items=missing_items,
            supporting_evidence=supporting_ev,
            validated_amount_paise=decision.estimated_amount_paise,
            currency=decision.currency,
            is_current=True,
        )
        self.db.add(val_row)

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type="validation.completed",
                entity_type="decision_recommendation",
                entity_id=decision.decision_id,
                outcome="recorded",
                details_json={
                    "validation_id": val_row.validation_id,
                    "validation_outcome": outcome,
                    "risk_level": risk_level,
                    "finance_authorized": finance_authorized,
                    "recommendation_version": decision.recommendation_version,
                    "snapshot_digest": decision.snapshot_digest,
                },
                summary=(
                    f"Catalyst validation {val_row.validation_id} for {decision.decision_id} "
                    f"(v{decision.recommendation_version}): {outcome} (risk={risk_level})."
                ),
            )
        )
        return val_row
