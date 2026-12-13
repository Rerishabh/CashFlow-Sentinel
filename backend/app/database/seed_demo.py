"""Deterministic, idempotent fictional demo dataset seeder for Apex Logistics Pvt. Ltd.

DEMO DATA NOTICE:
All customers, invoices, payments, disputes, credit notes, refunds, evidence
records, and financial cases in this module are 100% fictional demo data for
Stage 2 local development and testing. No real Zoho or financial records exist.
"""

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.database.init_db import init_db
from app.database.session import SessionLocal
from app.models.financial import (
    CreditNote,
    Customer,
    Dispute,
    Evidence,
    FinancialCase,
    Invoice,
    Payment,
    Refund,
)

logger = get_logger(__name__)

DEMO_DATASET_LABEL = "FICTIONAL DEMO DATA — Apex Logistics Pvt. Ltd. (Stage 2)"


def _get_or_create(
    db: Session,
    model: type[Any],
    unique_field: str,
    unique_value: str,
    payload: dict[str, Any],
) -> tuple[Any, bool]:
    existing = db.scalar(select(model).where(getattr(model, unique_field) == unique_value))
    if existing is not None:
        return existing, False
    instance = model(**payload)
    db.add(instance)
    db.flush()
    return instance, True


def seed_demo_data(db: Session) -> dict[str, int]:
    """Seed deterministic fictional demo records idempotently.

    Returns counts of newly inserted records per entity.
    """
    inserted = {
        "customers": 0,
        "invoices": 0,
        "payments": 0,
        "disputes": 0,
        "credit_notes": 0,
        "refunds": 0,
        "evidences": 0,
        "financial_cases": 0,
    }

    # 1. 10 Fictional Customers
    customer_specs = [
        ("CUST-DEMO-001", "Deccan Freight Carriers Pvt. Ltd.", "ap@deccanfreight.example.in", "+91-80-4001-1001", "active"),
        ("CUST-DEMO-002", "Western Corridor Fleet Services", "billing@westerncorridor.example.in", "+91-22-4001-1002", "active"),
        ("CUST-DEMO-003", "Kaveri Container Lines", "finance@kavericontainers.example.in", "+91-44-4001-1003", "active"),
        ("CUST-DEMO-004", "Horizon Cold Chain Logistics", "accounts@horizoncold.example.in", "+91-40-4001-1004", "active"),
        ("CUST-DEMO-005", "Indus Express Cargo LLP", "ar@indusexpress.example.in", "+91-11-4001-1005", "active"),
        ("CUST-DEMO-006", "Sahyadri Warehousing Corp.", "invoices@sahyadriwh.example.in", "+91-20-4001-1006", "active"),
        ("CUST-DEMO-007", "Narmada Multimodal Transit", "ops@narmadatransit.example.in", "+91-79-4001-1007", "active"),
        ("CUST-DEMO-008", "Brahmaputra River Freight", "settlements@brahmafreight.example.in", "+91-361-4001-1008", "on_hold"),
        ("CUST-DEMO-009", "Coromandel Port Handlers", "billing@coromandelport.example.in", "+91-44-4001-1009", "active"),
        ("CUST-DEMO-010", "Vindhya Parcel Network", "finance@vindhyaparcel.example.in", "+91-755-4001-1010", "inactive"),
    ]

    customers: dict[str, Customer] = {}
    for code, name, email, phone, status in customer_specs:
        obj, created = _get_or_create(
            db,
            Customer,
            "customer_code",
            code,
            {
                "customer_code": code,
                "name": name,
                "email": email,
                "phone": phone,
                "status": status,
            },
        )
        customers[code] = obj
        if created:
            inserted["customers"] += 1

    # 2. 20 Fictional Invoices (all INR, integer paise)
    invoice_specs = [
        ("INV-DEMO-001", "CUST-DEMO-001", date(2026, 10, 1), date(2026, 10, 31), 15000000, 15000000, 0, "paid"),
        ("INV-DEMO-002", "CUST-DEMO-001", date(2026, 10, 15), date(2026, 11, 14), 8450000, 16900000, 0, "overpaid"),
        ("INV-DEMO-003", "CUST-DEMO-002", date(2026, 10, 18), date(2026, 11, 17), 12000000, 16220000, 0, "overpaid"),
        ("INV-DEMO-004", "CUST-DEMO-002", date(2026, 11, 1), date(2026, 12, 1), 9500000, 5000000, 4500000, "partially_paid"),
        ("INV-DEMO-005", "CUST-DEMO-003", date(2026, 11, 3), date(2026, 12, 3), 11500000, 0, 11500000, "disputed"),
        ("INV-DEMO-006", "CUST-DEMO-003", date(2026, 11, 5), date(2026, 12, 5), 6400000, 6400000, 0, "paid"),
        ("INV-DEMO-007", "CUST-DEMO-004", date(2026, 11, 8), date(2026, 12, 8), 21000000, 17400000, 3600000, "disputed"),
        ("INV-DEMO-008", "CUST-DEMO-004", date(2026, 11, 10), date(2026, 12, 10), 7800000, 7800000, 0, "paid"),
        ("INV-DEMO-009", "CUST-DEMO-005", date(2026, 11, 12), date(2026, 12, 12), 13200000, 13200000, 0, "paid"),
        ("INV-DEMO-010", "CUST-DEMO-005", date(2026, 11, 15), date(2026, 12, 15), 5400000, 0, 5400000, "overdue"),
        ("INV-DEMO-011", "CUST-DEMO-006", date(2026, 11, 18), date(2026, 12, 18), 8900000, 8900000, 0, "paid"),
        ("INV-DEMO-012", "CUST-DEMO-006", date(2026, 11, 20), date(2026, 12, 20), 10500000, 4000000, 6500000, "partially_paid"),
        ("INV-DEMO-013", "CUST-DEMO-007", date(2026, 11, 22), date(2026, 12, 22), 14600000, 14600000, 0, "disputed"),
        ("INV-DEMO-014", "CUST-DEMO-007", date(2026, 11, 24), date(2026, 12, 24), 4300000, 0, 4300000, "issued"),
        ("INV-DEMO-015", "CUST-DEMO-008", date(2026, 11, 25), date(2026, 12, 25), 17500000, 17500000, 0, "paid"),
        ("INV-DEMO-016", "CUST-DEMO-008", date(2026, 11, 27), date(2026, 12, 27), 9200000, 0, 9200000, "disputed"),
        ("INV-DEMO-017", "CUST-DEMO-009", date(2026, 11, 29), date(2026, 12, 29), 11800000, 11800000, 0, "paid"),
        ("INV-DEMO-018", "CUST-DEMO-009", date(2026, 12, 1), date(2026, 12, 31), 6700000, 3000000, 3700000, "partially_paid"),
        ("INV-DEMO-019", "CUST-DEMO-010", date(2026, 12, 3), date(2027, 1, 2), 5100000, 0, 5100000, "overdue"),
        ("INV-DEMO-020", "CUST-DEMO-010", date(2026, 12, 5), date(2027, 1, 4), 8100000, 0, 8100000, "issued"),
    ]

    invoices: dict[str, Invoice] = {}
    for inv_no, cust_code, inv_dt, due_dt, total_p, paid_p, out_p, status in invoice_specs:
        cust = customers[cust_code]
        obj, created = _get_or_create(
            db,
            Invoice,
            "invoice_number",
            inv_no,
            {
                "invoice_number": inv_no,
                "customer_id": cust.id,
                "invoice_date": inv_dt,
                "due_date": due_dt,
                "currency": "INR",
                "total_amount_paise": total_p,
                "paid_amount_paise": paid_p,
                "outstanding_amount_paise": out_p,
                "status": status,
            },
        )
        invoices[inv_no] = obj
        if created:
            inserted["invoices"] += 1

    # 3. 25 Fictional Payments
    payment_specs = [
        ("PAY-DEMO-001", "INV-DEMO-001", 15000000, date(2026, 10, 20), "NEFT", "completed"),
        ("PAY-DEMO-002", "INV-DEMO-002", 8450000, date(2026, 11, 2), "RTGS", "completed"),
        ("PAY-DEMO-003", "INV-DEMO-002", 8450000, date(2026, 11, 2), "RTGS", "duplicate_flagged"),
        ("PAY-DEMO-004", "INV-DEMO-003", 12000000, date(2026, 11, 5), "NEFT", "completed"),
        ("PAY-DEMO-005", "INV-DEMO-003", 4220000, date(2026, 11, 6), "UPI", "overpayment_flagged"),
        ("PAY-DEMO-006", "INV-DEMO-004", 5000000, date(2026, 11, 15), "NEFT", "completed"),
        ("PAY-DEMO-007", "INV-DEMO-006", 6400000, date(2026, 11, 20), "IMPS", "completed"),
        ("PAY-DEMO-008", "INV-DEMO-007", 10000000, date(2026, 11, 22), "RTGS", "completed"),
        ("PAY-DEMO-009", "INV-DEMO-007", 7400000, date(2026, 11, 28), "NEFT", "completed"),
        ("PAY-DEMO-010", "INV-DEMO-008", 7800000, date(2026, 11, 29), "NEFT", "completed"),
        ("PAY-DEMO-011", "INV-DEMO-009", 6600000, date(2026, 11, 30), "RTGS", "completed"),
        ("PAY-DEMO-012", "INV-DEMO-009", 6600000, date(2026, 12, 1), "RTGS", "completed"),
        ("PAY-DEMO-013", "INV-DEMO-011", 8900000, date(2026, 12, 2), "NEFT", "completed"),
        ("PAY-DEMO-014", "INV-DEMO-012", 4000000, date(2026, 12, 3), "UPI", "completed"),
        ("PAY-DEMO-015", "INV-DEMO-013", 14600000, date(2026, 12, 4), "RTGS", "completed"),
        ("PAY-DEMO-016", "INV-DEMO-015", 10000000, date(2026, 12, 5), "NEFT", "completed"),
        ("PAY-DEMO-017", "INV-DEMO-015", 7500000, date(2026, 12, 6), "NEFT", "completed"),
        ("PAY-DEMO-018", "INV-DEMO-017", 11800000, date(2026, 12, 7), "RTGS", "completed"),
        ("PAY-DEMO-019", "INV-DEMO-018", 3000000, date(2026, 12, 8), "IMPS", "completed"),
        ("PAY-DEMO-020", "INV-DEMO-001", 1500000, date(2026, 10, 22), "UPI", "refunded"),
        ("PAY-DEMO-021", "INV-DEMO-006", 1200000, date(2026, 11, 21), "NEFT", "reversed"),
        ("PAY-DEMO-022", "INV-DEMO-008", 2500000, date(2026, 11, 30), "UPI", "pending"),
        ("PAY-DEMO-023", "INV-DEMO-011", 3100000, date(2026, 12, 4), "NEFT", "pending"),
        ("PAY-DEMO-024", "INV-DEMO-017", 2000000, date(2026, 12, 9), "RTGS", "refunded"),
        ("PAY-DEMO-025", "INV-DEMO-010", 5400000, date(2026, 12, 11), "NEFT", "failed"),
    ]

    payments: dict[str, Payment] = {}
    for pay_ref, inv_no, amt_p, pay_dt, method, status in payment_specs:
        inv = invoices[inv_no]
        obj, created = _get_or_create(
            db,
            Payment,
            "payment_reference",
            pay_ref,
            {
                "payment_reference": pay_ref,
                "invoice_id": inv.id,
                "customer_id": inv.customer_id,
                "amount_paise": amt_p,
                "currency": "INR",
                "payment_date": pay_dt,
                "payment_method": method,
                "status": status,
            },
        )
        payments[pay_ref] = obj
        if created:
            inserted["payments"] += 1

    # 4. 8 Fictional Disputes
    dispute_specs = [
        ("DSP-DEMO-001", "INV-DEMO-005", "rate_variance", "Fictional demo: Freight tariff billed above contracted rate.", 2500000, "open"),
        ("DSP-DEMO-002", "INV-DEMO-007", "sla_penalty", "Fictional demo: Cold chain temperature excursion SLA deduction.", 3600000, "under_review"),
        ("DSP-DEMO-003", "INV-DEMO-013", "detention_charge", "Fictional demo: Port detention hours disputed by consignee.", 1800000, "open"),
        ("DSP-DEMO-004", "INV-DEMO-016", "weight_mismatch", "Fictional demo: Chargeable weight discrepancy on manifest.", 2200000, "escalated"),
        ("DSP-DEMO-005", "INV-DEMO-002", "duplicate_billing", "Fictional demo: Duplicate settlement posted on same UTR.", 8450000, "under_review"),
        ("DSP-DEMO-006", "INV-DEMO-003", "overpayment", "Fictional demo: Excess remittance beyond invoice total.", 4220000, "open"),
        ("DSP-DEMO-007", "INV-DEMO-012", "damage_claim", "Fictional demo: Minor pallet damage reported at hub.", 1500000, "resolved"),
        ("DSP-DEMO-008", "INV-DEMO-018", "tax_mismatch", "Fictional demo: GST HSN code rate variance.", 900000, "open"),
    ]

    disputes: dict[str, Dispute] = {}
    for dsp_ref, inv_no, dsp_type, desc, amt_p, status in dispute_specs:
        inv = invoices[inv_no]
        obj, created = _get_or_create(
            db,
            Dispute,
            "dispute_reference",
            dsp_ref,
            {
                "dispute_reference": dsp_ref,
                "invoice_id": inv.id,
                "customer_id": inv.customer_id,
                "dispute_type": dsp_type,
                "description": desc,
                "disputed_amount_paise": amt_p,
                "status": status,
            },
        )
        disputes[dsp_ref] = obj
        if created:
            inserted["disputes"] += 1

    # 5. 5 Fictional Credit Notes
    credit_note_specs = [
        ("CN-DEMO-001", "INV-DEMO-007", 3600000, "Fictional demo: SLA cold-chain rebate credit note candidate.", "draft"),
        ("CN-DEMO-002", "INV-DEMO-005", 2500000, "Fictional demo: Contracted tariff adjustment credit note.", "pending_approval"),
        ("CN-DEMO-003", "INV-DEMO-012", 1500000, "Fictional demo: Pallet damage settlement credit.", "approved"),
        ("CN-DEMO-004", "INV-DEMO-013", 1800000, "Fictional demo: Detention fee waiver credit note.", "draft"),
        ("CN-DEMO-005", "INV-DEMO-018", 900000, "Fictional demo: GST rate correction credit note.", "draft"),
    ]

    for cn_ref, inv_no, amt_p, reason, status in credit_note_specs:
        inv = invoices[inv_no]
        _, created = _get_or_create(
            db,
            CreditNote,
            "credit_note_reference",
            cn_ref,
            {
                "credit_note_reference": cn_ref,
                "invoice_id": inv.id,
                "customer_id": inv.customer_id,
                "amount_paise": amt_p,
                "currency": "INR",
                "reason": reason,
                "status": status,
            },
        )
        if created:
            inserted["credit_notes"] += 1

    # 6. 3 Fictional Refunds
    refund_specs = [
        ("REF-DEMO-001", "PAY-DEMO-003", 8450000, "Fictional demo: Duplicate RTGS payment refund candidate.", "pending_approval"),
        ("REF-DEMO-002", "PAY-DEMO-005", 4220000, "Fictional demo: Excess UPI overpayment refund candidate.", "draft"),
        ("REF-DEMO-003", "PAY-DEMO-020", 1500000, "Fictional demo: Settled excess remittance refund.", "completed"),
    ]

    for ref_no, pay_ref, amt_p, reason, status in refund_specs:
        pay = payments[pay_ref]
        _, created = _get_or_create(
            db,
            Refund,
            "refund_reference",
            ref_no,
            {
                "refund_reference": ref_no,
                "payment_id": pay.id,
                "invoice_id": pay.invoice_id,
                "amount_paise": amt_p,
                "currency": "INR",
                "reason": reason,
                "status": status,
            },
        )
        if created:
            inserted["refunds"] += 1

    # 7. 12 Fictional Evidence Records
    evidence_specs = [
        ("EVD-DEMO-001", "INV-DEMO-002", "DSP-DEMO-005", "bank_statement", "HDFC Corporate Feed (Demo)", "Fictional demo: Matching UTR across two RTGS entries.", True),
        ("EVD-DEMO-002", "INV-DEMO-003", "DSP-DEMO-006", "payment_receipt", "UPI Gateway Log (Demo)", "Fictional demo: Excess UPI settlement receipt.", True),
        ("EVD-DEMO-003", "INV-DEMO-005", "DSP-DEMO-001", "rate_card", "Master Freight Agreement (Demo)", "Fictional demo: Signed Q4 rate schedule.", True),
        ("EVD-DEMO-004", "INV-DEMO-007", "DSP-DEMO-002", "iot_sensor_log", "Reefer Telemetry (Demo)", "Fictional demo: Temperature excursion log > 8C.", True),
        ("EVD-DEMO-005", "INV-DEMO-013", "DSP-DEMO-003", "gate_pass", "Nhava Sheva Terminal (Demo)", "Fictional demo: Gate-in and gate-out timestamps.", False),
        ("EVD-DEMO-006", "INV-DEMO-016", "DSP-DEMO-004", "weighbridge_slip", "Bhiwandi Hub Scale (Demo)", "Fictional demo: Certified weighbridge ticket.", True),
        ("EVD-DEMO-007", "INV-DEMO-012", "DSP-DEMO-007", "pod_photo", "Delivery App POD (Demo)", "Fictional demo: Signed proof of delivery with remarks.", True),
        ("EVD-DEMO-008", "INV-DEMO-018", "DSP-DEMO-008", "tax_invoice", "GST Portal Export (Demo)", "Fictional demo: HSN classification extract.", False),
        ("EVD-DEMO-009", "INV-DEMO-001", None, "pod_document", "ERP Archive (Demo)", "Fictional demo: Clean signed POD for settled invoice.", True),
        ("EVD-DEMO-010", "INV-DEMO-009", None, "bank_advice", "ICICI Remittance (Demo)", "Fictional demo: Split RTGS remittance advice.", True),
        ("EVD-DEMO-011", "INV-DEMO-010", None, "dunning_notice", "Collections Log (Demo)", "Fictional demo: First overdue reminder email.", False),
        ("EVD-DEMO-012", "INV-DEMO-019", None, "dunning_notice", "Collections Log (Demo)", "Fictional demo: Second overdue reminder email.", False),
    ]

    for evd_ref, inv_no, dsp_ref, evd_type, source, desc, verified in evidence_specs:
        inv = invoices[inv_no]
        dsp_id = disputes[dsp_ref].id if dsp_ref is not None else None
        _, created = _get_or_create(
            db,
            Evidence,
            "evidence_reference",
            evd_ref,
            {
                "evidence_reference": evd_ref,
                "invoice_id": inv.id,
                "dispute_id": dsp_id,
                "evidence_type": evd_type,
                "source": source,
                "description": desc,
                "verified": verified,
            },
        )
        if created:
            inserted["evidences"] += 1

    # 8. 10 Fictional Financial Cases
    case_specs = [
        ("CASE-DEMO-001", "INV-DEMO-002", "duplicate_payment", "high", "open", "Fictional demo: Duplicate RTGS payment of INR 84,500 detected."),
        ("CASE-DEMO-002", "INV-DEMO-003", "overpayment", "high", "open", "Fictional demo: Overpayment of INR 42,200 beyond invoice total."),
        ("CASE-DEMO-003", "INV-DEMO-005", "invoice_dispute", "high", "in_review", "Fictional demo: Contracted freight rate variance dispute."),
        ("CASE-DEMO-004", "INV-DEMO-007", "credit_note_opportunity", "medium", "in_review", "Fictional demo: Cold-chain SLA credit note evaluation."),
        ("CASE-DEMO-005", "INV-DEMO-013", "invoice_dispute", "medium", "open", "Fictional demo: Terminal detention charge verification."),
        ("CASE-DEMO-006", "INV-DEMO-016", "invoice_dispute", "high", "escalated", "Fictional demo: Manifest weight mismatch investigation."),
        ("CASE-DEMO-007", "INV-DEMO-012", "credit_note_opportunity", "low", "resolved", "Fictional demo: Pallet damage credit note approved."),
        ("CASE-DEMO-008", "INV-DEMO-018", "invoice_dispute", "low", "open", "Fictional demo: GST HSN rate variance review."),
        ("CASE-DEMO-009", "INV-DEMO-010", "overdue_follow_up", "medium", "open", "Fictional demo: Overdue invoice with failed payment attempt."),
        ("CASE-DEMO-010", "INV-DEMO-019", "overdue_follow_up", "medium", "open", "Fictional demo: Overdue invoice for inactive customer."),
    ]

    for case_ref, inv_no, case_type, priority, status, desc in case_specs:
        inv = invoices[inv_no]
        _, created = _get_or_create(
            db,
            FinancialCase,
            "case_reference",
            case_ref,
            {
                "case_reference": case_ref,
                "invoice_id": inv.id,
                "case_type": case_type,
                "priority": priority,
                "status": status,
                "description": desc,
            },
        )
        if created:
            inserted["financial_cases"] += 1

    db.commit()
    return inserted


def main() -> None:
    """CLI entry point to initialize the database and seed fictional demo data."""
    init_db()
    with SessionLocal() as db:
        inserted = seed_demo_data(db)
        logger.info("%s — Seed completed. Inserted: %s", DEMO_DATASET_LABEL, inserted)


if __name__ == "__main__":
    main()
