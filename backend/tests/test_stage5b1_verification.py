from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import threading

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine
from app.models.financial import Customer, Invoice, Payment
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _seed_two_approvers_and_decision(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        a1 = User(
            user_id="USR-APP-C1",
            full_name="Approver One",
            email="app1@apex.example.in",
            password_hash=hash_password("ApproverPass1!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        a2 = User(
            user_id="USR-APP-C2",
            full_name="Approver Two",
            email="app2@apex.example.in",
            password_hash=hash_password("ApproverPass2!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        cust = Customer(
            customer_code="CUST-5B11",
            name="Concurrent Freight",
            email="conc@example.in",
            phone="+91-80-6666-0001",
        )
        db.add_all([a1, a2, cust])
        db.flush()

        inv = Invoice(
            invoice_number="INV-5B11-1",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=400000,
            paid_amount_paise=600000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv)
        db.flush()

        db.add(
            Payment(
                payment_reference="PAY-5B11-1",
                invoice_id=inv.id,
                customer_id=cust.id,
                amount_paise=600000,
                currency="INR",
                payment_date=date(2026, 11, 5),
                payment_method="NEFT",
                status="completed",
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()
        InvestigationEngine(db).run()
        decs = DecisionEngine(db).evaluate_all()
        dec_id = decs[0].decision_id

    return engine, factory, dec_id


def test_concurrent_duplicate_approvals_blocked(tmp_path: Path) -> None:
    """Two simultaneous Finance Approver requests must produce only 1 active approval."""
    engine, factory, dec_id = _seed_two_approvers_and_decision(tmp_path, "conc_approve.db")
    try:
        barrier = threading.Barrier(2)

        def _approve_as(user_id_str: str) -> tuple[str, int]:
            with factory() as db:
                user = db.scalar(select(User).where(User.user_id == user_id_str))
                assert user is not None
                barrier.wait(timeout=5)
                try:
                    ApprovalService(db).approve_decision(
                        decision_id=dec_id, reviewer=user, reason="Concurrent check"
                    )
                    return ("approved", 200)
                except AppError as exc:
                    return (exc.code, exc.status_code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_approve_as, "USR-APP-C1")
            f2 = pool.submit(_approve_as, "USR-APP-C2")
            outcomes = sorted([f1.result(), f2.result()], key=lambda x: x[1])

        assert outcomes == [("approved", 200), ("duplicate_approval_blocked", 409)]

        with factory() as db:
            active_count = db.scalar(
                select(func.count(FinanceApproval.id)).where(
                    FinanceApproval.decision_id == dec_id,
                    FinanceApproval.status == "active",
                )
            )
            assert active_count == 1

            # Verify partial unique index at raw SQL level as well
            existing = db.scalar(select(FinanceApproval).limit(1))
            assert existing is not None
            with pytest.raises(IntegrityError):
                db.execute(
                    text(
                        "INSERT INTO finance_approvals "
                        "(approval_reference, decision_pk, investigation_pk, decision_id, "
                        "investigation_id, reviewer_user_id, reviewer_role, outcome, "
                        "approved_amount_paise, currency, recommendation_version, "
                        "snapshot_digest, status, created_at) "
                        "VALUES ('APR-RAW-DUP', :dpk, :ipk, :did, :iid, :uid, "
                        "'FINANCE_APPROVER', 'approved', 200000, 'INR', 1, 'abc', 'active', "
                        "CURRENT_TIMESTAMP)"
                    ),
                    {
                        "dpk": existing.decision_pk,
                        "ipk": existing.investigation_pk,
                        "did": existing.decision_id,
                        "iid": existing.investigation_id,
                        "uid": existing.reviewer_user_id,
                    },
                )
                db.flush()
            db.rollback()
    finally:
        engine.dispose()


def test_existing_database_compatibility_backfill_and_triggers(tmp_path: Path) -> None:
    """init_db must safely migrate pre-5B.1 SQLite DBs, backfill digests, and install triggers."""
    db_path = tmp_path / "legacy_stage4.db"
    engine = create_db_engine(f"sqlite:///{db_path}")

    # Simulate a Stage 4 database WITHOUT recommendation_version, snapshot_digest, or audit triggers
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE investigations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    investigation_id VARCHAR(128) NOT NULL UNIQUE,
                    case_reference VARCHAR(64),
                    customer_id INTEGER,
                    customer_reference VARCHAR(64),
                    invoice_references JSON NOT NULL,
                    detection_references JSON NOT NULL,
                    payment_references JSON NOT NULL,
                    dispute_references JSON NOT NULL,
                    evidence_references JSON NOT NULL,
                    investigation_status VARCHAR(32) NOT NULL,
                    priority VARCHAR(32) NOT NULL,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE decision_recommendations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    decision_id VARCHAR(160) NOT NULL UNIQUE,
                    investigation_pk INTEGER NOT NULL,
                    investigation_id VARCHAR(128) NOT NULL,
                    recommended_action VARCHAR(64) NOT NULL,
                    explanation JSON NOT NULL,
                    supporting_detection_ids JSON NOT NULL,
                    supporting_evidence JSON NOT NULL,
                    estimated_amount_paise INTEGER,
                    currency VARCHAR(3) NOT NULL,
                    confidence VARCHAR(64) NOT NULL,
                    risk_level VARCHAR(32) NOT NULL,
                    decision_status VARCHAR(32) NOT NULL,
                    created_at DATETIME NOT NULL,
                    updated_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO investigations (
                    investigation_id, invoice_references, detection_references,
                    payment_references, dispute_references, evidence_references,
                    investigation_status, priority, created_at, updated_at
                ) VALUES (
                    'INVST-LEGACY-1', '["INV-LEG-1"]', '["DET-LEG-1"]',
                    '["PAY-LEG-1"]', '[]', '["EVD-LEG-1"]',
                    'open', 'high', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO decision_recommendations (
                    decision_id, investigation_pk, investigation_id, recommended_action,
                    explanation, supporting_detection_ids, supporting_evidence,
                    estimated_amount_paise, currency, confidence, risk_level,
                    decision_status, created_at, updated_at
                ) VALUES (
                    'DEC-LEGACY-1', 1, 'INVST-LEGACY-1', 'refund_review',
                    '{"what_detected":"Legacy"}', '["DET-LEG-1"]', '["EVD-LEG-1"]',
                    125000, 'INR', 'high', 'high',
                    'pending_finance_review', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                """
            )
        )

    try:
        # Run init_db twice to verify idempotency
        init_db(target_engine=engine)
        init_db(target_engine=engine)

        factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        with factory() as db:
            dec = db.scalar(
                select(DecisionRecommendation).where(
                    DecisionRecommendation.decision_id == "DEC-LEGACY-1"
                )
            )
            assert dec is not None
            assert dec.recommendation_version == 1
            assert dec.estimated_amount_paise == 125000

            expected = compute_snapshot_digest(
                decision_id="DEC-LEGACY-1",
                recommendation_version=1,
                recommended_action="refund_review",
                estimated_amount_paise=125000,
                currency="INR",
                supporting_detection_ids=["DET-LEG-1"],
                supporting_evidence=["EVD-LEG-1"],
            )
            assert dec.snapshot_digest == expected

            # Insert an AuditEvent and verify SQLite triggers block raw UPDATE & DELETE
            db.add(
                AuditEvent(
                    event_id="AUD-LEG-TEST",
                    actor_user_id=None,
                    actor_role="SYSTEM",
                    actor_email=None,
                    event_type="system.migration_check",
                    entity_type="decision_recommendation",
                    entity_id="DEC-LEGACY-1",
                    outcome="recorded",
                    details_json={},
                    summary="Legacy DB trigger verification",
                )
            )
            db.commit()

            with pytest.raises((IntegrityError, OperationalError), match="immutable"):
                db.execute(
                    text("UPDATE audit_events SET summary = 'tamper' WHERE event_id = 'AUD-LEG-TEST'")
                )
            db.rollback()

            with pytest.raises((IntegrityError, OperationalError), match="immutable"):
                db.execute(
                    text("DELETE FROM audit_events WHERE event_id = 'AUD-LEG-TEST'")
                )
            db.rollback()
    finally:
        engine.dispose()


def test_audit_failure_rolls_back_approval_atomically(tmp_path: Path) -> None:
    """If AuditEvent persistence fails, neither FinanceApproval nor Decision status may commit."""
    engine, factory, dec_id = _seed_two_approvers_and_decision(tmp_path, "atomic_rollback.db")

    def _fail_audit_insert(_mapper, _connection, _target) -> None:
        raise RuntimeError("Simulated audit persistence failure")

    event.listen(AuditEvent, "before_insert", _fail_audit_insert)
    try:
        with factory() as db:
            user = db.scalar(select(User).where(User.user_id == "USR-APP-C1"))
            assert user is not None
            with pytest.raises(RuntimeError, match="Simulated audit persistence failure"):
                ApprovalService(db).approve_decision(decision_id=dec_id, reviewer=user)
            db.rollback()

        with factory() as db:
            assert db.scalar(select(func.count(FinanceApproval.id))) == 0
            assert db.scalar(select(func.count(AuditEvent.id))) == 0
            dec = db.scalar(
                select(DecisionRecommendation).where(DecisionRecommendation.decision_id == dec_id)
            )
            assert dec is not None
            assert dec.decision_status == "pending_finance_review"
    finally:
        event.remove(AuditEvent, "before_insert", _fail_audit_insert)
        engine.dispose()
