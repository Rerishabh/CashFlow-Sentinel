from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any, Literal

from fastapi import status
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.integrations.zoho.sandbox_adapter import SandboxAdapterResult
from app.models.base import utc_now
from app.models.execution import ExecutionAttempt, ExecutionIntent
from app.models.financial import Customer, Invoice
from app.models.governance import FinanceApproval
from app.models.investigation import DecisionRecommendation, Investigation
from app.models.zoho import ZohoExternalMapping


_VALID_GST_TREATMENTS = frozenset({"business_gst", "business_none", "consumer", "overseas"})
_INDIAN_GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
_PLACE_OF_SUPPLY_RE = re.compile(r"^[A-Z]{2}$")
_HSN_SAC_RE = re.compile(r"^[0-9]{4,8}$")


class DraftCreditNoteLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    rate: Decimal = Field(gt=Decimal("0"))
    quantity: int = Field(gt=0)
    tax_id: str | None = None
    hsn_or_sac: str | None = None

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("exclude_none", True)
        return super().model_dump(*args, **kwargs)


class DraftCreditNoteRequest(BaseModel):
    """Strict draft-only Zoho Books POST /creditnotes payload schema."""

    model_config = ConfigDict(extra="forbid")

    customer_id: str = Field(min_length=1, max_length=64)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    reference_number: str = Field(min_length=1, max_length=100)
    is_draft: Literal[True] = True
    notes: str = Field(min_length=1, max_length=1000)
    line_items: list[DraftCreditNoteLineItem] = Field(min_length=1, max_length=1)
    gst_treatment: str | None = None
    gst_no: str | None = None
    place_of_supply: str | None = None

    def model_dump(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("exclude_none", True)
        return super().model_dump(*args, **kwargs)


def paise_to_inr_decimal(amount_paise: int | None) -> Decimal:
    """Convert positive integer paise to quantized 2-decimal INR Decimal without float."""
    if amount_paise is None or amount_paise <= 0:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_execution_amount",
            message="Draft credit note requires a positive integer amount in INR paise.",
        )
    return (Decimal(amount_paise) / Decimal("100")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def resolve_sandbox_customer_id(
    db: Session,
    *,
    organization_id: str,
    customer_code: str,
) -> str:
    """Resolve an unambiguous active sandbox Zoho customer_id from ZohoExternalMapping."""
    org_id = organization_id.strip()
    if not org_id:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="invalid_zoho_sandbox_organization_id",
            message="ZOHO_SANDBOX_ORGANIZATION_ID is missing or empty.",
        )

    matches = list(
        db.scalars(
            select(ZohoExternalMapping).where(
                ZohoExternalMapping.organization_id == org_id,
                ZohoExternalMapping.entity_type == "customers",
                ZohoExternalMapping.local_reference == customer_code,
                ZohoExternalMapping.is_deleted_in_zoho.is_(False),
                ZohoExternalMapping.external_status == "active",
            )
        ).all()
    )
    if len(matches) == 0:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="missing_zoho_customer_mapping",
            message=(
                f"No active sandbox ZohoExternalMapping found for customer '{customer_code}' "
                f"in organization '{org_id}'."
            ),
        )
    if len(matches) > 1:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="ambiguous_zoho_customer_mapping",
            message=(
                f"Multiple active sandbox ZohoExternalMapping records found for customer "
                f"'{customer_code}' in organization '{org_id}'."
            ),
        )
    return matches[0].zoho_entity_id


