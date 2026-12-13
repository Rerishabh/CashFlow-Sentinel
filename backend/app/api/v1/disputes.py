from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import get_or_404, paginate_query
from app.core.rbac import PERM_READ_FINANCIALS
from app.database.session import get_db
from app.models.financial import Dispute
from app.schemas.common import PaginatedResponse
from app.schemas.financial import DisputeRead

router = APIRouter(
    prefix="/disputes",
    tags=["Disputes"],
    dependencies=[Depends(require_permission(PERM_READ_FINANCIALS))],
)


@router.get("", response_model=PaginatedResponse[DisputeRead], summary="List disputes")
def list_disputes(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    status: str | None = Query(None, description="Filter by dispute status"),
    invoice_id: int | None = Query(None, ge=1, description="Filter by invoice ID"),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DisputeRead]:
    stmt = select(Dispute)
    if status is not None:
        stmt = stmt.where(Dispute.status == status)
    if invoice_id is not None:
        stmt = stmt.where(Dispute.invoice_id == invoice_id)
    items, total = paginate_query(db, Dispute, stmt, page, page_size)
    return PaginatedResponse[DisputeRead].create(
        items=[DisputeRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{dispute_id}", response_model=DisputeRead, summary="Get dispute by ID")
def get_dispute(dispute_id: int, db: Session = Depends(get_db)) -> DisputeRead:
    dispute = get_or_404(db, Dispute, dispute_id, "Dispute")
    return DisputeRead.model_validate(dispute)
