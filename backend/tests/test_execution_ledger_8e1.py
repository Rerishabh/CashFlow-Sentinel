from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine
from app.models.execution import ExecutionAttempt, ExecutionIntent
from app.models.financial import Customer, Invoice, Payment
from app.models.governance import AuditEvent
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.execution.ledger_service import ExecutionLedgerService
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _setup_ready_intent(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E1-APP",
            full_name="Finance Approver",
            email="app.8e1@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)

        cust = Customer(
            customer_code="CUST-8E1-1",
            name="Stage 8E1 Logistics",
            email="cust8e1@example.in",
            phone="+91-80-5555-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E1-1",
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
                payment_reference="PAY-8E1-1",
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
        intent_id = intent.intent_id

    return engine, factory, intent_id


def test_ledger_state_machine_uncertain_blocking_and_history_preservation(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id = _setup_ready_intent(tmp_path, "ledger_sm.db")
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e1@apex.example.in"))
            assert actor is not None
            svc = ExecutionLedgerService(db)

            # 1. Create attempt 1 -> PENDING
            att1 = svc.create_attempt(intent_id=intent_id, actor=actor, sandbox_mode=True)
            assert att1.status == "PENDING"
            assert att1.amount_paise == 25_000
            assert att1.currency == "INR"
            assert att1.sandbox_mode is True
            assert att1.external_reference_id is None

            # Invalid direct jump PENDING -> SUCCEEDED must be rejected
            with pytest.raises(AppError) as exc_jump:
                svc.transition_attempt(
                    attempt_id=att1.attempt_id, new_status="SUCCEEDED", actor=actor
                )
            assert exc_jump.value.code == "invalid_execution_transition"

            # 2. PENDING -> IN_PROGRESS -> UNCERTAIN
            att1 = svc.transition_attempt(
                attempt_id=att1.attempt_id, new_status="IN_PROGRESS", actor=actor
            )
            assert att1.status == "IN_PROGRESS"

            att1 = svc.transition_attempt(
                attempt_id=att1.attempt_id,
                new_status="UNCERTAIN",
                actor=actor,
                error_message="Gateway timeout before response",
            )
            assert att1.status == "UNCERTAIN"
            assert att1.completed_at is None

            # 3. UNCERTAIN blocks another attempt for same idempotency_key
            with pytest.raises(AppError) as exc_uncertain:
                svc.create_attempt(intent_id=intent_id, actor=actor, sandbox_mode=True)
            assert exc_uncertain.value.status_code == 409
            assert exc_uncertain.value.code == "unresolved_execution_attempt"

            # UNCERTAIN cannot transition directly to FAILED or IN_PROGRESS
            with pytest.raises(AppError) as exc_bad:
                svc.transition_attempt(
                    attempt_id=att1.attempt_id, new_status="FAILED", actor=actor
                )
            assert exc_bad.value.code == "invalid_execution_transition"

            # Reconciliation requires non-empty reconciliation_notes
            with pytest.raises(AppError) as exc_notes:
                svc.transition_attempt(
                    attempt_id=att1.attempt_id,
                    new_status="RECONCILED_FAILED",
                    actor=actor,
                    reconciliation_notes="   ",
                )
            assert exc_notes.value.status_code == 422

            # 4. Explicit reconciliation to RECONCILED_FAILED
            att1 = svc.transition_attempt(
                attempt_id=att1.attempt_id,
                new_status="RECONCILED_FAILED",
                actor=actor,
                reconciliation_notes="Verified in Zoho sandbox: no refund was created.",
            )
            assert att1.status == "RECONCILED_FAILED"
            assert att1.completed_at is not None

            # 5. Now a retry creates a NEW separate attempt row while preserving att1
            att2 = svc.create_attempt(intent_id=intent_id, actor=actor, sandbox_mode=True)
            assert att2.attempt_id != att1.attempt_id
            att2 = svc.transition_attempt(
                attempt_id=att2.attempt_id, new_status="IN_PROGRESS", actor=actor
            )
            att2 = svc.transition_attempt(
                attempt_id=att2.attempt_id,
                new_status="SUCCEEDED",
                actor=actor,
                external_reference_id="ZOHO-SBX-REF-9001",
                outcome_notes="Sandbox refund recorded.",
            )
            assert att2.status == "SUCCEEDED"
            assert att2.external_reference_id == "ZOHO-SBX-REF-9001"

            # 6. SUCCEEDED blocks any further attempt
            with pytest.raises(AppError) as exc_done:
                svc.create_attempt(intent_id=intent_id, actor=actor, sandbox_mode=True)
            assert exc_done.value.code == "execution_already_succeeded"

            # Both historical rows preserved in table
            all_rows = list(
                db.scalars(
                    select(ExecutionAttempt).order_by(ExecutionAttempt.id.asc())
                ).all()
            )
            assert [r.attempt_id for r in all_rows] == [att1.attempt_id, att2.attempt_id]
            assert [r.status for r in all_rows] == ["RECONCILED_FAILED", "SUCCEEDED"]
    finally:
        engine.dispose()


def test_paise_none_vs_zero_and_non_ready_intent_blocked(tmp_path: Path) -> None:
    engine, factory, intent_id = _setup_ready_intent(tmp_path, "ledger_paise.db")
    try:
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e1@apex.example.in"))
            intent = db.scalar(
                select(ExecutionIntent).where(ExecutionIntent.intent_id == intent_id)
            )
            assert actor and intent

            # Zero paise is preserved as 0 (not coerced to None)
            intent.amount_paise = 0
            db.commit()
            att_zero = ExecutionLedgerService(db).create_attempt(
                intent_id=intent_id, actor=actor
            )
            assert att_zero.amount_paise == 0

            # Non-READY_FOR_EXECUTION intent is blocked
            intent.status = "BLOCKED"
            db.commit()
            with pytest.raises(AppError) as exc_not_ready:
                ExecutionLedgerService(db).create_attempt(
                    intent_id=intent_id, actor=actor
                )
            assert exc_not_ready.value.code == "intent_not_ready"
    finally:
        engine.dispose()


def test_unresolved_attempt_concurrency_and_partial_unique_index(tmp_path: Path) -> None:
    engine, factory, intent_id = _setup_ready_intent(tmp_path, "ledger_conc.db")
    try:
        def _worker() -> str:
            with factory() as wdb:
                actor = wdb.scalar(
                    select(User).where(User.email == "app.8e1@apex.example.in")
                )
                try:
                    att = ExecutionLedgerService(wdb).create_attempt(
                        intent_id=intent_id, actor=actor
                    )
                    return f"OK:{att.attempt_id}"
                except AppError as exc:
                    return f"ERR:{exc.code}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker)
            f2 = pool.submit(_worker)
            results = sorted([f1.result(), f2.result()])

        assert results[0] == "ERR:unresolved_execution_attempt"
        assert results[1].startswith("OK:ATT-")

        with factory() as db:
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 1
            existing = db.scalar(select(ExecutionAttempt))
            assert existing is not None

            # Direct DB insert of duplicate unresolved attempt violates partial unique index
            db.add(
                ExecutionAttempt(
                    attempt_id="ATT-DUP-TEST",
                    intent_pk=existing.intent_pk,
                    intent_id=existing.intent_id,
                    decision_id=existing.decision_id,
                    idempotency_key=existing.idempotency_key,
                    recommendation_version=existing.recommendation_version,
                    snapshot_digest=existing.snapshot_digest,
                    intent_status_at_start="READY_FOR_EXECUTION",
                    action_type=existing.action_type,
                    amount_paise=existing.amount_paise,
                    currency="INR",
                    sandbox_mode=True,
                    status="IN_PROGRESS",
                )
            )
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()
    finally:
        engine.dispose()


def test_ledger_audit_rollback_integrity_recovery_and_init_db_idempotency(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id = _setup_ready_intent(tmp_path, "ledger_rollback.db")
    try:
        # 1. Atomic rollback when AuditEvent insert fails
        def _fail_audit(_mapper, _conn, target):
            if target.entity_type == "execution_attempt":
                raise RuntimeError("Simulated ledger audit failure")

        event.listen(AuditEvent, "before_insert", _fail_audit)
        try:
            with factory() as db:
                actor = db.scalar(select(User).where(User.email == "app.8e1@apex.example.in"))
                assert actor is not None
                with pytest.raises(RuntimeError, match="Simulated ledger audit failure"):
                    ExecutionLedgerService(db).create_attempt(
                        intent_id=intent_id, actor=actor
                    )
                db.rollback()
                assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0
                assert (
                    db.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.entity_type == "execution_attempt"
                        )
                    )
                    == 0
                )
        finally:
            event.remove(AuditEvent, "before_insert", _fail_audit)

        # 2. IntegrityError inside create_attempt -> clean rollback & usable session
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e1@apex.example.in"))
            assert actor is not None
            with patch.object(
                db,
                "commit",
                side_effect=[None, IntegrityError("stmt", {}, Exception("uq_unresolved"))],
            ):
                with pytest.raises(AppError) as exc_info:
                    ExecutionLedgerService(db).create_attempt(
                        intent_id=intent_id, actor=actor
                    )
            assert exc_info.value.status_code == 409
            assert exc_info.value.code == "unresolved_execution_attempt"
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0

        # 3. Existing SQLite DB missing index -> init_db creates it idempotently
        with engine.begin() as conn:
            conn.execute(
                text("DROP INDEX IF EXISTS uq_execution_attempts_unresolved_idempotency")
            )
        init_db(target_engine=engine)
        init_db(target_engine=engine)
        with engine.connect() as conn:
            idx_sql = conn.execute(
                text(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type='index' AND name='uq_execution_attempts_unresolved_idempotency'"
                )
            ).scalar()
            assert idx_sql is not None
            assert "WHERE status IN ('PENDING', 'IN_PROGRESS', 'UNCERTAIN')" in idx_sql
    finally:
        engine.dispose()
