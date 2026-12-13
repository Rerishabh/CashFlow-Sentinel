from datetime import date
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.database.init_db import init_db
from app.database.session import create_db_engine
from app.models.financial import CreditNote, Customer, Dispute, Evidence, Invoice, Payment, Refund
from app.models.intelligence import DetectionResult, ScanRun
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.intelligence.rules import (
    detect_credit_note_opportunities,
    detect_duplicate_payments,
    detect_overdue_invoices,
    detect_overpayments,
    detect_underpayments,
    detect_unmatched_payments,
)


def _new_db(tmp_path: Path, name: str = "intel.db") -> Session:
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return factory()


def _seed_customer(db: Session, code: str = "C-1") -> Customer:
    cust = Customer(
        customer_code=code,
        name=f"Customer {code}",
        email=f"{code.lower()}@example.in",
        phone="+91-80-1000-0001",
        status="active",
    )
    db.add(cust)
    db.flush()
    return cust


def test_empty_dataset_returns_no_findings(tmp_path: Path) -> None:
    """Engine and all individual rules should cleanly return empty lists on an empty DB."""
    with _new_db(tmp_path, "empty.db") as db:
        engine = FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13))
        scan_run, results = engine.scan()
        assert scan_run.total_findings == 0
        assert scan_run.new_findings_count == 0
        assert results == []


def test_confirmed_and_potential_duplicate_payments(tmp_path: Path) -> None:
    """RULE 1 should distinguish flagged duplicates and matching (invoice, amount, date) tuples."""
    with _new_db(tmp_path, "dup.db") as db:
        cust = _seed_customer(db)
        inv = Invoice(
            invoice_number="INV-DUP-1",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=1000000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv)
        db.flush()

        # Confirmed duplicate_flagged payment + matching tuple
        p1 = Payment(
            payment_reference="PAY-DUP-1A",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 11, 5),
            payment_method="RTGS",
            status="completed",
        )
        p2 = Payment(
            payment_reference="PAY-DUP-1B",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 11, 5),
            payment_method="RTGS",
            status="duplicate_flagged",
        )
        # Potential duplicate on another invoice (both completed, same invoice+amount+date)
        inv2 = Invoice(
            invoice_number="INV-DUP-2",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 2),
            due_date=date(2026, 12, 2),
            currency="INR",
            total_amount_paise=300000,
            paid_amount_paise=600000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv2)
        db.flush()
        p3 = Payment(
            payment_reference="PAY-DUP-2A",
            invoice_id=inv2.id,
            customer_id=cust.id,
            amount_paise=300000,
            currency="INR",
            payment_date=date(2026, 11, 6),
            payment_method="NEFT",
            status="completed",
        )
        p4 = Payment(
            payment_reference="PAY-DUP-2B",
            invoice_id=inv2.id,
            customer_id=cust.id,
            amount_paise=300000,
            currency="INR",
            payment_date=date(2026, 11, 6),
            payment_method="NEFT",
            status="completed",
        )
        db.add_all([p1, p2, p3, p4])
        db.commit()

        findings = detect_duplicate_payments(db)
        by_id = {f.detection_id: f for f in findings}
        assert "DET-DUP-FLAG-PAY-DUP-1B" in by_id
        assert by_id["DET-DUP-FLAG-PAY-DUP-1B"].confidence == "high_flagged_payment_record"
        assert "DET-DUP-TUPLE-INV-DUP-2-300000-2026-11-06" in by_id
        assert (
            by_id["DET-DUP-TUPLE-INV-DUP-2-300000-2026-11-06"].confidence
            == "medium_matching_invoice_amount_date"
        )


