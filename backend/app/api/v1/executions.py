from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.rbac import (
    PERM_EXECUTE_EXECUTION_INTENTS,
    PERM_READ_EXECUTION_INTENTS,
    PERM_RECONCILE_EXECUTION_INTENTS,
)
from app.database.session import get_db
from app.integrations.zoho.sandbox_adapter import ZohoSandboxExecutionAdapter
from app.integrations.zoho.sandbox_governance import SandboxWriteGovernanceGuard
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager
from app.models.execution import ExecutionAttempt
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.execution import (
    ExecutionAttemptRead,
    ExecutionDispatchRequest,
    ExecutionMarkUncertainRequest,
    ExecutionReconcileRequest,
    ExecutionRecoveryImportResponse,
)
from app.services.execution.dispatch_service import SandboxDispatchService
from app.services.execution.reconciliation_service import ExecutionReconciliationService

router = APIRouter(prefix="/executions", tags=["Sandbox Executions"])


def get_sandbox_execution_adapter() -> ZohoSandboxExecutionAdapter:
    """Construct the sandbox adapter strictly from sandbox settings (no production fallback)."""
    settings = get_settings()
    token_mgr = SandboxOAuthTokenManager(settings)
    http_transport = SandboxBooksHttpTransport(settings, token_mgr)
    return ZohoSandboxExecutionAdapter(
        sandbox_enabled=settings.zoho_sandbox_enabled,
        organization_id=settings.zoho_sandbox_organization_id,
        transport=None,
        write_guard=SandboxWriteGovernanceGuard(settings),
        http_transport=http_transport,
        settings=settings,
    )


