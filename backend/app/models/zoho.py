from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utc_now


class ZohoReconciliationSnapshot(Base):
    """Persisted read-only Zoho Books fetch & reconciliation snapshot (no tokens/secrets)."""

    __tablename__ = "zoho_reconciliation_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_reference: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    fetch_status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    reconciliation_status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    authentication_state: Mapped[str] = mapped_column(String(32), nullable=False)
    pages_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    record_counts: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    organization_data: Mapped[dict[str, object] | None] = mapped_column(JSON, nullable=True)
    mapped_records: Mapped[dict[str, list[dict[str, object]]]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    discrepancies: Mapped[list[dict[str, object]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_last_successful: Mapped[bool] = mapped_column(
        Boolean, index=True, nullable=False, default=False
    )
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class ZohoSyncCheckpoint(Base):
    """Incremental read-only sync checkpoint per (organization_id, entity_type)."""

    __tablename__ = "zoho_sync_checkpoints"
    __table_args__ = (
        UniqueConstraint("organization_id", "entity_type", name="uq_zoho_checkpoint_org_entity"),
        CheckConstraint(
            "fetch_status IN ('success', 'partial', 'failed', 'not_run')",
            name="ck_zoho_checkpoint_fetch_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    last_successful_cursor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_attempted_cursor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fetch_status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="not_run"
    )
    pages_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_successful_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )


class ZohoExternalMapping(Base):
    """External-to-local mapping registry with normalized fingerprint (read-only over local DB)."""

    __tablename__ = "zoho_external_mappings"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "entity_type",
            "zoho_entity_id",
            name="uq_zoho_ext_mapping",
        ),
        CheckConstraint(
            "amount_paise IS NULL OR amount_paise >= 0",
            name="ck_zoho_ext_amount_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    zoho_entity_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    local_reference: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    external_status: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    is_deleted_in_zoho: Mapped[bool] = mapped_column(
        Boolean, index=True, nullable=False, default=False
    )
    amount_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(8), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