def test_overpayment_accounts_for_refunds_and_reversed_in_integer_paise(tmp_path: Path) -> None:
    """RULE 2 should calculate excess in integer paise after refunds and reversed payments."""
    with _new_db(tmp_path, "overpay.db") as db:
        cust = _seed_customer(db)
        inv = Invoice(
            invoice_number="INV-OVP-1",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=1000000,
            paid_amount_paise=1250000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv)
        db.flush()

        p_ok = Payment(
            payment_reference="PAY-OVP-1",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=1000000,
            currency="INR",
            payment_date=date(2026, 11, 3),
            payment_method="NEFT",
            status="completed",
        )
        p_excess = Payment(
            payment_reference="PAY-OVP-2",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=350000,
            currency="INR",
            payment_date=date(2026, 11, 4),
            payment_method="UPI",
            status="overpayment_flagged",
        )
        p_reversed = Payment(
            payment_reference="PAY-OVP-REV",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 11, 5),
            payment_method="NEFT",
            status="reversed",
        )
        db.add_all([p_ok, p_excess, p_reversed])
        db.flush()

        # Partial refund of 100000 paise on p_excess -> net excess should be 250000 paise
        refund = Refund(
            refund_reference="REF-OVP-1",
            payment_id=p_excess.id,
            invoice_id=inv.id,
            amount_paise=100000,
            currency="INR",
            reason="Partial excess refund",
            status="completed",
        )
        db.add(refund)
        db.commit()

        findings = detect_overpayments(db)
        assert len(findings) == 1
        assert findings[0].detected_amount_paise == 250000
        assert isinstance(findings[0].detected_amount_paise, int)
        assert findings[0].currency == "INR"


def test_underpayment_and_overdue_invoices_with_injectable_date(tmp_path: Path) -> None:
    """RULE 3 & RULE 5 should distinguish normal vs overdue underpayments and never flag paid invoices."""
    with _new_db(tmp_path, "under_overdue.db") as db:
        cust = _seed_customer(db)
        inv_partial_ok = Invoice(
            invoice_number="INV-PART-OK",
            customer_id=cust.id,
            invoice_date=date(2026, 12, 1),
            due_date=date(2026, 12, 20),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=200000,
            outstanding_amount_paise=300000,
            status="partially_paid",
        )
        inv_partial_late = Invoice(
            invoice_number="INV-PART-LATE",
            customer_id=cust.id,
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 11, 1),
            currency="INR",
            total_amount_paise=800000,
            paid_amount_paise=300000,
            outstanding_amount_paise=500000,
            status="partially_paid",
        )
        inv_paid_past_due = Invoice(
            invoice_number="INV-PAID-PAST",
            customer_id=cust.id,
            invoice_date=date(2026, 9, 1),
            due_date=date(2026, 10, 1),
            currency="INR",
            total_amount_paise=400000,
            paid_amount_paise=400000,
            outstanding_amount_paise=0,
            status="paid",
        )
        db.add_all([inv_partial_ok, inv_partial_late, inv_paid_past_due])
        db.flush()

        db.add_all(
            [
                Payment(
                    payment_reference="PAY-P1",
                    invoice_id=inv_partial_ok.id,
                    customer_id=cust.id,
                    amount_paise=200000,
                    currency="INR",
                    payment_date=date(2026, 12, 5),
                    payment_method="NEFT",
                    status="completed",
                ),
                Payment(
                    payment_reference="PAY-P2",
                    invoice_id=inv_partial_late.id,
                    customer_id=cust.id,
                    amount_paise=300000,
                    currency="INR",
                    payment_date=date(2026, 10, 15),
                    payment_method="NEFT",
                    status="completed",
                ),
                Payment(
                    payment_reference="PAY-P3",
                    invoice_id=inv_paid_past_due.id,
                    customer_id=cust.id,
                    amount_paise=400000,
                    currency="INR",
                    payment_date=date(2026, 9, 25),
                    payment_method="RTGS",
                    status="completed",
                ),
            ]
        )
        db.commit()

        as_of = date(2026, 12, 13)
        under_findings = {f.invoice_reference: f for f in detect_underpayments(db, as_of_date=as_of)}
        assert under_findings["INV-PART-OK"].severity == "low"
        assert under_findings["INV-PART-OK"].detected_amount_paise == 300000
        assert under_findings["INV-PART-LATE"].severity == "high"
        assert under_findings["INV-PART-LATE"].detected_amount_paise == 500000

        overdue_findings = {
            f.invoice_reference: f for f in detect_overdue_invoices(db, as_of_date=as_of)
        }
        assert "INV-PART-LATE" in overdue_findings
        assert "INV-PART-OK" not in overdue_findings
        assert "INV-PAID-PAST" not in overdue_findings


