from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ZohoConnectionStatusRead(BaseModel):
    """Non-sensitive Zoho integration configuration & connection status."""

    integration_enabled: bool
    region: str | None = None
    accounts_url: str | None = None
    books_api_base_url: str | None = None
    credentials_configured: bool
    missing_fields: list[str]
    configuration_state: Literal["disabled", "incomplete", "configured"] = "disabled"
    authentication_state: Literal["not_checked", "authenticated", "reconnect_required"] = (
        "not_checked"
    )
    connection_state: Literal["disabled", "not_configured", "ready", "reconnect_required"]
    message: str


class ZohoBooksRecordPreview(BaseModel):
    zoho_id: str
    local_reference: str | None = None
    record_type: str
    status: str | None = None
    currency: str | None = None
    currency_supported: bool = True
    amount_paise: int | None = None
    display_name: str | None = None
    mapping_warnings: list[str] = Field(default_factory=list)


class ZohoDiscrepancyRead(BaseModel):
    record_type: str
    local_identifier: str | None = None
    zoho_identifier: str | None = None
    category: str
    local_value: str | None = None
    zoho_value: str | None = None
    amount_difference_paise: int | None = None
    explanation: str
    verification_status: str


class ZohoReconciliationSummaryRead(BaseModel):
    run_reference: str | None = None
    fetch_status: Literal["success", "partial", "failed", "not_run"]
    reconciliation_status: Literal["completed", "partial", "failed", "not_run"]
    authentication_state: Literal["authenticated", "not_checked", "reconnect_required"]
    pages_fetched: int = 0
    record_counts: dict[str, int] = Field(default_factory=dict)
    discrepancy_count: int = 0
    error_summary: str | None = None
    last_successful_run_reference: str | None = None
    last_successful_at: datetime | None = None
    executed_at: datetime | None = None
    discrepancies: list[ZohoDiscrepancyRead] = Field(default_factory=list)


class ZohoSyncCheckpointRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    organization_id: str
    entity_type: str
    last_successful_cursor: str | None = None
    last_attempted_cursor: str | None = None
    fetch_status: Literal["success", "partial", "failed", "not_run"]
    pages_fetched: int
    records_fetched: int
    error_summary: str | None = None
    last_attempted_at: datetime | None = None
    last_successful_at: datetime | None = None


class ZohoSyncRunRequest(BaseModel):
    entity_types: list[str] | None = None
    full_refresh: bool = False


class ZohoSyncRunResponse(BaseModel):
    checkpoints: list[ZohoSyncCheckpointRead]
    reconciliation: ZohoReconciliationSummaryRead
    mappings_created: int = 0
    mappings_updated: int = 0
    mappings_unchanged: int = 0


class ZohoSandboxCustomerSyncResponse(BaseModel):
    organization_id: str
    checkpoint: ZohoSyncCheckpointRead
    fetch_status: str
    pages_fetched: int
    records_fetched: int
    mappings_created: int
    mappings_updated: int
    mappings_unchanged: int
    deletions_inferred: int
    unmatched_count: int
    error_message: str | None = None
    warnings: list[str] = Field(default_factory=list)
