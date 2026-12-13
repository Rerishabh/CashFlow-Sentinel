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


class ExecutionDispatchRequest(BaseModel):
    intent_id: str
    recommendation_version: int = Field(ge=1)
    snapshot_digest: str = Field(min_length=1, max_length=64)


class ExecutionReconcileRequest(BaseModel):
    target_status: Literal["RECONCILED_SUCCEEDED", "RECONCILED_FAILED"]
    reconciliation_notes: str = Field(min_length=3, max_length=1000)
    external_reference_id: str | None = Field(default=None, max_length=128)


class ExecutionMarkUncertainRequest(BaseModel):
    recovery_notes: str = Field(min_length=5, max_length=1000)
    evidence_reference: str = Field(min_length=3, max_length=128)
    external_reference_id: str | None = Field(default=None, max_length=128)


class ExecutionRecoveryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    recovery_id: str
    attempt_id: str
    intent_id: str
    organization_id: str
    external_reference_id: str | None = None
    adapter_outcome: str
    recovery_status: Literal[
        "PENDING_RECONCILIATION",
        "RESOLVED_SUCCEEDED",
        "RESOLVED_FAILED",
    ]
    persistence_error: str
    reconciliation_notes: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime


class ExecutionAttemptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    attempt_id: str
    intent_id: str
    decision_id: str
    idempotency_key: str
    recommendation_version: int
    snapshot_digest: str
    intent_status_at_start: str
    action_type: str
    amount_paise: int | None = Field(default=None, ge=0)
    currency: str
    sandbox_mode: bool
    status: Literal[
        "PENDING",
        "IN_PROGRESS",
        "SUCCEEDED",
        "FAILED",
        "UNCERTAIN",
        "RECONCILED_SUCCEEDED",
        "RECONCILED_FAILED",
    ]
    external_reference_id: str | None = None
    initiated_by_role: str | None = None
    outcome_notes: str | None = None
    error_message: str | None = None
    reconciliation_notes: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
    recovery_records: list[ExecutionRecoveryRead] = Field(default_factory=list)


class ExecutionRecoveryImportResponse(BaseModel):
    imported_count: int = Field(ge=0)
    skipped_count: int = Field(ge=0)
    transitioned_to_uncertain_count: int = Field(ge=0)
    recovery_ids: list[str]
    attempt_ids: list[str]
