from typing import Any

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.core.config import Settings, get_settings
from app.core.exceptions import AppError
from app.core.rbac import PERM_READ_ZOHO_BOOKS, PERM_SYNC_ZOHO_BOOKS_READONLY
from app.database.session import get_db
from app.integrations.zoho.reconciliation import ZohoBooksReconciliationService
from app.integrations.zoho.sandbox_customer_sync import SandboxCustomerSyncService
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager
from app.integrations.zoho.sync_service import ZohoBooksSyncService
from app.models.user import User
from app.models.zoho import ZohoReconciliationSnapshot, ZohoSyncCheckpoint
from app.schemas.common import PaginatedResponse
from app.schemas.zoho import (
    ZohoBooksRecordPreview,
    ZohoDiscrepancyRead,
    ZohoReconciliationSummaryRead,
    ZohoSandboxCustomerSyncResponse,
    ZohoSyncCheckpointRead,
    ZohoSyncRunRequest,
    ZohoSyncRunResponse,
)

router = APIRouter(prefix="/integrations/zoho/books", tags=["Zoho Books (Read-Only)"])


def _latest_snapshots(
    db: Session,
) -> tuple[ZohoReconciliationSnapshot | None, ZohoReconciliationSnapshot | None]:
    latest = db.scalar(
        select(ZohoReconciliationSnapshot)
        .order_by(ZohoReconciliationSnapshot.id.desc())
        .limit(1)
    )
    last_ok = db.scalar(
        select(ZohoReconciliationSnapshot)
        .where(ZohoReconciliationSnapshot.is_last_successful.is_(True))
        .order_by(ZohoReconciliationSnapshot.id.desc())
        .limit(1)
    )
    return latest, last_ok


def _preview_records(
    db: Session,
    *,
    entity_key: str,
    page: int,
    page_size: int,
    status_filter: str | None = None,
) -> PaginatedResponse[ZohoBooksRecordPreview]:
    latest, last_ok = _latest_snapshots(db)
    source = latest if (latest and latest.mapped_records.get(entity_key)) else last_ok
    raw_items: list[dict[str, Any]] = (
        list(source.mapped_records.get(entity_key, [])) if source else []
    )
    if status_filter is not None:
        raw_items = [x for x in raw_items if str(x.get("status") or "") == status_filter]

    total = len(raw_items)
    offset = (page - 1) * page_size
    slice_items = [ZohoBooksRecordPreview(**x) for x in raw_items[offset : offset + page_size]]
    return PaginatedResponse[ZohoBooksRecordPreview].create(
        items=slice_items,
        total=total,
        page=page,
        page_size=page_size,
    )


def _to_reconciliation_summary(
    latest: ZohoReconciliationSnapshot | None,
    last_ok: ZohoReconciliationSnapshot | None,
) -> ZohoReconciliationSummaryRead:
    if latest is None:
        return ZohoReconciliationSummaryRead(
            fetch_status="not_run",
            reconciliation_status="not_run",
            authentication_state="not_checked",
        )

    # Preserve last successful discrepancies if latest failed completely
    discrepancies_src = (
        latest.discrepancies
        if latest.reconciliation_status in {"completed", "partial"}
        else (last_ok.discrepancies if last_ok else [])
    )
    return ZohoReconciliationSummaryRead(
        run_reference=latest.run_reference,
        fetch_status=latest.fetch_status,  # type: ignore[arg-type]
        reconciliation_status=latest.reconciliation_status,  # type: ignore[arg-type]
        authentication_state=latest.authentication_state,  # type: ignore[arg-type]
        pages_fetched=latest.pages_fetched,
        record_counts=dict(latest.record_counts or {}),
        discrepancy_count=len(discrepancies_src),
        error_summary=latest.error_summary,
        last_successful_run_reference=last_ok.run_reference if last_ok else None,
        last_successful_at=last_ok.executed_at if last_ok else None,
        executed_at=latest.executed_at,
        discrepancies=[ZohoDiscrepancyRead(**d) for d in discrepancies_src],
    )


