from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import get_or_404, paginate_query
from app.core.rbac import PERM_READ_FINANCIALS
from app.database.session import get_db
from app.models.financial import Customer
from app.schemas.common import PaginatedResponse
from app.schemas.financial import CustomerRead

router = APIRouter(
    prefix="/customers",
    tags=["Customers"],
    dependencies=[Depends(require_permission(PERM_READ_FINANCIALS))],
)


@router.get("", response_model=PaginatedResponse[CustomerRead], summary="List customers")
def list_customers(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    status: str | None = Query(None, description="Filter by customer status"),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CustomerRead]:
    stmt = select(Customer)
    if status is not None:
        stmt = stmt.where(Customer.status == status)
    items, total = paginate_query(db, Customer, stmt, page, page_size)
    return PaginatedResponse[CustomerRead].create(
        items=[CustomerRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{customer_id}", response_model=CustomerRead, summary="Get customer by ID")
def get_customer(customer_id: int, db: Session = Depends(get_db)) -> CustomerRead:
    customer = get_or_404(db, Customer, customer_id, "Customer")
    return CustomerRead.model_validate(customer)
