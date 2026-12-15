from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import threading
from uuid import uuid4

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger
from app.integrations.zoho.sandbox_adapter import (
    ZohoSandboxExecutionAdapter,
    _sanitize_error_text,
)
from app.models.base import utc_now
from app.models.execution import ExecutionAttempt, ExecutionIntent, ExecutionRecoveryRecord
from app.models.governance import AuditEvent
from app.models.user import User
from app.services.execution.authorization_service import PreExecutionAuthorizationService
from app.services.execution.ledger_service import ExecutionLedgerService

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover - POSIX branch
    import fcntl

logger = get_logger(__name__)

_FALLBACK_THREAD_LOCK = threading.Lock()


@contextmanager
def cross_process_fallback_lock(fallback_path: Path) -> Iterator[None]:
    """Acquire both an in-process thread lock and a cross-process file lock for JSONL writes."""
    lock_path = fallback_path.with_suffix(fallback_path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _FALLBACK_THREAD_LOCK:
        with lock_path.open("a+b") as lock_fh:
            if lock_path.stat().st_size == 0:
                lock_fh.write(b"0")
                lock_fh.flush()
            if os.name == "nt":
                lock_fh.seek(0)
                msvcrt.locking(lock_fh.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock_fh.seek(0)
                    msvcrt.locking(lock_fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:  # pragma: no cover - POSIX branch
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def append_jsonl_fallback_record(fallback_path: Path, payload: dict[str, object]) -> None:
    """Append a single JSONL recovery record under cross-process + thread locks with fsync."""
    with cross_process_fallback_lock(fallback_path):
        fallback_path.parent.mkdir(parents=True, exist_ok=True)
        with fallback_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())


@dataclass(frozen=True)
class SplitBrainRecoveryRecord:
    """Secondary in-memory mirror when post-success DB persistence fails."""

    attempt_id: str
    intent_id: str
    idempotency_key: str
    external_reference_id: str | None
    adapter_outcome: str
    persistence_error: str
    recorded_at: datetime


# Secondary process-local mirror (durable primary storage is ExecutionRecoveryRecord in DB).
SPLIT_BRAIN_RECOVERY_STORE: dict[str, SplitBrainRecoveryRecord] = {}


class SandboxDispatchService:
    """Controlled sandbox execution dispatch runner with durable split-brain & UNCERTAIN safety."""

    def __init__(
        self,
        db: Session,
        adapter: ZohoSandboxExecutionAdapter,
        recovery_store: dict[str, SplitBrainRecoveryRecord] | None = None,
        fallback_path: Path | None = None,
    ) -> None:
        self.db = db
        self.adapter = adapter
        self.recovery_store = (
            recovery_store if recovery_store is not None else SPLIT_BRAIN_RECOVERY_STORE
        )
        self.fallback_path = fallback_path or Path(
            get_settings().execution_recovery_fallback_path
        )

    def _write_out_of_band_fallback(self, payload: dict[str, object]) -> None:
        """Best-effort locked + fsynced JSONL fallback when the primary DB itself is unavailable."""
        append_jsonl_fallback_record(self.fallback_path, payload)

    def dispatch(
        self,
        *,
        intent_id: str,
        expected_version: int,
        expected_snapshot_digest: str,
        actor: User | None,
    ) -> ExecutionAttempt:
        """Authorize (PENDING), validate sandbox config, transition to IN_PROGRESS, and dispatch."""
        if self.adapter.write_guard is None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="sandbox_governance_missing",
                message="SandboxWriteGovernanceGuard is required; governance validation cannot be skipped.",
            )

        intent_row = self.db.scalar(
            select(ExecutionIntent).where(ExecutionIntent.intent_id == intent_id)
        )
        if intent_row is not None:
            try:
                self.adapter.validate_write_gate(
                    action_type=intent_row.action_type,
                    attempt_sandbox_mode=True,
                )
            except AppError as gate_err:
                self.db.add(
                    AuditEvent(
                        event_id=f"AUD-{uuid4().hex[:10].upper()}",
                        actor_user_id=actor.id if actor else None,
                        actor_role=actor.role if actor else "SYSTEM",
                        actor_email=actor.email if actor else None,
                        event_type="execution_dispatch.blocked_write_gate",
                        entity_type="execution_intent",
                        entity_id=intent_row.intent_id,
                        outcome="denied",
                        details_json={
                            "action_type": intent_row.action_type,
                            "error_code": gate_err.code,
                        },
                        summary=(
                            f"Blocked sandbox dispatch for {intent_row.intent_id}: "
                            f"{gate_err.code}."
                        ),
                    )
                )
                self.db.commit()
                raise

        org_id = self.adapter.validate_sandbox_config(attempt_sandbox_mode=True)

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

        ledger = ExecutionLedgerService(self.db)
        attempt = ledger.transition_attempt(
            attempt_id=attempt.attempt_id,
            new_status="IN_PROGRESS",
            actor=actor,
            outcome_notes="Dispatching authorized attempt to Zoho sandbox adapter.",
        )

        result = self.adapter.execute(attempt, db=self.db)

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
                now = utc_now()
                err_text = _sanitize_error_text(f"{type(exc).__name__}: {exc}")
                self.recovery_store[attempt.attempt_id] = SplitBrainRecoveryRecord(
                    attempt_id=attempt.attempt_id,
                    intent_id=attempt.intent_id,
                    idempotency_key=attempt.idempotency_key,
                    external_reference_id=result.external_reference_id,
                    adapter_outcome=result.outcome,
                    persistence_error=err_text,
                    recorded_at=now,
                )

                try:
                    fresh = self.db.scalar(
                        select(ExecutionAttempt).where(
                            ExecutionAttempt.attempt_id == attempt.attempt_id
                        )
                    )
                    if fresh is None:
                        raise RuntimeError("ExecutionAttempt disappeared during recovery.")

                    if fresh.status == "IN_PROGRESS":
                        ledger.transition_attempt(
                            attempt_id=fresh.attempt_id,
                            new_status="UNCERTAIN",
                            actor=actor,
                            external_reference_id=result.external_reference_id,
                            error_message=(
                                "External sandbox succeeded but local SUCCEEDED/audit persistence failed; "
                                "marked UNCERTAIN for reconciliation."
                            ),
                            acquire_lock=True,
                            auto_commit=False,
                        )

                    rec = ExecutionRecoveryRecord(
                        recovery_id=f"REC-{uuid4().hex[:10].upper()}",
                        attempt_pk=fresh.id,
                        attempt_id=fresh.attempt_id,
                        intent_id=fresh.intent_id,
                        idempotency_key=fresh.idempotency_key,
                        organization_id=org_id,
                        external_reference_id=result.external_reference_id,
                        adapter_outcome=result.outcome,
                        recovery_status="PENDING_RECONCILIATION",
                        persistence_error=err_text,
                    )
                    self.db.add(rec)
                    self.db.add(
                        AuditEvent(
                            event_id=f"AUD-{uuid4().hex[:10].upper()}",
                            actor_user_id=actor.id if actor else None,
                            actor_role=actor.role if actor else "SYSTEM",
                            actor_email=actor.email if actor else None,
                            event_type="execution_recovery.recorded",
                            entity_type="execution_recovery",
                            entity_id=rec.recovery_id,
                            outcome="recorded",
                            details_json={
                                "attempt_id": fresh.attempt_id,
                                "external_reference_id": result.external_reference_id,
                                "idempotency_key": fresh.idempotency_key,
                            },
                            summary=(
                                f"Durable recovery record {rec.recovery_id} created for "
                                f"attempt {fresh.attempt_id} (external_ref={result.external_reference_id})."
                            ),
                        )
                    )
                    self.db.commit()
                except Exception as db_exc:
                    self.db.rollback()
                    db_err_text = _sanitize_error_text(f"{type(db_exc).__name__}: {db_exc}")
                    fallback_payload: dict[str, object] = {
                        "attempt_id": attempt.attempt_id,
                        "intent_id": attempt.intent_id,
                        "idempotency_key": attempt.idempotency_key,
                        "organization_id": org_id,
                        "external_reference_id": result.external_reference_id,
                        "adapter_outcome": result.outcome,
                        "persistence_error": err_text,
                        "db_recovery_error": db_err_text,
                        "recorded_at": now.isoformat(),
                    }
                    try:
                        self._write_out_of_band_fallback(fallback_payload)
                    except Exception as fb_exc:
                        logger.error(
                            "Dual recovery failure for attempt=%s (%s); neither DB nor JSONL fallback succeeded.",
                            attempt.attempt_id,
                            type(fb_exc).__name__,
                        )
                        raise AppError(
                            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            code="post_execution_recovery_unavailable",
                            message=(
                                f"Sandbox execution succeeded (external_reference_id={result.external_reference_id}) "
                                f"for attempt '{attempt.attempt_id}', but neither database nor disk fallback "
                                "recovery persistence succeeded. Do not retry."
                            ),
                        ) from fb_exc

                    raise AppError(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        code="post_execution_db_recovery_failed",
                        message=(
                            f"Sandbox execution succeeded (external_reference_id={result.external_reference_id}) "
                            f"for attempt '{attempt.attempt_id}', and primary DB recovery persistence also failed; "
                            "an out-of-band recovery fallback artifact was written. Do not retry."
                        ),
                    ) from db_exc

                raise AppError(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    code="post_execution_persistence_failed",
                    message=(
                        f"Sandbox execution succeeded (external_reference_id={result.external_reference_id}) "
                        f"for attempt '{attempt.attempt_id}', but SUCCEEDED persistence failed. "
                        "A durable ExecutionRecoveryRecord was saved and retry is blocked until reconciled."
                    ),
                ) from exc

        if result.outcome == "UNCERTAIN":
            updated = ledger.transition_attempt(
                attempt_id=attempt.attempt_id,
                new_status="UNCERTAIN",
                actor=actor,
                error_message=result.sanitized_message,
                acquire_lock=True,
                auto_commit=False,
            )
            rec = ExecutionRecoveryRecord(
                recovery_id=f"REC-{uuid4().hex[:10].upper()}",
                attempt_pk=updated.id,
                attempt_id=updated.attempt_id,
                intent_id=updated.intent_id,
                idempotency_key=updated.idempotency_key,
                organization_id=org_id,
                external_reference_id=result.external_reference_id,
                adapter_outcome=result.outcome,
                recovery_status="PENDING_RECONCILIATION",
                persistence_error=result.sanitized_message,
            )
            self.db.add(rec)
            self.db.commit()
            self.db.refresh(updated)
            return updated

        return ledger.transition_attempt(
            attempt_id=attempt.attempt_id,
            new_status="FAILED",
            actor=actor,
            error_message=result.sanitized_message,
        )
