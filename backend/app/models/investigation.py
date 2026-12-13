from datetime import datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utc_now


class Investigation(Base):
    """Persistent financial investigation grouping related findings by customer & invoice."""

    __tablename__ = "investigations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(
        String(128), unique=True, index=True, nullable=False
    )
    case_reference: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), index=True, nullable=True
    )
    customer_reference: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    invoice_references: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    detection_references: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    payment_references: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    dispute_references: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    evidence_references: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    investigation_status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="open"
    )
    priority: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="medium"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    decisions: Mapped[list["DecisionRecommendation"]] = relationship(
        back_populates="investigation"
    )


class DecisionRecommendation(Base):
    """Explainable financial recommendation awaiting Finance authorization."""

    __tablename__ = "decision_recommendations"
    __table_args__ = (
        CheckConstraint(
            "estimated_amount_paise IS NULL OR estimated_amount_paise >= 0",
            name="ck_decision_estimated_amount_non_negative",
        ),
        CheckConstraint("currency = 'INR'", name="ck_decision_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    decision_id: Mapped[str] = mapped_column(
        String(160), unique=True, index=True, nullable=False
    )
    investigation_pk: Mapped[int] = mapped_column(
        ForeignKey("investigations.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    investigation_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    recommended_action: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    explanation: Mapped[dict[str, object]] = mapped_column(JSON, nullable=False)
    supporting_detection_ids: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    supporting_evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    estimated_amount_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    confidence: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    decision_status: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="pending_finance_review"
    )
    recommendation_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    snapshot_digest: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False, default=""
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    investigation: Mapped["Investigation"] = relationship(back_populates="decisions")
