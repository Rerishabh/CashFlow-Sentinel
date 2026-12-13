from dataclasses import dataclass
from datetime import datetime

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.integrations.zoho.sandbox_adapter import ZohoSandboxExecutionAdapter
from app.models.base import utc_now
from app.models.execution import ExecutionAttempt
from app.models.user import User
from app.services.execution.authorization_service import PreExecutionAuthorizationService
from app.services.execution.ledger_service import ExecutionLedgerService

logger = get_logger(__name__)


@dataclass(frozen=True)
class SplitBrainRecoveryRecord:
    """In-memory diagnostic/reconciliation context when post-success DB persistence fails.

    NOTE: This in-memory store is temporary and non-durable across a process restart.
    """

    attempt_id: str
    intent_id: str
    idempotency_key: str
    external_reference_id: str | None
    adapter_outcome: str
    persistence_error: str
    recorded_at: datetime


# Process-local temporary recovery store (non-durable across restarts).
SPLIT_BRAIN_RECOVERY_STORE: dict[str, SplitBrainRecoveryRecord] = {}


class SandboxDispatchService:
    """Controlled sandbox execution dispatch runner with split-brain & UNCERTAIN safety."""

    def __init__(
        self,
        db: Session,
        adapter: ZohoSandboxExecutionAdapter,
        recovery_store: dict[str, SplitBrainRecoveryRecord] | None = None,
    ) -> None:
        self.db = db
        self.adapter = adapter
        self.recovery_store = (
            recovery_store if recovery_store is not None else SPLIT_BRAIN_RECOVERY_STORE
        )

    def dispatch(
        self,
        *,
        intent_id: str,
        expected_version: int,
        expected_snapshot_digest: str,
        actor: User | None,
    ) -> ExecutionAttempt:
        """Authorize (PENDING), validate sandbox config, transition to IN_PROGRESS, and dispatch."""
        # 1. Validate sandbox configuration before creating/mutating any attempt
        self.adapter.validate_sandbox_config(attempt_sandbox_mode=True)

        # 2. Authorize via Stage 8E.2 (leaves newly authorized attempt in PENDING)
        auth_svc = PreExecutionAuthorizationService(self.db)
        attempt = auth_svc.authorize_and_open_attempt(
            intent_id=intent_id,
            expected_version=expected_version,
            expected_snapshot_digest=expected_snapshot_digest,
            actor=actor,
            sandbox_mode=True,
            start_in_progress=False,
        )
        assert attempt.status == "PENDING"

        # 3. Transition PENDING -> IN_PROGRESS immediately before adapter dispatch
        ledger = ExecutionLedgerService(self.db)
        attempt = ledger.transition_attempt(
            attempt_id=attempt.attempt_id,
            new_status="IN_PROGRESS",
            actor=actor,
            outcome_notes="Dispatching authorized attempt to Zoho sandbox adapter.",
        )

        # 4. Invoke sandbox adapter transport (mocked/injectable in Stage 8E.3)
        result = self.adapter.execute(attempt)

        # 5. Persist outcome with split-brain protection
        if result.outcome == "SUCCEEDED":
            try:
                return ledger.transition_attempt(
                    attempt_id=attempt.attempt_id,
                    new_status="SUCCEEDED",
                    actor=actor,
                    external_reference_id=result.external_reference_id,
                    outcome_notes=result.sanitized_message,
                )
            except Exception as exc:
                self.db.rollback()
                # Preserve external_reference_id & reconciliation context in recoverable in-memory state
                self.recovery_store[attempt.attempt_id] = SplitBrainRecoveryRecord(
                    attempt_id=attempt.attempt_id,
                    intent_id=attempt.intent_id,
                    idempotency_key=attempt.idempotency_key,
                    external_reference_id=result.external_reference_id,
                    adapter_outcome=result.outcome,
                    persistence_error=f"{type(exc).__name__}: {exc}",
                    recorded_at=utc_now(),
                )
                logger.error(
                    "Post-success persistence failed for attempt=%s external_ref=%s; "
                    "recorded in temporary in-memory recovery store (never marking FAILED).",
                    attempt.attempt_id,
                    result.external_reference_id,
                )

                # Best-effort attempt to record UNCERTAIN if session allows (never FAILED)
                try:
                    fresh = self.db.scalar(
                        select(ExecutionAttempt).where(
                            ExecutionAttempt.attempt_id == attempt.attempt_id
                        )
                    )
                    if fresh is not None and fresh.status == "IN_PROGRESS":
                        ledger.transition_attempt(
                            attempt_id=fresh.attempt_id,
                            new_status="UNCERTAIN",
                            actor=actor,
                            external_reference_id=result.external_reference_id,
                            error_message=(
                                "External sandbox succeeded but local SUCCEEDED/audit persistence failed; "
                                "marked UNCERTAIN for reconciliation."
                            ),
                        )
                except Exception:
                    self.db.rollback()

                raise AppError(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    code="post_execution_persistence_failed",
                    message=(
                        f"Sandbox execution succeeded (external_reference_id={result.external_reference_id}) "
                        f"for attempt '{attempt.attempt_id}', but local persistence failed. "
                        "Attempt remains unresolved and blocked from retry until reconciled."
                    ),
                ) from exc

        if result.outcome == "UNCERTAIN":
            return ledger.transition_attempt(
                attempt_id=attempt.attempt_id,
                new_status="UNCERTAIN",
                actor=actor,
                error_message=result.sanitized_message,
            )

        return ledger.transition_attempt(
            attempt_id=attempt.attempt_id,
            new_status="FAILED",
            actor=actor,
            error_message=result.sanitized_message,
        )
