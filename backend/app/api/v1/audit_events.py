from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.core.rbac import PERM_READ_AUDIT_EVENTS
from app.database.session import get_db
from app.models.governance import AuditEvent
from app.schemas.common import PaginatedResponse
from app.schemas.governance import AuditEventRead

router = APIRouter(
    prefix="/audit-events",
    tags=["Audit Trail"],
    dependencies=[Depends(require_permission(PERM_READ_AUDIT_EVENTS))],
)


@router.get(
    "",
    response_model=PaginatedResponse[AuditEventRead],
    summary="List immutable audit events (read-only)",
)
def list_audit_events(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    event_type: str | None = Query(None),
    entity_type: str | None = Query(None),
    entity_id: str | None = Query(None),
    outcome: str | None = Query(None),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AuditEventRead]:
    stmt = select(AuditEvent)
    if event_type is not None:
        stmt = stmt.where(AuditEvent.event_type == event_type)
    if entity_type is not None:
        stmt = stmt.where(AuditEvent.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(AuditEvent.entity_id == entity_id)
    if outcome is not None:
        stmt = stmt.where(AuditEvent.outcome == outcome)

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    offset = (page - 1) * page_size
    items = list(
        db.scalars(stmt.order_by(AuditEvent.id.desc()).offset(offset).limit(page_size)).all()
    )
    return PaginatedResponse[AuditEventRead].create(
        items=[AuditEventRead.model_validate(item) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )
