from dataclasses import dataclass
from datetime import datetime
from typing import Literal

SeverityLevel = Literal["critical", "high", "medium", "low"]

RULE_DUPLICATE_PAYMENT = "RULE_1_DUPLICATE_PAYMENT"
RULE_OVERPAYMENT = "RULE_2_OVERPAYMENT"
RULE_UNDERPAYMENT = "RULE_3_UNDERPAYMENT"
RULE_UNMATCHED_PAYMENT = "RULE_4_UNMATCHED_PAYMENT"
RULE_OVERDUE_INVOICE = "RULE_5_OVERDUE_INVOICE"
RULE_CREDIT_NOTE_OPPORTUNITY = "RULE_6_CREDIT_NOTE_OPPORTUNITY"

ALL_RULE_CODES: tuple[str, ...] = (
    RULE_DUPLICATE_PAYMENT,
    RULE_OVERPAYMENT,
    RULE_UNDERPAYMENT,
    RULE_UNMATCHED_PAYMENT,
    RULE_OVERDUE_INVOICE,
    RULE_CREDIT_NOTE_OPPORTUNITY,
)

SETTLED_PAYMENT_STATUSES = frozenset({"completed", "duplicate_flagged", "overpayment_flagged"})
SETTLED_REFUND_STATUSES = frozenset({"completed", "approved"})
OPEN_DISPUTE_STATUSES = frozenset({"open", "under_review", "escalated"})


@dataclass(frozen=True)
class DetectionFinding:
    """Structured deterministic anomaly finding produced by a detection rule."""

    detection_id: str
    rule_code: str
    case_reference: str | None
    invoice_reference: str | None
    severity: SeverityLevel
    title: str
    description: str
    detected_amount_paise: int
    currency: Literal["INR"]
    evidence_references: list[str]
    confidence: str
    recommended_action: str
    detected_at: datetime
