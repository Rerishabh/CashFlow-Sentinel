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
from app.models.user import User

logger = get_logger(__name__)

UNRESOLVED_ATTEMPT_STATUSES: frozenset[str] = frozenset(
    {"PENDING", "IN_PROGRESS", "UNCERTAIN"}
)
SUCCEEDED_ATTEMPT_STATUSES: frozenset[str] = frozenset(
    {"SUCCEEDED", "RECONCILED_SUCCEEDED"}
)
TERMINAL_ATTEMPT_STATUSES: frozenset[str] = frozenset(
    {"SUCCEEDED", "FAILED", "RECONCILED_SUCCEEDED", "RECONCILED_FAILED"}
)

ALLOWED_EXECUTION_TRANSITIONS: dict[str, frozenset[str]] = {
    "PENDING": frozenset({"IN_PROGRESS", "FAILED"}),
    "IN_PROGRESS": frozenset({"SUCCEEDED", "FAILED", "UNCERTAIN"}),
    "UNCERTAIN": frozenset({"RECONCILED_SUCCEEDED", "RECONCILED_FAILED"}),
    "SUCCEEDED": frozenset(),
    "FAILED": frozenset(),
    "RECONCILED_SUCCEEDED": frozenset(),
    "RECONCILED_FAILED": frozenset(),
}


