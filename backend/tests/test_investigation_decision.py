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
from app.models.financial import Customer, Invoice, Payment
from app.models.investigation import DecisionRecommendation, Investigation
from app.models.user import User
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _new_session(tmp_path: Path, name: str) -> Session:
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return factory()


def test_grouping_related_and_separating_unrelated_findings(tmp_path: Path) -> None:
    """Related findings group by (customer, invoice); unrelated findings stay separate even with same amount."""
    with _new_session(tmp_path, "group.db") as db:
        c1 = Customer(
            customer_code="CUST-G1",
            name="Group One",
            email="g1@example.in",
            phone="+91-80-1111-0001",
        )
        c2 = Customer(
            customer_code="CUST-G2",
            name="Group Two",
            email="g2@example.in",
            phone="+91-80-1111-0002",
        )
        db.add_all([c1, c2])
        db.flush()

        # Invoice 1: overdue + duplicate/overpayment (multiple findings on same invoice)
        inv1 = Invoice(
            invoice_number="INV-G1",
            customer_id=c1.id,
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 11, 1),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=1000000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        # Invoice 2: different customer, exact same amount 500000, overdue
        inv2 = Invoice(
            invoice_number="INV-G2",
            customer_id=c2.id,
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 11, 1),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=0,
            outstanding_amount_paise=500000,
            status="overdue",
        )
        db.add_all([inv1, inv2])
        db.flush()

        # Two payments on inv1 (duplicate_flagged + completed)
        db.add_all(
            [
                Payment(
                    payment_reference="PAY-G1-A",
                    invoice_id=inv1.id,
                    customer_id=c1.id,
                    amount_paise=500000,
                    currency="INR",
                    payment_date=date(2026, 10, 15),
                    payment_method="NEFT",
                    status="completed",
                ),
                Payment(
                    payment_reference="PAY-G1-B",
                    invoice_id=inv1.id,
                    customer_id=c1.id,
                    amount_paise=500000,
                    currency="INR",
                    payment_date=date(2026, 10, 15),
                    payment_method="NEFT",
                    status="duplicate_flagged",
                ),
                # Unmatched payment (customer mismatch c2 on inv1 of c1) -> separate investigation
                Payment(
                    payment_reference="PAY-UNM-SEP",
                    invoice_id=inv1.id,
                    customer_id=c2.id,
                    amount_paise=500000,
                    currency="INR",
                    payment_date=date(2026, 10, 20),
                    payment_method="UPI",
                    status="pending",
                ),
            ]
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()
        stats = InvestigationEngine(db).run()
        decisions = DecisionEngine(db).evaluate_all()

        # Should produce 2 distinct investigations (INVST-CUST-G1-INV-G1 and INVST-CUST-G2-INV-G2)
        by_id = {inv.investigation_id: inv for inv in stats.investigations}
        assert "INVST-CUST-G1-INV-G1" in by_id
        assert "INVST-CUST-G2-INV-G2" in by_id
        assert len(by_id) == 2

        # Multiple findings (duplicate payment + overpayment + unmatched) grouped under INVST-CUST-G1-INV-G1
        invst1 = by_id["INVST-CUST-G1-INV-G1"]
        assert invst1.customer_reference == "CUST-G1"
        assert invst1.invoice_references == ["INV-G1"]
        assert len(invst1.detection_references) >= 3
        assert set(invst1.payment_references) == {"PAY-G1-A", "PAY-G1-B", "PAY-UNM-SEP"}

        # Insufficient evidence is explicitly reported (no Evidence rows exist in this DB)
        for dec in decisions:
            assert dec.decision_status == "pending_finance_review"
            assert dec.currency == "INR"
            assert isinstance(dec.estimated_amount_paise, int)
            assert "Insufficient documentary evidence" in dec.explanation["missing_information"]


def test_all_six_recommendation_types_and_idempotency(tmp_path: Path) -> None:
    """All 6 recommendation types should be generated on demo + unmatched data, and repeated runs are idempotent."""
    with _new_session(tmp_path, "all_six.db") as db:
        seed_demo_data(db)

        # Add one unmatched payment (customer mismatch) so RULE_4 is also exercised
        inv10 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-DEMO-010"))
        cust1 = db.scalar(select(Customer).where(Customer.customer_code == "CUST-DEMO-001"))
        assert inv10 is not None and cust1 is not None
        db.add(
            Payment(
                payment_reference="PAY-DEMO-UNMATCHED",
                invoice_id=inv10.id,
                customer_id=cust1.id,  # mismatch with inv10's customer
                amount_paise=100000,
                currency="INR",
                payment_date=date(2026, 12, 10),
                payment_method="NEFT",
                status="pending",
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()

        run1 = InvestigationEngine(db).run()
        decs1 = DecisionEngine(db).evaluate_all()
        assert run1.created > 0
        assert run1.updated == 0

        actions = {d.recommended_action for d in decs1}
        assert {
            "payment_verification",
            "refund_review",
            "payment_reconciliation",
            "collections_review",
            "outstanding_balance_review",
            "credit_note_review",
        }.issubset(actions)

        # Repeated run must not create duplicate investigations or decisions
        run2 = InvestigationEngine(db).run()
        decs2 = DecisionEngine(db).evaluate_all()
        assert run2.created == 0
        assert run2.updated == run1.processed
        assert db.scalar(select(func.count(Investigation.id))) == run1.processed
        assert db.scalar(select(func.count(DecisionRecommendation.id))) == len(decs2)


def test_investigation_and_decision_api_endpoints(tmp_path: Path) -> None:
    """Stage 4 API endpoints should support run, list, pagination, filters, detail, summary, and 404."""
    db_path = tmp_path / "stage4_api.db"
    test_engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=test_engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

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
        # Run Stage 3 scan first
        scan_resp = client.post("/api/v1/intelligence/scan", json={"as_of_date": "2026-12-13"})
        assert scan_resp.status_code == 200

        # Run Stage 4 investigation + decision engine
        run_resp = client.post("/api/v1/investigations/run")
        assert run_resp.status_code == 200
        run_data = run_resp.json()
        assert run_data["investigations_processed"] > 0
        assert run_data["decisions_generated"] > 0

        # List investigations with pagination
        list_resp = client.get("/api/v1/investigations?page=1&page_size=5")
        assert list_resp.status_code == 200
        list_data = list_resp.json()
        assert len(list_data["items"]) <= 5
        assert list_data["total"] == run_data["investigations_processed"]

        # Filter by priority
        high_resp = client.get("/api/v1/investigations?priority=high")
        assert high_resp.status_code == 200
        assert all(i["priority"] == "high" for i in high_resp.json()["items"])

        # Investigation detail
        first_inv_id = list_data["items"][0]["investigation_id"]
        det_resp = client.get(f"/api/v1/investigations/{first_inv_id}")
        assert det_resp.status_code == 200
        assert det_resp.json()["investigation_id"] == first_inv_id

        # Missing investigation -> 404
        assert client.get("/api/v1/investigations/INVST-MISSING").status_code == 404

        # Summary endpoint
        sum_resp = client.get("/api/v1/investigations/summary")
        assert sum_resp.status_code == 200
        sum_data = sum_resp.json()
        assert sum_data["total_investigations"] == run_data["investigations_processed"]
        assert sum_data["pending_decisions"] == run_data["decisions_generated"]

        # Decisions list + filter + detail + 404
        dec_list = client.get(
            "/api/v1/decisions?page=1&page_size=5&decision_status=pending_finance_review"
        )
        assert dec_list.status_code == 200
        dec_items = dec_list.json()["items"]
        assert len(dec_items) > 0
        first_dec_id = dec_items[0]["decision_id"]

        dec_detail = client.get(f"/api/v1/decisions/{first_dec_id}")
        assert dec_detail.status_code == 200
        assert "what_detected" in dec_detail.json()["explanation"]
        assert dec_detail.json()["decision_status"] == "pending_finance_review"

        assert client.get("/api/v1/decisions/DEC-MISSING").status_code == 404

    app.dependency_overrides.clear()
    test_engine.dispose()


def test_distinct_amounts_within_same_investigation_and_unverified_vs_zero_paise(
    tmp_path: Path,
) -> None:
    """Recommendations in the same investigation must attribute their own rule amounts,
    and unverified/unavailable amounts (None) must be distinct from verified 0 paise."""
    from app.models.financial import Dispute
    from app.models.intelligence import DetectionResult, ScanRun
    from app.services.intelligence.types import RULE_CREDIT_NOTE_OPPORTUNITY

    with _new_session(tmp_path, "attr.db") as db:
        cust = Customer(
            customer_code="CUST-ATTR",
            name="Attribution Logistics",
            email="attr@example.in",
            phone="+91-80-2222-0001",
        )
        db.add(cust)
        db.flush()

        # Invoice total: 5,00,000 paise; paid via two 5,00,000 payments (1 duplicate, 5,00,000 overpayment)
        # PLUS a separate Dispute for 1,25,000 paise (credit-note opportunity)
        inv = Invoice(
            invoice_number="INV-ATTR-1",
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

        db.add_all(
            [
                Payment(
                    payment_reference="PAY-ATTR-1",
                    invoice_id=inv.id,
                    customer_id=cust.id,
                    amount_paise=500000,
                    currency="INR",
                    payment_date=date(2026, 11, 5),
                    payment_method="NEFT",
                    status="completed",
                ),
                Payment(
                    payment_reference="PAY-ATTR-2",
                    invoice_id=inv.id,
                    customer_id=cust.id,
                    amount_paise=500000,
                    currency="INR",
                    payment_date=date(2026, 11, 5),
                    payment_method="NEFT",
                    status="duplicate_flagged",
                ),
                Dispute(
                    dispute_reference="DSP-ATTR-1",
                    invoice_id=inv.id,
                    customer_id=cust.id,
                    dispute_type="rate_variance",
                    description="Distinct dispute amount",
                    disputed_amount_paise=125000,
                    status="open",
                ),
            ]
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()
        InvestigationEngine(db).run()
        decs = DecisionEngine(db).evaluate_all()

        by_action = {d.recommended_action: d for d in decs}
        assert by_action["payment_verification"].estimated_amount_paise == 500000
        assert by_action["refund_review"].estimated_amount_paise == 500000
        # Credit-note recommendation must use DSP-ATTR-1's 125000, NOT 500000
        assert by_action["credit_note_review"].estimated_amount_paise == 125000

        # Now test verified 0 paise vs unavailable/unverified amount (None)
        inv2 = Invoice(
            invoice_number="INV-ATTR-ZERO",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=300000,
            paid_amount_paise=0,
            outstanding_amount_paise=300000,
            status="disputed",
        )
        db.add(inv2)
        db.flush()
        db.add(
            Dispute(
                dispute_reference="DSP-ATTR-ZERO",
                invoice_id=inv2.id,
                customer_id=cust.id,
                dispute_type="other",
                description="Verified zero disputed amount",
                disputed_amount_paise=0,
                status="open",
            )
        )
        scan_run = ScanRun(
            scan_reference="SCAN-ATTR-MANUAL",
            rules_executed=[RULE_CREDIT_NOTE_OPPORTUNITY],
            as_of_date=date(2026, 12, 13),
            total_findings=2,
            new_findings_count=2,
            updated_findings_count=0,
            status="completed",
        )
        db.add(scan_run)
        db.flush()

        # 1) Verified 0 paise dispute
        db.add(
            DetectionResult(
                detection_id="DET-CN-DSP-ATTR-ZERO",
                scan_run_id=scan_run.id,
                rule_code=RULE_CREDIT_NOTE_OPPORTUNITY,
                case_reference=None,
                invoice_reference="INV-ATTR-ZERO",
                severity="low",
                title="Zero amount dispute",
                description="Verified 0 paise dispute",
                detected_amount_paise=0,
                currency="INR",
                evidence_references=["DSP-ATTR-ZERO"],
                confidence="low_no_supporting_evidence",
                recommended_action="Recommend review.",
                is_active=True,
            )
        )
        # 2) Unverified/unavailable credit-note finding with NO supporting Dispute in DB
        db.add(
            DetectionResult(
                detection_id="DET-CN-NO-DISPUTE-ROW",
                scan_run_id=scan_run.id,
                rule_code=RULE_CREDIT_NOTE_OPPORTUNITY,
                case_reference=None,
                invoice_reference=None,
                severity="low",
                title="Missing dispute record",
                description="No dispute record in DB",
                detected_amount_paise=0,
                currency="INR",
                evidence_references=[],
                confidence="low_no_supporting_evidence",
                recommended_action="Recommend review.",
                is_active=True,
            )
        )
        db.commit()

        InvestigationEngine(db).run()
        decs2 = DecisionEngine(db).evaluate_all()
        by_det = {tuple(d.supporting_detection_ids): d for d in decs2}

        zero_dec = by_det[("DET-CN-DSP-ATTR-ZERO",)]
        assert zero_dec.estimated_amount_paise == 0

        unverified_dec = by_det[("DET-CN-NO-DISPUTE-ROW",)]
        assert unverified_dec.estimated_amount_paise is None
        assert "unverified/unavailable" in unverified_dec.explanation["missing_information"]

