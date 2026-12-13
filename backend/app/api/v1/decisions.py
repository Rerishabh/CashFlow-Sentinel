from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.approvals import to_approval_read
from app.api.v1.auth_deps import get_current_user, require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.rbac import PERM_READ_DECISIONS
from app.database.session import get_db
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.governance import (
    ApproveDecisionRequest,
    FinanceApprovalRead,
    RejectDecisionRequest,
)
from app.schemas.investigation import DecisionRecommendationRead
from app.services.governance.approval_service import ApprovalService

router = APIRouter(
    prefix="/decisions",
    tags=["Decision Recommendations"],
    dependencies=[Depends(require_permission(PERM_READ_DECISIONS))],
)


@router.get(
    "",
    response_model=PaginatedResponse[DecisionRecommendationRead],
    summary="List decision recommendations",
)
def list_decisions(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    decision_status: str | None = Query(None, description="Filter by decision_status"),
    risk_level: str | None = Query(None, description="Filter by risk_level"),
    recommended_action: str | None = Query(None, description="Filter by recommended_action"),
    investigation_id: str | None = Query(None, description="Filter by investigation_id"),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DecisionRecommendationRead]:
    stmt = select(DecisionRecommendation)
    if decision_status is not None:
        stmt = stmt.where(DecisionRecommendation.decision_status == decision_status)
    if risk_level is not None:
        stmt = stmt.where(DecisionRecommendation.risk_level == risk_level)
    if recommended_action is not None:
        stmt = stmt.where(DecisionRecommendation.recommended_action == recommended_action)
    if investigation_id is not None:
        stmt = stmt.where(DecisionRecommendation.investigation_id == investigation_id)

    items, total = paginate_query(db, DecisionRecommendation, stmt, page, page_size)
    return PaginatedResponse[DecisionRecommendationRead].create(
        items=[DecisionRecommendationRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{decision_id}",
    response_model=DecisionRecommendationRead,
    summary="Get decision recommendation by decision_id",
)
def get_decision(
    decision_id: str, db: Session = Depends(get_db)
) -> DecisionRecommendationRead:
    record = db.scalar(
        select(DecisionRecommendation).where(
            DecisionRecommendation.decision_id == decision_id
        )
    )
    if record is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"DecisionRecommendation '{decision_id}' was not found.",
        )
    return DecisionRecommendationRead.model_validate(record)


@router.post(
    "/{decision_id}/approve",
    response_model=FinanceApprovalRead,
    summary="Approve a decision recommendation (FINANCE_APPROVER only)",
)
def approve_decision(
    decision_id: str,
    payload: ApproveDecisionRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FinanceApprovalRead:
    req = payload or ApproveDecisionRequest()
    approval = ApprovalService(db).approve_decision(
        decision_id=decision_id,
        reviewer=current_user,
        reason=req.reason,
        expected_version=req.expected_version,
        expected_snapshot_digest=req.expected_snapshot_digest,
    )
    return to_approval_read(db, approval)


@router.post(
    "/{decision_id}/reject",
    response_model=FinanceApprovalRead,
    summary="Reject a decision recommendation with reason (FINANCE_APPROVER only)",
)
def reject_decision(
    decision_id: str,
    payload: RejectDecisionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FinanceApprovalRead:
    rejection = ApprovalService(db).reject_decision(
        decision_id=decision_id,
        reviewer=current_user,
        reason=payload.reason,
        expected_version=payload.expected_version,
        expected_snapshot_digest=payload.expected_snapshot_digest,
    )
    return to_approval_read(db, rejection)