@router.get(
    "/organization",
    summary="Get read-only Zoho Books organization preview",
)
def get_zoho_organization(
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    latest, last_ok = _latest_snapshots(db)
    source = latest if (latest and latest.organization_data) else last_ok
    return {
        "organization": source.organization_data if source else None,
        "fetch_status": latest.fetch_status if latest else "not_run",
        "authentication_state": latest.authentication_state if latest else "not_checked",
    }


@router.get(
    "/customers",
    response_model=PaginatedResponse[ZohoBooksRecordPreview],
    summary="List read-only Zoho Books customers",
)
def list_zoho_customers(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZohoBooksRecordPreview]:
    return _preview_records(
        db, entity_key="customers", page=page, page_size=page_size, status_filter=status
    )


@router.get(
    "/invoices",
    response_model=PaginatedResponse[ZohoBooksRecordPreview],
    summary="List read-only Zoho Books invoices",
)
def list_zoho_invoices(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZohoBooksRecordPreview]:
    return _preview_records(
        db, entity_key="invoices", page=page, page_size=page_size, status_filter=status
    )


@router.get(
    "/payments",
    response_model=PaginatedResponse[ZohoBooksRecordPreview],
    summary="List read-only Zoho Books payments",
)
def list_zoho_payments(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZohoBooksRecordPreview]:
    return _preview_records(
        db, entity_key="payments", page=page, page_size=page_size, status_filter=status
    )


@router.get(
    "/credit-notes",
    response_model=PaginatedResponse[ZohoBooksRecordPreview],
    summary="List read-only Zoho Books credit notes",
)
def list_zoho_credit_notes(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZohoBooksRecordPreview]:
    return _preview_records(
        db, entity_key="credit_notes", page=page, page_size=page_size, status_filter=status
    )


@router.get(
    "/refunds",
    response_model=PaginatedResponse[ZohoBooksRecordPreview],
    summary="List read-only Zoho Books refunds",
)
def list_zoho_refunds(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZohoBooksRecordPreview]:
    return _preview_records(
        db, entity_key="refunds", page=page, page_size=page_size, status_filter=status
    )


@router.get(
    "/reconciliation",
    response_model=ZohoReconciliationSummaryRead,
    summary="Get latest read-only Zoho Books reconciliation summary and discrepancies",
)
def get_zoho_reconciliation(
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> ZohoReconciliationSummaryRead:
    latest, last_ok = _latest_snapshots(db)
    return _to_reconciliation_summary(latest, last_ok)


@router.post(
    "/reconciliation/run",
    response_model=ZohoReconciliationSummaryRead,
    summary="Run read-only Zoho Books fetch and reconciliation comparison",
)
def run_zoho_reconciliation(
    actor: User = Depends(require_permission(PERM_SYNC_ZOHO_BOOKS_READONLY)),
    db: Session = Depends(get_db),
) -> ZohoReconciliationSummaryRead:
    snapshot = ZohoBooksReconciliationService(db).run_reconciliation(actor=actor)
    _, last_ok = _latest_snapshots(db)
    return _to_reconciliation_summary(snapshot, last_ok)


@router.get(
    "/reconciliation/history",
    response_model=PaginatedResponse[ZohoReconciliationSummaryRead],
    summary="List Zoho Books reconciliation run history",
)
def list_reconciliation_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    reconciliation_status: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZohoReconciliationSummaryRead]:
    stmt = select(ZohoReconciliationSnapshot)
    if reconciliation_status is not None:
        stmt = stmt.where(
            ZohoReconciliationSnapshot.reconciliation_status == reconciliation_status
        )
    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    offset = (page - 1) * page_size
    rows = list(
        db.scalars(
            stmt.order_by(ZohoReconciliationSnapshot.id.desc())
            .offset(offset)
            .limit(page_size)
        ).all()
    )
    _, last_ok = _latest_snapshots(db)
    return PaginatedResponse[ZohoReconciliationSummaryRead].create(
        items=[_to_reconciliation_summary(r, last_ok) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/reconciliation/history/{run_id}",
    response_model=ZohoReconciliationSummaryRead,
    summary="Get Zoho Books reconciliation run detail by run_reference",
)
def get_reconciliation_history_detail(
    run_id: str,
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> ZohoReconciliationSummaryRead:
    row = db.scalar(
        select(ZohoReconciliationSnapshot).where(
            ZohoReconciliationSnapshot.run_reference == run_id
        )
    )
    if row is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"Reconciliation run '{run_id}' was not found.",
        )
    _, last_ok = _latest_snapshots(db)
    return _to_reconciliation_summary(row, last_ok)


@router.get(
    "/sync/checkpoints",
    response_model=list[ZohoSyncCheckpointRead],
    summary="List incremental Zoho Books sync checkpoints",
)
def list_sync_checkpoints(
    _: User = Depends(require_permission(PERM_READ_ZOHO_BOOKS)),
    db: Session = Depends(get_db),
) -> list[ZohoSyncCheckpointRead]:
    rows = list(
        db.scalars(select(ZohoSyncCheckpoint).order_by(ZohoSyncCheckpoint.entity_type.asc())).all()
    )
    return [ZohoSyncCheckpointRead.model_validate(r) for r in rows]


@router.post(
    "/sync/run",
    response_model=ZohoSyncRunResponse,
    summary="Run incremental read-only Zoho Books synchronization",
)
def run_incremental_sync(
    payload: ZohoSyncRunRequest | None = Body(default=None),
    actor: User = Depends(require_permission(PERM_SYNC_ZOHO_BOOKS_READONLY)),
    db: Session = Depends(get_db),
) -> ZohoSyncRunResponse:
    req = payload or ZohoSyncRunRequest()
    outcome = ZohoBooksSyncService(db).run_incremental_sync(
        actor=actor,
        entity_types=req.entity_types,
        full_refresh=req.full_refresh,
    )
    _, last_ok = _latest_snapshots(db)
    return ZohoSyncRunResponse(
        checkpoints=[ZohoSyncCheckpointRead.model_validate(c) for c in outcome.checkpoints],
        reconciliation=_to_reconciliation_summary(outcome.reconciliation, last_ok),
        mappings_created=outcome.mappings_created,
        mappings_updated=outcome.mappings_updated,
        mappings_unchanged=outcome.mappings_unchanged,
    )


def get_sandbox_customer_sync_deps() -> tuple[Settings, SandboxBooksHttpTransport]:
    """Construct sandbox customer sync dependencies strictly from sandbox settings."""
    settings = get_settings()
    token_mgr = SandboxOAuthTokenManager(settings)
    http_transport = SandboxBooksHttpTransport(settings, token_mgr)
    return settings, http_transport


@router.post(
    "/sandbox/customers/sync",
    response_model=ZohoSandboxCustomerSyncResponse,
    summary="Run read-only sandbox customer mapping sync (GET /contacts)",
)
def run_sandbox_customer_sync(
    actor: User = Depends(require_permission(PERM_SYNC_ZOHO_BOOKS_READONLY)),
    db: Session = Depends(get_db),
    deps: tuple[Settings, SandboxBooksHttpTransport] = Depends(
        get_sandbox_customer_sync_deps
    ),
) -> ZohoSandboxCustomerSyncResponse:
    settings, http_transport = deps
    outcome = SandboxCustomerSyncService(
        db,
        settings=settings,
        http_transport=http_transport,
    ).sync_customers(actor=actor)
    return ZohoSandboxCustomerSyncResponse(
        organization_id=outcome.organization_id,
        checkpoint=ZohoSyncCheckpointRead.model_validate(outcome.checkpoint),
        fetch_status=outcome.fetch_status,
        pages_fetched=outcome.pages_fetched,
        records_fetched=outcome.records_fetched,
        mappings_created=outcome.mappings_created,
        mappings_updated=outcome.mappings_updated,
        mappings_unchanged=outcome.mappings_unchanged,
        deletions_inferred=outcome.deletions_inferred,
        unmatched_count=outcome.unmatched_count,
        error_message=outcome.error_message,
        warnings=outcome.warnings,
    )