class ExecutionLedgerService:
    """Persistent execution ledger and state machine (no Zoho financial writes in Stage 8E.1)."""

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
                entity_type="execution_attempt",
                entity_id=entity_id,
                outcome=outcome,
                details_json=details or {},
                summary=summary,
            )
        )

    def _acquire_sqlite_or_intent_lock(self, intent_id: str) -> ExecutionIntent:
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

    def _acquire_attempt_lock(self, attempt_id: str) -> ExecutionAttempt:
        dialect = self.db.bind.dialect.name if self.db.bind is not None else ""
        if dialect == "sqlite":
            if self.db.in_transaction():
                self.db.commit()
            self.db.execute(text("BEGIN IMMEDIATE"))
            attempt = self.db.scalar(
                select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == attempt_id)
            )
        else:
            attempt = self.db.scalar(
                select(ExecutionAttempt)
                .where(ExecutionAttempt.attempt_id == attempt_id)
                .with_for_update()
            )

        if attempt is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"ExecutionAttempt '{attempt_id}' was not found.",
            )
        return attempt

    def create_attempt(
        self,
        *,
        intent_id: str,
        actor: User | None,
        sandbox_mode: bool = True,
        acquire_lock: bool = True,
        auto_commit: bool = True,
    ) -> ExecutionAttempt:
        """Create a new PENDING ExecutionAttempt row if no unresolved/succeeded attempt exists."""
        if acquire_lock:
            intent = self._acquire_sqlite_or_intent_lock(intent_id)
        else:
            intent = self.db.scalar(
                select(ExecutionIntent).where(ExecutionIntent.intent_id == intent_id)
            )
            if intent is None:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="not_found",
                    message=f"ExecutionIntent '{intent_id}' was not found.",
                )

        if intent.status != "READY_FOR_EXECUTION":
            self._record_audit(
                actor=actor,
                event_type="execution_attempt.blocked_intent_not_ready",
                entity_id=intent.intent_id,
                outcome="denied",
                summary=(
                    f"Blocked execution attempt for {intent.intent_id}: "
                    f"intent status is '{intent.status}', expected 'READY_FOR_EXECUTION'."
                ),
                details={"intent_status": intent.status, "idempotency_key": intent.idempotency_key},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="intent_not_ready",
                message=(
                    f"ExecutionIntent '{intent.intent_id}' has status '{intent.status}' "
                    "and is not READY_FOR_EXECUTION."
                ),
            )

        if intent.currency != "INR":
            self._record_audit(
                actor=actor,
                event_type="execution_attempt.blocked_invalid_currency",
                entity_id=intent.intent_id,
                outcome="denied",
                summary=f"Blocked execution attempt for {intent.intent_id}: unsupported currency '{intent.currency}'.",
                details={"currency": intent.currency},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="unsupported_currency",
                message=f"Unsupported currency '{intent.currency}'; only 'INR' is permitted.",
            )

        existing_attempts = list(
            self.db.scalars(
                select(ExecutionAttempt)
                .where(ExecutionAttempt.idempotency_key == intent.idempotency_key)
                .order_by(ExecutionAttempt.id.desc())
            ).all()
        )

        for existing in existing_attempts:
            if existing.status in UNRESOLVED_ATTEMPT_STATUSES:
                self._record_audit(
                    actor=actor,
                    event_type="execution_attempt.blocked_unresolved",
                    entity_id=existing.attempt_id,
                    outcome="denied",
                    summary=(
                        f"Blocked new execution attempt for {intent.intent_id}: "
                        f"unresolved attempt {existing.attempt_id} is '{existing.status}'."
                    ),
                    details={
                        "existing_attempt_id": existing.attempt_id,
                        "existing_status": existing.status,
                        "idempotency_key": intent.idempotency_key,
                    },
                )
                self.db.commit()
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="unresolved_execution_attempt",
                    message=(
                        f"Existing attempt '{existing.attempt_id}' is '{existing.status}'; "
                        "cannot start another attempt until resolved or explicitly reconciled."
                    ),
                )

            if existing.status in SUCCEEDED_ATTEMPT_STATUSES:
                self._record_audit(
                    actor=actor,
                    event_type="execution_attempt.blocked_already_succeeded",
                    entity_id=existing.attempt_id,
                    outcome="denied",
                    summary=(
                        f"Blocked duplicate execution attempt for {intent.intent_id}: "
                        f"attempt {existing.attempt_id} already '{existing.status}'."
                    ),
                    details={
                        "existing_attempt_id": existing.attempt_id,
                        "existing_status": existing.status,
                        "idempotency_key": intent.idempotency_key,
                    },
                )
                self.db.commit()
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    code="execution_already_succeeded",
                    message=(
                        f"Execution already succeeded in attempt '{existing.attempt_id}' "
                        f"(status='{existing.status}')."
                    ),
                )

        attempt = ExecutionAttempt(
            attempt_id=f"ATT-{uuid4().hex[:10].upper()}",
            intent_pk=intent.id,
            intent_id=intent.intent_id,
            decision_id=intent.decision_id,
            idempotency_key=intent.idempotency_key,
            recommendation_version=intent.recommendation_version,
            snapshot_digest=intent.snapshot_digest,
            intent_status_at_start=intent.status,
            action_type=intent.action_type,
            amount_paise=intent.amount_paise,
            currency=intent.currency,
            sandbox_mode=sandbox_mode,
            status="PENDING",
            initiated_by_user_id=actor.id if actor else None,
            initiated_by_role=actor.role if actor else "SYSTEM",
        )
        self.db.add(attempt)
        self._record_audit(
            actor=actor,
            event_type="execution_attempt.created",
            entity_id=attempt.attempt_id,
            outcome="recorded",
            summary=(
                f"Created ExecutionAttempt {attempt.attempt_id} (PENDING, sandbox={sandbox_mode}) "
                f"for {intent.intent_id}."
            ),
            details={
                "intent_id": intent.intent_id,
                "decision_id": intent.decision_id,
                "idempotency_key": intent.idempotency_key,
                "amount_paise": intent.amount_paise,
                "currency": intent.currency,
                "sandbox_mode": sandbox_mode,
            },
        )
        if not auto_commit:
            return attempt

        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="unresolved_execution_attempt",
                message="Concurrent unresolved execution attempt already exists for this idempotency key.",
            ) from exc

        self.db.refresh(attempt)
        return attempt

    def transition_attempt(
        self,
        *,
        attempt_id: str,
        new_status: str,
        actor: User | None,
        external_reference_id: str | None = None,
        outcome_notes: str | None = None,
        error_message: str | None = None,
        reconciliation_notes: str | None = None,
        acquire_lock: bool = True,
        auto_commit: bool = True,
    ) -> ExecutionAttempt:
        """Validate and apply an execution attempt state transition with atomic audit logging."""
        if acquire_lock:
            attempt = self._acquire_attempt_lock(attempt_id)
        else:
            attempt = self.db.scalar(
                select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == attempt_id)
            )
            if attempt is None:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    code="not_found",
                    message=f"ExecutionAttempt '{attempt_id}' was not found.",
                )
        allowed = ALLOWED_EXECUTION_TRANSITIONS.get(attempt.status, frozenset())
        if new_status not in allowed:
            self._record_audit(
                actor=actor,
                event_type="execution_attempt.invalid_transition",
                entity_id=attempt.attempt_id,
                outcome="denied",
                summary=(
                    f"Rejected invalid transition '{attempt.status}' -> '{new_status}' "
                    f"on {attempt.attempt_id}."
                ),
                details={"from_status": attempt.status, "to_status": new_status},
            )
            self.db.commit()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="invalid_execution_transition",
                message=(
                    f"Cannot transition ExecutionAttempt '{attempt.attempt_id}' "
                    f"from '{attempt.status}' to '{new_status}'."
                ),
            )

        if new_status in {"RECONCILED_SUCCEEDED", "RECONCILED_FAILED"} and not (
            reconciliation_notes and reconciliation_notes.strip()
        ):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="reconciliation_notes_required",
                message="Explicit reconciliation_notes are required when resolving an UNCERTAIN attempt.",
            )

        prev_status = attempt.status
        attempt.status = new_status
        if external_reference_id is not None:
            attempt.external_reference_id = external_reference_id
        if outcome_notes is not None:
            attempt.outcome_notes = outcome_notes
        if error_message is not None:
            attempt.error_message = error_message
        if reconciliation_notes is not None:
            attempt.reconciliation_notes = reconciliation_notes.strip()
        if new_status in TERMINAL_ATTEMPT_STATUSES:
            attempt.completed_at = utc_now()

        event_type = (
            f"execution_attempt.reconciled_{new_status.lower()}"
            if prev_status == "UNCERTAIN"
            else f"execution_attempt.transition_{new_status.lower()}"
        )
        self._record_audit(
            actor=actor,
            event_type=event_type,
            entity_id=attempt.attempt_id,
            outcome="recorded",
            summary=(
                f"Transitioned ExecutionAttempt {attempt.attempt_id}: "
                f"{prev_status} -> {new_status}."
            ),
            details={
                "from_status": prev_status,
                "to_status": new_status,
                "external_reference_id": attempt.external_reference_id,
                "idempotency_key": attempt.idempotency_key,
            },
        )
        if not auto_commit:
            return attempt

        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="execution_ledger_conflict",
                message="Database constraint conflict while updating ExecutionAttempt.",
            ) from exc

        self.db.refresh(attempt)
        return attempt