def test_unmatched_payment_detection(tmp_path: Path) -> None:
    """RULE 4 should flag customer-mismatched or unmatched payments without marking invalid."""
    with _new_db(tmp_path, "unmatched.db") as db:
        c1 = _seed_customer(db, "C-U1")
        c2 = _seed_customer(db, "C-U2")
        inv = Invoice(
            invoice_number="INV-U-1",
            customer_id=c1.id,
            invoice_date=date(2026, 12, 1),
            due_date=date(2026, 12, 31),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=0,
            outstanding_amount_paise=500000,
            status="issued",
        )
        db.add(inv)
        db.flush()

        # Payment linked to inv (c1) but recorded under c2
        pay = Payment(
            payment_reference="PAY-UNM-1",
            invoice_id=inv.id,
            customer_id=c2.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 12, 4),
            payment_method="NEFT",
            status="completed",
        )
        db.add(pay)
        db.commit()

        findings = detect_unmatched_payments(db)
        assert len(findings) == 1
        assert findings[0].evidence_references == ["PAY-UNM-1"]
        assert "Do not assume the payment is invalid" in findings[0].recommended_action


def test_credit_note_opportunities_with_and_without_evidence(tmp_path: Path) -> None:
    """RULE 6 should reflect evidence strength and never invent evidence or create credit notes."""
    with _new_db(tmp_path, "cn.db") as db:
        cust = _seed_customer(db, "C-CN")
        inv1 = Invoice(
            invoice_number="INV-CN-1",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=0,
            outstanding_amount_paise=500000,
            status="disputed",
        )
        inv2 = Invoice(
            invoice_number="INV-CN-2",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 2),
            due_date=date(2026, 12, 2),
            currency="INR",
            total_amount_paise=400000,
            paid_amount_paise=0,
            outstanding_amount_paise=400000,
            status="disputed",
        )
        db.add_all([inv1, inv2])
        db.flush()

        d1 = Dispute(
            dispute_reference="DSP-WITH-EVD",
            invoice_id=inv1.id,
            customer_id=cust.id,
            dispute_type="sla_penalty",
            description="Verified SLA breach",
            disputed_amount_paise=100000,
            status="open",
        )
        d2 = Dispute(
            dispute_reference="DSP-NO-EVD",
            invoice_id=inv2.id,
            customer_id=cust.id,
            dispute_type="rate_variance",
            description="Missing evidence",
            disputed_amount_paise=50000,
            status="open",
        )
        db.add_all([d1, d2])
        db.flush()

        ev = Evidence(
            evidence_reference="EVD-VER-1",
            invoice_id=inv1.id,
            dispute_id=d1.id,
            evidence_type="iot_sensor_log",
            source="Reefer Log",
            description="Verified breach",
            verified=True,
        )
        db.add(ev)
        db.commit()

        findings = {f.detection_id: f for f in detect_credit_note_opportunities(db)}
        assert findings["DET-CN-DSP-WITH-EVD"].confidence == "high_verified_evidence"
        assert "EVD-VER-1" in findings["DET-CN-DSP-WITH-EVD"].evidence_references

        assert findings["DET-CN-DSP-NO-EVD"].confidence == "low_no_supporting_evidence"
        assert findings["DET-CN-DSP-NO-EVD"].evidence_references == ["DSP-NO-EVD"]

        # Ensure zero credit notes were created automatically
        assert db.scalar(select(func.count(CreditNote.id))) == 0


def test_repeated_scan_does_not_duplicate_detection_results(tmp_path: Path) -> None:
    """Repeated scans should record new ScanRuns while upserting DetectionResults."""
    with _new_db(tmp_path, "repeat.db") as db:
        cust = _seed_customer(db, "C-REP")
        inv = Invoice(
            invoice_number="INV-REP-1",
            customer_id=cust.id,
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 11, 1),
            currency="INR",
            total_amount_paise=250000,
            paid_amount_paise=0,
            outstanding_amount_paise=250000,
            status="overdue",
        )
        db.add(inv)
        db.commit()

        engine = FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13))
        scan1, res1 = engine.scan()
        assert scan1.new_findings_count == 1
        assert scan1.updated_findings_count == 0
        assert len(res1) == 1

        scan2, res2 = engine.scan()
        assert scan2.new_findings_count == 0
        assert scan2.updated_findings_count == 1
        assert len(res2) == 1

        assert db.scalar(select(func.count(ScanRun.id))) == 2
        assert db.scalar(select(func.count(DetectionResult.id))) == 1
