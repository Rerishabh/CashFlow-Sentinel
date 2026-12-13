from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class InvestigationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    investigation_id: str
    case_reference: str | None
    customer_reference: str | None
    invoice_references: list[str]
    detection_references: list[str]
    payment_references: list[str]
    dispute_references: list[str]
    evidence_references: list[str]
    investigation_status: str
    priority: Literal["critical", "high", "medium", "low"]
    created_at: datetime
    updated_at: datetime


class DecisionExplanation(BaseModel):
    what_detected: str
    supporting_records: list[str]
    why_recommended: str
    missing_information: str
    finance_verification_checklist: list[str]


class DecisionRecommendationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    decision_id: str
    investigation_id: str
    recommended_action: str
    explanation: DecisionExplanation
    supporting_detection_ids: list[str]
    supporting_evidence: list[str]
    estimated_amount_paise: int | None = Field(default=None, ge=0)
    currency: Literal["INR"]
    confidence: str
    risk_level: Literal["critical", "high", "medium", "low"]
    decision_status: str
    recommendation_version: int = 1
    snapshot_digest: str = ""
    created_at: datetime
    updated_at: datetime


class InvestigationRunResponse(BaseModel):
    investigations_processed: int = Field(ge=0)
    investigations_created: int = Field(ge=0)
    investigations_updated: int = Field(ge=0)
    investigations_closed: int = Field(ge=0)
    decisions_generated: int = Field(ge=0)
    investigations: list[InvestigationRead]
    decisions: list[DecisionRecommendationRead]


class InvestigationSummaryResponse(BaseModel):
    total_investigations: int = Field(ge=0)
    open_investigations: int = Field(ge=0)
    pending_decisions: int = Field(ge=0)
    by_status: dict[str, int]
    by_priority: dict[str, int]
    by_recommended_action: dict[str, int]
