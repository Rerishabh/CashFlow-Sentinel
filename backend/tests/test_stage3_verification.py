from collections.abc import Generator
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth_deps import get_current_user
from app.database.init_db import init_db
from app.database.seed_demo import seed_demo_data
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.financial import Customer, Dispute, Evidence, Invoice, Payment, Refund
from app.models.intelligence import DetectionResult, ScanRun
from app.models.user import User
from app.services.intelligence.rules import detect_duplicate_payments, detect_overpayments


def _new_session(tmp_path: Path, name: str) -> Session:
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return factory()


def test_confirmed_duplicate_via_normalized_reference_collision(tmp_path: Path) -> None:
    """Case/whitespace-normalized reference collision triggers confirmed duplicate without dropping UNIQUE."""
    with _new_session(tmp_path, "dup_norm.db") as db:
        cust = Customer(
            customer_code="CUST-DUP-NORM",
            name="Norm Freight",
            email="norm@example.in",
            phone="+91-80-9999-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-DUP-NORM-1",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=400000,
            paid_amount_paise=800000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv)
        db.flush()

        # Distinct under SQLite binary UNIQUE, identical after strip().upper()
        p1 = Payment(
            payment_reference="PAY-CONF-100",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=400000,
            currency="INR",
            payment_date=date(2026, 11, 10),
            payment_method="NEFT",
            status="completed",
        )
        p2 = Payment(
            payment_reference="pay-conf-100 ",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=400000,
            currency="INR",
            payment_date=date(2026, 11, 11),
            payment_method="NEFT",
            status="completed",
        )
        db.add_all([p1, p2])
        db.commit()

        findings = detect_duplicate_payments(db)
        assert len(findings) == 1
        assert findings[0].detection_id == "DET-DUP-REF-PAY-CONF-100"
        assert findings[0].severity == "critical"
        assert findings[0].confidence == "high_confirmed_reference_match"
        assert findings[0].detected_amount_paise == 400000


def test_overpayment_edge_cases_refunded_failed_reversed_and_draft_refund(tmp_path: Path) -> None:
    """Overpayment calculation must ignore failed/reversed/refunded payments and draft refunds."""
    with _new_session(tmp_path, "ovp_edge.db") as db:
        cust = Customer(
            customer_code="CUST-OVP-E",
            name="Edge Freight",
            email="edge@example.in",
            phone="+91-80-9999-0002",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-OVP-EDGE",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=500000,
            outstanding_amount_paise=0,
            status="paid",
        )
        db.add(inv)
        db.flush()

        p_completed = Payment(
            payment_reference="PAY-E-1",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 11, 2),
            payment_method="NEFT",
            status="completed",
        )
        p_failed = Payment(
            payment_reference="PAY-E-FAIL",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 11, 2),
            payment_method="NEFT",
            status="failed",
        )
        p_reversed = Payment(
            payment_reference="PAY-E-REV",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=500000,
            currency="INR",
            payment_date=date(2026, 11, 3),
            payment_method="RTGS",
            status="reversed",
        )
        p_refunded = Payment(
            payment_reference="PAY-E-REF",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=200000,
            currency="INR",
            payment_date=date(2026, 11, 4),
            payment_method="UPI",
            status="refunded",
        )
        db.add_all([p_completed, p_failed, p_reversed, p_refunded])
        db.flush()

        # Refund linked to already-refunded payment must not double-subtract
        r_for_refunded = Refund(
            refund_reference="REF-E-1",
            payment_id=p_refunded.id,
            invoice_id=inv.id,
            amount_paise=200000,
            currency="INR",
            reason="Already refunded payment",
            status="completed",
        )
        # Draft refund on p_completed must not reduce net paid
        r_draft = Refund(
            refund_reference="REF-E-DRAFT",
            payment_id=p_completed.id,
            invoice_id=inv.id,
            amount_paise=100000,
            currency="INR",
            reason="Unapproved draft",
            status="draft",
        )
        db.add_all([r_for_refunded, r_draft])
        db.commit()

        # Exact 500000 settled == 500000 invoice total -> NOT overpaid
        assert detect_overpayments(db) == []


def test_stale_findings_deactivated_and_evidence_integrity_verified(tmp_path: Path) -> None:
    """Obsolete findings must deactivate on rescan while preserving ScanRun history & real evidence."""
    db_path = tmp_path / "stale_verify.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with session_factory() as db:
        seed_demo_data(db)

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: User(
        user_id="USR-TEST-ADMIN",
        full_name="Test Admin",
        email="test@example.in",
        password_hash="unused",
        role="OPS_ADMIN",
        is_active=True,
    )

    with TestClient(app) as client:
        # 1. Initial scan
        scan1 = client.post("/api/v1/intelligence/scan", json={"as_of_date": "2026-12-13"})
        assert scan1.status_code == 200
        initial_results = scan1.json()["results"]
        initial_ids = {r["detection_id"] for r in initial_results}
        assert "DET-OVERDUE-INV-DEMO-005" in initial_ids

        # 2. Verify every evidence reference corresponds to an actual DB record
        with session_factory() as db:
            valid_refs: set[str] = set()
            valid_refs.update(db.scalars(select(Invoice.invoice_number)).all())
            valid_refs.update(db.scalars(select(Payment.payment_reference)).all())
            valid_refs.update(db.scalars(select(Dispute.dispute_reference)).all())
            valid_refs.update(db.scalars(select(Evidence.evidence_reference)).all())

            for finding in initial_results:
                for ref in finding["evidence_references"]:
                    assert ref in valid_refs, f"Unknown evidence reference {ref!r}"

            # 3. Settle INV-DEMO-005 so DET-OVERDUE-INV-DEMO-005 is no longer valid
            inv5 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-DEMO-005"))
            assert inv5 is not None
            inv5.status = "paid"
            inv5.paid_amount_paise = inv5.total_amount_paise
            inv5.outstanding_amount_paise = 0
            db.commit()

        # 4. Run second scan
        scan2 = client.post("/api/v1/intelligence/scan", json={"as_of_date": "2026-12-13"})
        assert scan2.status_code == 200

        # Active results & summary must no longer include DET-OVERDUE-INV-DEMO-005
        active_list = client.get("/api/v1/intelligence/results?page=1&page_size=100").json()
        active_ids = {item["detection_id"] for item in active_list["items"]}
        assert "DET-OVERDUE-INV-DEMO-005" not in active_ids

        summary = client.get("/api/v1/intelligence/summary").json()
        assert summary["total_findings"] == len(active_ids)

        # Historical ScanRuns and resolved DetectionResult record are preserved
        with session_factory() as db:
            assert db.scalar(select(func.count(ScanRun.id))) == 2
            stale_row = db.scalar(
                select(DetectionResult).where(
                    DetectionResult.detection_id == "DET-OVERDUE-INV-DEMO-005"
                )
            )
            assert stale_row is not None
            assert stale_row.is_active is False
            assert stale_row.resolved_at is not None

    app.dependency_overrides.clear()
    engine.dispose()
