from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import get_or_404, paginate_query
from app.core.rbac import PERM_READ_FINANCIALS
from app.database.session import get_db
from app.models.financial import FinancialCase
from app.schemas.common import PaginatedResponse
from app.schemas.financial import FinancialCaseRead

router = APIRouter(
    prefix="/cases",
    tags=["Financial Cases"],
    dependencies=[Depends(require_permission(PERM_READ_FINANCIALS))],
)


@router.get("", response_model=PaginatedResponse[FinancialCaseRead], summary="List financial cases")
def list_cases(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    status: str | None = Query(None, description="Filter by case status"),
    priority: str | None = Query(None, description="Filter by priority"),
    db: Session = Depends(get_db),
) -> PaginatedResponse[FinancialCaseRead]:
    stmt = select(FinancialCase)
    if status is not None:
        stmt = stmt.where(FinancialCase.status == status)
    if priority is not None:
        stmt = stmt.where(FinancialCase.priority == priority)
    items, total = paginate_query(db, FinancialCase, stmt, page, page_size)
    return PaginatedResponse[FinancialCaseRead].create(
        items=[FinancialCaseRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{case_id}", response_model=FinancialCaseRead, summary="Get financial case by ID")
def get_case(case_id: int, db: Session = Depends(get_db)) -> FinancialCaseRead:
    case = get_or_404(db, FinancialCase, case_id, "FinancialCase")
    return FinancialCaseRead.model_validate(case)
