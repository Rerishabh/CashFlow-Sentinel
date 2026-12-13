from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.execution import ExecutionIntent
from app.models.financial import Customer, Invoice, Payment
from app.models.governance import AuditEvent
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.execution.preparation_service import (
    ExecutionPreparationService,
    compute_execution_idempotency_key,
)
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _setup_exec_env(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        db.add_all(
            [
                User(
                    user_id="USR-EX-APP",
                    full_name="Finance Approver",
                    email="exec.app@apex.example.in",
                    password_hash=hash_password("Approver123!"),
                    role="FINANCE_APPROVER",
                    is_active=True,
                ),
                User(
                    user_id="USR-EX-SUP",
                    full_name="Support Agent",
                    email="exec.sup@apex.example.in",
                    password_hash=hash_password("Support123!"),
                    role="SUPPORT_AGENT",
                    is_active=True,
                ),
            ]
        )

        cust = Customer(
            customer_code="CUST-EX-1",
            name="Execution Prep Logistics",
            email="exec@example.in",
            phone="+91-80-7777-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-EX-1",
            customer_id=cust.id,
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 2, 15),
            currency="INR",
            total_amount_paise=100_000,
            paid_amount_paise=125_000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv)
        db.flush()

        db.add(
            Payment(
                payment_reference="PAY-EX-1",
                invoice_id=inv.id,
                customer_id=cust.id,
                amount_paise=125_000,
                currency="INR",
                payment_date=date(2026, 2, 10),
                payment_method="neft",
                status="completed",
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 2, 20)).scan()
        InvestigationEngine(db).run()
        DecisionEngine(db).evaluate_all()

        decision = db.scalar(
            select(DecisionRecommendation).where(
                DecisionRecommendation.recommended_action == "refund_review"
            )
        )
        assert decision is not None
        decision_id = decision.decision_id

    return engine, factory, decision_id


def _auth_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_ready_only_when_approved_and_catalyst_valid_and_blocked_reevaluation(
    tmp_path: Path,
) -> None:
    engine, factory, decision_id = _setup_exec_env(tmp_path, "exec_gate.db")
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "exec.app@apex.example.in"))
            assert approver is not None

            # 1. Unapproved + unvalidated -> BLOCKED
            intents = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[decision_id]
            )
            assert len(intents) == 1
            intent = intents[0]
            assert intent.status == "BLOCKED"
            assert any("pending_finance_review" in r for r in intent.blocking_reasons)
            assert any("No current CatalystValidationResult" in r for r in intent.blocking_reasons)
            first_intent_id = intent.intent_id

            # 2. Approve, but still no Catalyst validation -> re-evaluated BLOCKED
            ApprovalService(db).approve_decision(decision_id=decision_id, reviewer=approver)
            intents2 = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[decision_id]
            )
            assert intents2[0].intent_id == first_intent_id
            assert intents2[0].status == "BLOCKED"
            assert intents2[0].preflight_checks["finance_approved"] is True
            assert intents2[0].preflight_checks["catalyst_valid"] is False

            # 3. Run Catalyst validation (VALID) -> previously BLOCKED intent promoted to READY_FOR_EXECUTION
            CatalystValidationService(db).run_validations(
                actor=approver, decision_ids=[decision_id]
            )
            intents3 = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[decision_id]
            )
            assert intents3[0].intent_id == first_intent_id
            assert intents3[0].status == "READY_FOR_EXECUTION"
            assert intents3[0].blocking_reasons == []
            assert all(intents3[0].preflight_checks.values())

            # 4. Audit events recorded for creation, re-evaluation, and promotion
            audit_types = set(
                db.scalars(
                    select(AuditEvent.event_type).where(
                        AuditEvent.entity_id == first_intent_id
                    )
                ).all()
            )
            assert "execution_intent.prepared_blocked" in audit_types
            assert "execution_intent.reevaluated_blocked" in audit_types
            assert "execution_intent.promoted_ready" in audit_types
    finally:
        engine.dispose()


def test_blocking_for_rejected_null_amount_and_stale_invalidation(
    tmp_path: Path,
) -> None:
    engine, factory, decision_id = _setup_exec_env(tmp_path, "exec_stale.db")
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "exec.app@apex.example.in"))
            assert approver is not None

            # Approve and validate -> READY_FOR_EXECUTION
            ApprovalService(db).approve_decision(decision_id=decision_id, reviewer=approver)
            CatalystValidationService(db).run_validations(
                actor=approver, decision_ids=[decision_id]
            )
            ready = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[decision_id]
            )[0]
            assert ready.status == "READY_FOR_EXECUTION"
            old_intent_id = ready.intent_id

            # Mutate decision version & digest -> old intent must transition to STALE_INVALIDATED
            decision = db.scalar(
                select(DecisionRecommendation).where(
                    DecisionRecommendation.decision_id == decision_id
                )
            )
            assert decision is not None
            decision.recommendation_version = 2
            decision.estimated_amount_paise = None
            decision.snapshot_digest = compute_snapshot_digest(
                decision_id=decision.decision_id,
                recommendation_version=2,
                recommended_action=decision.recommended_action,
                estimated_amount_paise=None,
                currency=decision.currency,
                supporting_detection_ids=list(decision.supporting_detection_ids),
                supporting_evidence=list(decision.supporting_evidence),
            )
            db.commit()

            next_intents = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[decision_id]
            )
            assert len(next_intents) == 1
            new_intent = next_intents[0]
            assert new_intent.intent_id != old_intent_id
            assert new_intent.status == "BLOCKED"
            assert any("missing/unverified (null)" in r for r in new_intent.blocking_reasons)

            # Historical STALE_INVALIDATED row is retained
            old_row = db.scalar(
                select(ExecutionIntent).where(ExecutionIntent.intent_id == old_intent_id)
            )
            assert old_row is not None
            assert old_row.status == "STALE_INVALIDATED"
            assert old_row.invalidated_at is not None

            # Verify idempotency key distinguishes None vs 0 paise
            key_none = compute_execution_idempotency_key(
                decision_id=decision_id,
                recommendation_version=2,
                snapshot_digest=decision.snapshot_digest,
                action_type=decision.recommended_action,
                amount_paise=None,
                currency="INR",
            )
            key_zero = compute_execution_idempotency_key(
                decision_id=decision_id,
                recommendation_version=2,
                snapshot_digest=decision.snapshot_digest,
                action_type=decision.recommended_action,
                amount_paise=0,
                currency="INR",
            )
            assert key_none != key_zero
    finally:
        engine.dispose()


