from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.database.init_db import init_db
from app.database.seed_demo import seed_demo_data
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


def test_seed_demo_data_counts_relationships_and_idempotency(tmp_path: Path) -> None:
    """Seed script should populate exact counts, valid relationships, and be idempotent."""
    db_path = tmp_path / "seed_test.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with session_factory() as db:
        first_run = seed_demo_data(db)
        assert first_run == {
            "customers": 10,
            "invoices": 20,
            "payments": 25,
            "disputes": 8,
            "credit_notes": 5,
            "refunds": 3,
            "evidences": 12,
            "financial_cases": 10,
        }

        # Second run must insert 0 new rows
        second_run = seed_demo_data(db)
        assert all(count == 0 for count in second_run.values())

        # Verify total counts in database
        assert db.scalar(select(func.count(Customer.id))) == 10
        assert db.scalar(select(func.count(Invoice.id))) == 20
        assert db.scalar(select(func.count(Payment.id))) == 25
        assert db.scalar(select(func.count(Dispute.id))) == 8
        assert db.scalar(select(func.count(CreditNote.id))) == 5
        assert db.scalar(select(func.count(Refund.id))) == 3
        assert db.scalar(select(func.count(Evidence.id))) == 12
        assert db.scalar(select(func.count(FinancialCase.id))) == 10

        # Verify financial relationship consistency
        for payment in db.scalars(select(Payment)).all():
            assert payment.customer_id == payment.invoice.customer_id
            assert payment.currency == "INR"
            assert payment.amount_paise >= 0

        for refund in db.scalars(select(Refund)).all():
            assert refund.invoice_id == refund.payment.invoice_id
            assert refund.currency == "INR"

        for dispute in db.scalars(select(Dispute)).all():
            assert dispute.customer_id == dispute.invoice.customer_id

        for credit_note in db.scalars(select(CreditNote)).all():
            assert credit_note.customer_id == credit_note.invoice.customer_id
