from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import get_or_404, paginate_query
from app.core.rbac import PERM_READ_FINANCIALS
from app.database.session import get_db
from app.models.financial import Invoice
from app.schemas.common import PaginatedResponse
from app.schemas.financial import InvoiceRead

router = APIRouter(
    prefix="/invoices",
    tags=["Invoices"],
    dependencies=[Depends(require_permission(PERM_READ_FINANCIALS))],
)


@router.get("", response_model=PaginatedResponse[InvoiceRead], summary="List invoices")
def list_invoices(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    status: str | None = Query(None, description="Filter by invoice status"),
    customer_id: int | None = Query(None, ge=1, description="Filter by customer ID"),
    db: Session = Depends(get_db),
) -> PaginatedResponse[InvoiceRead]:
    stmt = select(Invoice)
    if status is not None:
        stmt = stmt.where(Invoice.status == status)
    if customer_id is not None:
        stmt = stmt.where(Invoice.customer_id == customer_id)
    items, total = paginate_query(db, Invoice, stmt, page, page_size)
    return PaginatedResponse[InvoiceRead].create(
        items=[InvoiceRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{invoice_id}", response_model=InvoiceRead, summary="Get invoice by ID")
def get_invoice(invoice_id: int, db: Session = Depends(get_db)) -> InvoiceRead:
    invoice = get_or_404(db, Invoice, invoice_id, "Invoice")
    return InvoiceRead.model_validate(invoice)
