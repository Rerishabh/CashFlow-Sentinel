from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utc_now


class ScanRun(Base):
    """Persisted metadata for a FinancialIntelligenceEngine scan execution."""

    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scan_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    rules_executed: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_findings: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    new_findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_findings_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False, default="completed")
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    detection_results: Mapped[list["DetectionResult"]] = relationship(back_populates="scan_run")


class DetectionResult(Base):
    """Persisted structured financial anomaly finding (deduplicated by detection_id)."""

    __tablename__ = "detection_results"
    __table_args__ = (
        CheckConstraint("detected_amount_paise >= 0", name="ck_detection_amount_non_negative"),
        CheckConstraint("currency = 'INR'", name="ck_detection_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    detection_id: Mapped[str] = mapped_column(
        String(128), unique=True, index=True, nullable=False
    )
    scan_run_id: Mapped[int] = mapped_column(
        ForeignKey("scan_runs.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    rule_code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    case_reference: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    invoice_reference: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    severity: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    detected_amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    confidence: Mapped[str] = mapped_column(String(64), nullable=False)
    recommended_action: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    scan_run: Mapped["ScanRun"] = relationship(back_populates="detection_results")
