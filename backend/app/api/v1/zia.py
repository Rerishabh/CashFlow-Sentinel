from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.core.exceptions import AppError
from app.core.rbac import PERM_GENERATE_ZIA_INSIGHTS, PERM_READ_ZIA_INSIGHTS
from app.database.session import get_db
from app.models.user import User
from app.models.zia import ZiaInsight
from app.schemas.common import PaginatedResponse
from app.schemas.zia import ZiaClaimRead, ZiaInsightRead
from app.services.zia.service import ZiaIntelligenceService

router = APIRouter(prefix="/zia", tags=["Zia Intelligence Layer"])


def _to_insight_read(svc: ZiaIntelligenceService, insight: ZiaInsight) -> ZiaInsightRead:
    stale = svc.is_insight_stale(insight)
    return ZiaInsightRead(
        insight_id=insight.insight_id,
        target_type=insight.target_type,  # type: ignore[arg-type]
        target_id=insight.target_id,
        investigation_id=insight.investigation_id,
        decision_id=insight.decision_id,
        recommendation_version=insight.recommendation_version,
        snapshot_digest=insight.snapshot_digest,
        validation_id=insight.validation_id,
        validation_outcome=insight.validation_outcome,
        provider_name=insight.provider_name,
        narrative=insight.narrative,
        validated_claims=[
            ZiaClaimRead.model_validate(c) for c in (insight.validated_claims or [])
        ],
        rejected_claims_count=insight.rejected_claims_count,
        referenced_ids=list(insight.referenced_ids or []),
        referenced_amounts_paise=list(insight.referenced_amounts_paise or []),
        grounding_status=insight.grounding_status,  # type: ignore[arg-type]
        advisory_only=True,
        is_current=insight.is_current and not stale,
        is_stale=stale,
        generated_at=insight.generated_at,
    )


@router.post(
    "/investigations/{investigation_id}/explain",
    response_model=ZiaInsightRead,
    summary="Generate grounded Zia advisory explanation for an Investigation",
)
def explain_investigation(
    investigation_id: str,
    actor: User = Depends(require_permission(PERM_GENERATE_ZIA_INSIGHTS)),
    db: Session = Depends(get_db),
) -> ZiaInsightRead:
    svc = ZiaIntelligenceService(db)
    insight = svc.explain_investigation(investigation_id, actor=actor)
    return _to_insight_read(svc, insight)


@router.post(
    "/decisions/{decision_id}/explain",
    response_model=ZiaInsightRead,
    summary="Generate grounded Zia advisory explanation for a DecisionRecommendation",
)
def explain_decision(
    decision_id: str,
    actor: User = Depends(require_permission(PERM_GENERATE_ZIA_INSIGHTS)),
    db: Session = Depends(get_db),
) -> ZiaInsightRead:
    svc = ZiaIntelligenceService(db)
    insight = svc.explain_decision(decision_id, actor=actor)
    return _to_insight_read(svc, insight)


@router.get(
    "/insights",
    response_model=PaginatedResponse[ZiaInsightRead],
    summary="List Zia advisory insights",
)
def list_insights(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    target_type: str | None = Query(None),
    target_id: str | None = Query(None),
    current_only: bool = Query(True),
    _: User = Depends(require_permission(PERM_READ_ZIA_INSIGHTS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ZiaInsightRead]:
    stmt = select(ZiaInsight).order_by(ZiaInsight.id.desc())
    if current_only:
        stmt = stmt.where(ZiaInsight.is_current.is_(True))
    if target_type is not None:
        stmt = stmt.where(ZiaInsight.target_type == target_type)
    if target_id is not None:
        stmt = stmt.where(ZiaInsight.target_id == target_id)

    svc = ZiaIntelligenceService(db)
    all_rows = list(db.scalars(stmt).all())
    reads = [_to_insight_read(svc, r) for r in all_rows]
    if current_only:
        reads = [r for r in reads if not r.is_stale]

    total = len(reads)
    offset = (page - 1) * page_size
    return PaginatedResponse[ZiaInsightRead].create(
        items=reads[offset : offset + page_size],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/insights/{insight_id}",
    response_model=ZiaInsightRead,
    summary="Get Zia advisory insight by insight_id",
)
def get_insight(
    insight_id: str,
    _: User = Depends(require_permission(PERM_READ_ZIA_INSIGHTS)),
    db: Session = Depends(get_db),
) -> ZiaInsightRead:
    insight = db.scalar(select(ZiaInsight).where(ZiaInsight.insight_id == insight_id))
    if insight is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"ZiaInsight '{insight_id}' was not found.",
        )
    svc = ZiaIntelligenceService(db)
    return _to_insight_read(svc, insight)
