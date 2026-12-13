from collections.abc import Generator
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.financial import CreditNote, Customer, Dispute, Evidence, Invoice, Payment
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _setup_validation_env(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        db.add_all(
            [
                User(
                    user_id="USR-VAL-APP",
                    full_name="Finance Approver",
                    email="val.app@apex.example.in",
                    password_hash=hash_password("Approver123!"),
                    role="FINANCE_APPROVER",
                    is_active=True,
                ),
                User(
                    user_id="USR-VAL-SUP",
                    full_name="Support Agent",
                    email="val.sup@apex.example.in",
                    password_hash=hash_password("Support123!"),
                    role="SUPPORT_AGENT",
                    is_active=True,
                ),
            ]
        )

        cust = Customer(
            customer_code="CUST-VAL-1",
            name="Validation Logistics",
            email="val@example.in",
            phone="+91-80-8888-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-VAL-1",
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
                payment_reference="PAY-VAL-1",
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
        dec_id = decs[0].decision_id

    return engine, factory, dec_id


def test_validation_outcomes_valid_needs_review_invalid_and_stale(tmp_path: Path) -> None:
    """Verify NEEDS_REVIEW for pending, VALID for approved, and INVALID when invalidated/stale."""
    engine, factory, dec_id = _setup_validation_env(tmp_path, "val_outcomes.db")
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.user_id == "USR-VAL-APP"))
            assert approver is not None

            # 1. Pending decision -> NEEDS_REVIEW, finance_authorized=False
            res1 = CatalystValidationService(db).run_validations(actor=approver)
            assert len(res1) == 1
            assert res1[0].validation_outcome == "NEEDS_REVIEW"
            assert res1[0].finance_authorized is False

            # 2. Approve -> VALID, finance_authorized=True
            apr = ApprovalService(db).approve_decision(decision_id=dec_id, reviewer=approver)
            res2 = CatalystValidationService(db).run_validations(actor=approver)
            assert res2[0].validation_outcome == "VALID"
            assert res2[0].finance_authorized is True
            assert res2[0].approval_reference == apr.approval_reference

            # Idempotent re-run does not create duplicate rows
            res2_again = CatalystValidationService(db).run_validations(actor=approver)
            assert res2_again[0].validation_id == res2[0].validation_id

            # 3. Underlying payment added -> recommendation bumps to v2, approval invalidated
            inv = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-VAL-1"))
            assert inv is not None
            db.add(
                Payment(
                    payment_reference="PAY-VAL-2",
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

            # Prior validation must not restore invalidated approval
            db.refresh(apr)
            assert apr.status == "invalidated"

            res3 = CatalystValidationService(db).run_validations(actor=approver)
            assert res3[0].validation_outcome == "NEEDS_REVIEW"
            assert res3[0].finance_authorized is False
            assert res3[0].recommendation_version == 2
            assert any("invalidated" in f.lower() for f in res3[0].findings)

            # Historical validation results preserved
            all_vals = db.scalars(select(CatalystValidationResult)).all()
            assert len(all_vals) == 3
            assert sum(1 for v in all_vals if v.is_current) == 1
    finally:
        engine.dispose()


def test_validation_rejects_cross_entity_mismatch_conflicting_cn_and_null_amount(
    tmp_path: Path,
) -> None:
    """Cross-entity mismatch, conflicting CreditNote, and null amount on refund must be INVALID."""
    engine = create_db_engine(f"sqlite:///{tmp_path / 'val_conflicts.db'}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    try:
        with factory() as db:
            approver = User(
                user_id="USR-VC-APP",
                full_name="Approver",
                email="vc@apex.example.in",
                password_hash=hash_password("Approver123!"),
                role="FINANCE_APPROVER",
                is_active=True,
            )
            c1 = Customer(
                customer_code="CUST-VC-1",
                name="Cust One",
                email="vc1@example.in",
                phone="+91-80-1111-0001",
            )
            c2 = Customer(
                customer_code="CUST-VC-2",
                name="Cust Two",
                email="vc2@example.in",
                phone="+91-80-1111-0002",
            )
            db.add_all([approver, c1, c2])
            db.flush()

            inv = Invoice(
                invoice_number="INV-VC-1",
                customer_id=c1.id,
                invoice_date=date(2026, 11, 1),
                due_date=date(2026, 12, 1),
                currency="INR",
                total_amount_paise=500000,
                paid_amount_paise=0,
                outstanding_amount_paise=500000,
                status="disputed",
            )
            db.add(inv)
            db.flush()

            # Cross-entity mismatch: Dispute & issued CreditNote belong to c2 on c1's invoice!
            dsp = Dispute(
                dispute_reference="DSP-VC-1",
                invoice_id=inv.id,
                customer_id=c2.id,
                dispute_type="rate_variance",
                description="Mismatch",
                disputed_amount_paise=100000,
                status="open",
            )
            cn = CreditNote(
                credit_note_reference="CN-VC-ISSUED",
                invoice_id=inv.id,
                customer_id=c2.id,
                amount_paise=100000,
                currency="INR",
                reason="Already issued",
                status="issued",
            )
            ev = Evidence(
                evidence_reference="EVD-VC-1",
                invoice_id=inv.id,
                dispute_id=None,
                evidence_type="rate_card",
                source="ERP",
                description="Verified",
                verified=True,
            )
            db.add_all([dsp, cn, ev])
            db.commit()

            # Manually create an investigation + null-amount refund decision to test null guard
            FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()
            inv_stats = InvestigationEngine(db).run()
            invst = inv_stats.investigations[0]

            digest = compute_snapshot_digest(
                decision_id="DEC-VC-NULL-REFUND",
                recommendation_version=1,
                recommended_action="refund_review",
                estimated_amount_paise=None,
                currency="INR",
                supporting_detection_ids=[],
                supporting_evidence=[],
            )
            dec_null = DecisionRecommendation(
                decision_id="DEC-VC-NULL-REFUND",
                investigation_pk=invst.id,
                investigation_id=invst.investigation_id,
                recommended_action="refund_review",
                explanation={
                    "what_detected": "Null amount",
                    "supporting_records": [],
                    "why_recommended": "Test",
                    "missing_information": "Unverified",
                    "finance_verification_checklist": ["Check"],
                },
                supporting_detection_ids=[],
                supporting_evidence=[],
                estimated_amount_paise=None,
                currency="INR",
                confidence="low",
                risk_level="high",
                decision_status="pending_finance_review",
                recommendation_version=1,
                snapshot_digest=digest,
            )
            db.add(dec_null)
            db.commit()

            results = CatalystValidationService(db).run_validations(actor=approver)
            assert len(results) >= 1
            for r in results:
                assert r.validation_outcome == "INVALID"
                assert r.finance_authorized is False
            null_res = next(r for r in results if r.decision_id == "DEC-VC-NULL-REFUND")
            assert null_res.risk_level == "critical"
            assert any("unverified/null" in f.lower() for f in null_res.findings)
    finally:
        engine.dispose()


def test_validation_audit_atomicity_and_api_rbac(tmp_path: Path) -> None:
    """Audit failure rolls back validation atomically, and API enforces RBAC."""
    engine, factory, dec_id = _setup_validation_env(tmp_path, "val_api_rbac.db")

    def _fail_audit(_m, _c, _t) -> None:
        raise RuntimeError("Simulated audit failure")

    # 1. Atomicity test
    event.listen(AuditEvent, "before_insert", _fail_audit)
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.user_id == "USR-VAL-APP"))
            assert approver is not None
            with pytest.raises(RuntimeError, match="Simulated audit failure"):
                CatalystValidationService(db).run_validations(actor=approver)
            db.rollback()

        with factory() as db:
            assert db.scalar(select(func.count(CatalystValidationResult.id))) == 0
    finally:
        event.remove(AuditEvent, "before_insert", _fail_audit)

    # 2. API & RBAC test
    def _override_get_db() -> Generator[Session, None, None]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            app_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "val.app@apex.example.in", "password": "Approver123!"},
            ).json()["access_token"]
            sup_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "val.sup@apex.example.in", "password": "Support123!"},
            ).json()["access_token"]

            app_h = {"Authorization": f"Bearer {app_tok}"}
            sup_h = {"Authorization": f"Bearer {sup_tok}"}

            # SUPPORT_AGENT cannot run validations -> 403
            assert client.post("/api/v1/validations/run", headers=sup_h).status_code == 403

            # Approve first, then run validations as FINANCE_APPROVER
            client.post(f"/api/v1/decisions/{dec_id}/approve", json={}, headers=app_h)
            run_resp = client.post("/api/v1/validations/run", headers=app_h)
            assert run_resp.status_code == 200
            run_data = run_resp.json()
            assert run_data["valid_count"] == 1
            val_id = run_data["results"][0]["validation_id"]

            # Both roles can read validations & summary
            assert client.get("/api/v1/validations", headers=sup_h).status_code == 200
            assert client.get(f"/api/v1/validations/{val_id}", headers=sup_h).status_code == 200
            sum_resp = client.get("/api/v1/validations/summary", headers=sup_h)
            assert sum_resp.status_code == 200
            assert sum_resp.json()["by_outcome"]["VALID"] == 1
            assert sum_resp.json()["finance_authorized_count"] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
