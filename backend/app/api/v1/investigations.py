from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.rbac import PERM_READ_INVESTIGATIONS, PERM_RUN_INVESTIGATIONS
from app.database.session import get_db
from app.models.investigation import DecisionRecommendation, Investigation
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.investigation import (
    DecisionRecommendationRead,
    InvestigationRead,
    InvestigationRunResponse,
    InvestigationSummaryResponse,
)
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine

router = APIRouter(prefix="/investigations", tags=["Investigations"])


@router.post(
    "/run",
    response_model=InvestigationRunResponse,
    summary="Run investigation grouping and decision recommendation engines",
)
def run_investigations(
    _: User = Depends(require_permission(PERM_RUN_INVESTIGATIONS)),
    db: Session = Depends(get_db),
) -> InvestigationRunResponse:
    """Group active detections into Investigations and generate pending DecisionRecommendations."""
    inv_stats = InvestigationEngine(db).run()
    decisions = DecisionEngine(db).evaluate_all()

    return InvestigationRunResponse(
        investigations_processed=inv_stats.processed,
        investigations_created=inv_stats.created,
        investigations_updated=inv_stats.updated,
        investigations_closed=inv_stats.closed,
        decisions_generated=len(decisions),
        investigations=[InvestigationRead.model_validate(i) for i in inv_stats.investigations],
        decisions=[DecisionRecommendationRead.model_validate(d) for d in decisions],
    )


@router.get(
    "/summary",
    response_model=InvestigationSummaryResponse,
    summary="Get investigation and decision summary counts",
)
def get_investigation_summary(
    _: User = Depends(require_permission(PERM_READ_INVESTIGATIONS)),
    db: Session = Depends(get_db),
) -> InvestigationSummaryResponse:
    total_investigations = int(db.scalar(select(func.count(Investigation.id))) or 0)
    open_investigations = int(
        db.scalar(
            select(func.count(Investigation.id)).where(
                Investigation.investigation_status == "open"
            )
        )
        or 0
    )
    pending_decisions = int(
        db.scalar(
            select(func.count(DecisionRecommendation.id)).where(
                DecisionRecommendation.decision_status == "pending_finance_review"
            )
        )
        or 0
    )

    status_rows = db.execute(
        select(Investigation.investigation_status, func.count(Investigation.id)).group_by(
            Investigation.investigation_status
        )
    ).all()
    by_status = {str(st): int(cnt) for st, cnt in status_rows}

    priority_rows = db.execute(
        select(Investigation.priority, func.count(Investigation.id)).group_by(
            Investigation.priority
        )
    ).all()
    by_priority = {str(pr): int(cnt) for pr, cnt in priority_rows}

    action_rows = db.execute(
        select(
            DecisionRecommendation.recommended_action,
            func.count(DecisionRecommendation.id),
        )
        .where(DecisionRecommendation.decision_status == "pending_finance_review")
        .group_by(DecisionRecommendation.recommended_action)
    ).all()
    by_recommended_action = {str(act): int(cnt) for act, cnt in action_rows}

    return InvestigationSummaryResponse(
        total_investigations=total_investigations,
        open_investigations=open_investigations,
        pending_decisions=pending_decisions,
        by_status=by_status,
        by_priority=by_priority,
        by_recommended_action=by_recommended_action,
    )


@router.get(
    "",
    response_model=PaginatedResponse[InvestigationRead],
    summary="List investigations",
)
def list_investigations(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    investigation_status: str | None = Query(None, description="Filter by investigation_status"),
    priority: str | None = Query(None, description="Filter by priority"),
    customer_reference: str | None = Query(None, description="Filter by customer_reference"),
    _: User = Depends(require_permission(PERM_READ_INVESTIGATIONS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[InvestigationRead]:
    stmt = select(Investigation)
    if investigation_status is not None:
        stmt = stmt.where(Investigation.investigation_status == investigation_status)
    if priority is not None:
        stmt = stmt.where(Investigation.priority == priority)
    if customer_reference is not None:
        stmt = stmt.where(Investigation.customer_reference == customer_reference)

    items, total = paginate_query(db, Investigation, stmt, page, page_size)
    return PaginatedResponse[InvestigationRead].create(
        items=[InvestigationRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{investigation_id}",
    response_model=InvestigationRead,
    summary="Get investigation by investigation_id",
)
def get_investigation(
    investigation_id: str,
    _: User = Depends(require_permission(PERM_READ_INVESTIGATIONS)),
    db: Session = Depends(get_db),
) -> InvestigationRead:
    record = db.scalar(
        select(Investigation).where(Investigation.investigation_id == investigation_id)
    )
    if record is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"Investigation '{investigation_id}' was not found.",
        )
    return InvestigationRead.model_validate(record)
