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
from app.models.execution import ExecutionIntent
from app.models.financial import (
    CreditNote,
    Customer,
    Dispute,
    Evidence,
    Invoice,
    Payment,
    Refund,
)
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.models.validation import CatalystValidationResult
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _setup_refund_and_cn_env(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8D1-APP",
            full_name="Finance Approver",
            email="app.8d1@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)

        cust = Customer(
            customer_code="CUST-8D1-1",
            name="Stage 8D1 Logistics",
            email="cust8d1@example.in",
            phone="+91-80-6666-0001",
        )
        db.add(cust)
        db.flush()

        # Invoice 1: Overpayment (refund_review)
        inv1 = Invoice(
            invoice_number="INV-8D1-REF",
            customer_id=cust.id,
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 2, 15),
            currency="INR",
            total_amount_paise=100_000,
            paid_amount_paise=120_000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        # Invoice 2: Dispute + verified evidence (credit_note_review)
        inv2 = Invoice(
            invoice_number="INV-8D1-CN",
            customer_id=cust.id,
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 2, 15),
            currency="INR",
            total_amount_paise=200_000,
            paid_amount_paise=0,
            outstanding_amount_paise=200_000,
            status="disputed",
        )
        # Invoice 3: Unrelated invoice
        inv3 = Invoice(
            invoice_number="INV-8D1-OTHER",
            customer_id=cust.id,
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 2, 15),
            currency="INR",
            total_amount_paise=50_000,
            paid_amount_paise=50_000,
            outstanding_amount_paise=0,
            status="paid",
        )
        db.add_all([inv1, inv2, inv3])
        db.flush()

        pay1 = Payment(
            payment_reference="PAY-8D1-REF",
            invoice_id=inv1.id,
            customer_id=cust.id,
            amount_paise=120_000,
            currency="INR",
            payment_date=date(2026, 2, 10),
            payment_method="neft",
            status="completed",
        )
        pay3 = Payment(
            payment_reference="PAY-8D1-OTHER",
            invoice_id=inv3.id,
            customer_id=cust.id,
            amount_paise=50_000,
            currency="INR",
            payment_date=date(2026, 2, 10),
            payment_method="neft",
            status="completed",
        )
        db.add_all([pay1, pay3])

        dsp = Dispute(
            dispute_reference="DSP-8D1-CN",
            invoice_id=inv2.id,
            customer_id=cust.id,
            dispute_type="billing_error",
            description="Verified billing discrepancy",
            disputed_amount_paise=25_000,
            status="open",
        )
        db.add(dsp)
        db.flush()

        db.add(
            Evidence(
                evidence_reference="EV-8D1-CN",
                invoice_id=inv2.id,
                dispute_id=dsp.id,
                evidence_type="pod_document",
                source="warehouse_portal",
                description="Verified signed POD",
                verified=True,
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 2, 20)).scan()
        InvestigationEngine(db).run()
        DecisionEngine(db).evaluate_all()

        ref_dec = db.scalar(
            select(DecisionRecommendation).where(
                DecisionRecommendation.recommended_action == "refund_review"
            )
        )
        cn_dec = db.scalar(
            select(DecisionRecommendation).where(
                DecisionRecommendation.recommended_action == "credit_note_review"
            )
        )
        assert ref_dec is not None and cn_dec is not None

        ApprovalService(db).approve_decision(decision_id=ref_dec.decision_id, reviewer=approver)
        ApprovalService(db).approve_decision(decision_id=cn_dec.decision_id, reviewer=approver)
        CatalystValidationService(db).run_validations(
            actor=approver, decision_ids=[ref_dec.decision_id, cn_dec.decision_id]
        )
        ref_dec_id = ref_dec.decision_id
        cn_dec_id = cn_dec.decision_id

    return engine, factory, ref_dec_id, cn_dec_id


@pytest.mark.parametrize(
    "refund_status",
    ["pending", "pending_approval", "processing", "approved", "completed"],
)
def test_conflicting_refund_statuses_block_preparation(
    tmp_path: Path, refund_status: str
) -> None:
    engine, factory, ref_dec_id, _ = _setup_refund_and_cn_env(
        tmp_path, f"ref_{refund_status}.db"
    )
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8d1@apex.example.in"))
            inv1 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-8D1-REF"))
            pay1 = db.scalar(select(Payment).where(Payment.payment_reference == "PAY-8D1-REF"))
            assert approver and inv1 and pay1

            db.add(
                Refund(
                    refund_reference=f"REF-CONFLICT-{refund_status.upper()}",
                    payment_id=pay1.id,
                    invoice_id=inv1.id,
                    amount_paise=20_000,
                    currency="INR",
                    reason="Conflicting refund",
                    status=refund_status,
                )
            )
            db.commit()

            intent = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[ref_dec_id]
            )[0]
            assert intent.status == "BLOCKED"
            assert intent.preflight_checks["no_conflicting_financial_action"] is False
            assert any(
                f"status='{refund_status}'" in r for r in intent.blocking_reasons
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "cn_status",
    ["pending_approval", "approved", "issued"],
)
def test_conflicting_credit_note_statuses_block_preparation(
    tmp_path: Path, cn_status: str
) -> None:
    engine, factory, _, cn_dec_id = _setup_refund_and_cn_env(
        tmp_path, f"cn_{cn_status}.db"
    )
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8d1@apex.example.in"))
            inv2 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-8D1-CN"))
            assert approver and inv2

            db.add(
                CreditNote(
                    credit_note_reference=f"CN-CONFLICT-{cn_status.upper()}",
                    invoice_id=inv2.id,
                    customer_id=inv2.customer_id,
                    amount_paise=25_000,
                    currency="INR",
                    reason="Conflicting credit note",
                    status=cn_status,
                )
            )
            db.commit()

            intent = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[cn_dec_id]
            )[0]
            assert intent.status == "BLOCKED"
            assert intent.preflight_checks["no_conflicting_financial_action"] is False
            assert any(f"status='{cn_status}'" in r for r in intent.blocking_reasons)
    finally:
        engine.dispose()


