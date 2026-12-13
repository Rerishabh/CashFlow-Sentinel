from collections import defaultdict
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.financial import Dispute, Evidence, Invoice, Payment
from app.models.governance import AuditEvent, FinanceApproval
from app.models.intelligence import DetectionResult
from app.models.investigation import DecisionRecommendation, Investigation
from app.services.governance.snapshot import compute_snapshot_digest
from app.services.intelligence.types import (
    RULE_CREDIT_NOTE_OPPORTUNITY,
    RULE_DUPLICATE_PAYMENT,
    RULE_OVERDUE_INVOICE,
    RULE_OVERPAYMENT,
    RULE_UNDERPAYMENT,
    RULE_UNMATCHED_PAYMENT,
)

logger = get_logger(__name__)

RULE_TO_ACTION: dict[str, tuple[str, str, str]] = {
    RULE_DUPLICATE_PAYMENT: (
        "payment_verification",
        "Multiple or flagged duplicate payment settlements were detected for the same invoice.",
        "Verify bank UTR/remittance advices and confirm with the customer before any refund or reversal.",
    ),
    RULE_OVERPAYMENT: (
        "refund_review",
        "Net settled payments exceed the invoice total in integer paise.",
        "Review excess payment balance to determine whether to issue a customer refund or apply to open receivables.",
    ),
    RULE_UNMATCHED_PAYMENT: (
        "payment_reconciliation",
        "A payment cannot be reliably associated with a matching invoice and customer.",
        "Reconcile payment remittance details with the customer ledger; do not assume the payment is invalid.",
    ),
    RULE_OVERDUE_INVOICE: (
        "collections_review",
        "The invoice has an unpaid balance past its contractual due date.",
        "Initiate Finance collections review and check for any open disputes blocking settlement.",
    ),
    RULE_UNDERPAYMENT: (
        "outstanding_balance_review",
        "Partial payment has been settled, leaving a remaining balance.",
        "Review installment schedule or overdue shortfall and follow up with the customer as needed.",
    ),
    RULE_CREDIT_NOTE_OPPORTUNITY: (
        "credit_note_review",
        "An open dispute and/or supporting evidence indicates a potential credit-note adjustment.",
        "Evaluate dispute validity and supporting evidence before recommending credit-note issuance.",
    ),
}

RISK_RANK: dict[str, int] = {"critical": 4, "high": 3, "medium": 2, "low": 1}


