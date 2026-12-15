from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.executions import get_sandbox_execution_adapter
from app.core.config import Settings
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.integrations.zoho.sandbox_adapter import ZohoSandboxExecutionAdapter
from app.integrations.zoho.sandbox_governance import SandboxWriteGovernanceGuard
from app.main import create_app
from app.models.execution import ExecutionAttempt, ExecutionRecoveryRecord
from app.models.financial import Customer, Invoice, Payment
from app.models.governance import AuditEvent
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.execution.ledger_service import ExecutionLedgerService
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.execution.reconciliation_service import ExecutionReconciliationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _setup_env_8e43(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E43-APP",
            full_name="Finance Approver",
            email="app.8e43@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        ops_admin = User(
            user_id="USR-8E43-ADM",
            full_name="Ops Admin",
            email="adm.8e43@apex.example.in",
            password_hash=hash_password("AdminPass123!"),
            role="OPS_ADMIN",
            is_active=True,
        )
        support = User(
            user_id="USR-8E43-SUP",
            full_name="Support Agent",
            email="sup.8e43@apex.example.in",
            password_hash=hash_password("Support123!"),
            role="SUPPORT_AGENT",
            is_active=True,
        )
        db.add_all([approver, ops_admin, support])

        cust = Customer(
            customer_code="CUST-8E43-1",
            name="Stage 8E43 Logistics",
            email="cust8e43@example.in",
            phone="+91-80-1010-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E43-1",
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
                payment_reference="PAY-8E43-1",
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
        ApprovalService(db).approve_decision(decision_id=decision.decision_id, reviewer=approver)
        CatalystValidationService(db).run_validations(
            actor=approver, decision_ids=[decision.decision_id]
        )
        intent = ExecutionPreparationService(db).prepare_intents(
            actor=approver, decision_ids=[decision.decision_id]
        )[0]
        return engine, factory, intent.intent_id


def _auth_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_mark_uncertain_rbac_validation_and_subsequent_reconciliation(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id = _setup_env_8e43(tmp_path, "mark_unc.db")
    external_calls = 0

    def _transport(_p: dict[str, object]) -> dict[str, object]:
        nonlocal external_calls
        external_calls += 1
        return {"status": "succeeded", "external_reference_id": "SHOULD-NOT-RUN"}

    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e43@apex.example.in"))
            assert actor is not None
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            att = ExecutionLedgerService(db).transition_attempt(
                attempt_id=att.attempt_id, new_status="IN_PROGRESS", actor=actor
            )
            att_id = att.attempt_id

        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_sandbox_execution_adapter] = (
            lambda: ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="60000000123",
                transport=_transport,
                write_guard=SandboxWriteGovernanceGuard(
                    Settings(
                        zoho_sandbox_enabled=True,
                        zoho_sandbox_write_enabled=True,
                        zoho_sandbox_allowed_actions="refund_review",
                        zoho_sandbox_organization_id="60000000123",
                    )
                ),
            )
        )

        with TestClient(app) as client:
            app_h = _auth_headers(client, "app.8e43@apex.example.in", "Approver123!")
            adm_h = _auth_headers(client, "adm.8e43@apex.example.in", "AdminPass123!")
            sup_h = _auth_headers(client, "sup.8e43@apex.example.in", "Support123!")

            # 1. OPS_ADMIN and SUPPORT_AGENT receive 403
            for headers in (adm_h, sup_h):
                resp = client.post(
                    f"/api/v1/executions/{att_id}/mark-uncertain",
                    json={
                        "recovery_notes": "Attempted unauthorized recovery",
                        "evidence_reference": "EV-UNAUTH-1",
                    },
                    headers=headers,
                )
                assert resp.status_code == 403

            # 2. Missing/blank recovery_notes or evidence_reference rejected (422)
            assert (
                client.post(
                    f"/api/v1/executions/{att_id}/mark-uncertain",
                    json={"recovery_notes": "   ", "evidence_reference": "EV-1"},
                    headers=app_h,
                ).status_code
                == 422
            )
            assert (
                client.post(
                    f"/api/v1/executions/{att_id}/mark-uncertain",
                    json={
                        "recovery_notes": "Valid operator notes",
                        "evidence_reference": "  ",
                    },
                    headers=app_h,
                ).status_code
                == 422
            )

            # 3. FINANCE_APPROVER transitions IN_PROGRESS -> UNCERTAIN
            ok_resp = client.post(
                f"/api/v1/executions/{att_id}/mark-uncertain",
                json={
                    "recovery_notes": "Stranded after dual persistence failure; verified logs.",
                    "evidence_reference": "EV-RECOVERY-LOG-42",
                },
                headers=app_h,
            )
            assert ok_resp.status_code == 200
            body = ok_resp.json()
            assert body["status"] == "UNCERTAIN"
            assert body["external_reference_id"] is None
            assert len(body["recovery_records"]) == 1
            assert body["recovery_records"][0]["recovery_status"] == "PENDING_RECONCILIATION"

            # 4. Repeated call on UNCERTAIN is rejected (409)
            rep_resp = client.post(
                f"/api/v1/executions/{att_id}/mark-uncertain",
                json={
                    "recovery_notes": "Repeated recovery should fail",
                    "evidence_reference": "EV-RECOVERY-LOG-42",
                },
                headers=app_h,
            )
            assert rep_resp.status_code == 409
            assert rep_resp.json()["error"]["code"] == "invalid_execution_transition"

            # 5. Subsequent reconciliation works using existing endpoint
            rec_resp = client.post(
                f"/api/v1/executions/{att_id}/reconcile",
                json={
                    "target_status": "RECONCILED_FAILED",
                    "reconciliation_notes": "Confirmed in Zoho sandbox: no refund created.",
                },
                headers=app_h,
            )
            assert rec_resp.status_code == 200
            assert rec_resp.json()["status"] == "RECONCILED_FAILED"
            assert rec_resp.json()["recovery_records"][0]["recovery_status"] == "RESOLVED_FAILED"

            assert external_calls == 0

        with factory() as db:
            evt = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_id == att_id,
                    AuditEvent.event_type == "execution_recovery.marked_uncertain",
                )
            )
            assert evt is not None
            assert evt.actor_email == "app.8e43@apex.example.in"
            assert evt.details_json["evidence_reference"] == "EV-RECOVERY-LOG-42"

        app.dependency_overrides.clear()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "bad_status",
    ["PENDING", "UNCERTAIN", "SUCCEEDED", "FAILED", "RECONCILED_SUCCEEDED", "RECONCILED_FAILED"],
)
def test_mark_uncertain_rejects_all_non_in_progress_statuses(
    tmp_path: Path, bad_status: str
) -> None:
    engine, factory, intent_id = _setup_env_8e43(tmp_path, f"st_{bad_status}.db")
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e43@apex.example.in"))
            assert actor is not None
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            att.status = bad_status
            db.commit()
            att_id = att.attempt_id

        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        with TestClient(app) as client:
            app_h = _auth_headers(client, "app.8e43@apex.example.in", "Approver123!")
            resp = client.post(
                f"/api/v1/executions/{att_id}/mark-uncertain",
                json={
                    "recovery_notes": "Should reject non-IN_PROGRESS",
                    "evidence_reference": "EV-BAD-STATUS",
                },
                headers=app_h,
            )
            assert resp.status_code == 409
            assert resp.json()["error"]["code"] == "invalid_execution_transition"
        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_mark_uncertain_audit_rollback_and_concurrency(tmp_path: Path) -> None:
    engine, factory, intent_id = _setup_env_8e43(tmp_path, "conc_8e43.db")
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e43@apex.example.in"))
            assert actor is not None
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            att = ExecutionLedgerService(db).transition_attempt(
                attempt_id=att.attempt_id, new_status="IN_PROGRESS", actor=actor
            )
            att_id = att.attempt_id

        # 1. AuditEvent failure rolls back all changes
        def _fail_audit(_mapper, _conn, target):
            if target.event_type == "execution_recovery.marked_uncertain":
                raise RuntimeError("Simulated mark-uncertain audit failure")

        event.listen(AuditEvent, "before_insert", _fail_audit)
        try:
            with factory() as db:
                actor = db.scalar(select(User).where(User.email == "app.8e43@apex.example.in"))
                with pytest.raises(RuntimeError, match="Simulated mark-uncertain audit failure"):
                    ExecutionReconciliationService(db).mark_attempt_uncertain(
                        attempt_id=att_id,
                        recovery_notes="Should roll back completely",
                        evidence_reference="EV-RB-1",
                        actor=actor,
                    )
                db.rollback()
                att_row = db.scalar(
                    select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == att_id)
                )
                assert att_row is not None and att_row.status == "IN_PROGRESS"
                assert db.scalar(select(ExecutionRecoveryRecord)) is None
        finally:
            event.remove(AuditEvent, "before_insert", _fail_audit)

        # 2. Concurrent recovery attempts cannot both succeed
        def _worker() -> str:
            with factory() as wdb:
                w_actor = wdb.scalar(
                    select(User).where(User.email == "app.8e43@apex.example.in")
                )
                try:
                    res = ExecutionReconciliationService(wdb).mark_attempt_uncertain(
                        attempt_id=att_id,
                        recovery_notes="Concurrent recovery worker",
                        evidence_reference="EV-CONC-1",
                        actor=w_actor,
                    )
                    return f"OK:{res.status}"
                except Exception as exc:
                    return f"ERR:{getattr(exc, 'code', type(exc).__name__)}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            f2 = pool.submit(_worker)
            results = sorted([f1.result(), f2.result()])

        assert results == ["ERR:invalid_execution_transition", "OK:UNCERTAIN"]
    finally:
        engine.dispose()
