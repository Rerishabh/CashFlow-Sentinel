from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import get_or_404, paginate_query
from app.core.rbac import PERM_READ_FINANCIALS
from app.database.session import get_db
from app.models.financial import Payment
from app.schemas.common import PaginatedResponse
from app.schemas.financial import PaymentRead

router = APIRouter(
    prefix="/payments",
    tags=["Payments"],
    dependencies=[Depends(require_permission(PERM_READ_FINANCIALS))],
)


@router.get("", response_model=PaginatedResponse[PaymentRead], summary="List payments")
def list_payments(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    status: str | None = Query(None, description="Filter by payment status"),
    invoice_id: int | None = Query(None, ge=1, description="Filter by invoice ID"),
    db: Session = Depends(get_db),
) -> PaginatedResponse[PaymentRead]:
    stmt = select(Payment)
    if status is not None:
        stmt = stmt.where(Payment.status == status)
    if invoice_id is not None:
        stmt = stmt.where(Payment.invoice_id == invoice_id)
    items, total = paginate_query(db, Payment, stmt, page, page_size)
    return PaginatedResponse[PaymentRead].create(
        items=[PaymentRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{payment_id}", response_model=PaymentRead, summary="Get payment by ID")
def get_payment(payment_id: int, db: Session = Depends(get_db)) -> PaymentRead:
    payment = get_or_404(db, Payment, payment_id, "Payment")
    return PaymentRead.model_validate(payment)
