from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ExecutionPrepareRequest(BaseModel):
    decision_ids: list[str] | None = Field(
        default=None,
        description="Optional list of decision_ids to evaluate; defaults to all recommendations.",
    )


class ExecutionIntentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    intent_id: str
    decision_id: str
    investigation_id: str
    approval_reference: str | None = None
    validation_id: str | None = None
    recommendation_version: int
    snapshot_digest: str
    action_type: str
    amount_paise: int | None = Field(default=None, ge=0)
    currency: str
    idempotency_key: str
    status: Literal[
        "BLOCKED",
        "READY_FOR_EXECUTION",
        "STALE_INVALIDATED",
        "CANCELLED",
    ]
    blocking_reasons: list[str]
    preflight_checks: dict[str, Any]
    prepared_at: datetime
    updated_at: datetime
    invalidated_at: datetime | None = None
    invalidation_reason: str | None = None


class ExecutionPrepareResponse(BaseModel):
    prepared_count: int = Field(ge=0)
    ready_count: int = Field(ge=0)
    blocked_count: int = Field(ge=0)
    stale_invalidated_count: int = Field(ge=0)
    intents: list[ExecutionIntentRead]
