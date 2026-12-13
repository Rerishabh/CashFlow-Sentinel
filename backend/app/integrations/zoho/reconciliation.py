from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.zoho.books_client import ZohoBooksReadClient, ZohoFetchResult
from app.integrations.zoho.mapper import (
    map_zoho_credit_note,
    map_zoho_customer,
    map_zoho_invoice,
    map_zoho_payment,
    map_zoho_refund,
)
from app.models.financial import CreditNote, Customer, Invoice, Payment, Refund
from app.models.governance import AuditEvent
from app.models.user import User
from app.models.zoho import ZohoReconciliationSnapshot


class ZohoBooksReconciliationService:
    """Read-only comparison & reconciliation service between Zoho Books and local DB."""

    def __init__(
        self,
        db: Session,
        *,
        client: ZohoBooksReadClient | None = None,
    ) -> None:
        self.db = db
        self.client = client or ZohoBooksReadClient()

    def run_reconciliation(self, *, actor: User | None) -> ZohoReconciliationSnapshot:
        """Fetch Zoho Books records read-only, compare against local DB, and persist snapshot."""
        org_res = self.client.get_organization()
        cust_res = self.client.list_customers()
        inv_res = self.client.list_invoices()
        pay_res = self.client.list_payments()
        cn_res = self.client.list_credit_notes()
        ref_res = self.client.list_refunds()

        all_results: list[ZohoFetchResult] = [
            org_res,
            cust_res,
            inv_res,
            pay_res,
            cn_res,
            ref_res,
        ]
        statuses = {r.fetch_status for r in all_results}
        if statuses == {"success"}:
            fetch_status = "success"
            reconciliation_status = "completed"
        elif "failed" in statuses and len(statuses) == 1:
            fetch_status = "failed"
            reconciliation_status = "failed"
        else:
            fetch_status = "partial"
            reconciliation_status = "partial"

        if any(r.authentication_state == "reconnect_required" for r in all_results):
            auth_state = "reconnect_required"
        elif any(r.authentication_state == "authenticated" for r in all_results):
            auth_state = "authenticated"
        else:
            auth_state = "not_checked"

        mapped_customers = [map_zoho_customer(x) for x in cust_res.items]
        mapped_invoices = [map_zoho_invoice(x) for x in inv_res.items]
        mapped_payments = [map_zoho_payment(x) for x in pay_res.items]
        mapped_credit_notes = [map_zoho_credit_note(x) for x in cn_res.items]
        mapped_refunds = [map_zoho_refund(x) for x in ref_res.items]

        discrepancies: list[dict[str, Any]] = []
        compare_missing_in_zoho = fetch_status == "success"

        self._compare_customers(mapped_customers, discrepancies, compare_missing_in_zoho)
        self._compare_amount_entities(
            record_type="invoice",
            mapped_items=mapped_invoices,
            local_rows=list(self.db.scalars(select(Invoice)).all()),
            local_ref_attr="invoice_number",
            local_amount_attr="total_amount_paise",
            discrepancies=discrepancies,
            compare_missing_in_zoho=compare_missing_in_zoho,
        )
        self._compare_amount_entities(
            record_type="payment",
            mapped_items=mapped_payments,
            local_rows=list(self.db.scalars(select(Payment)).all()),
            local_ref_attr="payment_reference",
            local_amount_attr="amount_paise",
            discrepancies=discrepancies,
            compare_missing_in_zoho=compare_missing_in_zoho,
        )
        self._compare_amount_entities(
            record_type="credit_note",
            mapped_items=mapped_credit_notes,
            local_rows=list(self.db.scalars(select(CreditNote)).all()),
            local_ref_attr="credit_note_reference",
            local_amount_attr="amount_paise",
            discrepancies=discrepancies,
            compare_missing_in_zoho=compare_missing_in_zoho,
        )
        self._compare_amount_entities(
            record_type="refund",
            mapped_items=mapped_refunds,
            local_rows=list(self.db.scalars(select(Refund)).all()),
            local_ref_attr="refund_reference",
            local_amount_attr="amount_paise",
            discrepancies=discrepancies,
            compare_missing_in_zoho=compare_missing_in_zoho,
        )

        errors = [
            f"{r.error_code}: {r.error_message}"
            for r in all_results
            if r.error_message
        ]
        error_summary = "; ".join(dict.fromkeys(errors)) if errors else None

        is_complete = reconciliation_status == "completed"
        if is_complete:
            prev_success = list(
                self.db.scalars(
                    select(ZohoReconciliationSnapshot).where(
                        ZohoReconciliationSnapshot.is_last_successful.is_(True)
                    )
                ).all()
            )
            for row in prev_success:
                row.is_last_successful = False

        snapshot = ZohoReconciliationSnapshot(
            run_reference=f"ZREC-{uuid4().hex[:10].upper()}",
            fetch_status=fetch_status,
            reconciliation_status=reconciliation_status,
            authentication_state=auth_state,
            pages_fetched=sum(r.pages_fetched for r in all_results),
            record_counts={
                "customers": len(mapped_customers),
                "invoices": len(mapped_invoices),
                "payments": len(mapped_payments),
                "credit_notes": len(mapped_credit_notes),
                "refunds": len(mapped_refunds),
            },
            organization_data=org_res.items[0] if org_res.items else None,
            mapped_records={
                "customers": mapped_customers,
                "invoices": mapped_invoices,
                "payments": mapped_payments,
                "credit_notes": mapped_credit_notes,
                "refunds": mapped_refunds,
            },
            discrepancies=discrepancies,
            error_summary=error_summary,
            is_last_successful=is_complete,
        )
        self.db.add(snapshot)

        self.db.add(
            AuditEvent(
                event_id=f"AUD-{uuid4().hex[:10].upper()}",
                actor_user_id=actor.id if actor else None,
                actor_role=actor.role if actor else "SYSTEM",
                actor_email=actor.email if actor else None,
                event_type="zoho.books_reconciliation",
                entity_type="zoho_reconciliation",
                entity_id=snapshot.run_reference,
                outcome="recorded",
                details_json={
                    "fetch_status": fetch_status,
                    "reconciliation_status": reconciliation_status,
                    "authentication_state": auth_state,
                    "discrepancy_count": len(discrepancies),
                },
                summary=(
                    f"Zoho Books read-only reconciliation {snapshot.run_reference}: "
                    f"fetch={fetch_status}, status={reconciliation_status}, "
                    f"discrepancies={len(discrepancies)}."
                ),
            )
        )
        self.db.commit()
        self.db.refresh(snapshot)
        return snapshot

    def _compare_customers(
        self,
        mapped_customers: list[dict[str, Any]],
        discrepancies: list[dict[str, Any]],
        compare_missing_in_zoho: bool,
    ) -> None:
        local_by_code = {
            c.customer_code: c for c in self.db.scalars(select(Customer)).all()
        }
        seen_codes: set[str] = set()

        for zc in mapped_customers:
            ref = zc["local_reference"]
            if not zc["currency_supported"]:
                discrepancies.append(
                    {
                        "record_type": "customer",
                        "local_identifier": ref,
                        "zoho_identifier": zc["zoho_id"],
                        "category": "currency_unsupported",
                        "local_value": "INR",
                        "zoho_value": zc["currency"],
                        "amount_difference_paise": None,
                        "explanation": f"Unsupported Zoho currency '{zc['currency']}'.",
                        "verification_status": "needs_review",
                    }
                )
            if not ref or ref not in local_by_code:
                discrepancies.append(
                    {
                        "record_type": "customer",
                        "local_identifier": ref,
                        "zoho_identifier": zc["zoho_id"],
                        "category": "missing_in_local",
                        "local_value": None,
                        "zoho_value": zc["display_name"] or zc["zoho_id"],
                        "amount_difference_paise": None,
                        "explanation": "Zoho customer not found in local CashFlow Sentinel database.",
                        "verification_status": "unverified",
                    }
                )
                continue

            seen_codes.add(ref)
            local = local_by_code[ref]
            if zc["status"] and zc["status"] != local.status.lower():
                discrepancies.append(
                    {
                        "record_type": "customer",
                        "local_identifier": local.customer_code,
                        "zoho_identifier": zc["zoho_id"],
                        "category": "status_mismatch",
                        "local_value": local.status,
                        "zoho_value": zc["status"],
                        "amount_difference_paise": None,
                        "explanation": "Customer status differs between local DB and Zoho Books.",
                        "verification_status": "needs_review",
                    }
                )

        if compare_missing_in_zoho:
            for code in sorted(set(local_by_code) - seen_codes):
                discrepancies.append(
                    {
                        "record_type": "customer",
                        "local_identifier": code,
                        "zoho_identifier": None,
                        "category": "missing_in_zoho",
                        "local_value": local_by_code[code].name,
                        "zoho_value": None,
                        "amount_difference_paise": None,
                        "explanation": "Local customer not present in Zoho Books response.",
                        "verification_status": "needs_review",
                    }
                )

    def _compare_amount_entities(
        self,
        *,
        record_type: str,
        mapped_items: list[dict[str, Any]],
        local_rows: list[Any],
        local_ref_attr: str,
        local_amount_attr: str,
        discrepancies: list[dict[str, Any]],
        compare_missing_in_zoho: bool,
    ) -> None:
        local_by_ref = {getattr(row, local_ref_attr): row for row in local_rows}
        seen_refs: set[str] = set()

        for z_item in mapped_items:
            ref = z_item["local_reference"]
            if not z_item["currency_supported"]:
                discrepancies.append(
                    {
                        "record_type": record_type,
                        "local_identifier": ref,
                        "zoho_identifier": z_item["zoho_id"],
                        "category": "currency_unsupported",
                        "local_value": "INR",
                        "zoho_value": z_item["currency"],
                        "amount_difference_paise": None,
                        "explanation": (
                            f"Zoho {record_type} uses unsupported currency '{z_item['currency']}'; "
                            "never silently converted to INR."
                        ),
                        "verification_status": "needs_review",
                    }
                )
                continue

            if z_item["mapping_warnings"]:
                discrepancies.append(
                    {
                        "record_type": record_type,
                        "local_identifier": ref,
                        "zoho_identifier": z_item["zoho_id"],
                        "category": "malformed_zoho_record",
                        "local_value": None,
                        "zoho_value": "; ".join(z_item["mapping_warnings"]),
                        "amount_difference_paise": None,
                        "explanation": "Zoho record has missing or malformed fields.",
                        "verification_status": "needs_review",
                    }
                )
                continue

            if not ref or ref not in local_by_ref:
                discrepancies.append(
                    {
                        "record_type": record_type,
                        "local_identifier": ref,
                        "zoho_identifier": z_item["zoho_id"],
                        "category": "missing_in_local",
                        "local_value": None,
                        "zoho_value": str(z_item["amount_paise"]),
                        "amount_difference_paise": z_item["amount_paise"],
                        "explanation": f"Zoho {record_type} '{ref}' not found in local database.",
                        "verification_status": "unverified",
                    }
                )
                continue

            seen_refs.add(ref)
            local = local_by_ref[ref]
            local_paise = int(getattr(local, local_amount_attr))
            zoho_paise = z_item["amount_paise"]
            if zoho_paise is not None and zoho_paise != local_paise:
                diff = zoho_paise - local_paise
                discrepancies.append(
                    {
                        "record_type": record_type,
                        "local_identifier": ref,
                        "zoho_identifier": z_item["zoho_id"],
                        "category": "amount_mismatch",
                        "local_value": f"{local_paise} paise",
                        "zoho_value": f"{zoho_paise} paise",
                        "amount_difference_paise": diff,
                        "explanation": (
                            f"Amount mismatch on {record_type} {ref}: "
                            f"local={local_paise} paise vs zoho={zoho_paise} paise."
                        ),
                        "verification_status": "needs_review",
                    }
                )

            if z_item["status"] and z_item["status"] != str(local.status).lower():
                discrepancies.append(
                    {
                        "record_type": record_type,
                        "local_identifier": ref,
                        "zoho_identifier": z_item["zoho_id"],
                        "category": "status_mismatch",
                        "local_value": str(local.status),
                        "zoho_value": str(z_item["status"]),
                        "amount_difference_paise": None,
                        "explanation": f"Status mismatch on {record_type} {ref}.",
                        "verification_status": "needs_review",
                    }
                )

        if compare_missing_in_zoho:
            for ref in sorted(set(local_by_ref) - seen_refs):
                local = local_by_ref[ref]
                local_paise = int(getattr(local, local_amount_attr))
                discrepancies.append(
                    {
                        "record_type": record_type,
                        "local_identifier": ref,
                        "zoho_identifier": None,
                        "category": "missing_in_zoho",
                        "local_value": f"{local_paise} paise",
                        "zoho_value": None,
                        "amount_difference_paise": -local_paise,
                        "explanation": f"Local {record_type} '{ref}' not present in Zoho Books.",
                        "verification_status": "needs_review",
                    }
                )
