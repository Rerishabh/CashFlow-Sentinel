from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ZiaClaim:
    statement: str
    verified: bool
    referenced_ids: list[str] = field(default_factory=list)
    referenced_amounts_paise: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class ProviderOutput:
    provider_name: str
    narrative: str
    claims: list[ZiaClaim]
    referenced_ids: list[str] = field(default_factory=list)
    referenced_amounts_paise: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class GroundedContext:
    target_type: str  # "investigation" | "decision_recommendation"
    target_id: str
    investigation_id: str
    investigation_status: str
    priority: str
    customer_reference: str | None
    case_reference: str | None
    decision_id: str | None
    recommended_action: str | None
    decision_status: str | None
    recommendation_version: int | None
    snapshot_digest: str | None
    estimated_amount_paise: int | None
    currency: str
    approval_reference: str | None
    approval_status: str | None
    validation_id: str | None
    validation_outcome: str | None
    finance_authorized: bool
    has_verified_evidence: bool
    has_missing_evidence: bool
    missing_information: str | None
    sanitized_notes: list[str]
    allowed_ids: frozenset[str]
    allowed_amounts_paise: frozenset[int]
    invoice_references: list[str]
    payment_references: list[str]
    dispute_references: list[str]
    evidence_references: list[str]
    detection_references: list[str]


class ZiaProvider(Protocol):
    """Protocol for Zia narrative providers (local deterministic or external LLM)."""

    def generate(self, context: GroundedContext) -> ProviderOutput: ...
