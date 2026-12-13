from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SupportedCurrency = Literal["INR"]


class CustomerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_code: str
    name: str
    email: str
    phone: str
    status: str
    created_at: datetime
    updated_at: datetime


class InvoiceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    invoice_number: str
    customer_id: int
    invoice_date: date
    due_date: date
    currency: SupportedCurrency
    total_amount_paise: int = Field(ge=0)
    paid_amount_paise: int = Field(ge=0)
    outstanding_amount_paise: int = Field(ge=0)
    status: str
    created_at: datetime
    updated_at: datetime


class PaymentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    payment_reference: str
    invoice_id: int
    customer_id: int
    amount_paise: int = Field(ge=0)
    currency: SupportedCurrency
    payment_date: date
    payment_method: str
    status: str
    created_at: datetime


class DisputeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dispute_reference: str
    invoice_id: int
    customer_id: int
    dispute_type: str
    description: str
    disputed_amount_paise: int = Field(ge=0)
    status: str
    created_at: datetime
    updated_at: datetime


class CreditNoteRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    credit_note_reference: str
    invoice_id: int
    customer_id: int
    amount_paise: int = Field(ge=0)
    currency: SupportedCurrency
    reason: str
    status: str
    created_at: datetime


class RefundRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    refund_reference: str
    payment_id: int
    invoice_id: int
    amount_paise: int = Field(ge=0)
    currency: SupportedCurrency
    reason: str
    status: str
    created_at: datetime


class EvidenceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    evidence_reference: str
    invoice_id: int
    dispute_id: int | None
    evidence_type: str
    source: str
    description: str
    verified: bool
    created_at: datetime


class FinancialCaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    case_reference: str
    invoice_id: int
    case_type: str
    priority: str
    status: str
    description: str
    created_at: datetime
    updated_at: datetime
