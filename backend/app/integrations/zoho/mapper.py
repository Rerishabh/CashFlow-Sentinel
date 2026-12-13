from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any


def decimal_to_paise(raw_amount: Any) -> tuple[int | None, str | None]:
    """Convert a Zoho decimal currency value to non-negative integer paise using Decimal.

    Never uses floating-point arithmetic. Returns (paise, warning_or_none).
    """
    if raw_amount is None or raw_amount == "":
        return None, "Missing amount value."
    if isinstance(raw_amount, bool):
        return None, "Invalid boolean amount value."

    try:
        dec = Decimal(str(raw_amount).strip())
    except (InvalidOperation, ValueError):
        return None, f"Malformed decimal amount '{raw_amount}'."

    if not dec.is_finite():
        return None, "Non-finite amount value."

    paise_dec = (dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    paise = int(paise_dec)
    if paise < 0:
        return None, f"Negative amount ({paise} paise) is not valid."
    return paise, None


def _map_amount_and_currency(
    raw_amount: Any,
    raw_currency: Any,
    *,
    require_amount: bool = True,
) -> tuple[int | None, str | None, bool, list[str]]:
    warnings: list[str] = []
    currency = str(raw_currency).strip().upper() if raw_currency else None
    if not currency:
        warnings.append("Missing currency_code.")
        return None, None, False, warnings

    if currency != "INR":
        warnings.append(f"Unsupported currency '{currency}'; not converted to INR.")
        return None, currency, False, warnings

    if not require_amount and (raw_amount is None or raw_amount == ""):
        return None, currency, True, warnings

    paise, warn = decimal_to_paise(raw_amount)
    if warn:
        warnings.append(warn)
    return paise, currency, True, warnings


def map_zoho_customer(raw: dict[str, Any]) -> dict[str, Any]:
    zoho_id = str(raw.get("contact_id") or "").strip()
    local_ref = str(raw.get("contact_number") or "").strip() or None
    name = str(raw.get("contact_name") or "").strip() or None
    status = str(raw.get("status") or "").strip().lower() or None
    currency = str(raw.get("currency_code") or "").strip().upper() or None
    warnings: list[str] = []
    if not zoho_id:
        warnings.append("Missing Zoho contact_id.")
    if not local_ref:
        warnings.append("Missing contact_number for local customer_code mapping.")
    return {
        "zoho_id": zoho_id or "UNKNOWN",
        "local_reference": local_ref,
        "record_type": "customer",
        "status": status,
        "currency": currency,
        "currency_supported": currency in (None, "INR"),
        "amount_paise": None,
        "display_name": name,
        "mapping_warnings": warnings,
    }


def map_zoho_invoice(raw: dict[str, Any]) -> dict[str, Any]:
    zoho_id = str(raw.get("invoice_id") or "").strip()
    local_ref = str(raw.get("invoice_number") or "").strip() or None
    status = str(raw.get("status") or "").strip().lower() or None
    paise, currency, supported, warnings = _map_amount_and_currency(
        raw.get("total"), raw.get("currency_code")
    )
    if not zoho_id:
        warnings.append("Missing Zoho invoice_id.")
    if not local_ref:
        warnings.append("Missing invoice_number.")
    return {
        "zoho_id": zoho_id or "UNKNOWN",
        "local_reference": local_ref,
        "record_type": "invoice",
        "status": status,
        "currency": currency,
        "currency_supported": supported,
        "amount_paise": paise,
        "display_name": str(raw.get("customer_name") or "").strip() or None,
        "mapping_warnings": warnings,
    }


def map_zoho_payment(raw: dict[str, Any]) -> dict[str, Any]:
    zoho_id = str(raw.get("payment_id") or "").strip()
    local_ref = str(raw.get("payment_number") or raw.get("reference_number") or "").strip() or None
    status = str(raw.get("status") or "completed").strip().lower()
    paise, currency, supported, warnings = _map_amount_and_currency(
        raw.get("amount"), raw.get("currency_code")
    )
    if not zoho_id:
        warnings.append("Missing Zoho payment_id.")
    if not local_ref:
        warnings.append("Missing payment_number/reference_number.")
    return {
        "zoho_id": zoho_id or "UNKNOWN",
        "local_reference": local_ref,
        "record_type": "payment",
        "status": status,
        "currency": currency,
        "currency_supported": supported,
        "amount_paise": paise,
        "display_name": str(raw.get("customer_name") or "").strip() or None,
        "mapping_warnings": warnings,
    }


def map_zoho_credit_note(raw: dict[str, Any]) -> dict[str, Any]:
    zoho_id = str(raw.get("creditnote_id") or "").strip()
    local_ref = str(raw.get("creditnote_number") or "").strip() or None
    status = str(raw.get("status") or "").strip().lower() or None
    paise, currency, supported, warnings = _map_amount_and_currency(
        raw.get("total"), raw.get("currency_code")
    )
    if not zoho_id:
        warnings.append("Missing Zoho creditnote_id.")
    if not local_ref:
        warnings.append("Missing creditnote_number.")
    return {
        "zoho_id": zoho_id or "UNKNOWN",
        "local_reference": local_ref,
        "record_type": "credit_note",
        "status": status,
        "currency": currency,
        "currency_supported": supported,
        "amount_paise": paise,
        "display_name": str(raw.get("customer_name") or "").strip() or None,
        "mapping_warnings": warnings,
    }


def map_zoho_refund(raw: dict[str, Any]) -> dict[str, Any]:
    zoho_id = str(raw.get("refund_id") or raw.get("creditnote_refund_id") or "").strip()
    local_ref = str(raw.get("reference_number") or "").strip() or None
    status = str(raw.get("status") or "completed").strip().lower()
    paise, currency, supported, warnings = _map_amount_and_currency(
        raw.get("amount"), raw.get("currency_code")
    )
    if not zoho_id:
        warnings.append("Missing Zoho refund_id.")
    if not local_ref:
        warnings.append("Missing reference_number.")
    return {
        "zoho_id": zoho_id or "UNKNOWN",
        "local_reference": local_ref,
        "record_type": "refund",
        "status": status,
        "currency": currency,
        "currency_supported": supported,
        "amount_paise": paise,
        "display_name": None,
        "mapping_warnings": warnings,
    }
