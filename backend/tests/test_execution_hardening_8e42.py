from collections.abc import Generator
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.executions import get_sandbox_execution_adapter
from app.core.config import Settings, get_settings
from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.integrations.zoho.sandbox_adapter import (
    ZohoSandboxExecutionAdapter,
    _sanitize_error_text,
)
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
    append_jsonl_fallback_record,
)
from app.services.execution.ledger_service import ExecutionLedgerService
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.execution.reconciliation_service import ExecutionReconciliationService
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


def _setup_env_8e42(tmp_path: Path, name: str):
    db_url = f"sqlite:///{tmp_path / name}"
    engine = create_db_engine(db_url)
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E42-APP",
            full_name="Finance Approver",
            email="app.8e42@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        ops_admin = User(
            user_id="USR-8E42-ADM",
            full_name="Ops Admin",
            email="adm.8e42@apex.example.in",
            password_hash=hash_password("AdminPass123!"),
            role="OPS_ADMIN",
            is_active=True,
        )
        support = User(
            user_id="USR-8E42-SUP",
            full_name="Support Agent",
            email="sup.8e42@apex.example.in",
            password_hash=hash_password("Support123!"),
            role="SUPPORT_AGENT",
            is_active=True,
        )
        db.add_all([approver, ops_admin, support])

        cust = Customer(
            customer_code="CUST-8E42-1",
            name="Stage 8E42 Logistics",
            email="cust8e42@example.in",
            phone="+91-80-9999-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E42-1",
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
                payment_reference="PAY-8E42-1",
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
        return db_url, engine, factory, intent.intent_id, intent.recommendation_version, intent.snapshot_digest


def _auth_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_ops_admin_and_support_agent_execution_rbac_least_privilege(
    tmp_path: Path,
) -> None:
    _, engine, factory, intent_id, ver, digest = _setup_env_8e42(tmp_path, "rbac_8e42.db")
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
            adm_h = _auth_headers(client, "adm.8e42@apex.example.in", "AdminPass123!")
            sup_h = _auth_headers(client, "sup.8e42@apex.example.in", "Support123!")
            app_h = _auth_headers(client, "app.8e42@apex.example.in", "Approver123!")

            # OPS_ADMIN and SUPPORT_AGENT can read executions
            assert client.get("/api/v1/executions", headers=adm_h).status_code == 200
            assert client.get("/api/v1/executions", headers=sup_h).status_code == 200

            # Both OPS_ADMIN and SUPPORT_AGENT are denied on dispatch (403)
            for headers in (adm_h, sup_h):
                assert (
                    client.post(
                        "/api/v1/executions/dispatch",
                        json={
                            "intent_id": intent_id,
                            "recommendation_version": ver,
                            "snapshot_digest": digest,
                        },
                        headers=headers,
                    ).status_code
                    == 403
                )

            # FINANCE_APPROVER can dispatch -> UNCERTAIN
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

            # OPS_ADMIN and SUPPORT_AGENT are denied on reconcile & recovery/import (403)
            for headers in (adm_h, sup_h):
                assert (
                    client.post(
                        f"/api/v1/executions/{att_id}/reconcile",
                        json={
                            "target_status": "RECONCILED_FAILED",
                            "reconciliation_notes": "Should be denied",
                        },
                        headers=headers,
                    ).status_code
                    == 403
                )
                assert (
                    client.post(
                        "/api/v1/executions/recovery/import",
                        headers=headers,
                    ).status_code
                    == 403
                )

            # FINANCE_APPROVER can reconcile
            rec = client.post(
                f"/api/v1/executions/{att_id}/reconcile",
                json={
                    "target_status": "RECONCILED_FAILED",
                    "reconciliation_notes": "Approved finance reconciliation.",
                },
                headers=app_h,
            )
            assert rec.status_code == 200
        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_recovery_import_malformed_lines_idempotency_rollback_and_http_endpoint(
    tmp_path: Path,
) -> None:
    _, engine, factory, intent_id, _, _ = _setup_env_8e42(tmp_path, "imp_8e42.db")
    fb_path = tmp_path / "imp_fallback.jsonl"
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e42@apex.example.in"))
            assert actor is not None
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            att = ExecutionLedgerService(db).transition_attempt(
                attempt_id=att.attempt_id, new_status="IN_PROGRESS", actor=actor
            )
            att_id = att.attempt_id

        # Write malformed, non-dict, missing attempt_id, missing org_id, and one valid line
        fb_path.write_text(
            "\n".join(
                [
                    "{not-valid-json",
                    '["a", "list"]',
                    json.dumps({"organization_id": "60000000123"}),
                    json.dumps({"attempt_id": att_id}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        append_jsonl_fallback_record(
            fb_path,
            {
                "attempt_id": att_id,
                "intent_id": intent_id,
                "organization_id": "60000000123",
                "external_reference_id": "ZOHO-IMP-8E42",
                "adapter_outcome": "SUCCEEDED",
                "persistence_error": "DB outage",
            },
        )

        # 1. AuditEvent failure rolls back import atomically
        def _fail_import_audit(_mapper, _conn, target):
            if target.event_type == "execution_recovery.imported":
                raise RuntimeError("Simulated import audit failure")

        event.listen(AuditEvent, "before_insert", _fail_import_audit)
        try:
            with factory() as db:
                actor = db.scalar(select(User).where(User.email == "app.8e42@apex.example.in"))
                with pytest.raises(RuntimeError, match="Simulated import audit failure"):
                    ExecutionReconciliationService(db).import_fallback_records(
                        actor=actor, fallback_path=fb_path
                    )
                db.rollback()
                att_row = db.scalar(
                    select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == att_id)
                )
                assert att_row is not None and att_row.status == "IN_PROGRESS"
                assert db.scalar(select(ExecutionRecoveryRecord)) is None
        finally:
            event.remove(AuditEvent, "before_insert", _fail_import_audit)

        # 2. HTTP endpoint invocation by FINANCE_APPROVER (with SUPPORT_AGENT 403 check)
        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        with patch.object(
            get_settings(), "execution_recovery_fallback_path", str(fb_path)
        ):
            with TestClient(app) as client:
                sup_h = _auth_headers(client, "sup.8e42@apex.example.in", "Support123!")
                app_h = _auth_headers(client, "app.8e42@apex.example.in", "Approver123!")

                assert (
                    client.post(
                        "/api/v1/executions/recovery/import", headers=sup_h
                    ).status_code
                    == 403
                )

                resp = client.post(
                    "/api/v1/executions/recovery/import", headers=app_h
                )
                assert resp.status_code == 200
                body = resp.json()
                assert body["imported_count"] == 1
                assert body["skipped_count"] == 4
                assert body["transitioned_to_uncertain_count"] == 1

                # Repeated import is idempotent
                resp2 = client.post(
                    "/api/v1/executions/recovery/import", headers=app_h
                )
                assert resp2.status_code == 200
                assert resp2.json()["imported_count"] == 0

                # Attempt transitioned to UNCERTAIN only (not auto-SUCCEEDED/FAILED)
                det = client.get(f"/api/v1/executions/{att_id}", headers=app_h)
                assert det.status_code == 200
                assert det.json()["status"] == "UNCERTAIN"
        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_dual_persistence_failure_restart_simulation(tmp_path: Path) -> None:
    db_url, engine, factory, intent_id, ver, digest = _setup_env_8e42(
        tmp_path, "dual_restart.db"
    )
    external_calls = 0

    def _transport(_p: dict[str, object]) -> dict[str, object]:
        nonlocal external_calls
        external_calls += 1
        return {"status": "succeeded", "external_reference_id": "ZOHO-DUAL-RESTART-1"}

    adapter = ZohoSandboxExecutionAdapter(
        sandbox_enabled=True,
        organization_id="60000000123",
        transport=_transport,
        write_guard=_guard(),
    )

    def _fail_both(_mapper, _conn, target):
        if isinstance(target, AuditEvent) and target.event_type == "execution_attempt.transition_succeeded":
            raise RuntimeError("Primary commit failure")
        if isinstance(target, ExecutionRecoveryRecord):
            raise RuntimeError("DB recovery failure")

    event.listen(AuditEvent, "before_insert", _fail_both)
    event.listen(ExecutionRecoveryRecord, "before_insert", _fail_both)
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e42@apex.example.in"))
            svc = SandboxDispatchService(
                db, adapter, recovery_store={}, fallback_path=tmp_path / "unused.jsonl"
            )
            with patch.object(svc, "_write_out_of_band_fallback", side_effect=OSError("disk full")):
                with pytest.raises(AppError) as exc_dual:
                    svc.dispatch(
                        intent_id=intent_id,
                        expected_version=ver,
                        expected_snapshot_digest=digest,
                        actor=actor,
                    )
            assert exc_dual.value.code == "post_execution_recovery_unavailable"
            assert "neither database nor disk fallback" in exc_dual.value.message.lower()
            att = db.scalar(select(ExecutionAttempt))
            assert att is not None and att.status == "IN_PROGRESS"
    finally:
        event.remove(AuditEvent, "before_insert", _fail_both)
        event.remove(ExecutionRecoveryRecord, "before_insert", _fail_both)
        engine.dispose()

    # Simulate application restart with fresh engine, session, and service instance
    restarted_engine = create_db_engine(db_url)
    restarted_factory = sessionmaker(autocommit=False, autoflush=False, bind=restarted_engine)
    try:
        with restarted_factory() as db2:
            actor2 = db2.scalar(select(User).where(User.email == "app.8e42@apex.example.in"))
            svc2 = SandboxDispatchService(
                db2, adapter, recovery_store={}, fallback_path=tmp_path / "unused.jsonl"
            )
            with pytest.raises(AppError) as exc_blk:
                svc2.dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor2,
                )
            assert exc_blk.value.code == "unresolved_execution_attempt"
            assert external_calls == 1
    finally:
        restarted_engine.dispose()


@pytest.mark.parametrize(
    "raw_secret",
    [
        "pwd=super_secret_pwd_123",
        "api_key=ak_live_98765",
        "apikey=ak_alt_54321",
        "https://dbuser:dbpass99@db.example.internal:5432/prod",
        "Bearer jwt_secret_token_xyz",
    ],
)
def test_error_sanitization_across_all_surfaces(tmp_path: Path, raw_secret: str) -> None:
    sanitized = _sanitize_error_text(raw_secret)
    assert "super_secret_pwd_123" not in sanitized
    assert "ak_live_98765" not in sanitized
    assert "ak_alt_54321" not in sanitized
    assert "dbpass99" not in sanitized
    assert "jwt_secret_token_xyz" not in sanitized

    # Test in DB ExecutionRecoveryRecord + AppError + in-memory + JSONL fallback
    _, engine, factory, intent_id, ver, digest = _setup_env_8e42(
        tmp_path, f"san_{abs(hash(raw_secret))}.db"
    )
    fb_path = tmp_path / "san_fallback.jsonl"
    adapter = ZohoSandboxExecutionAdapter(
        sandbox_enabled=True,
        organization_id="60000000123",
        transport=lambda _p: {
            "status": "succeeded",
            "external_reference_id": "ZOHO-SAN-1",
        },
        write_guard=_guard(),
    )

    def _fail_succ(_mapper, _conn, target):
        if isinstance(target, AuditEvent) and target.event_type == "execution_attempt.transition_succeeded":
            raise RuntimeError(f"Failure with {raw_secret}")

    event.listen(AuditEvent, "before_insert", _fail_succ)
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e42@apex.example.in"))
            rec_store: dict[str, SplitBrainRecoveryRecord] = {}
            with pytest.raises(AppError) as exc1:
                SandboxDispatchService(
                    db, adapter, recovery_store=rec_store, fallback_path=fb_path
                ).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            for secret_val in (
                "super_secret_pwd_123",
                "ak_live_98765",
                "ak_alt_54321",
                "dbpass99",
                "jwt_secret_token_xyz",
            ):
                assert secret_val not in exc1.value.message
                assert secret_val not in next(iter(rec_store.values())).persistence_error
                rec_row = db.scalar(select(ExecutionRecoveryRecord))
                assert rec_row is not None
                assert secret_val not in rec_row.persistence_error
    finally:
        event.remove(AuditEvent, "before_insert", _fail_succ)
        engine.dispose()

    # Also verify JSONL fallback redacts raw_secret
    _, engine2, factory2, intent_id2, ver2, digest2 = _setup_env_8e42(
        tmp_path, f"san_fb_{abs(hash(raw_secret))}.db"
    )

    def _fail_both(_mapper, _conn, target):
        if isinstance(target, AuditEvent) and target.event_type == "execution_attempt.transition_succeeded":
            raise RuntimeError(f"Primary err {raw_secret}")
        if isinstance(target, ExecutionRecoveryRecord):
            raise RuntimeError(f"Recovery err {raw_secret}")

    event.listen(AuditEvent, "before_insert", _fail_both)
    event.listen(ExecutionRecoveryRecord, "before_insert", _fail_both)
    try:
        with factory2() as db2:
            actor2 = db2.scalar(select(User).where(User.email == "app.8e42@apex.example.in"))
            with pytest.raises(AppError) as exc2:
                SandboxDispatchService(
                    db2, adapter, recovery_store={}, fallback_path=fb_path
                ).dispatch(
                    intent_id=intent_id2,
                    expected_version=ver2,
                    expected_snapshot_digest=digest2,
                    actor=actor2,
                )
            jsonl_text = fb_path.read_text(encoding="utf-8")
            for secret_val in (
                "super_secret_pwd_123",
                "ak_live_98765",
                "ak_alt_54321",
                "dbpass99",
                "jwt_secret_token_xyz",
            ):
                assert secret_val not in exc2.value.message
                assert secret_val not in jsonl_text
    finally:
        event.remove(AuditEvent, "before_insert", _fail_both)
        event.remove(ExecutionRecoveryRecord, "before_insert", _fail_both)
        engine2.dispose()
