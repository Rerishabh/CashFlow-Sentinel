from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ApproveDecisionRequest(BaseModel):
    """Strict approval payload — never accepts arbitrary amounts or currencies."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)
    expected_snapshot_digest: str | None = Field(default=None, min_length=64, max_length=64)
    reason: str | None = Field(default=None, max_length=1000)


class RejectDecisionRequest(BaseModel):
    """Strict rejection payload requiring a non-empty reason."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)
    expected_snapshot_digest: str | None = Field(default=None, min_length=64, max_length=64)
    reason: str = Field(min_length=1, max_length=1000)


class FinanceApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    approval_reference: str
    decision_id: str
    investigation_id: str
    reviewer_role: str
    reviewer_email: str | None = None
    outcome: Literal["approved", "rejected"]
    reason: str | None = None
    approved_amount_paise: int | None = Field(default=None, ge=0)
    currency: Literal["INR"]
    recommendation_version: int
    snapshot_digest: str
    status: Literal["active", "invalidated", "superseded"]
    is_valid: bool
    validity_reasons: list[str]
    is_stale: bool
    decision_status: str
    created_at: datetime


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    event_id: str
    actor_role: str | None = None
    actor_email: str | None = None
    event_type: str
    entity_type: str
    entity_id: str
    outcome: Literal["allowed", "denied", "recorded"]
    details_json: dict[str, object]
    summary: str
    created_at: datetime