def test_draft_and_unrelated_records_do_not_block_and_new_conflict_invalidates_ready(
    tmp_path: Path,
) -> None:
    engine, factory, ref_dec_id, cn_dec_id = _setup_refund_and_cn_env(
        tmp_path, "draft_unrelated.db"
    )
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8d1@apex.example.in"))
            inv1 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-8D1-REF"))
            inv2 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-8D1-CN"))
            inv3 = db.scalar(select(Invoice).where(Invoice.invoice_number == "INV-8D1-OTHER"))
            pay1 = db.scalar(select(Payment).where(Payment.payment_reference == "PAY-8D1-REF"))
            pay3 = db.scalar(select(Payment).where(Payment.payment_reference == "PAY-8D1-OTHER"))
            assert approver and inv1 and inv2 and inv3 and pay1 and pay3

            # Drafts on target invoices + completed/issued records on unrelated invoice
            db.add_all(
                [
                    Refund(
                        refund_reference="REF-DRAFT-1",
                        payment_id=pay1.id,
                        invoice_id=inv1.id,
                        amount_paise=20_000,
                        currency="INR",
                        reason="Unsubmitted draft",
                        status="draft",
                    ),
                    CreditNote(
                        credit_note_reference="CN-DRAFT-1",
                        invoice_id=inv2.id,
                        customer_id=inv2.customer_id,
                        amount_paise=25_000,
                        currency="INR",
                        reason="Unsubmitted draft",
                        status="draft",
                    ),
                    Refund(
                        refund_reference="REF-OTHER-COMPLETED",
                        payment_id=pay3.id,
                        invoice_id=inv3.id,
                        amount_paise=10_000,
                        currency="INR",
                        reason="Unrelated invoice refund",
                        status="completed",
                    ),
                    CreditNote(
                        credit_note_reference="CN-OTHER-ISSUED",
                        invoice_id=inv3.id,
                        customer_id=inv3.customer_id,
                        amount_paise=10_000,
                        currency="INR",
                        reason="Unrelated invoice CN",
                        status="issued",
                    ),
                ]
            )
            db.commit()

            intents = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[ref_dec_id, cn_dec_id]
            )
            assert all(i.status == "READY_FOR_EXECUTION" for i in intents)

            # Now introduce an active conflicting refund on inv1 -> READY_FOR_EXECUTION becomes STALE_INVALIDATED
            db.add(
                Refund(
                    refund_reference="REF-NEW-PENDING",
                    payment_id=pay1.id,
                    invoice_id=inv1.id,
                    amount_paise=20_000,
                    currency="INR",
                    reason="Submitted after preparation",
                    status="pending_approval",
                )
            )
            db.commit()

            re_eval = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[ref_dec_id]
            )[0]
            assert re_eval.status == "STALE_INVALIDATED"
            assert re_eval.invalidated_at is not None
            assert re_eval.invalidation_reason is not None
            assert "REF-NEW-PENDING" in re_eval.invalidation_reason
    finally:
        engine.dispose()


def test_same_key_stale_invalidation_on_revoked_approval_and_validation(
    tmp_path: Path,
) -> None:
    engine, factory, ref_dec_id, cn_dec_id = _setup_refund_and_cn_env(
        tmp_path, "same_key_stale.db"
    )
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8d1@apex.example.in"))
            assert approver is not None

            ready_ref, ready_cn = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[ref_dec_id, cn_dec_id]
            )
            assert ready_ref.status == "READY_FOR_EXECUTION"
            assert ready_cn.status == "READY_FOR_EXECUTION"

            # 1. Invalidate FinanceApproval on ref_dec without changing version/digest
            apr = db.scalar(
                select(FinanceApproval).where(
                    FinanceApproval.decision_id == ref_dec_id,
                    FinanceApproval.status == "active",
                )
            )
            assert apr is not None
            apr.status = "invalidated"

            # 2. Mark CatalystValidationResult non-current/INVALID on cn_dec without changing version/digest
            val = db.scalar(
                select(CatalystValidationResult).where(
                    CatalystValidationResult.decision_id == cn_dec_id,
                    CatalystValidationResult.is_current.is_(True),
                )
            )
            assert val is not None
            val.validation_outcome = "INVALID"
            db.commit()

            after_ref, after_cn = ExecutionPreparationService(db).prepare_intents(
                actor=approver, decision_ids=[ref_dec_id, cn_dec_id]
            )
            for item in (after_ref, after_cn):
                assert item.status == "STALE_INVALIDATED"
                assert item.invalidation_reason
                evt = db.scalar(
                    select(AuditEvent).where(
                        AuditEvent.entity_id == item.intent_id,
                        AuditEvent.event_type == "execution_intent.stale_invalidated",
                    )
                )
                assert evt is not None
    finally:
        engine.dispose()


