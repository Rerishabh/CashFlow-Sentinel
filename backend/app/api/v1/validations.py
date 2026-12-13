from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.rbac import PERM_READ_VALIDATIONS, PERM_RUN_VALIDATIONS
from app.database.session import get_db
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.schemas.common import PaginatedResponse
from app.schemas.validation import (
    CatalystValidationRead,
    ValidationRunRequest,
    ValidationRunResponse,
    ValidationSummaryResponse,
)
from app.services.governance.validation_service import CatalystValidationService

router = APIRouter(prefix="/validations", tags=["Catalyst Validation"])


def _to_validation_read(val: CatalystValidationResult) -> CatalystValidationRead:
    decision = val.decision
    is_stale = (
        decision is None
        or val.recommendation_version != decision.recommendation_version
        or val.snapshot_digest != decision.snapshot_digest
    )
    return CatalystValidationRead(
        validation_id=val.validation_id,
        decision_id=val.decision_id,
        investigation_id=val.investigation_id,
        approval_reference=val.approval_reference,
        recommendation_version=val.recommendation_version,
        snapshot_digest=val.snapshot_digest,
        validation_outcome=val.validation_outcome,  # type: ignore[arg-type]
        risk_level=val.risk_level,  # type: ignore[arg-type]
        finance_authorized=val.finance_authorized,
        decision_status=decision.decision_status if decision else "unknown",
        is_stale=is_stale,
        findings=list(val.findings or []),
        missing_items=list(val.missing_items or []),
        supporting_evidence=list(val.supporting_evidence or []),
        validated_amount_paise=val.validated_amount_paise,
        currency=val.currency,  # type: ignore[arg-type]
        is_current=val.is_current,
        validated_at=val.validated_at,
    )


@router.post(
    "/run",
    response_model=ValidationRunResponse,
    summary="Run Catalyst validation checks",
)
def run_catalyst_validations(
    payload: ValidationRunRequest | None = Body(default=None),
    actor: User = Depends(require_permission(PERM_RUN_VALIDATIONS)),
    db: Session = Depends(get_db),
) -> ValidationRunResponse:
    req = payload or ValidationRunRequest()
    results = CatalystValidationService(db).run_validations(
        actor=actor, decision_ids=req.decision_ids
    )
    # Reload decision relationship for serialization
    reads = [_to_validation_read(r) for r in results]
    return ValidationRunResponse(
        validated_count=len(reads),
        valid_count=sum(1 for r in reads if r.validation_outcome == "VALID"),
        invalid_count=sum(1 for r in reads if r.validation_outcome == "INVALID"),
        needs_review_count=sum(1 for r in reads if r.validation_outcome == "NEEDS_REVIEW"),
        results=reads,
    )


@router.get(
    "/summary",
    response_model=ValidationSummaryResponse,
    summary="Get Catalyst validation summary counts",
)
def get_validation_summary(
    _: User = Depends(require_permission(PERM_READ_VALIDATIONS)),
    db: Session = Depends(get_db),
) -> ValidationSummaryResponse:
    current_filter = CatalystValidationResult.is_current.is_(True)
    total_current = int(
        db.scalar(select(func.count(CatalystValidationResult.id)).where(current_filter)) or 0
    )
    finance_authorized_count = int(
        db.scalar(
            select(func.count(CatalystValidationResult.id)).where(
                current_filter, CatalystValidationResult.finance_authorized.is_(True)
            )
        )
        or 0
    )

    outcome_rows = db.execute(
        select(
            CatalystValidationResult.validation_outcome,
            func.count(CatalystValidationResult.id),
        )
        .where(current_filter)
        .group_by(CatalystValidationResult.validation_outcome)
    ).all()
    by_outcome = {str(o): int(c) for o, c in outcome_rows}

    risk_rows = db.execute(
        select(
            CatalystValidationResult.risk_level,
            func.count(CatalystValidationResult.id),
        )
        .where(current_filter)
        .group_by(CatalystValidationResult.risk_level)
    ).all()
    by_risk_level = {str(r): int(c) for r, c in risk_rows}

    return ValidationSummaryResponse(
        total_current=total_current,
        by_outcome=by_outcome,
        by_risk_level=by_risk_level,
        finance_authorized_count=finance_authorized_count,
    )


@router.get(
    "",
    response_model=PaginatedResponse[CatalystValidationRead],
    summary="List Catalyst validation results",
)
def list_validations(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    validation_outcome: str | None = Query(None),
    risk_level: str | None = Query(None),
    decision_id: str | None = Query(None),
    current_only: bool = Query(True),
    _: User = Depends(require_permission(PERM_READ_VALIDATIONS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CatalystValidationRead]:
    stmt = select(CatalystValidationResult).options(
        selectinload(CatalystValidationResult.decision)
    )
    if current_only:
        stmt = stmt.where(CatalystValidationResult.is_current.is_(True))
    if validation_outcome is not None:
        stmt = stmt.where(CatalystValidationResult.validation_outcome == validation_outcome)
    if risk_level is not None:
        stmt = stmt.where(CatalystValidationResult.risk_level == risk_level)
    if decision_id is not None:
        stmt = stmt.where(CatalystValidationResult.decision_id == decision_id)

    items, total = paginate_query(db, CatalystValidationResult, stmt, page, page_size)
    return PaginatedResponse[CatalystValidationRead].create(
        items=[_to_validation_read(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{validation_id}",
    response_model=CatalystValidationRead,
    summary="Get Catalyst validation result by validation_id",
)
def get_validation(
    validation_id: str,
    _: User = Depends(require_permission(PERM_READ_VALIDATIONS)),
    db: Session = Depends(get_db),
) -> CatalystValidationRead:
    val = db.scalar(
        select(CatalystValidationResult)
        .options(selectinload(CatalystValidationResult.decision))
        .where(CatalystValidationResult.validation_id == validation_id)
    )
    if val is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"CatalystValidationResult '{validation_id}' was not found.",
        )
    return _to_validation_read(val)
