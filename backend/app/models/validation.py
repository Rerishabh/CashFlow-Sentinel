from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, utc_now


class CatalystValidationResult(Base):
    """Persisted deterministic Catalyst validation outcome for a DecisionRecommendation."""

    __tablename__ = "catalyst_validation_results"
    __table_args__ = (
        CheckConstraint(
            "validation_outcome IN ('VALID', 'INVALID', 'NEEDS_REVIEW')",
            name="ck_validation_outcome",
        ),
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high', 'critical')",
            name="ck_validation_risk_level",
        ),
        CheckConstraint(
            "validated_amount_paise IS NULL OR validated_amount_paise >= 0",
            name="ck_validation_amount_non_negative",
        ),
        CheckConstraint("currency = 'INR'", name="ck_validation_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    validation_id: Mapped[str] = mapped_column(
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
    decision_id: Mapped[str] = mapped_column(String(160), index=True, nullable=False)
    investigation_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    approval_reference: Mapped[str | None] = mapped_column(
        String(64), index=True, nullable=True
    )
    recommendation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    validation_outcome: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    finance_authorized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    findings: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    missing_items: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    supporting_evidence: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    validated_amount_paise: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    is_current: Mapped[bool] = mapped_column(Boolean, index=True, nullable=False, default=True)
    validated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    decision = relationship("DecisionRecommendation")
    investigation = relationship("Investigation")
    approval = relationship("FinanceApproval")
