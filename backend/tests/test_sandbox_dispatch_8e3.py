from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine
from app.integrations.zoho.sandbox_adapter import ZohoSandboxExecutionAdapter
from app.integrations.zoho.sandbox_governance import SandboxWriteGovernanceGuard
from app.models.execution import ExecutionAttempt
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


def _guard(enabled: bool = True, org_id: str = "60000000123") -> SandboxWriteGovernanceGuard:
    return SandboxWriteGovernanceGuard(
        Settings(
            zoho_sandbox_enabled=enabled,
            zoho_sandbox_write_enabled=True,
            zoho_sandbox_allowed_actions="refund_review",
            zoho_sandbox_organization_id=org_id,
        )
    )


def _setup_ready_intent_8e3(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E3-APP",
            full_name="Finance Approver",
            email="app.8e3@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)

        cust = Customer(
            customer_code="CUST-8E3-1",
            name="Stage 8E3 Logistics",
            email="cust8e3@example.in",
            phone="+91-80-3333-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E3-1",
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
                payment_reference="PAY-8E3-1",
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
        return engine, factory, intent.intent_id, intent.recommendation_version, intent.snapshot_digest


def test_sandbox_dispatch_pending_to_in_progress_to_succeeded(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e3(
        tmp_path, "sbx_ok.db"
    )
    try:
        captured_payloads: list[dict[str, object]] = []

        def _ok_transport(payload: dict[str, object]) -> dict[str, object]:
            captured_payloads.append(payload)
            return {
                "status": "succeeded",
                "external_reference_id": "ZOHO-SBX-REF-1001",
                "message": "Sandbox refund created.",
            }

        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="60000000123",
            transport=_ok_transport,
            write_guard=_guard(),
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e3@apex.example.in"))
            assert actor is not None

            attempt = SandboxDispatchService(db, adapter).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=actor,
            )
            assert attempt.status == "SUCCEEDED"
            assert attempt.external_reference_id == "ZOHO-SBX-REF-1001"
            assert attempt.external_reference_id != attempt.attempt_id
            assert attempt.external_reference_id != attempt.intent_id
            assert attempt.completed_at is not None
            assert len(captured_payloads) == 1
            assert captured_payloads[0]["sandbox"] is True
            assert captured_payloads[0]["amount_paise"] == 25_000
            assert captured_payloads[0]["currency"] == "INR"

            audit_types = list(
                db.scalars(
                    select(AuditEvent.event_type)
                    .where(AuditEvent.entity_id == attempt.attempt_id)
                    .order_by(AuditEvent.id.asc())
                ).all()
            )
            assert audit_types == [
                "execution_attempt.created",
                "execution_attempt.transition_in_progress",
                "execution_attempt.transition_succeeded",
            ]
    finally:
        engine.dispose()


@pytest.mark.parametrize("mode", ["timeout", "http_503", "malformed"])
def test_sandbox_dispatch_timeout_and_ambiguous_responses_mark_uncertain_and_block_retry(
    tmp_path: Path, mode: str
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e3(
        tmp_path, f"sbx_{mode}.db"
    )
    try:
        def _transport(_payload: dict[str, object]) -> dict[str, object]:
            if mode == "timeout":
                raise httpx.ReadTimeout("Simulated sandbox timeout")
            if mode == "http_503":
                return {"http_status": 503, "status": "failed", "error": "Service unavailable"}
            return {"status": "mystery_state"}

        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="60000000123",
            transport=_transport,
            write_guard=_guard(),
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e3@apex.example.in"))
            assert actor is not None
            svc = SandboxDispatchService(db, adapter)

            attempt = svc.dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=actor,
            )
            assert attempt.status == "UNCERTAIN"
            assert attempt.completed_at is None

            # Blind retry while UNCERTAIN must be blocked
            with pytest.raises(AppError) as exc_retry:
                svc.dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_retry.value.code == "unresolved_execution_attempt"
    finally:
        engine.dispose()


def test_sandbox_dispatch_deterministic_failure_sanitizes_secrets(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e3(
        tmp_path, "sbx_fail.db"
    )
    try:
        def _fail_transport(_payload: dict[str, object]) -> dict[str, object]:
            return {
                "http_status": 400,
                "status": "failed",
                "error": "Bearer super_secret_token_xyz rejected by sandbox",
            }

        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="60000000123",
            transport=_fail_transport,
            write_guard=_guard(),
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e3@apex.example.in"))
            assert actor is not None

            attempt = SandboxDispatchService(db, adapter).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=actor,
            )
            assert attempt.status == "FAILED"
            assert attempt.error_message is not None
            assert "super_secret_token_xyz" not in attempt.error_message
            assert "redacted" in attempt.error_message.lower()
    finally:
        engine.dispose()


def test_post_success_persistence_failure_split_brain_protection(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e3(
        tmp_path, "sbx_split_brain.db"
    )
    try:
        def _ok_transport(_payload: dict[str, object]) -> dict[str, object]:
            return {
                "status": "succeeded",
                "external_reference_id": "ZOHO-SBX-SPLIT-77",
                "message": "External sandbox refund succeeded.",
            }

        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="60000000123",
            transport=_ok_transport,
            write_guard=_guard(),
        )
        recovery_store: dict[str, SplitBrainRecoveryRecord] = {}

        def _fail_succeeded_audit(_mapper, _conn, target):
            if target.event_type == "execution_attempt.transition_succeeded":
                raise RuntimeError("Simulated DB failure after external sandbox success")

        event.listen(AuditEvent, "before_insert", _fail_succeeded_audit)
        try:
            with factory() as db:
                actor = db.scalar(select(User).where(User.email == "app.8e3@apex.example.in"))
                assert actor is not None
                svc = SandboxDispatchService(db, adapter, recovery_store=recovery_store)

                with pytest.raises(AppError) as exc_split:
                    svc.dispatch(
                        intent_id=intent_id,
                        expected_version=ver,
                        expected_snapshot_digest=digest,
                        actor=actor,
                    )
                assert exc_split.value.code == "post_execution_persistence_failed"
                assert "ZOHO-SBX-SPLIT-77" in exc_split.value.message

                # Recoverable in-memory record preserves external_reference_id
                assert len(recovery_store) == 1
                rec = next(iter(recovery_store.values()))
                assert rec.external_reference_id == "ZOHO-SBX-SPLIT-77"
                assert rec.adapter_outcome == "SUCCEEDED"

                # Attempt is NEVER marked FAILED; best-effort UNCERTAIN preserves external_reference_id
                row = db.scalar(select(ExecutionAttempt))
                assert row is not None
                assert row.status != "FAILED"
                assert row.status in {"IN_PROGRESS", "UNCERTAIN"}
                assert row.external_reference_id == "ZOHO-SBX-SPLIT-77"

                # Duplicate dispatch is blocked while unresolved
                with pytest.raises(AppError) as exc_dup:
                    svc.dispatch(
                        intent_id=intent_id,
                        expected_version=ver,
                        expected_snapshot_digest=digest,
                        actor=actor,
                    )
                assert exc_dup.value.code == "unresolved_execution_attempt"
        finally:
            event.remove(AuditEvent, "before_insert", _fail_succeeded_audit)
    finally:
        engine.dispose()


def test_sandbox_guard_blocks_disabled_or_invalid_org_and_rollback(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e3(
        tmp_path, "sbx_guard.db"
    )
    try:
        calls = 0

        def _transport(_payload: dict[str, object]) -> dict[str, object]:
            nonlocal calls
            calls += 1
            return {"status": "succeeded", "external_reference_id": "SHOULD-NOT-RUN"}

        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e3@apex.example.in"))
            assert actor is not None

            # 1. Sandbox disabled -> blocked, zero transport calls, zero attempts
            disabled_adapter = ZohoSandboxExecutionAdapter(
                sandbox_enabled=False,
                organization_id="60000000123",
                transport=_transport,
                write_guard=_guard(enabled=False),
            )
            with pytest.raises(AppError) as exc_dis:
                SandboxDispatchService(db, disabled_adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_dis.value.code == "sandbox_execution_disabled"

            # 2. Missing/invalid organization_id -> blocked
            bad_org_adapter = ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="",
                transport=_transport,
                write_guard=_guard(org_id=""),
            )
            with pytest.raises(AppError) as exc_org:
                SandboxDispatchService(db, bad_org_adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_org.value.code == "invalid_zoho_sandbox_organization_id"
            assert calls == 0
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0
    finally:
        engine.dispose()
