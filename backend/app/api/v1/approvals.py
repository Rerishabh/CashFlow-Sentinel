from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.rbac import PERM_READ_APPROVALS
from app.database.session import get_db
from app.models.governance import FinanceApproval
from app.schemas.common import PaginatedResponse
from app.schemas.governance import FinanceApprovalRead
from app.services.governance.approval_service import ApprovalService

router = APIRouter(
    prefix="/approvals",
    tags=["Finance Approvals"],
    dependencies=[Depends(require_permission(PERM_READ_APPROVALS))],
)


def to_approval_read(db: Session, approval: FinanceApproval) -> FinanceApprovalRead:
    """Serialize FinanceApproval enriched with live verify_approval_validity state."""
    is_valid, validity_reasons = ApprovalService(db).verify_approval_validity(
        approval.approval_reference
    )
    decision = approval.decision
    reviewer = approval.reviewer
    is_stale = (
        decision is None
        or approval.recommendation_version != decision.recommendation_version
        or approval.snapshot_digest != decision.snapshot_digest
    )
    return FinanceApprovalRead(
        approval_reference=approval.approval_reference,
        decision_id=approval.decision_id,
        investigation_id=approval.investigation_id,
        reviewer_role=approval.reviewer_role,
        reviewer_email=reviewer.email if reviewer else None,
        outcome=approval.outcome,  # type: ignore[arg-type]
        reason=approval.reason,
        approved_amount_paise=approval.approved_amount_paise,
        currency=approval.currency,  # type: ignore[arg-type]
        recommendation_version=approval.recommendation_version,
        snapshot_digest=approval.snapshot_digest,
        status=approval.status,  # type: ignore[arg-type]
        is_valid=is_valid,
        validity_reasons=validity_reasons,
        is_stale=is_stale,
        decision_status=decision.decision_status if decision else "unknown",
        created_at=approval.created_at,
    )


@router.get(
    "",
    response_model=PaginatedResponse[FinanceApprovalRead],
    summary="List Finance approval/rejection records",
)
def list_approvals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    decision_id: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    outcome: str | None = Query(None),
    db: Session = Depends(get_db),
) -> PaginatedResponse[FinanceApprovalRead]:
    stmt = select(FinanceApproval).options(
        selectinload(FinanceApproval.decision),
        selectinload(FinanceApproval.reviewer),
    )
    if decision_id is not None:
        stmt = stmt.where(FinanceApproval.decision_id == decision_id)
    if status_filter is not None:
        stmt = stmt.where(FinanceApproval.status == status_filter)
    if outcome is not None:
        stmt = stmt.where(FinanceApproval.outcome == outcome)

    items, total = paginate_query(db, FinanceApproval, stmt, page, page_size)
    return PaginatedResponse[FinanceApprovalRead].create(
        items=[to_approval_read(db, item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{approval_id}",
    response_model=FinanceApprovalRead,
    summary="Get Finance approval record by approval_reference",
)
def get_approval(approval_id: str, db: Session = Depends(get_db)) -> FinanceApprovalRead:
    approval = db.scalar(
        select(FinanceApproval)
        .options(
            selectinload(FinanceApproval.decision),
            selectinload(FinanceApproval.reviewer),
        )
        .where(FinanceApproval.approval_reference == approval_id)
    )
    if approval is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"FinanceApproval '{approval_id}' was not found.",
        )
    return to_approval_read(db, approval)
