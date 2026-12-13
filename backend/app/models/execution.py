from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utc_now


class ExecutionIntent(Base):
    """Controlled execution-preparation intent gated by Finance approval and Catalyst validation."""

    __tablename__ = "execution_intents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('BLOCKED', 'READY_FOR_EXECUTION', 'STALE_INVALIDATED', 'CANCELLED')",
            name="ck_execution_intent_status",
        ),
        CheckConstraint(
            "amount_paise IS NULL OR amount_paise >= 0",
            name="ck_execution_intent_amount_non_negative",
        ),
        Index(
            "uq_execution_intents_active_decision_idempotency",
            "decision_id",
            "idempotency_key",
            unique=True,
            sqlite_where=text("status IN ('BLOCKED', 'READY_FOR_EXECUTION')"),
            postgresql_where=text("status IN ('BLOCKED', 'READY_FOR_EXECUTION')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    intent_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    decision_pk: Mapped[int] = mapped_column(
        ForeignKey("decision_recommendations.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    investigation_pk: Mapped[int] = mapped_column(
        ForeignKey("investigations.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    approval_pk: Mapped[int | None] = mapped_column(
        ForeignKey("finance_approvals.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    validation_pk: Mapped[int | None] = mapped_column(
        ForeignKey("catalyst_validation_results.id", ondelete="RESTRICT"),
        index=True,
        nullable=True,
    )
    decision_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    investigation_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    approval_reference: Mapped[str | None] = mapped_column(
        String(64), index=True, nullable=True
    )
    validation_id: Mapped[str | None] = mapped_column(
        String(64), index=True, nullable=True
    )
    recommendation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    amount_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="BLOCKED"
    )
    blocking_reasons: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    preflight_checks: Mapped[dict[str, object]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    prepared_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    prepared_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    invalidation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    decision = relationship("DecisionRecommendation")
    investigation = relationship("Investigation")
    approval = relationship("FinanceApproval")
    validation = relationship("CatalystValidationResult")
    prepared_by = relationship("User")


class ExecutionAttempt(Base):
    """Persistent execution ledger entry tracking individual execution attempts and states."""

    __tablename__ = "execution_attempts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING', 'IN_PROGRESS', 'SUCCEEDED', 'FAILED', "
            "'UNCERTAIN', 'RECONCILED_SUCCEEDED', 'RECONCILED_FAILED')",
            name="ck_execution_attempt_status",
        ),
        CheckConstraint(
            "amount_paise IS NULL OR amount_paise >= 0",
            name="ck_execution_attempt_amount_non_negative",
        ),
        CheckConstraint("currency = 'INR'", name="ck_execution_attempt_currency_inr"),
        Index(
            "uq_execution_attempts_unresolved_idempotency",
            "idempotency_key",
            unique=True,
            sqlite_where=text("status IN ('PENDING', 'IN_PROGRESS', 'UNCERTAIN')"),
            postgresql_where=text("status IN ('PENDING', 'IN_PROGRESS', 'UNCERTAIN')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    attempt_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    intent_pk: Mapped[int] = mapped_column(
        ForeignKey("execution_intents.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    intent_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    decision_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    recommendation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    intent_status_at_start: Mapped[str] = mapped_column(String(32), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    amount_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    sandbox_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="PENDING"
    )
    external_reference_id: Mapped[str | None] = mapped_column(
        String(128), index=True, nullable=True
    )
    initiated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    initiated_by_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    reconciliation_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    intent = relationship("ExecutionIntent")
    initiated_by = relationship("User")
    recovery_records = relationship(
        "ExecutionRecoveryRecord",
        back_populates="attempt",
        order_by="ExecutionRecoveryRecord.id.asc()",
    )


class ExecutionRecoveryRecord(Base):
    """Durable recovery/reconciliation record for UNCERTAIN or split-brain execution attempts."""

    __tablename__ = "execution_recovery_records"
    __table_args__ = (
        CheckConstraint(
            "recovery_status IN ('PENDING_RECONCILIATION', 'RESOLVED_SUCCEEDED', 'RESOLVED_FAILED')",
            name="ck_execution_recovery_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recovery_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    attempt_pk: Mapped[int] = mapped_column(
        ForeignKey("execution_attempts.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    attempt_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    intent_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    organization_id: Mapped[str] = mapped_column(String(64), nullable=False)
    external_reference_id: Mapped[str | None] = mapped_column(
        String(128), index=True, nullable=True
    )
    adapter_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    recovery_status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="PENDING_RECONCILIATION"
    )
    persistence_error: Mapped[str] = mapped_column(Text, nullable=False)
    reconciliation_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    attempt = relationship("ExecutionAttempt", back_populates="recovery_records")
    resolved_by = relationship("User")