def test_transactional_rollback_on_audit_failure_and_integrity_error_recovery(
    tmp_path: Path,
) -> None:
    engine, factory, ref_dec_id, _ = _setup_refund_and_cn_env(tmp_path, "rollback.db")
    try:
        # 1. Simulate AuditEvent persistence failure -> both ExecutionIntent and AuditEvent roll back
        def _fail_audit(_mapper, _conn, target):
            if target.entity_type == "execution_intent":
                raise RuntimeError("Simulated audit write failure")

        event.listen(AuditEvent, "before_insert", _fail_audit)
        try:
            with factory() as db:
                approver = db.scalar(select(User).where(User.email == "app.8d1@apex.example.in"))
                assert approver is not None
                with pytest.raises(RuntimeError, match="Simulated audit write failure"):
                    ExecutionPreparationService(db).prepare_intents(
                        actor=approver, decision_ids=[ref_dec_id]
                    )
                db.rollback()
                assert db.scalar(select(func.count(ExecutionIntent.id))) == 0
                assert (
                    db.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.entity_type == "execution_intent"
                        )
                    )
                    == 0
                )
        finally:
            event.remove(AuditEvent, "before_insert", _fail_audit)

        # 2. Simulate IntegrityError on commit -> 409 AppError, clean rollback, session still usable
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8d1@apex.example.in"))
            assert approver is not None
            with patch.object(
                db,
                "commit",
                side_effect=[None, IntegrityError("stmt", {}, Exception("uq_active"))],
            ):
                with pytest.raises(AppError) as exc_info:
                    ExecutionPreparationService(db).prepare_intents(
                        actor=approver, decision_ids=[ref_dec_id]
                    )
            assert exc_info.value.status_code == 409
            assert exc_info.value.code == "duplicate_execution_intent"
            # Session remains usable after rollback
            assert db.scalar(select(func.count(ExecutionIntent.id))) == 0
            assert (
                db.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.entity_type == "execution_intent"
                    )
                )
                == 0
            )
    finally:
        engine.dispose()


def test_init_db_idempotent_index_creation_on_existing_db_preserving_history(
    tmp_path: Path,
) -> None:
    engine, factory, ref_dec_id, _ = _setup_refund_and_cn_env(tmp_path, "existing_idx.db")
    try:
        with factory() as db:
            dec = db.scalar(
                select(DecisionRecommendation).where(
                    DecisionRecommendation.decision_id == ref_dec_id
                )
            )
            assert dec is not None
            db.add_all(
                [
                    ExecutionIntent(
                        intent_id="INT-HIST-STALE",
                        decision_pk=dec.id,
                        investigation_pk=dec.investigation_pk,
                        decision_id=dec.decision_id,
                        investigation_id=dec.investigation_id,
                        recommendation_version=dec.recommendation_version,
                        snapshot_digest=dec.snapshot_digest,
                        action_type=dec.recommended_action,
                        amount_paise=dec.estimated_amount_paise,
                        currency=dec.currency,
                        idempotency_key="hist-key-1",
                        status="STALE_INVALIDATED",
                    ),
                    ExecutionIntent(
                        intent_id="INT-HIST-CANCEL",
                        decision_pk=dec.id,
                        investigation_pk=dec.investigation_pk,
                        decision_id=dec.decision_id,
                        investigation_id=dec.investigation_id,
                        recommendation_version=dec.recommendation_version,
                        snapshot_digest=dec.snapshot_digest,
                        action_type=dec.recommended_action,
                        amount_paise=dec.estimated_amount_paise,
                        currency=dec.currency,
                        idempotency_key="hist-key-1",
                        status="CANCELLED",
                    ),
                ]
            )
            db.commit()

        # Simulate pre-8D existing DB where the partial unique index did not exist yet
        with engine.begin() as conn:
            conn.execute(
                text("DROP INDEX IF EXISTS uq_execution_intents_active_decision_idempotency")
            )

        # Re-run init_db twice idempotently
        init_db(target_engine=engine)
        init_db(target_engine=engine)

        with engine.connect() as conn:
            idx_sql = conn.execute(
                text(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type='index' AND name='uq_execution_intents_active_decision_idempotency'"
                )
            ).scalar()
            assert idx_sql is not None
            assert "WHERE status IN ('BLOCKED', 'READY_FOR_EXECUTION')" in idx_sql

        with factory() as db:
            statuses = set(
                db.scalars(select(ExecutionIntent.status)).all()
            )
            assert statuses == {"STALE_INVALIDATED", "CANCELLED"}
    finally:
        engine.dispose()
