from uuid import uuid4

from fastapi import status
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.models.base import utc_now
from app.models.execution import ExecutionAttempt, ExecutionIntent
from app.models.governance import AuditEvent
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.execution.ledger_service import ExecutionLedgerService
from app.services.execution.preparation_service import ExecutionPreparationService

logger = get_logger(__name__)


class PreExecutionAuthorizationService:
    """Fresh pre-execution revalidation & confirmation gate before opening ledger attempts.

    Does NOT perform Zoho financial write calls or execution dispatch.
    """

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

    def _acquire_intent_lock(self, intent_id: str) -> ExecutionIntent:
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
            intent = self.db.scalar(
                select(ExecutionIntent).where(ExecutionIntent.intent_id == intent_id)
            )
        else:
            intent = self.db.scalar(
                select(ExecutionIntent)
                .where(ExecutionIntent.intent_id == intent_id)
                .with_for_update()
            )

        if intent is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"ExecutionIntent '{intent_id}' was not found.",
            )
        return intent

    def authorize_and_open_attempt(
        self,
        *,
        intent_id: str,
        expected_version: int,
        expected_snapshot_digest: str,
        actor: User | None,
        sandbox_mode: bool = True,
        start_in_progress: bool = False,
    ) -> ExecutionAttempt:
        """Revalidate all governance, Catalyst, amount, and conflict rules before opening an attempt."""
        intent = self._acquire_intent_lock(intent_id)

        # 1. Intent must currently be READY_FOR_EXECUTION
        if intent.status != "READY_FOR_EXECUTION":
            self._record_audit(
                actor=actor,
                event_type="execution_authorization.denied_intent_not_ready",
                entity_id=intent.intent_id,
                outcome="denied",
                summary=(
                    f"Pre-execution authorization denied for {intent.intent_id}: "
                    f"intent status is '{intent.status}'."
                ),
                details={"intent_status": intent.status},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="intent_not_ready",
                message=(
                    f"ExecutionIntent '{intent.intent_id}' has status '{intent.status}' "
                    "and cannot be authorized for execution."
                ),
            )

        # 2. Explicit confirmation binding must match intent version & digest
        if (
            expected_version != intent.recommendation_version
            or expected_snapshot_digest != intent.snapshot_digest
        ):
            self._record_audit(
                actor=actor,
                event_type="execution_authorization.denied_confirmation_mismatch",
                entity_id=intent.intent_id,
                outcome="denied",
                summary=(
                    f"Pre-execution authorization denied for {intent.intent_id}: "
                    "confirmation version/digest mismatch."
                ),
                details={
                    "expected_version": expected_version,
                    "intent_version": intent.recommendation_version,
                    "expected_snapshot_digest": expected_snapshot_digest,
                    "intent_snapshot_digest": intent.snapshot_digest,
                },
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="confirmation_binding_mismatch",
                message=(
                    "Confirmation version or snapshot_digest does not match "
                    f"ExecutionIntent '{intent.intent_id}'."
                ),
            )

        # 3. Fresh revalidation against live database state
        decision = self.db.get(DecisionRecommendation, intent.decision_pk)
        reasons: list[str] = []
        if decision is None:
            reasons.append("Linked DecisionRecommendation record is missing.")
            preflight_checks: dict[str, object] = {}
        else:
            if decision.recommendation_version != intent.recommendation_version:
                reasons.append(
                    f"Recommendation version changed (v{decision.recommendation_version} != "
                    f"intent v{intent.recommendation_version})."
                )
            if decision.snapshot_digest != intent.snapshot_digest:
                reasons.append(
                    "Decision snapshot_digest no longer matches prepared ExecutionIntent."
                )
            if decision.estimated_amount_paise != intent.amount_paise:
                reasons.append(
                    "Decision estimated_amount_paise no longer matches prepared ExecutionIntent."
                )
            if decision.currency != intent.currency:
                reasons.append(
                    f"Decision currency '{decision.currency}' no longer matches intent '{intent.currency}'."
                )

            gate = ExecutionPreparationService(self.db)._evaluate_preflight_gate(decision)
            preflight_checks = gate.preflight_checks
            for r in gate.blocking_reasons:
                if r not in reasons:
                    reasons.append(r)

        if reasons:
            now = utc_now()
            intent.status = "STALE_INVALIDATED"
            intent.invalidated_at = now
            intent.invalidation_reason = "; ".join(reasons)
            intent.blocking_reasons = reasons
            intent.preflight_checks = preflight_checks

            self._record_audit(
                actor=actor,
                event_type="execution_authorization.denied_stale_invalidated",
                entity_id=intent.intent_id,
                outcome="denied",
                summary=(
                    f"Pre-execution revalidation failed for {intent.intent_id}; "
                    "transitioned to STALE_INVALIDATED."
                ),
                details={"reasons": reasons},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="pre_execution_revalidation_failed",
                message=(
                    f"Pre-execution revalidation failed for '{intent.intent_id}'; "
                    f"intent transitioned to STALE_INVALIDATED: {'; '.join(reasons)}"
                ),
            )

        # 4. All fresh checks passed -> authorize and open ledger attempt atomically
        self._record_audit(
            actor=actor,
            event_type="execution_authorization.granted",
            entity_id=intent.intent_id,
            outcome="allowed",
            summary=(
                f"Pre-execution authorization granted for {intent.intent_id} "
                f"(v{intent.recommendation_version})."
            ),
            details={
                "decision_id": intent.decision_id,
                "idempotency_key": intent.idempotency_key,
                "sandbox_mode": sandbox_mode,
            },
        )

        ledger = ExecutionLedgerService(self.db)
        attempt = ledger.create_attempt(
            intent_id=intent.intent_id,
            actor=actor,
            sandbox_mode=sandbox_mode,
            acquire_lock=False,
            auto_commit=False,
        )
        if start_in_progress:
            self.db.flush()
            attempt = ledger.transition_attempt(
                attempt_id=attempt.attempt_id,
                new_status="IN_PROGRESS",
                actor=actor,
                acquire_lock=False,
                auto_commit=False,
            )

        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="unresolved_execution_attempt",
                message="Concurrent unresolved execution attempt conflict.",
            ) from exc

        self.db.refresh(attempt)
        return attempt
