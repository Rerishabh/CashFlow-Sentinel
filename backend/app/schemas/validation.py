from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ValidationRunRequest(BaseModel):
    decision_ids: list[str] | None = Field(
        default=None,
        description="Optional list of decision_ids to validate; defaults to all recommendations.",
    )


class CatalystValidationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    validation_id: str
    decision_id: str
    investigation_id: str
    approval_reference: str | None = None
    recommendation_version: int
    snapshot_digest: str
    validation_outcome: Literal["VALID", "INVALID", "NEEDS_REVIEW"]
    risk_level: Literal["low", "medium", "high", "critical"]
    finance_authorized: bool
    decision_status: str
    is_stale: bool
    findings: list[str]
    missing_items: list[str]
    supporting_evidence: list[str]
    validated_amount_paise: int | None = Field(default=None, ge=0)
    currency: Literal["INR"]
    is_current: bool
    validated_at: datetime


class ValidationRunResponse(BaseModel):
    validated_count: int = Field(ge=0)
    valid_count: int = Field(ge=0)
    invalid_count: int = Field(ge=0)
    needs_review_count: int = Field(ge=0)
    results: list[CatalystValidationRead]


class ValidationSummaryResponse(BaseModel):
    total_current: int = Field(ge=0)
    by_outcome: dict[str, int]
    by_risk_level: dict[str, int]
    finance_authorized_count: int = Field(ge=0)
