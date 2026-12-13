from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ZiaClaimRead(BaseModel):
    statement: str
    verified: bool
    referenced_ids: list[str]
    referenced_amounts_paise: list[int]


class ZiaInsightRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    insight_id: str
    target_type: Literal["investigation", "decision_recommendation"]
    target_id: str
    investigation_id: str
    decision_id: str | None = None
    recommendation_version: int | None = None
    snapshot_digest: str | None = None
    validation_id: str | None = None
    validation_outcome: str | None = None
    provider_name: str
    narrative: str
    validated_claims: list[ZiaClaimRead]
    rejected_claims_count: int = Field(ge=0)
    referenced_ids: list[str]
    referenced_amounts_paise: list[int]
    grounding_status: Literal["GROUNDED", "GROUNDED_WITH_UNVERIFIED_GAPS"]
    advisory_only: bool = True
    is_current: bool
    is_stale: bool
    generated_at: datetime
