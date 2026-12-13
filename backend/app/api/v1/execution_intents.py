from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth_deps import require_permission
from app.api.v1.helpers import paginate_query
from app.core.exceptions import AppError
from app.core.rbac import PERM_PREPARE_EXECUTION_INTENTS, PERM_READ_EXECUTION_INTENTS
from app.database.session import get_db
from app.models.execution import ExecutionIntent
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.execution import (
    ExecutionIntentRead,
    ExecutionPrepareRequest,
    ExecutionPrepareResponse,
)
from app.services.execution.preparation_service import ExecutionPreparationService

router = APIRouter(prefix="/execution-intents", tags=["Execution Preparation"])


@router.post(
    "/prepare",
    response_model=ExecutionPrepareResponse,
    summary="Evaluate pre-flight eligibility and prepare controlled execution intents",
)
def prepare_execution_intents(
    payload: ExecutionPrepareRequest | None = Body(default=None),
    actor: User = Depends(require_permission(PERM_PREPARE_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> ExecutionPrepareResponse:
    req = payload or ExecutionPrepareRequest()
    intents = ExecutionPreparationService(db).prepare_intents(
        actor=actor,
        decision_ids=req.decision_ids,
    )
    reads = [ExecutionIntentRead.model_validate(i) for i in intents]
    return ExecutionPrepareResponse(
        prepared_count=len(reads),
        ready_count=sum(1 for r in reads if r.status == "READY_FOR_EXECUTION"),
        blocked_count=sum(1 for r in reads if r.status == "BLOCKED"),
        stale_invalidated_count=sum(1 for r in reads if r.status == "STALE_INVALIDATED"),
        intents=reads,
    )


@router.get(
    "",
    response_model=PaginatedResponse[ExecutionIntentRead],
    summary="List execution-preparation intents",
)
def list_execution_intents(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    intent_status: str | None = Query(None, alias="status"),
    decision_id: str | None = Query(None),
    _: User = Depends(require_permission(PERM_READ_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ExecutionIntentRead]:
    stmt = select(ExecutionIntent)
    if intent_status:
        stmt = stmt.where(ExecutionIntent.status == intent_status)
    if decision_id:
        stmt = stmt.where(ExecutionIntent.decision_id == decision_id)

    items, total = paginate_query(db, ExecutionIntent, stmt, page, page_size)
    return PaginatedResponse[ExecutionIntentRead].create(
        items=[ExecutionIntentRead.model_validate(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{intent_id}",
    response_model=ExecutionIntentRead,
    summary="Get execution-preparation intent detail",
)
def get_execution_intent(
    intent_id: str,
    _: User = Depends(require_permission(PERM_READ_EXECUTION_INTENTS)),
    db: Session = Depends(get_db),
) -> ExecutionIntentRead:
    intent = db.scalar(
        select(ExecutionIntent).where(ExecutionIntent.intent_id == intent_id)
    )
    if intent is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            code="not_found",
            message=f"ExecutionIntent '{intent_id}' was not found.",
        )
    return ExecutionIntentRead.model_validate(intent)