class DecisionEngine:
    """Generates explainable, pending-review DecisionRecommendations from Investigations."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def evaluate_all(self) -> list[DecisionRecommendation]:
        """Analyze all investigations and upsert explainable DecisionRecommendations."""
        investigations = list(
            self.db.scalars(select(Investigation).order_by(Investigation.id.asc())).all()
        )
        active_detections = {
            d.detection_id: d
            for d in self.db.scalars(
                select(DetectionResult).where(DetectionResult.is_active.is_(True))
            ).all()
        }
        evidences_by_ref = {
            ev.evidence_reference: ev
            for ev in self.db.scalars(select(Evidence)).all()
        }
        disputes_by_ref = {
            dsp.dispute_reference: dsp
            for dsp in self.db.scalars(select(Dispute)).all()
        }
        invoices_by_ref = {
            inv.invoice_number: inv
            for inv in self.db.scalars(select(Invoice)).all()
        }
        payments_by_ref = {
            pay.payment_reference: pay
            for pay in self.db.scalars(select(Payment)).all()
        }
        existing_decisions = {
            dec.decision_id: dec
            for dec in self.db.scalars(select(DecisionRecommendation)).all()
        }

        generated: list[DecisionRecommendation] = []
        active_decision_ids: set[str] = set()

        for invst in investigations:
            if invst.investigation_status != "open":
                continue

            linked_dets = [
                active_detections[det_id]
                for det_id in invst.detection_references
                if det_id in active_detections
            ]
            if not linked_dets:
                continue

            by_rule: dict[str, list[DetectionResult]] = defaultdict(list)
            for det in linked_dets:
                by_rule[det.rule_code].append(det)

            for rule_code, dets in sorted(by_rule.items()):
                action_code, why_text, base_verify = RULE_TO_ACTION.get(
                    rule_code,
                    (
                        "manual_finance_review",
                        "Anomalous financial pattern requires Finance review.",
                        "Review underlying invoice, payment, and dispute records.",
                    ),
                )
                decision_id = f"DEC-{invst.investigation_id}-{action_code.upper()}"
                active_decision_ids.add(decision_id)

                supporting_det_ids = sorted(d.detection_id for d in dets)
                supporting_ev_set: set[str] = set()
                for d in dets:
                    supporting_ev_set.update(d.evidence_references)
                supporting_ev = sorted(supporting_ev_set)

                # Check real Evidence records in DB to assess sufficiency honestly
                db_evidences = [
                    evidences_by_ref[ref] for ref in invst.evidence_references if ref in evidences_by_ref
                ]
                verified_db_ev = [ev for ev in db_evidences if ev.verified]

                missing_parts: list[str] = []
                if not db_evidences:
                    missing_parts.append(
                        "Insufficient documentary evidence: no Evidence records exist in the database for this investigation."
                    )
                elif not verified_db_ev:
                    missing_parts.append(
                        "Unverified evidence only: supporting Evidence records exist but none are marked verified."
                    )
                if not invst.invoice_references:
                    missing_parts.append("No associated Invoice record is currently linked.")
                if not invst.payment_references and rule_code in {
                    RULE_DUPLICATE_PAYMENT,
                    RULE_OVERPAYMENT,
                    RULE_UNMATCHED_PAYMENT,
                }:
                    missing_parts.append("No Payment record reference is linked.")

                estimated_amount_paise, amount_note = self._resolve_rule_amount_paise(
                    rule_code=rule_code,
                    dets=dets,
                    invst=invst,
                    disputes_by_ref=disputes_by_ref,
                    invoices_by_ref=invoices_by_ref,
                    payments_by_ref=payments_by_ref,
                )
                if amount_note:
                    missing_parts.append(amount_note)

                missing_info = (
                    " ".join(missing_parts)
                    if missing_parts
                    else "All primary financial and verified evidence references are present."
                )

                risk_level = max(
                    (d.severity for d in dets), key=lambda s: RISK_RANK.get(s, 0)
                )
                confidence = dets[0].confidence if len(dets) == 1 else "combined_rule_evidence"

                supporting_records = sorted(
                    {
                        *invst.invoice_references,
                        *invst.payment_references,
                        *invst.dispute_references,
                    }
                )
                what_detected = "; ".join(d.title for d in dets)

                checklist = [
                    base_verify,
                    "Confirm figures in INR paise against Zoho Books / bank statements.",
                    "Explicitly authorize or reject before any financial execution.",
                ]
                if missing_parts:
                    checklist.insert(0, "Obtain and verify missing supporting evidence before approval.")

                explanation = {
                    "what_detected": what_detected,
                    "supporting_records": supporting_records,
                    "why_recommended": why_text,
                    "missing_information": missing_info,
                    "finance_verification_checklist": checklist,
                }

                existing = existing_by_id = existing_decisions.get(decision_id)
                if existing is None:
                    digest = compute_snapshot_digest(
                        decision_id=decision_id,
                        recommendation_version=1,
                        recommended_action=action_code,
                        estimated_amount_paise=estimated_amount_paise,
                        currency="INR",
                        supporting_detection_ids=supporting_det_ids,
                        supporting_evidence=supporting_ev,
                    )
                    dec = DecisionRecommendation(
                        decision_id=decision_id,
                        investigation_pk=invst.id,
                        investigation_id=invst.investigation_id,
                        recommended_action=action_code,
                        explanation=explanation,
                        supporting_detection_ids=supporting_det_ids,
                        supporting_evidence=supporting_ev,
                        estimated_amount_paise=estimated_amount_paise,
                        currency="INR",
                        confidence=confidence,
                        risk_level=risk_level,
                        decision_status="pending_finance_review",
                        recommendation_version=1,
                        snapshot_digest=digest,
                    )
                    self.db.add(dec)
                    generated.append(dec)
                else:
                    fields_changed = (
                        existing.recommended_action != action_code
                        or existing.estimated_amount_paise != estimated_amount_paise
                        or existing.currency != "INR"
                        or sorted(existing.supporting_detection_ids) != supporting_det_ids
                        or sorted(existing.supporting_evidence) != supporting_ev
                    )
                    existing.explanation = explanation
                    existing.supporting_detection_ids = supporting_det_ids
                    existing.supporting_evidence = supporting_ev
                    existing.estimated_amount_paise = estimated_amount_paise
                    existing.confidence = confidence
                    existing.risk_level = risk_level

                    if fields_changed:
                        old_version = existing.recommendation_version
                        new_version = old_version + 1
                        existing.recommendation_version = new_version
                        existing.snapshot_digest = compute_snapshot_digest(
                            decision_id=existing.decision_id,
                            recommendation_version=new_version,
                            recommended_action=action_code,
                            estimated_amount_paise=estimated_amount_paise,
                            currency="INR",
                            supporting_detection_ids=supporting_det_ids,
                            supporting_evidence=supporting_ev,
                        )
                        existing.decision_status = "pending_finance_review"

                        active_approvals = list(
                            self.db.scalars(
                                select(FinanceApproval).where(
                                    FinanceApproval.decision_pk == existing.id,
                                    FinanceApproval.status == "active",
                                )
                            ).all()
                        )
                        for approval in active_approvals:
                            approval.status = "invalidated"
                            self.db.add(
                                AuditEvent(
                                    event_id=f"AUD-{uuid4().hex[:10].upper()}",
                                    actor_user_id=None,
                                    actor_role="SYSTEM",
                                    actor_email=None,
                                    event_type="decision.approval_invalidated",
                                    entity_type="approval",
                                    entity_id=approval.approval_reference,
                                    outcome="recorded",
                                    details_json={
                                        "decision_id": existing.decision_id,
                                        "old_version": old_version,
                                        "new_version": new_version,
                                    },
                                    summary=(
                                        f"Invalidated approval {approval.approval_reference} due to "
                                        f"recommendation change (v{old_version} -> v{new_version})."
                                    ),
                                )
                            )
                    elif existing.decision_status == "superseded":
                        existing.decision_status = "pending_finance_review"
                    generated.append(existing)

        # Mark decisions whose investigation closed or rule no longer applies as superseded
        for dec_id, dec in existing_decisions.items():
            if dec_id not in active_decision_ids and dec.decision_status == "pending_finance_review":
                dec.decision_status = "superseded"
                active_approvals = list(
                    self.db.scalars(
                        select(FinanceApproval).where(
                            FinanceApproval.decision_pk == dec.id,
                            FinanceApproval.status == "active",
                        )
                    ).all()
                )
                for approval in active_approvals:
                    approval.status = "superseded"

        self.db.commit()
        for dec in generated:
            self.db.refresh(dec)

        logger.info("DecisionEngine evaluated %d recommendation(s).", len(generated))
        return generated

    @staticmethod
    def _resolve_rule_amount_paise(
        *,
        rule_code: str,
        dets: list[DetectionResult],
        invst: Investigation,
        disputes_by_ref: dict[str, Dispute],
        invoices_by_ref: dict[str, Invoice],
        payments_by_ref: dict[str, Payment],
    ) -> tuple[int | None, str | None]:
        """Attribute estimated_amount_paise strictly from each rule's supporting records.

        Returns (amount_paise, optional_missing_note). Returns None when the amount
        cannot be verified from supporting records, distinguishing unavailable/unverified
        amounts from a verified 0 paise amount.
        """
        if rule_code == RULE_CREDIT_NOTE_OPPORTUNITY:
            matched_disputes: dict[str, Dispute] = {}
            for d in dets:
                for ref in d.evidence_references:
                    if ref in disputes_by_ref:
                        matched_disputes[ref] = disputes_by_ref[ref]
            if not matched_disputes:
                return (
                    None,
                    "Credit-note amount is unverified/unavailable: no supporting Dispute record found in the database.",
                )
            return sum(dsp.disputed_amount_paise for dsp in matched_disputes.values()), None

        if rule_code == RULE_DUPLICATE_PAYMENT:
            has_payment = any(
                ref in payments_by_ref for d in dets for ref in d.evidence_references
            )
            if not has_payment:
                return (
                    None,
                    "Duplicate payment amount is unverified/unavailable: no supporting Payment record found.",
                )
            return sum(d.detected_amount_paise for d in dets), None

        if rule_code == RULE_OVERPAYMENT:
            has_invoice = any(ref in invoices_by_ref for ref in invst.invoice_references)
            has_payment = any(ref in payments_by_ref for ref in invst.payment_references)
            if not (has_invoice and has_payment):
                return (
                    None,
                    "Overpayment amount is unverified/unavailable: missing supporting Invoice or Payment record.",
                )
            return sum(d.detected_amount_paise for d in dets), None

        if rule_code in {RULE_UNDERPAYMENT, RULE_OVERDUE_INVOICE}:
            has_invoice = any(ref in invoices_by_ref for ref in invst.invoice_references)
            if not has_invoice:
                return (
                    None,
                    "Invoice balance amount is unverified/unavailable: no supporting Invoice record found.",
                )
            return sum(d.detected_amount_paise for d in dets), None

        if rule_code == RULE_UNMATCHED_PAYMENT:
            has_payment = any(
                ref in payments_by_ref for d in dets for ref in d.evidence_references
            )
            if not has_payment:
                return (
                    None,
                    "Unmatched payment amount is unverified/unavailable: no supporting Payment record found.",
                )
            return sum(d.detected_amount_paise for d in dets), None

        return None, "Estimated amount is unverified/unavailable for this rule category."
