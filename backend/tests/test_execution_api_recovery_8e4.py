from collections.abc import Generator
from datetime import date
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.executions import get_sandbox_execution_adapter
from app.core.config import Settings
from app.core.exceptions import AppError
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
from app.services.execution.dispatch_service import (
    SandboxDispatchService,
    SplitBrainRecoveryRecord,
)
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _guard() -> SandboxWriteGovernanceGuard:
    return SandboxWriteGovernanceGuard(
        Settings(
            zoho_sandbox_enabled=True,
            zoho_sandbox_write_enabled=True,
            zoho_sandbox_allowed_actions="refund_review",
            zoho_sandbox_organization_id="60000000123",
        )
    )


def _setup_ready_intent_8e4(tmp_path: Path, name: str):
    db_url = f"sqlite:///{tmp_path / name}"
    engine = create_db_engine(db_url)
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E4-APP",
            full_name="Finance Approver",
            email="app.8e4@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        support = User(
            user_id="USR-8E4-SUP",
            full_name="Support Agent",
            email="sup.8e4@apex.example.in",
            password_hash=hash_password("Support123!"),
            role="SUPPORT_AGENT",
            is_active=True,
        )
        db.add_all([approver, support])

        cust = Customer(
            customer_code="CUST-8E4-1",
            name="Stage 8E4 Logistics",
            email="cust8e4@example.in",
            phone="+91-80-2222-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E4-1",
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
                payment_reference="PAY-8E4-1",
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
        assert intent.status == "READY_FOR_EXECUTION"
        return db_url, engine, factory, intent.intent_id, intent.recommendation_version, intent.snapshot_digest


def _auth_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_durable_recovery_survives_restart_and_db_outage_writes_fallback(
    tmp_path: Path,
) -> None:
    db_url, engine, factory, intent_id, ver, digest = _setup_ready_intent_8e4(
        tmp_path, "durable_rec.db"
    )
    fallback_file = tmp_path / "recovery_fallback.jsonl"

    def _ok_transport(_payload: dict[str, object]) -> dict[str, object]:
        return {
            "status": "succeeded",
            "external_reference_id": "ZOHO-SBX-DURABLE-55",
            "message": "External sandbox refund succeeded.",
        }

    adapter = ZohoSandboxExecutionAdapter(
        sandbox_enabled=True,
        organization_id="60000000123",
        transport=_ok_transport,
        write_guard=_guard(),
    )

    def _fail_succeeded_audit(_mapper, _conn, target):
        if target.event_type == "execution_attempt.transition_succeeded":
            raise RuntimeError("Primary commit failure after external success")

    event.listen(AuditEvent, "before_insert", _fail_succeeded_audit)
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e4@apex.example.in"))
            assert actor is not None
            recovery_store: dict[str, SplitBrainRecoveryRecord] = {}
            with pytest.raises(AppError) as exc:
                SandboxDispatchService(
                    db,
                    adapter,
                    recovery_store=recovery_store,
                    fallback_path=fallback_file,
                ).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc.value.code == "post_execution_persistence_failed"
    finally:
        event.remove(AuditEvent, "before_insert", _fail_succeeded_audit)
        engine.dispose()

    # Simulate process restart: brand new engine/session + empty in-memory store
    restarted_engine = create_db_engine(db_url)
    restarted_factory = sessionmaker(autocommit=False, autoflush=False, bind=restarted_engine)
    try:
        with restarted_factory() as db2:
            rec = db2.scalar(select(ExecutionRecoveryRecord))
            assert rec is not None
            assert rec.external_reference_id == "ZOHO-SBX-DURABLE-55"
            assert rec.recovery_status == "PENDING_RECONCILIATION"

            actor2 = db2.scalar(select(User).where(User.email == "app.8e4@apex.example.in"))
            with pytest.raises(AppError) as exc_dup:
                SandboxDispatchService(
                    db2,
                    adapter,
                    recovery_store={},
                    fallback_path=fallback_file,
                ).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor2,
                )
            assert exc_dup.value.code == "unresolved_execution_attempt"
    finally:
        restarted_engine.dispose()

    # Now test DB outage where ExecutionRecoveryRecord insert ALSO fails -> fallback file written
    db_url2, engine2, factory2, intent_id2, ver2, digest2 = _setup_ready_intent_8e4(
        tmp_path, "db_outage.db"
    )

    def _fail_both(_mapper, _conn, target):
        if isinstance(target, AuditEvent) and target.event_type == "execution_attempt.transition_succeeded":
            raise RuntimeError("Primary commit failure")
        if isinstance(target, ExecutionRecoveryRecord):
            raise RuntimeError("Simulated DB outage during recovery write")

    event.listen(AuditEvent, "before_insert", _fail_both)
    event.listen(ExecutionRecoveryRecord, "before_insert", _fail_both)
    try:
        with factory2() as db3:
            actor3 = db3.scalar(select(User).where(User.email == "app.8e4@apex.example.in"))
            with pytest.raises(AppError) as exc_outage:
                SandboxDispatchService(
                    db3,
                    adapter,
                    recovery_store={},
                    fallback_path=fallback_file,
                ).dispatch(
                    intent_id=intent_id2,
                    expected_version=ver2,
                    expected_snapshot_digest=digest2,
                    actor=actor3,
                )
            assert exc_outage.value.code == "post_execution_db_recovery_failed"
            assert fallback_file.exists()
            lines = fallback_file.read_text(encoding="utf-8").strip().splitlines()
            parsed = json.loads(lines[-1])
            assert parsed["external_reference_id"] == "ZOHO-SBX-DURABLE-55"
            assert parsed["intent_id"] == intent_id2
    finally:
        event.remove(AuditEvent, "before_insert", _fail_both)
        event.remove(ExecutionRecoveryRecord, "before_insert", _fail_both)
        engine2.dispose()


