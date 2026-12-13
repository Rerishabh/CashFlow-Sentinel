from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    event,
    text,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from app.models.base import Base, utc_now


class FinanceApproval(Base):
    """Human Finance authorization/rejection record bound to a decision version & digest."""

    __tablename__ = "finance_approvals"
    __table_args__ = (
        CheckConstraint("outcome IN ('approved', 'rejected')", name="ck_approval_outcome"),
        CheckConstraint(
            "status IN ('active', 'invalidated', 'superseded')",
            name="ck_approval_status",
        ),
        CheckConstraint(
            "approved_amount_paise IS NULL OR approved_amount_paise >= 0",
            name="ck_approval_amount_non_negative",
        ),
        CheckConstraint("currency = 'INR'", name="ck_approval_currency_inr"),
        Index(
            "uq_finance_approvals_active_decision",
            "decision_pk",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    approval_reference: Mapped[str] = mapped_column(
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
    decision_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    investigation_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    reviewer_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    reviewer_role: Mapped[str] = mapped_column(String(32), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_amount_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    recommendation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="active"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    decision = relationship("DecisionRecommendation")
    investigation = relationship("Investigation")
    reviewer = relationship("User")


class AuditEvent(Base):
    """Append-only immutable governance and authorization audit log."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('allowed', 'denied', 'recorded')",
            name="ck_audit_outcome",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    actor_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    entity_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    details_json: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False, default=dict)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


@event.listens_for(Session, "before_flush")
def _prevent_audit_event_mutation(
    session: Session, _flush_context: object, _instances: object
) -> None:
    """ORM-level immutability guard: forbid UPDATE or DELETE on AuditEvent."""
    for obj in session.dirty:
        if isinstance(obj, AuditEvent):
            raise ValueError("AuditEvent records are immutable and cannot be updated.")
    for obj in session.deleted:
        if isinstance(obj, AuditEvent):
            raise ValueError("AuditEvent records are immutable and cannot be deleted.")


@event.listens_for(AuditEvent, "before_update")
def _prevent_audit_mapper_update(_mapper: object, _connection: object, _target: object) -> None:
    raise ValueError("AuditEvent records are immutable and cannot be updated.")


@event.listens_for(AuditEvent, "before_delete")
def _prevent_audit_mapper_delete(_mapper: object, _connection: object, _target: object) -> None:
    raise ValueError("AuditEvent records are immutable and cannot be deleted.")
