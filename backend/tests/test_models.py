from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.database.init_db import init_db
from app.database.session import create_db_engine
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


def _make_session(tmp_path: Path) -> Session:
    db_path = tmp_path / "models_test.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_factory()


def test_create_all_financial_models_and_relationships(tmp_path: Path) -> None:
    """All 8 models should persist and navigate ORM relationships cleanly."""
    with _make_session(tmp_path) as db:
        customer = Customer(
            customer_code="CUST-T-001",
            name="Test Freight Ltd.",
            email="test@freight.example.in",
            phone="+91-80-0000-0001",
            status="active",
        )
        db.add(customer)
        db.flush()

        invoice = Invoice(
            invoice_number="INV-T-001",
            customer_id=customer.id,
            invoice_date=date(2026, 12, 1),
            due_date=date(2026, 12, 31),
            currency="INR",
            total_amount_paise=100000,
            paid_amount_paise=100000,
            outstanding_amount_paise=0,
            status="paid",
        )
        db.add(invoice)
        db.flush()

        payment = Payment(
            payment_reference="PAY-T-001",
            invoice_id=invoice.id,
            customer_id=customer.id,
            amount_paise=100000,
            currency="INR",
            payment_date=date(2026, 12, 5),
            payment_method="NEFT",
            status="completed",
        )
        dispute = Dispute(
            dispute_reference="DSP-T-001",
            invoice_id=invoice.id,
            customer_id=customer.id,
            dispute_type="rate_variance",
            description="Test dispute",
            disputed_amount_paise=10000,
            status="open",
        )
        credit_note = CreditNote(
            credit_note_reference="CN-T-001",
            invoice_id=invoice.id,
            customer_id=customer.id,
            amount_paise=10000,
            currency="INR",
            reason="Test credit note",
            status="draft",
        )
        db.add_all([payment, dispute, credit_note])
        db.flush()

        refund = Refund(
            refund_reference="REF-T-001",
            payment_id=payment.id,
            invoice_id=invoice.id,
            amount_paise=5000,
            currency="INR",
            reason="Test refund",
            status="draft",
        )
        evidence = Evidence(
            evidence_reference="EVD-T-001",
            invoice_id=invoice.id,
            dispute_id=dispute.id,
            evidence_type="pod_document",
            source="Test ERP",
            description="Signed POD",
            verified=True,
        )
        case = FinancialCase(
            case_reference="CASE-T-001",
            invoice_id=invoice.id,
            case_type="invoice_dispute",
            priority="medium",
            status="open",
            description="Test case",
        )
        db.add_all([refund, evidence, case])
        db.commit()

        db.refresh(invoice)
        assert invoice.customer.customer_code == "CUST-T-001"
        assert len(invoice.payments) == 1
        assert len(invoice.disputes) == 1
        assert len(invoice.credit_notes) == 1
        assert len(invoice.refunds) == 1
        assert len(invoice.evidences) == 1
        assert len(invoice.financial_cases) == 1
        assert invoice.evidences[0].dispute is not None
        assert invoice.evidences[0].dispute.dispute_reference == "DSP-T-001"


def test_foreign_key_constraint_enforced(tmp_path: Path) -> None:
    """SQLite foreign keys should reject orphan invoice records."""
    with _make_session(tmp_path) as db:
        orphan_invoice = Invoice(
            invoice_number="INV-ORPHAN-001",
            customer_id=99999,
            invoice_date=date(2026, 12, 1),
            due_date=date(2026, 12, 31),
            currency="INR",
            total_amount_paise=50000,
            paid_amount_paise=0,
            outstanding_amount_paise=50000,
            status="issued",
        )
        db.add(orphan_invoice)
        with pytest.raises(IntegrityError):
            db.flush()


def test_unique_constraints_enforced(tmp_path: Path) -> None:
    """Duplicate customer_code or email should raise IntegrityError."""
    with _make_session(tmp_path) as db:
        c1 = Customer(
            customer_code="CUST-UNIQ-1",
            name="Unique One",
            email="u1@example.in",
            phone="+91-80-1111-1111",
        )
        c2 = Customer(
            customer_code="CUST-UNIQ-1",
            name="Unique Two",
            email="u2@example.in",
            phone="+91-80-2222-2222",
        )
        db.add(c1)
        db.flush()
        db.add(c2)
        with pytest.raises(IntegrityError):
            db.flush()


def test_amount_and_currency_validation(tmp_path: Path) -> None:
    """Negative amounts and non-INR currencies should be rejected at ORM and DB levels."""
    with pytest.raises(ValueError, match="non-negative"):
        Invoice(
            invoice_number="INV-NEG-1",
            customer_id=1,
            invoice_date=date(2026, 12, 1),
            due_date=date(2026, 12, 31),
            currency="INR",
            total_amount_paise=-100,
            paid_amount_paise=0,
            outstanding_amount_paise=0,
            status="issued",
        )

    with pytest.raises(ValueError, match="INR"):
        Payment(
            payment_reference="PAY-USD-1",
            invoice_id=1,
            customer_id=1,
            amount_paise=1000,
            currency="USD",
            payment_date=date(2026, 12, 1),
            payment_method="NEFT",
            status="completed",
        )

    # Verify DB-level CHECK constraint as well
    with _make_session(tmp_path) as db:
        customer = Customer(
            customer_code="CUST-CHK-1",
            name="Check Co",
            email="chk@example.in",
            phone="+91-80-3333-3333",
        )
        db.add(customer)
        db.commit()

        with pytest.raises(IntegrityError):
            db.execute(
                text(
                    "INSERT INTO invoices (invoice_number, customer_id, invoice_date, due_date, "
                    "currency, total_amount_paise, paid_amount_paise, outstanding_amount_paise, "
                    "status, created_at, updated_at) "
                    "VALUES ('INV-CHK-1', :cid, '2026-12-01', '2026-12-31', 'INR', -50, 0, 0, "
                    "'issued', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"cid": customer.id},
            )
            db.flush()