def test_executions_api_rbac_and_uncertain_reconciliation_workflows(
    tmp_path: Path,
) -> None:
    _, engine, factory, intent_id, ver, digest = _setup_ready_intent_8e4(
        tmp_path, "api_exec.db"
    )
    try:
        mode = {"step": "timeout"}

        def _transport(_payload: dict[str, object]) -> dict[str, object]:
            if mode["step"] == "timeout":
                return {"http_status": 504, "status": "uncertain"}
            return {
                "status": "succeeded",
                "external_reference_id": "ZOHO-SBX-RETRY-OK-88",
                "message": "Succeeded after reconciliation.",
            }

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
                write_guard=_guard(),
            )
        )

        with TestClient(app) as client:
            sup_h = _auth_headers(client, "sup.8e4@apex.example.in", "Support123!")
            app_h = _auth_headers(client, "app.8e4@apex.example.in", "Approver123!")

            # 1. SUPPORT_AGENT denied on dispatch (403)
            assert (
                client.post(
                    "/api/v1/executions/dispatch",
                    json={
                        "intent_id": intent_id,
                        "recommendation_version": ver,
                        "snapshot_digest": digest,
                    },
                    headers=sup_h,
                ).status_code
                == 403
            )

            # 2. FINANCE_APPROVER dispatches -> HTTP 504 produces UNCERTAIN + ExecutionRecoveryRecord
            disp1 = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert disp1.status_code == 200
            att1_id = disp1.json()["attempt_id"]
            assert disp1.json()["status"] == "UNCERTAIN"
            assert len(disp1.json()["recovery_records"]) == 1

            # 3. SUPPORT_AGENT can list & get detail, but denied on reconcile (403)
            list_resp = client.get(
                "/api/v1/executions",
                params={"status": "UNCERTAIN", "intent_id": intent_id},
                headers=sup_h,
            )
            assert list_resp.status_code == 200
            assert list_resp.json()["total"] == 1

            det_resp = client.get(f"/api/v1/executions/{att1_id}", headers=sup_h)
            assert det_resp.status_code == 200
            assert det_resp.json()["attempt_id"] == att1_id
            assert (
                client.get("/api/v1/executions/ATT-MISSING", headers=sup_h).status_code == 404
            )

            assert (
                client.post(
                    f"/api/v1/executions/{att1_id}/reconcile",
                    json={
                        "target_status": "RECONCILED_FAILED",
                        "reconciliation_notes": "Support cannot reconcile",
                    },
                    headers=sup_h,
                ).status_code
                == 403
            )

            # 4. FINANCE_APPROVER reconciles UNCERTAIN -> RECONCILED_FAILED
            rec1 = client.post(
                f"/api/v1/executions/{att1_id}/reconcile",
                json={
                    "target_status": "RECONCILED_FAILED",
                    "reconciliation_notes": "Confirmed no refund in Zoho sandbox.",
                },
                headers=app_h,
            )
            assert rec1.status_code == 200
            assert rec1.json()["status"] == "RECONCILED_FAILED"
            assert rec1.json()["recovery_records"][0]["recovery_status"] == "RESOLVED_FAILED"

            # 5. Now fresh dispatch succeeds with a new attempt row (SUCCEEDED)
            mode["step"] = "ok"
            disp2 = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert disp2.status_code == 200
            assert disp2.json()["attempt_id"] != att1_id
            assert disp2.json()["status"] == "SUCCEEDED"
            assert disp2.json()["external_reference_id"] == "ZOHO-SBX-RETRY-OK-88"

            # 6. Subsequent dispatch is permanently blocked (409 execution_already_succeeded)
            disp3 = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert disp3.status_code == 409
            assert disp3.json()["error"]["code"] == "execution_already_succeeded"

        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_reconcile_uncertain_to_succeeded_permanently_blocks_dispatch(
    tmp_path: Path,
) -> None:
    _, engine, factory, intent_id, ver, digest = _setup_ready_intent_8e4(
        tmp_path, "api_rec_ok.db"
    )
    try:
        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_sandbox_execution_adapter] = (
            lambda: ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="60000000123",
                transport=lambda _p: {"http_status": 503, "status": "uncertain"},
                write_guard=_guard(),
            )
        )

        with TestClient(app) as client:
            app_h = _auth_headers(client, "app.8e4@apex.example.in", "Approver123!")
            disp = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert disp.status_code == 200
            att_id = disp.json()["attempt_id"]
            assert disp.json()["status"] == "UNCERTAIN"

            rec = client.post(
                f"/api/v1/executions/{att_id}/reconcile",
                json={
                    "target_status": "RECONCILED_SUCCEEDED",
                    "reconciliation_notes": "Confirmed refund exists in Zoho sandbox.",
                    "external_reference_id": "ZOHO-SBX-CONFIRMED-99",
                },
                headers=app_h,
            )
            assert rec.status_code == 200
            assert rec.json()["status"] == "RECONCILED_SUCCEEDED"
            assert rec.json()["external_reference_id"] == "ZOHO-SBX-CONFIRMED-99"
            assert rec.json()["recovery_records"][0]["recovery_status"] == "RESOLVED_SUCCEEDED"

            # Subsequent dispatch permanently blocked
            disp_after = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert disp_after.status_code == 409
            assert disp_after.json()["error"]["code"] == "execution_already_succeeded"

        with factory() as db:
            evt = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_id == att_id,
                    AuditEvent.event_type == "execution_reconciliation.resolved",
                )
            )
            assert evt is not None

        app.dependency_overrides.clear()
    finally:
        engine.dispose()
