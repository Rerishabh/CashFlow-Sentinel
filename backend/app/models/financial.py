from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.models.base import Base, utc_now


def _validate_non_negative(field_name: str, value: int) -> int:
    if value < 0:
        raise ValueError(f"{field_name} must be non-negative (received {value}).")
    return value


def _validate_currency(value: str) -> str:
    if value != "INR":
        raise ValueError(f"Only INR currency is supported in Stage 2 (received {value!r}).")
    return value


class Customer(Base):
    """Customer master record for Apex Logistics Pvt. Ltd."""

    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_code: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    phone: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    invoices: Mapped[list["Invoice"]] = relationship(back_populates="customer")
    payments: Mapped[list["Payment"]] = relationship(back_populates="customer")
    disputes: Mapped[list["Dispute"]] = relationship(back_populates="customer")
    credit_notes: Mapped[list["CreditNote"]] = relationship(back_populates="customer")


class Invoice(Base):
    """Customer invoice with integer paise monetary fields."""

    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint("total_amount_paise >= 0", name="ck_invoices_total_non_negative"),
        CheckConstraint("paid_amount_paise >= 0", name="ck_invoices_paid_non_negative"),
        CheckConstraint(
            "outstanding_amount_paise >= 0", name="ck_invoices_outstanding_non_negative"
        ),
        CheckConstraint("currency = 'INR'", name="ck_invoices_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invoice_number: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    total_amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_amount_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    outstanding_amount_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    customer: Mapped["Customer"] = relationship(back_populates="invoices")
    payments: Mapped[list["Payment"]] = relationship(back_populates="invoice")
    disputes: Mapped[list["Dispute"]] = relationship(back_populates="invoice")
    credit_notes: Mapped[list["CreditNote"]] = relationship(back_populates="invoice")
    refunds: Mapped[list["Refund"]] = relationship(back_populates="invoice")
    evidences: Mapped[list["Evidence"]] = relationship(back_populates="invoice")
    financial_cases: Mapped[list["FinancialCase"]] = relationship(back_populates="invoice")

    @validates("total_amount_paise", "paid_amount_paise", "outstanding_amount_paise")
    def validate_amounts(self, key: str, value: int) -> int:
        return _validate_non_negative(key, value)

    @validates("currency")
    def validate_currency(self, _key: str, value: str) -> str:
        return _validate_currency(value)


class Payment(Base):
    """Payment transaction linked to an invoice and customer."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount_paise >= 0", name="ck_payments_amount_non_negative"),
        CheckConstraint("currency = 'INR'", name="ck_payments_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    payment_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    payment_method: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    invoice: Mapped["Invoice"] = relationship(back_populates="payments")
    customer: Mapped["Customer"] = relationship(back_populates="payments")
    refunds: Mapped[list["Refund"]] = relationship(back_populates="payment")

    @validates("amount_paise")
    def validate_amount(self, key: str, value: int) -> int:
        return _validate_non_negative(key, value)

    @validates("currency")
    def validate_currency(self, _key: str, value: str) -> str:
        return _validate_currency(value)


class Dispute(Base):
    """Invoice dispute raised by a customer or internal operations."""

    __tablename__ = "disputes"
    __table_args__ = (
        CheckConstraint("disputed_amount_paise >= 0", name="ck_disputes_amount_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dispute_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    dispute_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    disputed_amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    invoice: Mapped["Invoice"] = relationship(back_populates="disputes")
    customer: Mapped["Customer"] = relationship(back_populates="disputes")
    evidences: Mapped[list["Evidence"]] = relationship(back_populates="dispute")

    @validates("disputed_amount_paise")
    def validate_amount(self, key: str, value: int) -> int:
        return _validate_non_negative(key, value)


class CreditNote(Base):
    """Credit note record associated with an invoice and customer."""

    __tablename__ = "credit_notes"
    __table_args__ = (
        CheckConstraint("amount_paise >= 0", name="ck_credit_notes_amount_non_negative"),
        CheckConstraint("currency = 'INR'", name="ck_credit_notes_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    credit_note_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    customer_id: Mapped[int] = mapped_column(
        ForeignKey("customers.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    invoice: Mapped["Invoice"] = relationship(back_populates="credit_notes")
    customer: Mapped["Customer"] = relationship(back_populates="credit_notes")

    @validates("amount_paise")
    def validate_amount(self, key: str, value: int) -> int:
        return _validate_non_negative(key, value)

    @validates("currency")
    def validate_currency(self, _key: str, value: str) -> str:
        return _validate_currency(value)


class Refund(Base):
    """Refund record linked to a payment and invoice."""

    __tablename__ = "refunds"
    __table_args__ = (
        CheckConstraint("amount_paise >= 0", name="ck_refunds_amount_non_negative"),
        CheckConstraint("currency = 'INR'", name="ck_refunds_currency_inr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    refund_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    amount_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    payment: Mapped["Payment"] = relationship(back_populates="refunds")
    invoice: Mapped["Invoice"] = relationship(back_populates="refunds")

    @validates("amount_paise")
    def validate_amount(self, key: str, value: int) -> int:
        return _validate_non_negative(key, value)

    @validates("currency")
    def validate_currency(self, _key: str, value: str) -> str:
        return _validate_currency(value)


class Evidence(Base):
    """Supporting evidence attached to an invoice and optionally a dispute."""

    __tablename__ = "evidences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    evidence_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    dispute_id: Mapped[int | None] = mapped_column(
        ForeignKey("disputes.id", ondelete="SET NULL"), index=True, nullable=True
    )
    evidence_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    invoice: Mapped["Invoice"] = relationship(back_populates="evidences")
    dispute: Mapped["Dispute | None"] = relationship(back_populates="evidences")


class FinancialCase(Base):
    """Investigation case tracking financial anomalies or disputes for an invoice."""

    __tablename__ = "financial_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_reference: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    invoice_id: Mapped[int] = mapped_column(
        ForeignKey("invoices.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    case_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    priority: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    invoice: Mapped["Invoice"] = relationship(back_populates="financial_cases")