class DraftCreditNotePayloadBuilder:
    """Builds and validates an intent-bound draft credit note payload from local DB state."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def _resolve_customer_gst_fields(
        self, customer: Customer
    ) -> tuple[dict[str, str], dict[str, str]]:
        """Validate optional customer-scoped India GST config fail-closed."""
        gst_customer = self.settings.zoho_sandbox_gst_customer_code.strip()
        gst_treatment = self.settings.zoho_sandbox_gst_treatment.strip().lower()
        gst_no = self.settings.zoho_sandbox_gst_no.strip()
        place_of_supply = self.settings.zoho_sandbox_place_of_supply.strip()
        tax_id = self.settings.zoho_sandbox_tax_id.strip()
        hsn_or_sac = self.settings.zoho_sandbox_hsn_or_sac.strip()

        any_gst_field = any(
            (gst_treatment, gst_no, place_of_supply, tax_id, hsn_or_sac)
        )
        if not gst_customer:
            if any_gst_field:
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="invalid_sandbox_gst_config",
                    message=(
                        "Sandbox GST fields require ZOHO_SANDBOX_GST_CUSTOMER_CODE "
                        "so GST settings are never applied globally."
                    ),
                )
            return {}, {}

        if not gst_treatment:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_gst_config",
                message=(
                    "ZOHO_SANDBOX_GST_CUSTOMER_CODE requires ZOHO_SANDBOX_GST_TREATMENT."
                ),
            )

        if gst_customer != customer.customer_code.strip():
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_gst_config",
                message=(
                    f"Configured ZOHO_SANDBOX_GST_CUSTOMER_CODE '{gst_customer}' does not "
                    f"match target customer '{customer.customer_code}'."
                ),
            )

        if gst_treatment not in _VALID_GST_TREATMENTS:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_gst_config",
                message=(
                    f"Unsupported ZOHO_SANDBOX_GST_TREATMENT '{gst_treatment}'. "
                    "Allowed: business_gst, business_none, consumer, overseas."
                ),
            )

        if gst_treatment == "business_gst":
            if not gst_no or not _INDIAN_GSTIN_RE.fullmatch(gst_no):
                raise AppError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    code="invalid_sandbox_gst_config",
                    message=(
                        "ZOHO_SANDBOX_GST_TREATMENT='business_gst' requires a valid "
                        "15-character Indian GSTIN in ZOHO_SANDBOX_GST_NO."
                    ),
                )
        elif gst_no:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_gst_config",
                message=(
                    f"ZOHO_SANDBOX_GST_NO must be empty when gst_treatment='{gst_treatment}'."
                ),
            )

        if place_of_supply and not _PLACE_OF_SUPPLY_RE.fullmatch(place_of_supply):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_gst_config",
                message="ZOHO_SANDBOX_PLACE_OF_SUPPLY must be a 2-letter uppercase state code.",
            )

        if hsn_or_sac and not _HSN_SAC_RE.fullmatch(hsn_or_sac):
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_sandbox_gst_config",
                message="ZOHO_SANDBOX_HSN_OR_SAC must be a 4 to 8 digit numeric code.",
            )

        req_gst: dict[str, str] = {"gst_treatment": gst_treatment}
        if gst_no:
            req_gst["gst_no"] = gst_no
        if place_of_supply:
            req_gst["place_of_supply"] = place_of_supply

        line_gst: dict[str, str] = {}
        if tax_id:
            line_gst["tax_id"] = tax_id
        if hsn_or_sac:
            line_gst["hsn_or_sac"] = hsn_or_sac

        return req_gst, line_gst

    def build(
        self,
        *,
        attempt: ExecutionAttempt,
        extra_overrides: dict[str, Any] | None = None,
    ) -> DraftCreditNoteRequest:
        intent = self.db.get(ExecutionIntent, attempt.intent_pk)
        if intent is None or attempt.intent_id != intent.intent_id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message=f"Linked ExecutionIntent '{attempt.intent_id}' not found.",
            )

        if attempt.action_type != "create_draft_credit_note" or intent.action_type != "create_draft_credit_note":
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_execution_action",
                message="DraftCreditNotePayloadBuilder requires action_type='create_draft_credit_note'.",
            )

        decision = self.db.get(DecisionRecommendation, intent.decision_pk)
        approval = (
            self.db.get(FinanceApproval, intent.approval_pk)
            if intent.approval_pk is not None
            else None
        )
        if decision is None or approval is None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="missing_governance_records",
                message="DecisionRecommendation or FinanceApproval missing for draft credit note.",
            )

        if (
            attempt.amount_paise != intent.amount_paise
            or intent.amount_paise != decision.estimated_amount_paise
            or decision.estimated_amount_paise != approval.approved_amount_paise
        ):
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                code="amount_integrity_mismatch",
                message="Execution amount mismatch across attempt, intent, decision, and approval.",
            )

        if attempt.currency != "INR" or intent.currency != "INR":
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="unsupported_currency",
                message="Only 'INR' currency is permitted for draft credit notes.",
            )

        rate = paise_to_inr_decimal(attempt.amount_paise)

        investigation = self.db.get(Investigation, intent.investigation_pk)
        if investigation is None or not investigation.invoice_references:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="missing_investigation_invoice",
                message="Linked Investigation has no invoice reference for customer resolution.",
            )

        invoice = self.db.scalar(
            select(Invoice).where(Invoice.invoice_number == investigation.invoice_references[0])
        )
        if invoice is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message="Linked Invoice not found for customer resolution.",
            )
        customer = self.db.get(Customer, invoice.customer_id)
        if customer is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                code="not_found",
                message="Linked Customer not found.",
            )

        zoho_customer_id = resolve_sandbox_customer_id(
            self.db,
            organization_id=self.settings.zoho_sandbox_organization_id,
            customer_code=customer.customer_code,
        )

        req_gst, line_gst = self._resolve_customer_gst_fields(customer)

        line_item_data: dict[str, Any] = {
            "name": "Credit Note Adjustment",
            "description": (
                f"Invoice {invoice.invoice_number} / {investigation.investigation_id}"
            ),
            "rate": rate,
            "quantity": 1,
            **line_gst,
        }

        raw_data: dict[str, Any] = {
            "customer_id": zoho_customer_id,
            "date": utc_now().strftime("%Y-%m-%d"),
            "reference_number": attempt.intent_id[:100],
            "is_draft": True,
            "notes": (
                f"CashFlow Sentinel sandbox draft ({intent.decision_id} "
                f"v{intent.recommendation_version})"
            ),
            "line_items": [line_item_data],
            **req_gst,
        }
        if extra_overrides:
            raw_data.update(extra_overrides)

        try:
            return DraftCreditNoteRequest.model_validate(raw_data)
        except ValidationError as exc:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                code="invalid_draft_credit_note_payload",
                message=f"Draft credit note payload validation failed: {exc.errors()[0]['msg']}",
            ) from exc


def parse_draft_credit_note_response(
    payload: dict[str, Any] | None,
    *,
    attempt: ExecutionAttempt,
) -> SandboxAdapterResult:
    """Strictly verify Zoho Books 2xx draft credit note response; classify violations UNCERTAIN."""
    if not isinstance(payload, dict) or payload.get("code") != 0:
        return SandboxAdapterResult(
            outcome="UNCERTAIN",
            external_reference_id=None,
            sanitized_message="Zoho Books response code != 0 or missing payload; marked UNCERTAIN.",
        )

    creditnote = payload.get("creditnote")
    if not isinstance(creditnote, dict):
        return SandboxAdapterResult(
            outcome="UNCERTAIN",
            external_reference_id=None,
            sanitized_message="Zoho Books response missing 'creditnote' object; marked UNCERTAIN.",
        )

    cn_id = str(creditnote.get("creditnote_id") or "").strip()
    cn_num = str(creditnote.get("creditnote_number") or "").strip()
    cn_status = str(creditnote.get("status") or "").strip().lower()

    if not cn_id or cn_id in {attempt.attempt_id, attempt.intent_id, attempt.decision_id}:
        return SandboxAdapterResult(
            outcome="UNCERTAIN",
            external_reference_id=None,
            sanitized_message="Zoho Books response missing valid distinct creditnote_id; marked UNCERTAIN.",
        )

    if not cn_num:
        return SandboxAdapterResult(
            outcome="UNCERTAIN",
            external_reference_id=cn_id,
            sanitized_message="Zoho Books response missing auto-generated creditnote_number; marked UNCERTAIN.",
        )

    if cn_status != "draft":
        return SandboxAdapterResult(
            outcome="UNCERTAIN",
            external_reference_id=cn_id,
            sanitized_message=(
                f"Zoho Books credit note status is '{cn_status or 'missing'}', expected 'draft'; "
                "marked UNCERTAIN."
            ),
        )

    return SandboxAdapterResult(
        outcome="SUCCEEDED",
        external_reference_id=cn_id,
        sanitized_message=f"Sandbox draft credit note {cn_num} ({cn_id}) created.",
    )
