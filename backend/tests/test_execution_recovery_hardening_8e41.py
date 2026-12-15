from collections.abc import Generator
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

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


def _mp_append_worker(args: tuple[str, int]) -> None:
    path_str, idx = args
    append_jsonl_fallback_record(
        Path(path_str),
        {
            "attempt_id": f"ATT-MP-{idx}",
            "external_reference_id": f"ZOHO-MP-{idx}",
            "padding": "X" * 120,
        },
    )


def _setup_ready_intent_8e41(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E41-APP",
            full_name="Finance Approver",
            email="app.8e41@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)

        cust = Customer(
            customer_code="CUST-8E41-1",
            name="Stage 8E41 Logistics",
            email="cust8e41@example.in",
            phone="+91-80-1111-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E41-1",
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
                payment_reference="PAY-8E41-1",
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
        return engine, factory, intent.intent_id, intent.recommendation_version, intent.snapshot_digest


def _auth_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_concurrent_multiprocess_and_multithread_jsonl_fallback_writes(
    tmp_path: Path,
) -> None:
    fb_path = tmp_path / "concurrent_fallback.jsonl"

    with ProcessPoolExecutor(max_workers=3) as pool:
        list(pool.map(_mp_append_worker, [(str(fb_path), i) for i in range(6)]))

    with ThreadPoolExecutor(max_workers=4) as tpool:
        list(tpool.map(_mp_append_worker, [(str(fb_path), i) for i in range(6, 12)]))

    lines = fb_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 12
    parsed_ids = set()
    for line in lines:
        obj = json.loads(line)
        parsed_ids.add(obj["external_reference_id"])
    assert parsed_ids == {f"ZOHO-MP-{i}" for i in range(12)}


def test_dual_db_and_fallback_failure_sanitizes_and_blocks_retry(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e41(
        tmp_path, "dual_fail.db"
    )
    adapter = ZohoSandboxExecutionAdapter(
        sandbox_enabled=True,
        organization_id="60000000123",
        transport=lambda _p: {
            "status": "succeeded",
            "external_reference_id": "ZOHO-DUAL-FAIL-1",
        },
        write_guard=_guard(),
    )

    def _fail_both(_mapper, _conn, target):
        if isinstance(target, AuditEvent) and target.event_type == "execution_attempt.transition_succeeded":
            raise RuntimeError("postgresql://admin:super_secret_pw@db.internal/prod failed")
        if isinstance(target, ExecutionRecoveryRecord):
            raise RuntimeError("Bearer secret_db_token_999 unavailable")

    event.listen(AuditEvent, "before_insert", _fail_both)
    event.listen(ExecutionRecoveryRecord, "before_insert", _fail_both)
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e41@apex.example.in"))
            recovery_store: dict[str, SplitBrainRecoveryRecord] = {}
            svc = SandboxDispatchService(
                db,
                adapter,
                recovery_store=recovery_store,
                fallback_path=tmp_path / "blocked.jsonl",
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
            assert "super_secret_pw" not in exc_dual.value.message
            assert "secret_db_token_999" not in exc_dual.value.message
            assert "ZOHO-DUAL-FAIL-1" in exc_dual.value.message
            assert len(recovery_store) == 1
            rec = next(iter(recovery_store.values()))
            assert "super_secret_pw" not in rec.persistence_error

            # Duplicate dispatch remains blocked because attempt is IN_PROGRESS
            with pytest.raises(AppError) as exc_dup:
                svc.dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_dup.value.code == "unresolved_execution_attempt"
    finally:
        event.remove(AuditEvent, "before_insert", _fail_both)
        event.remove(ExecutionRecoveryRecord, "before_insert", _fail_both)
        engine.dispose()


def test_reconcile_rejects_non_uncertain_requires_ext_ref_and_rolls_back_on_audit_fail(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e41(
        tmp_path, "rec_guards.db"
    )
    try:
        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        mode = {"outcome": "uncertain"}

        def _transport(_p: dict[str, object]) -> dict[str, object]:
            if mode["outcome"] == "uncertain":
                return {"http_status": 503, "status": "uncertain"}
            return {"status": "succeeded", "external_reference_id": "ZOHO-OK-901"}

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
            app_h = _auth_headers(client, "app.8e41@apex.example.in", "Approver123!")

            # 1. Dispatch with mismatched version / digest via HTTP API -> 409
            bad_ver = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver + 1,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert bad_ver.status_code == 409
            assert bad_ver.json()["error"]["code"] == "confirmation_binding_mismatch"

            bad_dig = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": "f" * 64,
                },
                headers=app_h,
            )
            assert bad_dig.status_code == 409
            assert bad_dig.json()["error"]["code"] == "confirmation_binding_mismatch"

            # 2. Dispatch UNCERTAIN attempt
            unc = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers=app_h,
            )
            assert unc.status_code == 200
            att_id = unc.json()["attempt_id"]

            # 3. Reconcile to RECONCILED_SUCCEEDED without external_reference_id -> 422
            no_ref = client.post(
                f"/api/v1/executions/{att_id}/reconcile",
                json={
                    "target_status": "RECONCILED_SUCCEEDED",
                    "reconciliation_notes": "Missing external reference",
                },
                headers=app_h,
            )
            assert no_ref.status_code == 422
            assert no_ref.json()["error"]["code"] == "external_reference_required"

        # 4. Atomic rollback on AuditEvent failure during reconcile_attempt
        def _fail_rec_audit(_mapper, _conn, target):
            if target.event_type == "execution_reconciliation.resolved":
                raise RuntimeError("Simulated reconciliation audit failure")

        event.listen(AuditEvent, "before_insert", _fail_rec_audit)
        try:
            with factory() as db:
                actor = db.scalar(select(User).where(User.email == "app.8e41@apex.example.in"))
                with pytest.raises(RuntimeError, match="Simulated reconciliation audit failure"):
                    ExecutionReconciliationService(db).reconcile_attempt(
                        attempt_id=att_id,
                        target_status="RECONCILED_SUCCEEDED",
                        reconciliation_notes="Should roll back",
                        external_reference_id="ZOHO-ROLLBACK-1",
                        actor=actor,
                    )
                db.rollback()
                att_row = db.scalar(
                    select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == att_id)
                )
                rec_row = db.scalar(
                    select(ExecutionRecoveryRecord).where(
                        ExecutionRecoveryRecord.attempt_id == att_id
                    )
                )
                assert att_row is not None and att_row.status == "UNCERTAIN"
                assert rec_row is not None and rec_row.recovery_status == "PENDING_RECONCILIATION"
        finally:
            event.remove(AuditEvent, "before_insert", _fail_rec_audit)

        # 5. Reconcile UNCERTAIN -> RECONCILED_SUCCEEDED, then verify reconciling SUCCEEDED fails (409)
        with TestClient(app) as client:
            app_h = _auth_headers(client, "app.8e41@apex.example.in", "Approver123!")
            ok_rec = client.post(
                f"/api/v1/executions/{att_id}/reconcile",
                json={
                    "target_status": "RECONCILED_SUCCEEDED",
                    "reconciliation_notes": "Confirmed in sandbox",
                    "external_reference_id": "ZOHO-OK-901",
                },
                headers=app_h,
            )
            assert ok_rec.status_code == 200

            non_unc = client.post(
                f"/api/v1/executions/{att_id}/reconcile",
                json={
                    "target_status": "RECONCILED_FAILED",
                    "reconciliation_notes": "Cannot reconcile terminal attempt",
                },
                headers=app_h,
            )
            assert non_unc.status_code == 409
            assert non_unc.json()["error"]["code"] == "invalid_execution_transition"

        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_post_restoration_fallback_import_moves_in_progress_to_uncertain(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e41(
        tmp_path, "import_fb.db"
    )
    fb_path = tmp_path / "import_fallback.jsonl"
    try:
        # Create a stranded IN_PROGRESS attempt and corresponding JSONL fallback line
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e41@apex.example.in"))
            assert actor is not None
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            att = ExecutionLedgerService(db).transition_attempt(
                attempt_id=att.attempt_id, new_status="IN_PROGRESS", actor=actor
            )
            att_id = att.attempt_id

        append_jsonl_fallback_record(
            fb_path,
            {
                "attempt_id": att_id,
                "intent_id": intent_id,
                "idempotency_key": "k",
                "organization_id": "60000000123",
                "external_reference_id": "ZOHO-STRANDED-42",
                "adapter_outcome": "SUCCEEDED",
                "persistence_error": "DB outage during SUCCEEDED commit",
            },
        )

        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e41@apex.example.in"))
            summary = ExecutionReconciliationService(db).import_fallback_records(
                actor=actor, fallback_path=fb_path
            )
            assert summary.imported_count == 1
            assert summary.transitioned_to_uncertain_count == 1
            assert summary.attempt_ids == [att_id]

            att_row = db.scalar(
                select(ExecutionAttempt).where(ExecutionAttempt.attempt_id == att_id)
            )
            assert att_row is not None
            # Must move to UNCERTAIN (never auto-SUCCEEDED or auto-FAILED)
            assert att_row.status == "UNCERTAIN"
            assert att_row.external_reference_id == "ZOHO-STRANDED-42"

            rec_row = db.scalar(
                select(ExecutionRecoveryRecord).where(
                    ExecutionRecoveryRecord.attempt_id == att_id
                )
            )
            assert rec_row is not None
            assert rec_row.recovery_status == "PENDING_RECONCILIATION"

            evt = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_id == att_id,
                    AuditEvent.event_type == "execution_recovery.imported",
                )
            )
            assert evt is not None

            # Idempotent second import skips duplicate
            summary2 = ExecutionReconciliationService(db).import_fallback_records(
                actor=actor, fallback_path=fb_path
            )
            assert summary2.imported_count == 0
            assert summary2.skipped_count == 1

            # Now explicit reconciliation succeeds
            final_att = ExecutionReconciliationService(db).reconcile_attempt(
                attempt_id=att_id,
                target_status="RECONCILED_SUCCEEDED",
                reconciliation_notes="Verified stranded external refund in Zoho sandbox.",
                actor=actor,
            )
            assert final_att.status == "RECONCILED_SUCCEEDED"
    finally:
        engine.dispose()