def test_partial_unique_index_concurrency_and_rbac_api(tmp_path: Path) -> None:
    engine, factory, decision_id = _setup_exec_env(tmp_path, "exec_conc.db")
    try:
        # 1. Partial unique index blocks duplicate active (BLOCKED/READY_FOR_EXECUTION)
        #    while allowing STALE_INVALIDATED / CANCELLED historical rows.
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "exec.app@apex.example.in"))
            assert approver is not None
            ApprovalService(db).approve_decision(decision_id=decision_id, reviewer=approver)
            CatalystValidationService(db).run_validations(
                actor=approver, decision_ids=[decision_id]
            )

        def _worker() -> str:
            with factory() as wdb:
                app_user = wdb.scalar(
                    select(User).where(User.email == "exec.app@apex.example.in")
                )
                res = ExecutionPreparationService(wdb).prepare_intents(
                    actor=app_user, decision_ids=[decision_id]
                )
                return res[0].intent_id

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            f2 = pool.submit(_worker)
            id1 = f1.result()
            id2 = f2.result()

        assert id1 == id2
        with factory() as db:
            count = db.scalar(
                select(func.count(ExecutionIntent.id)).where(
                    ExecutionIntent.decision_id == decision_id
                )
            )
            assert count == 1

            existing = db.scalar(
                select(ExecutionIntent).where(ExecutionIntent.intent_id == id1)
            )
            assert existing is not None

            # Direct duplicate active insert violates partial unique index
            dup = ExecutionIntent(
                intent_id="INT-DUP-TEST",
                decision_pk=existing.decision_pk,
                investigation_pk=existing.investigation_pk,
                decision_id=existing.decision_id,
                investigation_id=existing.investigation_id,
                recommendation_version=existing.recommendation_version,
                snapshot_digest=existing.snapshot_digest,
                action_type=existing.action_type,
                amount_paise=existing.amount_paise,
                currency=existing.currency,
                idempotency_key=existing.idempotency_key,
                status="BLOCKED",
            )
            db.add(dup)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # Historical CANCELLED row with same (decision_id, idempotency_key) IS allowed
            cancelled = ExecutionIntent(
                intent_id="INT-CANCELLED-HIST",
                decision_pk=existing.decision_pk,
                investigation_pk=existing.investigation_pk,
                decision_id=existing.decision_id,
                investigation_id=existing.investigation_id,
                recommendation_version=existing.recommendation_version,
                snapshot_digest=existing.snapshot_digest,
                action_type=existing.action_type,
                amount_paise=existing.amount_paise,
                currency=existing.currency,
                idempotency_key=existing.idempotency_key,
                status="CANCELLED",
            )
            db.add(cancelled)
            db.commit()

        # 2. RBAC & API endpoints
        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        with TestClient(app) as client:
            sup_h = _auth_headers(client, "exec.sup@apex.example.in", "Support123!")
            app_h = _auth_headers(client, "exec.app@apex.example.in", "Approver123!")

            assert (
                client.post(
                    "/api/v1/execution-intents/prepare",
                    json={"decision_ids": [decision_id]},
                    headers=sup_h,
                ).status_code
                == 403
            )
            prep_resp = client.post(
                "/api/v1/execution-intents/prepare",
                json={"decision_ids": [decision_id]},
                headers=app_h,
            )
            assert prep_resp.status_code == 200
            assert prep_resp.json()["ready_count"] == 1

            list_resp = client.get(
                "/api/v1/execution-intents",
                params={"status": "READY_FOR_EXECUTION", "decision_id": decision_id},
                headers=sup_h,
            )
            assert list_resp.status_code == 200
            assert list_resp.json()["total"] == 1

            detail_resp = client.get(
                f"/api/v1/execution-intents/{id1}",
                headers=sup_h,
            )
            assert detail_resp.status_code == 200
            assert detail_resp.json()["intent_id"] == id1

            assert (
                client.get(
                    "/api/v1/execution-intents/INT-MISSING",
                    headers=sup_h,
                ).status_code
                == 404
            )
        app.dependency_overrides.clear()
    finally:
        engine.dispose()
