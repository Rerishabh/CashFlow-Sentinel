from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.rbac import PERM_READ_INTELLIGENCE, PERM_RUN_INTELLIGENCE
from app.database.session import get_db
from app.models.intelligence import DetectionResult, ScanRun
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.intelligence import (
    DetectionResultRead,
    IntelligenceSummaryResponse,
    ScanRequest,
    ScanResponse,
    ScanRunRead,
)
from app.services.intelligence.engine import FinancialIntelligenceEngine

router = APIRouter(prefix="/intelligence", tags=["Financial Intelligence"])


@router.post("/scan", response_model=ScanResponse, summary="Run financial intelligence scan")
def run_intelligence_scan(
    payload: ScanRequest | None = Body(default=None),
    _: User = Depends(require_permission(PERM_RUN_INTELLIGENCE)),
    db: Session = Depends(get_db),
) -> ScanResponse:
    """Analyze current database records using deterministic detection rules."""
    req = payload or ScanRequest()
    engine = FinancialIntelligenceEngine(db, as_of_date=req.as_of_date)
    try:
        scan_run, results = engine.scan(rule_codes=req.rule_codes)
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_rule_code",
            message=str(exc),
        ) from exc

    return ScanResponse(
        scan_run=ScanRunRead.model_validate(scan_run),
        results=[DetectionResultRead.model_validate(r) for r in results],
    )


@router.get(
    "/results",
    response_model=PaginatedResponse[DetectionResultRead],
    summary="List investigation detection results",
)
def list_detection_results(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(50, ge=1, le=100, description="Items per page"),
    rule_code: str | None = Query(None, description="Filter by rule_code"),
    severity: str | None = Query(None, description="Filter by severity"),
    include_resolved: bool = Query(
        False, description="Include resolved/obsolete findings from prior scans"
    ),
    _: User = Depends(require_permission(PERM_READ_INTELLIGENCE)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DetectionResultRead]:
    stmt = select(DetectionResult)
    if not include_resolved:
        stmt = stmt.where(DetectionResult.is_active.is_(True))
    if rule_code is not None:
        stmt = stmt.where(DetectionResult.rule_code == rule_code)
    if severity is not None:
        stmt = stmt.where(DetectionResult.severity == severity)
    items, total = paginate_query(db, DetectionResult, stmt, page, page_size)
    return PaginatedResponse[DetectionResultRead].create(
        items=[DetectionResultRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/summary",
    response_model=IntelligenceSummaryResponse,
    summary="Get detection summary grouped by rule and severity",
)
def get_intelligence_summary(
    _: User = Depends(require_permission(PERM_READ_INTELLIGENCE)),
    db: Session = Depends(get_db),
) -> IntelligenceSummaryResponse:
    active_filter = DetectionResult.is_active.is_(True)
    total_findings = int(
        db.scalar(select(func.count(DetectionResult.id)).where(active_filter)) or 0
    )
    total_amount_paise = int(
        db.scalar(
            select(func.coalesce(func.sum(DetectionResult.detected_amount_paise), 0)).where(
                active_filter
            )
        )
        or 0
    )

    severity_rows = db.execute(
        select(DetectionResult.severity, func.count(DetectionResult.id))
        .where(active_filter)
        .group_by(DetectionResult.severity)
    ).all()
    by_severity = {str(sev): int(cnt) for sev, cnt in severity_rows}

    rule_rows = db.execute(
        select(DetectionResult.rule_code, func.count(DetectionResult.id))
        .where(active_filter)
        .group_by(DetectionResult.rule_code)
    ).all()
    by_rule = {str(rule): int(cnt) for rule, cnt in rule_rows}

    latest_scan_row = db.scalar(select(ScanRun).order_by(ScanRun.id.desc()).limit(1))
    latest_scan = ScanRunRead.model_validate(latest_scan_row) if latest_scan_row else None

    return IntelligenceSummaryResponse(
        total_findings=total_findings,
        total_detected_amount_paise=total_amount_paise,
        by_severity=by_severity,
        by_rule=by_rule,
        latest_scan=latest_scan,
    )


@router.get(
    "/results/{detection_id}",
    response_model=DetectionResultRead,
    summary="Get a detection result by detection_id",
)
def get_detection_result(
    detection_id: str,
    _: User = Depends(require_permission(PERM_READ_INTELLIGENCE)),
    db: Session = Depends(get_db),
) -> DetectionResultRead:
    result = db.scalar(
        select(DetectionResult).where(DetectionResult.detection_id == detection_id)
    )
    if result is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"DetectionResult '{detection_id}' was not found.",
        )
    return DetectionResultRead.model_validate(result)
