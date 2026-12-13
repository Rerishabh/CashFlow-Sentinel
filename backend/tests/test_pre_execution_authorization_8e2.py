from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine
from app.models.execution import ExecutionAttempt, ExecutionIntent
from app.models.financial import Customer, Invoice, Payment, Refund
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.services.execution.authorization_service import PreExecutionAuthorizationService
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _setup_ready_intent_8e2(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E2-APP",
            full_name="Finance Approver",
            email="app.8e2@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)

        cust = Customer(
            customer_code="CUST-8E2-1",
            name="Stage 8E2 Logistics",
            email="cust8e2@example.in",
            phone="+91-80-4444-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E2-1",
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
                payment_reference="PAY-8E2-1",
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


def test_pre_execution_authorization_success_and_confirmation_binding(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e2(
        tmp_path, "auth_ok.db"
    )
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e2@apex.example.in"))
            assert actor is not None
            svc = PreExecutionAuthorizationService(db)

            # 1. Wrong confirmation version -> denied, zero attempts created, intent stays READY
            with pytest.raises(AppError) as exc_ver:
                svc.authorize_and_open_attempt(
                    intent_id=intent_id,
                    expected_version=ver + 1,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_ver.value.code == "confirmation_binding_mismatch"
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0

            # 2. Wrong confirmation digest -> denied, zero attempts created
            with pytest.raises(AppError) as exc_dig:
                svc.authorize_and_open_attempt(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest="0" * 64,
                    actor=actor,
                )
            assert exc_dig.value.code == "confirmation_binding_mismatch"
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0

            # 3. Matching confirmation + valid fresh state -> opens PENDING attempt by default
            attempt = svc.authorize_and_open_attempt(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=actor,
            )
            assert attempt.status == "PENDING"
            assert attempt.sandbox_mode is True
            assert attempt.initiated_by_user_id == actor.id
            assert attempt.initiated_by_role == "FINANCE_APPROVER"
            assert attempt.amount_paise == 25_000
            assert attempt.currency == "INR"

            # 4. Second call while PENDING is blocked by Stage 8E.1 ledger rules
            with pytest.raises(AppError) as exc_dup:
                svc.authorize_and_open_attempt(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_dup.value.code == "unresolved_execution_attempt"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "tamper_mode",
    ["revoke_approval", "invalidate_validation", "bump_decision_version", "add_refund_conflict"],
)
def test_pre_execution_revalidation_denies_and_marks_stale_invalidated(
    tmp_path: Path, tamper_mode: str
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e2(
        tmp_path, f"auth_{tamper_mode}.db"
    )
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e2@apex.example.in"))
            intent = db.scalar(
                select(ExecutionIntent).where(ExecutionIntent.intent_id == intent_id)
            )
            assert actor and intent

            if tamper_mode == "revoke_approval":
                apr = db.scalar(
                    select(FinanceApproval).where(
                        FinanceApproval.decision_id == intent.decision_id,
                        FinanceApproval.status == "active",
                    )
                )
                assert apr is not None
                apr.status = "invalidated"
            elif tamper_mode == "invalidate_validation":
                val = db.scalar(
                    select(CatalystValidationResult).where(
                        CatalystValidationResult.decision_id == intent.decision_id,
                        CatalystValidationResult.is_current.is_(True),
                    )
                )
                assert val is not None
                val.validation_outcome = "NEEDS_REVIEW"
            elif tamper_mode == "bump_decision_version":
                dec = db.get(DecisionRecommendation, intent.decision_pk)
                assert dec is not None
                dec.recommendation_version = ver + 1
                dec.snapshot_digest = compute_snapshot_digest(
                    decision_id=dec.decision_id,
                    recommendation_version=dec.recommendation_version,
                    recommended_action=dec.recommended_action,
                    estimated_amount_paise=dec.estimated_amount_paise,
                    currency=dec.currency,
                    supporting_detection_ids=list(dec.supporting_detection_ids),
                    supporting_evidence=list(dec.supporting_evidence),
                )
            elif tamper_mode == "add_refund_conflict":
                inv = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-8E2-1"))
                pay = db.scalar(select(Payment).where(Payment.payment_reference == "PAY-8E2-1"))
                assert inv and pay
                db.add(
                    Refund(
                        refund_reference="REF-8E2-CONFLICT",
                        payment_id=pay.id,
                        invoice_id=inv.id,
                        amount_paise=25_000,
                        currency="INR",
                        reason="Conflicting refund created after preparation",
                        status="pending_approval",
                    )
                )
            db.commit()

            with pytest.raises(AppError) as exc_stale:
                PreExecutionAuthorizationService(db).authorize_and_open_attempt(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_stale.value.code == "pre_execution_revalidation_failed"
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0

            db.refresh(intent)
            assert intent.status == "STALE_INVALIDATED"
            assert intent.invalidation_reason
            evt = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_id == intent_id,
                    AuditEvent.event_type == "execution_authorization.denied_stale_invalidated",
                )
            )
            assert evt is not None

            # Subsequent call on STALE_INVALIDATED intent is rejected as intent_not_ready
            with pytest.raises(AppError) as exc_not_ready:
                PreExecutionAuthorizationService(db).authorize_and_open_attempt(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_not_ready.value.code == "intent_not_ready"
    finally:
        engine.dispose()


def test_pre_execution_authorization_atomic_rollback_on_audit_failure(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e2(
        tmp_path, "auth_rollback.db"
    )
    try:
        def _fail_audit(_mapper, _conn, target):
            if target.event_type in {
                "execution_authorization.granted",
                "execution_attempt.created",
            }:
                raise RuntimeError("Simulated auth audit failure")

        event.listen(AuditEvent, "before_insert", _fail_audit)
        try:
            with factory() as db:
                actor = db.scalar(select(User).where(User.email == "app.8e2@apex.example.in"))
                assert actor is not None
                with pytest.raises(RuntimeError, match="Simulated auth audit failure"):
                    PreExecutionAuthorizationService(db).authorize_and_open_attempt(
                        intent_id=intent_id,
                        expected_version=ver,
                        expected_snapshot_digest=digest,
                        actor=actor,
                    )
                db.rollback()
                assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0
                assert (
                    db.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.event_type == "execution_authorization.granted"
                        )
                    )
                    == 0
                )
        finally:
            event.remove(AuditEvent, "before_insert", _fail_audit)
    finally:
        engine.dispose()
