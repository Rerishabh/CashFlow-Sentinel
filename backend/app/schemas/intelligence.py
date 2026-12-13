from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ScanRequest(BaseModel):
    """Optional parameters for triggering a financial intelligence scan."""

    as_of_date: date | None = Field(
        default=None,
        description="Optional reference date for deterministic overdue evaluation.",
    )
    rule_codes: list[str] | None = Field(
        default=None,
        description="Optional subset of rule codes to run; defaults to all rules.",
    )


class ScanRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    scan_reference: str
    rules_executed: list[str]
    as_of_date: date
    total_findings: int
    new_findings_count: int
    updated_findings_count: int
    status: str
    executed_at: datetime


class DetectionResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    detection_id: str
    rule_code: str
    case_reference: str | None
    invoice_reference: str | None
    severity: Literal["critical", "high", "medium", "low"]
    title: str
    description: str
    detected_amount_paise: int = Field(ge=0)
    currency: Literal["INR"]
    evidence_references: list[str]
    confidence: str
    recommended_action: str
    is_active: bool = True
    resolved_at: datetime | None = None
    detected_at: datetime


class ScanResponse(BaseModel):
    scan_run: ScanRunRead
    results: list[DetectionResultRead]


class IntelligenceSummaryResponse(BaseModel):
    total_findings: int = Field(ge=0)
    total_detected_amount_paise: int = Field(ge=0)
    currency: Literal["INR"] = "INR"
    by_severity: dict[str, int]
    by_rule: dict[str, int]
    latest_scan: ScanRunRead | None = None
