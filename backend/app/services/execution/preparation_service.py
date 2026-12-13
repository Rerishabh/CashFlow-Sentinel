import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.models.base import utc_now
from app.models.execution import ExecutionIntent
from app.models.financial import Invoice
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation, Investigation
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest

logger = get_logger(__name__)

# Unsubmitted 'draft' records are excluded from hard conflict blocking;
# all active, pending, in-progress, approved, issued, or completed records block preparation.
BLOCKING_CREDIT_NOTE_STATUSES: frozenset[str] = frozenset(
    {"pending", "pending_approval", "processing", "approved", "issued"}
)
BLOCKING_REFUND_STATUSES: frozenset[str] = frozenset(
    {"pending", "pending_approval", "processing", "approved", "completed"}
)


def compute_execution_idempotency_key(
    *,
    decision_id: str,
    recommendation_version: int,
    snapshot_digest: str,
    action_type: str,
    amount_paise: int | None,
    currency: str,
) -> str:
    """Compute a deterministic SHA-256 idempotency key for an execution-preparation intent.

    Preserves None vs 0 for amount_paise.
    """
    payload = {
        "action_type": action_type,
        "amount_paise": amount_paise,
        "currency": currency,
        "decision_id": decision_id,
        "recommendation_version": recommendation_version,
        "snapshot_digest": snapshot_digest,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class _GateEvaluation:
    eligible: bool
    blocking_reasons: list[str]
    preflight_checks: dict[str, Any]
    approval: FinanceApproval | None
    validation: CatalystValidationResult | None


class ExecutionPreparationService:
    """Controlled execution-preparation layer (no live financial writes or Zoho execution)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def _record_audit(
        self,
        *,
        actor: User | None,
        event_type: str,
        entity_id: str,
        outcome: str,
        summary: str,
        details: dict[str, object] | None = None,
    ) -> None:
        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type=event_type,
                entity_type="execution_intent",
                entity_id=entity_id,
                outcome=outcome,
                details_json=details or {},
                summary=summary,
            )
        )

    def _acquire_lock(self, decision_ids: list[str] | None) -> list[DecisionRecommendation]:
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
            stmt = select(DecisionRecommendation).order_by(DecisionRecommendation.id.asc())
            if decision_ids is not None:
                stmt = stmt.where(DecisionRecommendation.decision_id.in_(decision_ids))
            return list(self.db.scalars(stmt).all())

        stmt = select(DecisionRecommendation).order_by(DecisionRecommendation.id.asc())
        if decision_ids is not None:
            stmt = stmt.where(DecisionRecommendation.decision_id.in_(decision_ids))
        return list(self.db.scalars(stmt.with_for_update()).all())

    def _evaluate_preflight_gate(self, decision: DecisionRecommendation) -> _GateEvaluation:
        blocking_reasons: list[str] = []

        # 1. Snapshot & version integrity on DecisionRecommendation itself
        live_digest = compute_snapshot_digest(
            decision_id=decision.decision_id,
            recommendation_version=decision.recommendation_version,
            recommended_action=decision.recommended_action,
            estimated_amount_paise=decision.estimated_amount_paise,
            currency=decision.currency,
            supporting_detection_ids=list(decision.supporting_detection_ids or []),
            supporting_evidence=list(decision.supporting_evidence or []),
        )
        digest_matches_live = decision.snapshot_digest == live_digest
        if not digest_matches_live:
            blocking_reasons.append(
                "Decision snapshot_digest does not match live canonical recommendation fields."
            )

        # 2. Finance approval gate
        approval = self.db.scalar(
            select(FinanceApproval)
            .where(
                FinanceApproval.decision_pk == decision.id,
                FinanceApproval.status == "active",
            )
            .order_by(FinanceApproval.id.desc())
        )
        approval_valid = False
        if decision.decision_status != "approved":
            blocking_reasons.append(
                f"Decision status is '{decision.decision_status}', expected 'approved'."
            )
        elif approval is None:
            blocking_reasons.append("No active FinanceApproval record exists for this decision.")
        else:
            is_valid, reasons = ApprovalService(self.db).verify_approval_validity(
                approval.approval_reference
            )
            if is_valid:
                approval_valid = True
            else:
                blocking_reasons.extend(
                    f"Finance approval invalid: {r}" for r in reasons
                )

        # 3. Catalyst validation gate (must be current, matching version/digest, and VALID)
        validation = self.db.scalar(
            select(CatalystValidationResult)
            .where(
                CatalystValidationResult.decision_pk == decision.id,
                CatalystValidationResult.is_current.is_(True),
            )
            .order_by(CatalystValidationResult.id.desc())
        )
        validation_valid = False
        if validation is None:
            blocking_reasons.append("No current CatalystValidationResult exists for this decision.")
        else:
            if validation.recommendation_version != decision.recommendation_version:
                blocking_reasons.append(
                    f"Catalyst validation is stale (v{validation.recommendation_version} != "
                    f"decision v{decision.recommendation_version})."
                )
            if validation.snapshot_digest != decision.snapshot_digest:
                blocking_reasons.append(
                    "Catalyst validation snapshot_digest does not match current decision."
                )
            if validation.validation_outcome != "VALID":
                blocking_reasons.append(
                    f"Catalyst validation outcome is '{validation.validation_outcome}', expected 'VALID'."
                )
            if not validation.finance_authorized:
                blocking_reasons.append(
                    "Catalyst validation does not confirm Finance authorization."
                )
            if (
                validation.recommendation_version == decision.recommendation_version
                and validation.snapshot_digest == decision.snapshot_digest
                and validation.validation_outcome == "VALID"
                and validation.finance_authorized
            ):
                validation_valid = True

        # 4. Amount & currency gate (INR + non-null non-negative integer paise)
        currency_valid = decision.currency == "INR"
        if not currency_valid:
            blocking_reasons.append(
                f"Unsupported currency '{decision.currency}'; only 'INR' is permitted."
            )

        amount_valid = False
        if decision.estimated_amount_paise is None:
            blocking_reasons.append(
                "Estimated amount in INR paise is missing/unverified (null); cannot prepare execution."
            )
        elif decision.estimated_amount_paise < 0:
            blocking_reasons.append(
                f"Estimated amount ({decision.estimated_amount_paise} paise) cannot be negative."
            )
        else:
            amount_valid = True

        if approval is not None and approval.approved_amount_paise != decision.estimated_amount_paise:
            amount_valid = False
            blocking_reasons.append(
                "Approved amount does not match decision estimated_amount_paise."
            )

        # 5. Conflicting or already-executed active financial actions
        no_conflicts = True
        investigation = self.db.get(Investigation, decision.investigation_pk)
        if investigation is None:
            no_conflicts = False
            blocking_reasons.append("Linked Investigation record is missing.")
        else:
            inv_refs = list(investigation.invoice_references or [])
            if inv_refs:
                invoices = list(
                    self.db.scalars(
                        select(Invoice)
                        .where(Invoice.invoice_number.in_(inv_refs))
                        .options(
                            selectinload(Invoice.credit_notes),
                            selectinload(Invoice.refunds),
                        )
                    ).all()
                )
                for inv in invoices:
                    if decision.recommended_action == "credit_note_review":
                        conflicting_cns = [
                            f"{cn.credit_note_reference} (status='{cn.status}')"
                            for cn in inv.credit_notes
                            if cn.status in BLOCKING_CREDIT_NOTE_STATUSES
                        ]
                        if conflicting_cns:
                            no_conflicts = False
                            blocking_reasons.append(
                                f"Conflicting CreditNote(s) already exist on "
                                f"{inv.invoice_number}: {', '.join(conflicting_cns)}."
                            )
                    elif decision.recommended_action == "refund_review":
                        conflicting_refunds = [
                            f"{r.refund_reference} (status='{r.status}')"
                            for r in inv.refunds
                            if r.status in BLOCKING_REFUND_STATUSES
                        ]
                        if conflicting_refunds:
                            no_conflicts = False
                            blocking_reasons.append(
                                f"Conflicting Refund(s) already exist on "
                                f"{inv.invoice_number}: {', '.join(conflicting_refunds)}."
                            )

        eligible = len(blocking_reasons) == 0
        preflight_checks = {
            "finance_approved": approval_valid,
            "catalyst_valid": validation_valid,
            "snapshot_integrity": digest_matches_live,
            "amount_and_currency_valid": currency_valid and amount_valid,
            "no_conflicting_financial_action": no_conflicts,
        }
        return _GateEvaluation(
            eligible=eligible,
            blocking_reasons=blocking_reasons,
            preflight_checks=preflight_checks,
            approval=approval,
            validation=validation,
        )

    def prepare_intents(
        self,
        *,
        actor: User | None,
        decision_ids: list[str] | None = None,
    ) -> list[ExecutionIntent]:
        """Evaluate pre-flight eligibility and prepare/re-evaluate ExecutionIntents atomically."""
        decisions = self._acquire_lock(decision_ids)
        now = utc_now()
        result_intents: list[ExecutionIntent] = []

        for decision in decisions:
            idempotency_key = compute_execution_idempotency_key(
                decision_id=decision.decision_id,
                recommendation_version=decision.recommendation_version,
                snapshot_digest=decision.snapshot_digest,
                action_type=decision.recommended_action,
                amount_paise=decision.estimated_amount_paise,
                currency=decision.currency,
            )

            active_intents = list(
                self.db.scalars(
                    select(ExecutionIntent).where(
                        ExecutionIntent.decision_pk == decision.id,
                        ExecutionIntent.status.in_(["BLOCKED", "READY_FOR_EXECUTION"]),
                    )
                ).all()
            )

            same_key_intent: ExecutionIntent | None = None
            for existing in active_intents:
                if existing.idempotency_key != idempotency_key:
                    existing.status = "STALE_INVALIDATED"
                    existing.invalidated_at = now
                    existing.invalidation_reason = (
                        "Underlying recommendation version, snapshot digest, action, or amount changed."
                    )
                    self._record_audit(
                        actor=actor,
                        event_type="execution_intent.stale_invalidated",
                        entity_id=existing.intent_id,
                        outcome="recorded",
                        summary=(
                            f"ExecutionIntent {existing.intent_id} transitioned to STALE_INVALIDATED "
                            f"because recommendation {decision.decision_id} changed."
                        ),
                        details={
                            "decision_id": decision.decision_id,
                            "old_idempotency_key": existing.idempotency_key,
                            "new_idempotency_key": idempotency_key,
                        },
                    )
                else:
                    same_key_intent = existing

            gate = self._evaluate_preflight_gate(decision)

            if same_key_intent is not None:
                same_key_intent.approval_pk = gate.approval.id if gate.approval else None
                same_key_intent.approval_reference = (
                    gate.approval.approval_reference if gate.approval else None
                )
                same_key_intent.validation_pk = gate.validation.id if gate.validation else None
                same_key_intent.validation_id = (
                    gate.validation.validation_id if gate.validation else None
                )
                same_key_intent.preflight_checks = gate.preflight_checks
                same_key_intent.prepared_by_user_id = actor.id if actor else None

                if same_key_intent.status == "READY_FOR_EXECUTION":
                    if gate.eligible:
                        same_key_intent.blocking_reasons = []
                        self._record_audit(
                            actor=actor,
                            event_type="execution_intent.reevaluated_ready",
                            entity_id=same_key_intent.intent_id,
                            outcome="allowed",
                            summary=(
                                f"ExecutionIntent {same_key_intent.intent_id} re-verified "
                                f"READY_FOR_EXECUTION for {decision.decision_id}."
                            ),
                            details={"idempotency_key": idempotency_key},
                        )
                    else:
                        same_key_intent.status = "STALE_INVALIDATED"
                        same_key_intent.blocking_reasons = gate.blocking_reasons
                        same_key_intent.invalidated_at = now
                        same_key_intent.invalidation_reason = "; ".join(gate.blocking_reasons)
                        self._record_audit(
                            actor=actor,
                            event_type="execution_intent.stale_invalidated",
                            entity_id=same_key_intent.intent_id,
                            outcome="denied",
                            summary=(
                                f"ExecutionIntent {same_key_intent.intent_id} transitioned from "
                                f"READY_FOR_EXECUTION to STALE_INVALIDATED."
                            ),
                            details={"blocking_reasons": gate.blocking_reasons},
                        )
                elif same_key_intent.status == "BLOCKED":
                    same_key_intent.blocking_reasons = gate.blocking_reasons
                    if gate.eligible:
                        same_key_intent.status = "READY_FOR_EXECUTION"
                        self._record_audit(
                            actor=actor,
                            event_type="execution_intent.promoted_ready",
                            entity_id=same_key_intent.intent_id,
                            outcome="allowed",
                            summary=(
                                f"Previously BLOCKED ExecutionIntent {same_key_intent.intent_id} "
                                f"passed full pre-flight gate and is now READY_FOR_EXECUTION."
                            ),
                            details={
                                "decision_id": decision.decision_id,
                                "idempotency_key": idempotency_key,
                            },
                        )
                    else:
                        self._record_audit(
                            actor=actor,
                            event_type="execution_intent.reevaluated_blocked",
                            entity_id=same_key_intent.intent_id,
                            outcome="denied",
                            summary=(
                                f"ExecutionIntent {same_key_intent.intent_id} remains BLOCKED "
                                f"after re-evaluation."
                            ),
                            details={"blocking_reasons": gate.blocking_reasons},
                        )

                result_intents.append(same_key_intent)
                continue

            new_status = "READY_FOR_EXECUTION" if gate.eligible else "BLOCKED"
            intent = ExecutionIntent(
                intent_id=f"INT-{uuid4().hex[:10].upper()}",
                decision_pk=decision.id,
                investigation_pk=decision.investigation_pk,
                approval_pk=gate.approval.id if gate.approval else None,
                validation_pk=gate.validation.id if gate.validation else None,
                decision_id=decision.decision_id,
                investigation_id=decision.investigation_id,
                approval_reference=gate.approval.approval_reference if gate.approval else None,
                validation_id=gate.validation.validation_id if gate.validation else None,
                recommendation_version=decision.recommendation_version,
                snapshot_digest=decision.snapshot_digest,
                action_type=decision.recommended_action,
                amount_paise=decision.estimated_amount_paise,
                currency=decision.currency,
                idempotency_key=idempotency_key,
                status=new_status,
                blocking_reasons=gate.blocking_reasons,
                preflight_checks=gate.preflight_checks,
                prepared_by_user_id=actor.id if actor else None,
            )
            self.db.add(intent)
            self._record_audit(
                actor=actor,
                event_type=(
                    "execution_intent.prepared_ready"
                    if gate.eligible
                    else "execution_intent.prepared_blocked"
                ),
                entity_id=intent.intent_id,
                outcome="allowed" if gate.eligible else "denied",
                summary=(
                    f"Prepared ExecutionIntent {intent.intent_id} ({new_status}) for "
                    f"{decision.decision_id} v{decision.recommendation_version}."
                ),
                details={
                    "decision_id": decision.decision_id,
                    "idempotency_key": idempotency_key,
                    "blocking_reasons": gate.blocking_reasons,
                },
            )
            result_intents.append(intent)

        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="duplicate_execution_intent",
                message="Concurrent execution-intent preparation conflict detected.",
            ) from exc

        for item in result_intents:
            self.db.refresh(item)

        logger.info("ExecutionPreparationService processed %d intent(s).", len(result_intents))
        return result_intents
