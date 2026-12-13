from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import AppError
from app.core.rbac import (
    PERM_APPROVE_DECISIONS,
    PERM_REJECT_DECISIONS,
    has_permission,
)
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


def _setup_db(tmp_path: Path, name: str) -> tuple[Session, dict[str, User], str]:
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = factory()

    approver = User(
        user_id="USR-APP-1",
        full_name="Finance Approver",
        email="approver@apex.example.in",
        password_hash=hash_password("Approver123!"),
        role="FINANCE_APPROVER",
        is_active=True,
    )
    admin = User(
        user_id="USR-ADM-1",
        full_name="Ops Admin",
        email="admin@apex.example.in",
        password_hash=hash_password("Admin123!"),
        role="OPS_ADMIN",
        is_active=True,
    )
    support = User(
        user_id="USR-SUP-1",
        full_name="Support Agent",
        email="support@apex.example.in",
        password_hash=hash_password("Support123!"),
        role="SUPPORT_AGENT",
        is_active=True,
    )
    db.add_all([approver, admin, support])

    cust = Customer(
        customer_code="CUST-5B1",
        name="Governance Freight",
        email="gov@example.in",
        phone="+91-80-5555-0001",
    )
    db.add(cust)
    db.flush()

    inv = Invoice(
        invoice_number="INV-5B1-1",
        customer_id=cust.id,
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        currency="INR",
        total_amount_paise=500000,
        paid_amount_paise=750000,
        outstanding_amount_paise=0,
        status="overpaid",
    )
    db.add(inv)
    db.flush()

    db.add(
        Payment(
            payment_reference="PAY-5B1-1",
            invoice_id=inv.id,
            customer_id=cust.id,
            amount_paise=750000,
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
    assert len(decs) == 1

    return (
        db,
        {"approver": approver, "admin": admin, "support": support},
        decs[0].decision_id,
    )


def test_canonical_snapshot_digest_determinism_and_null_vs_zero() -> None:
    d1 = compute_snapshot_digest(
        decision_id="DEC-1",
        recommendation_version=1,
        recommended_action="refund_review",
        estimated_amount_paise=0,
        currency="INR",
        supporting_detection_ids=["DET-B", "DET-A"],
        supporting_evidence=["EVD-2", "EVD-1"],
    )
    d2 = compute_snapshot_digest(
        decision_id="DEC-1",
        recommendation_version=1,
        recommended_action="refund_review",
        estimated_amount_paise=0,
        currency="INR",
        supporting_detection_ids=["DET-A", "DET-B"],
        supporting_evidence=["EVD-1", "EVD-2"],
    )
    d_null = compute_snapshot_digest(
        decision_id="DEC-1",
        recommendation_version=1,
        recommended_action="refund_review",
        estimated_amount_paise=None,
        currency="INR",
        supporting_detection_ids=["DET-A", "DET-B"],
        supporting_evidence=["EVD-1", "EVD-2"],
    )
    assert len(d1) == 64
    assert d1 == d2
    assert d1 != d_null


def test_rbac_permissions_for_approval_and_rejection() -> None:
    assert has_permission("FINANCE_APPROVER", PERM_APPROVE_DECISIONS) is True
    assert has_permission("FINANCE_APPROVER", PERM_REJECT_DECISIONS) is True
    assert has_permission("OPS_ADMIN", PERM_APPROVE_DECISIONS) is False
    assert has_permission("OPS_ADMIN", PERM_REJECT_DECISIONS) is False
    assert has_permission("SUPPORT_AGENT", PERM_APPROVE_DECISIONS) is False
    assert has_permission("SUPPORT_AGENT", PERM_REJECT_DECISIONS) is False


def test_approval_duplicate_prevention_and_rbac_enforcement(tmp_path: Path) -> None:
    db, users, dec_id = _setup_db(tmp_path, "approve_5b1.db")
    try:
        svc = ApprovalService(db)

        # OPS_ADMIN and SUPPORT_AGENT cannot approve -> 403 + AuditEvent recorded
        for actor in (users["admin"], users["support"]):
            with pytest.raises(AppError) as exc_info:
                svc.approve_decision(decision_id=dec_id, reviewer=actor)
            assert exc_info.value.status_code == 403

        # FINANCE_APPROVER approves
        approval = svc.approve_decision(
            decision_id=dec_id, reviewer=users["approver"], reason="Verified bank UTR."
        )
        assert approval.outcome == "approved"
        assert approval.status == "active"
        assert approval.approved_amount_paise == 250000
        assert approval.recommendation_version == 1

        # Duplicate active approval blocked -> 409
        with pytest.raises(AppError) as dup_exc:
            svc.approve_decision(decision_id=dec_id, reviewer=users["approver"])
        assert dup_exc.value.status_code == 409
        assert dup_exc.value.code == "duplicate_approval_blocked"

        # Validity check passes
        valid, reasons = svc.verify_approval_validity(approval.approval_reference)
        assert valid is True
        assert reasons == []
    finally:
        db.close()


def test_rejection_requires_reason_and_persists(tmp_path: Path) -> None:
    db, users, dec_id = _setup_db(tmp_path, "reject_5b1.db")
    try:
        svc = ApprovalService(db)

        with pytest.raises(AppError) as empty_exc:
            svc.reject_decision(decision_id=dec_id, reviewer=users["approver"], reason="   ")
        assert empty_exc.value.status_code == 422
        assert empty_exc.value.code == "rejection_reason_required"

        rej = svc.reject_decision(
            decision_id=dec_id,
            reviewer=users["approver"],
            reason="Customer offset against next invoice.",
        )
        assert rej.outcome == "rejected"
        assert rej.reason == "Customer offset against next invoice."
        dec = db.scalar(
            select(DecisionRecommendation).where(DecisionRecommendation.decision_id == dec_id)
        )
        assert dec is not None
        assert dec.decision_status == "rejected"
    finally:
        db.close()


def test_recommendation_version_bump_invalidates_prior_approval_and_validity_check(
    tmp_path: Path,
) -> None:
    db, users, dec_id = _setup_db(tmp_path, "invalidate_5b1.db")
    try:
        svc = ApprovalService(db)
        approval = svc.approve_decision(decision_id=dec_id, reviewer=users["approver"])
        apr_ref = approval.approval_reference

        # Re-running with NO changes preserves v1 & approved status
        DecisionEngine(db).evaluate_all()
        db.refresh(approval)
        assert approval.status == "active"

        # Now add a second payment so overpayment amount changes (250000 -> 350000)
        inv = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-5B1-1"))
        assert inv is not None
        db.add(
            Payment(
                payment_reference="PAY-5B1-2",
                invoice_id=inv.id,
                customer_id=inv.customer_id,
                amount_paise=100000,
                currency="INR",
                payment_date=date(2026, 11, 6),
                payment_method="UPI",
                status="completed",
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()
        InvestigationEngine(db).run()
        DecisionEngine(db).evaluate_all()

        db.refresh(approval)
        dec = db.scalar(
            select(DecisionRecommendation).where(DecisionRecommendation.decision_id == dec_id)
        )
        assert dec is not None
        assert dec.recommendation_version == 2
        assert dec.estimated_amount_paise == 350000
        assert dec.decision_status == "pending_finance_review"
        assert approval.status == "invalidated"

        # Validity check must reject the invalidated approval
        valid, reasons = svc.verify_approval_validity(apr_ref)
        assert valid is False
        assert len(reasons) >= 2

        # Re-approve v2, then tamper with reviewer role -> verify_approval_validity catches it
        approval_v2 = svc.approve_decision(decision_id=dec_id, reviewer=users["approver"])
        users["approver"].role = "SUPPORT_AGENT"
        db.commit()
        valid2, reasons2 = svc.verify_approval_validity(approval_v2.approval_reference)
        assert valid2 is False
        assert any("Reviewer role" in r for r in reasons2)
    finally:
        db.close()


def test_audit_event_immutability_orm_and_sqlite_triggers(tmp_path: Path) -> None:
    db, users, dec_id = _setup_db(tmp_path, "audit_immut.db")
    try:
        svc = ApprovalService(db)
        svc.approve_decision(decision_id=dec_id, reviewer=users["approver"])

        audit_row = db.scalar(select(AuditEvent).limit(1))
        assert audit_row is not None

        # 1. ORM UPDATE blocked
        audit_row.summary = "Tampered summary"
        with pytest.raises(ValueError, match="immutable"):
            db.flush()
        db.rollback()

        # 2. ORM DELETE blocked
        audit_row = db.scalar(select(AuditEvent).limit(1))
        assert audit_row is not None
        db.delete(audit_row)
        with pytest.raises(ValueError, match="immutable"):
            db.flush()
        db.rollback()

        # 3. Raw SQL UPDATE blocked by SQLite trigger
        with pytest.raises((IntegrityError, OperationalError), match="immutable"):
            db.execute(
                text("UPDATE audit_events SET summary = 'raw sql tamper' WHERE id = :id"),
                {"id": audit_row.id},
            )
        db.rollback()

        # 4. Raw SQL DELETE blocked by SQLite trigger
        with pytest.raises((IntegrityError, OperationalError), match="immutable"):
            db.execute(
                text("DELETE FROM audit_events WHERE id = :id"),
                {"id": audit_row.id},
            )
        db.rollback()
    finally:
        db.close()