@router.post(
    "/dispatch",
    response_model=ExecutionAttemptRead,
    summary="Dispatch a READY_FOR_EXECUTION intent to the Zoho sandbox adapter",
)
def dispatch_sandbox_execution(
    payload: ExecutionDispatchRequest,
    actor: User = Depends(require_permission(PERM_EXECUTE_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
    adapter: ZohoSandboxExecutionAdapter = Depends(get_sandbox_execution_adapter),
) -> ExecutionAttemptRead:
    attempt = SandboxDispatchService(db, adapter).dispatch(
        intent_id=payload.intent_id,
        expected_version=payload.recommendation_version,
        expected_snapshot_digest=payload.snapshot_digest,
        actor=actor,
    )
    loaded = db.scalar(
        select(ExecutionAttempt)
        .where(ExecutionAttempt.attempt_id == attempt.attempt_id)
        .options(selectinload(ExecutionAttempt.recovery_records))
    )
    return ExecutionAttemptRead.model_validate(loaded or attempt)


@router.post(
    "/recovery/import",
    response_model=ExecutionRecoveryImportResponse,
    summary="Import out-of-band JSONL fallback recovery records after DB restoration",
)
def import_recovery_fallback_records(
    actor: User = Depends(require_permission(PERM_RECONCILE_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> ExecutionRecoveryImportResponse:
    summary = ExecutionReconciliationService(db).import_fallback_records(actor=actor)
    return ExecutionRecoveryImportResponse(
        imported_count=summary.imported_count,
        skipped_count=summary.skipped_count,
        transitioned_to_uncertain_count=summary.transitioned_to_uncertain_count,
        recovery_ids=summary.recovery_ids,
        attempt_ids=summary.attempt_ids,
    )


@router.get(
    "",
    response_model=PaginatedResponse[ExecutionAttemptRead],
    summary="List execution ledger attempts",
)
def list_execution_attempts(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    attempt_status: str | None = Query(None, alias="status"),
    decision_id: str | None = Query(None),
    intent_id: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ExecutionAttemptRead]:
    stmt = select(ExecutionAttempt).options(selectinload(ExecutionAttempt.recovery_records))
    if attempt_status:
        stmt = stmt.where(ExecutionAttempt.status == attempt_status)
    if decision_id:
        stmt = stmt.where(ExecutionAttempt.decision_id == decision_id)
    if intent_id:
        stmt = stmt.where(ExecutionAttempt.intent_id == intent_id)

    items, total = paginate_query(db, ExecutionAttempt, stmt, page, page_size)
    return PaginatedResponse[ExecutionAttemptRead].create(
        items=[ExecutionAttemptRead.model_validate(a) for a in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{attempt_id}",
    response_model=ExecutionAttemptRead,
    summary="Get execution attempt detail",
)
def get_execution_attempt(
    attempt_id: str,
    _: User = Depends(require_permission(PERM_READ_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> ExecutionAttemptRead:
    attempt = db.scalar(
        select(ExecutionAttempt)
        .where(ExecutionAttempt.attempt_id == attempt_id)
        .options(selectinload(ExecutionAttempt.recovery_records))
    )
    if attempt is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"ExecutionAttempt '{attempt_id}' was not found.",
        )
    return ExecutionAttemptRead.model_validate(attempt)


@router.post(
    "/{attempt_id}/mark-uncertain",
    response_model=ExecutionAttemptRead,
    summary="Manually transition a stranded IN_PROGRESS attempt to UNCERTAIN",
)
def mark_execution_attempt_uncertain(
    attempt_id: str,
    payload: ExecutionMarkUncertainRequest,
    actor: User = Depends(require_permission(PERM_RECONCILE_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> ExecutionAttemptRead:
    attempt = ExecutionReconciliationService(db).mark_attempt_uncertain(
        attempt_id=attempt_id,
        recovery_notes=payload.recovery_notes,
        evidence_reference=payload.evidence_reference,
        external_reference_id=payload.external_reference_id,
        actor=actor,
    )
    loaded = db.scalar(
        select(ExecutionAttempt)
        .where(ExecutionAttempt.attempt_id == attempt.attempt_id)
        .options(selectinload(ExecutionAttempt.recovery_records))
    )
    return ExecutionAttemptRead.model_validate(loaded or attempt)


@router.post(
    "/{attempt_id}/reconcile",
    response_model=ExecutionAttemptRead,
    summary="Explicitly reconcile an UNCERTAIN execution attempt",
)
def reconcile_execution_attempt(
    attempt_id: str,
    payload: ExecutionReconcileRequest,
    actor: User = Depends(require_permission(PERM_RECONCILE_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> ExecutionAttemptRead:
    attempt = ExecutionReconciliationService(db).reconcile_attempt(
        attempt_id=attempt_id,
        target_status=payload.target_status,
        reconciliation_notes=payload.reconciliation_notes,
        external_reference_id=payload.external_reference_id,
        actor=actor,
    )
    loaded = db.scalar(
        select(ExecutionAttempt)
        .where(ExecutionAttempt.attempt_id == attempt.attempt_id)
        .options(selectinload(ExecutionAttempt.recovery_records))
    )
    return ExecutionAttemptRead.model_validate(loaded or attempt)


@router.post(
    "/{attempt_id}/reconcile-sandbox",
    response_model=ExecutionAttemptRead,
    summary="Reconcile an UNCERTAIN execution attempt via read-only sandbox GET /creditnotes",
)
def reconcile_execution_attempt_from_sandbox(
    attempt_id: str,
    actor: User = Depends(require_permission(PERM_RECONCILE_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
    adapter: ZohoSandboxExecutionAdapter = Depends(get_sandbox_execution_adapter),
) -> ExecutionAttemptRead:
    if adapter.http_transport is None:
        raise AppError(
            "Sandbox HTTP transport is not configured for reconciliation.",
            status_code=409,
            code="sandbox_transport_missing",
        )
    attempt = ExecutionReconciliationService(db).reconcile_uncertain_from_sandbox(
        attempt_id=attempt_id,
        http_transport=adapter.http_transport,
        actor=actor,
    )
    loaded = db.scalar(
        select(ExecutionAttempt)
        .where(ExecutionAttempt.attempt_id == attempt.attempt_id)
        .options(selectinload(ExecutionAttempt.recovery_records))
    )
    return ExecutionAttemptRead.model_validate(loaded or attempt)
