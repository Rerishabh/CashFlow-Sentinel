from collections.abc import Generator
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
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
from app.integrations.zoho.sandbox_credit_note import (
    DraftCreditNotePayloadBuilder,
    DraftCreditNoteRequest,
)
from app.integrations.zoho.sandbox_governance import SandboxWriteGovernanceGuard
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager
from app.main import create_app
from app.models.execution import ExecutionAttempt, ExecutionIntent, ExecutionRecoveryRecord
from app.models.financial import Customer, Dispute, Evidence, Invoice
from app.models.governance import AuditEvent, FinanceApproval
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.models.zoho import ZohoExternalMapping
from app.services.execution.dispatch_service import SandboxDispatchService
from app.services.execution.ledger_service import ExecutionLedgerService
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.execution.reconciliation_service import ExecutionReconciliationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.snapshot import compute_snapshot_digest
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _sbx_settings(**overrides: object) -> Settings:
    data: dict[str, object] = {
        "zoho_sandbox_enabled": True,
        "zoho_sandbox_write_enabled": True,
        "zoho_sandbox_allowed_actions": "credit_note_review,create_draft_credit_note",
        "zoho_sandbox_allowed_hosts": "sandbox-accounts.example.test,sandbox-books.example.test",
        "zoho_sandbox_accounts_url": "https://sandbox-accounts.example.test",
        "zoho_sandbox_books_api_base_url": "https://sandbox-books.example.test/api/v3",
        "zoho_sandbox_client_id": "sbx-client-1",
        "zoho_sandbox_client_secret": "sbx-secret-1",
        "zoho_sandbox_refresh_token": "sbx-refresh-1",
        "zoho_sandbox_organization_id": "SBXORG123",
    }
    data.update(overrides)
    return Settings(**data)


def _setup_draft_cn_env(tmp_path: Path, name: str, *, amount_paise: int = 12_345):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E5B-APP",
            full_name="Finance Approver",
            email="app.8e5b@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)

        cust = Customer(
            customer_code="CUST-8E5B-1",
            name="Stage 8E5B Logistics",
            email="cust8e5b@example.in",
            phone="+91-80-8585-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-8E5B-1",
            customer_id=cust.id,
            invoice_date=date(2026, 2, 1),
            due_date=date(2026, 2, 15),
            currency="INR",
            total_amount_paise=100_000,
            paid_amount_paise=0,
            outstanding_amount_paise=100_000,
            status="disputed",
        )
        db.add(inv)
        db.flush()

        dsp = Dispute(
            dispute_reference="DSP-8E5B-1",
            invoice_id=inv.id,
            customer_id=cust.id,
            dispute_type="billing_error",
            description="Verified dispute",
            disputed_amount_paise=amount_paise,
            status="open",
        )
        db.add(dsp)
        db.flush()

        db.add(
            Evidence(
                evidence_reference="EV-8E5B-1",
                invoice_id=inv.id,
                dispute_id=dsp.id,
                evidence_type="pod_document",
                source="warehouse",
                description="Signed POD",
                verified=True,
            )
        )
        db.add(
            ZohoExternalMapping(
                organization_id="SBXORG123",
                entity_type="customers",
                zoho_entity_id="ZOHO-CUST-888",
                local_reference="CUST-8E5B-1",
                external_status="active",
                is_deleted_in_zoho=False,
                fingerprint="fp-cust-1",
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 2, 20)).scan()
        InvestigationEngine(db).run()
        DecisionEngine(db).evaluate_all()

        dec = db.scalar(
            select(DecisionRecommendation).where(
                DecisionRecommendation.recommended_action == "credit_note_review"
            )
        )
        assert dec is not None
        dec.recommended_action = "create_draft_credit_note"
        dec.snapshot_digest = compute_snapshot_digest(
            decision_id=dec.decision_id,
            recommendation_version=dec.recommendation_version,
            recommended_action=dec.recommended_action,
            estimated_amount_paise=dec.estimated_amount_paise,
            currency=dec.currency,
            supporting_detection_ids=list(dec.supporting_detection_ids),
            supporting_evidence=list(dec.supporting_evidence),
        )
        db.commit()

        ApprovalService(db).approve_decision(decision_id=dec.decision_id, reviewer=approver)
        CatalystValidationService(db).run_validations(
            actor=approver, decision_ids=[dec.decision_id]
        )
        intent = ExecutionPreparationService(db).prepare_intents(
            actor=approver, decision_ids=[dec.decision_id]
        )[0]
        assert intent.status == "READY_FOR_EXECUTION"
        return engine, factory, intent.intent_id, intent.recommendation_version, intent.snapshot_digest


def test_customer_mapping_validation_and_forbidden_payload_fields(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(tmp_path, "map_8e5b.db")
    try:
        settings = _sbx_settings()
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            builder = DraftCreditNotePayloadBuilder(db, settings)

            # 1. Valid mapping + forbidden field rejected
            for forbidden in (
                {"status": "open"},
                {"send": True},
                {"creditnote_number": "CN-MANUAL-1"},
                {"ignore_auto_number_generation": True},
                {"invoices": [{"invoice_id": "1"}]},
                {"refund": True},
                {"void": True},
                {"email": "x@example.com"},
            ):
                with pytest.raises(AppError) as exc_forb:
                    builder.build(attempt=att, extra_overrides=forbidden)
                assert exc_forb.value.code == "invalid_draft_credit_note_payload"

            # 2. Ambiguous duplicate mapping (>1) -> fails closed
            db.add(
                ZohoExternalMapping(
                    organization_id="SBXORG123",
                    entity_type="customers",
                    zoho_entity_id="ZOHO-CUST-DUP",
                    local_reference="CUST-8E5B-1",
                    external_status="active",
                    is_deleted_in_zoho=False,
                    fingerprint="fp-cust-2",
                )
            )
            db.commit()
            with pytest.raises(AppError) as exc_dup:
                builder.build(attempt=att)
            assert exc_dup.value.code == "ambiguous_zoho_customer_mapping"

            # 3. Deleted / inactive / wrong-org mapping -> missing_zoho_customer_mapping
            for row in db.scalars(select(ZohoExternalMapping)).all():
                row.is_deleted_in_zoho = True
            db.add(
                ZohoExternalMapping(
                    organization_id="OTHER_ORG",
                    entity_type="customers",
                    zoho_entity_id="ZOHO-CUST-OTHER",
                    local_reference="CUST-8E5B-1",
                    external_status="active",
                    is_deleted_in_zoho=False,
                    fingerprint="fp-cust-other",
                )
            )
            db.commit()
            with pytest.raises(AppError) as exc_miss:
                builder.build(attempt=att)
            assert exc_miss.value.code == "missing_zoho_customer_mapping"
    finally:
        engine.dispose()


def test_decimal_serialization_and_draft_credit_note_outcomes(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(
        tmp_path, "exec_8e5b.db", amount_paise=12_345
    )
    try:
        captured_raw_bodies: list[bytes] = []

        def _make_adapter(books_handler):
            s = _sbx_settings()
            tok = SandboxOAuthTokenManager(
                s,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200, json={"access_token": "sbx-tok-1", "expires_in": 3600}
                    )
                ),
            )
            http = SandboxBooksHttpTransport(
                s, tok, transport=httpx.MockTransport(books_handler)
            )
            return ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="SBXORG123",
                transport=None,
                write_guard=SandboxWriteGovernanceGuard(s),
                http_transport=http,
                settings=s,
            )

        # 1. Valid 201 draft credit note -> SUCCEEDED + exact JSON number 123.45 + is_draft:true
        def _ok_books(request: httpx.Request) -> httpx.Response:
            captured_raw_bodies.append(request.content)
            return httpx.Response(
                201,
                json={
                    "code": 0,
                    "creditnote": {
                        "creditnote_id": "ZOHO-CN-SBX-101",
                        "creditnote_number": "CN-000101",
                        "status": "draft",
                    },
                },
            )

        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            att = SandboxDispatchService(db, _make_adapter(_ok_books)).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=actor,
            )
            assert att.status == "SUCCEEDED"
            assert att.external_reference_id == "ZOHO-CN-SBX-101"
            raw_text = captured_raw_bodies[0].decode("utf-8")
            assert '"rate":123.45' in raw_text
            assert '"is_draft":true' in raw_text
            assert "creditnote_number" not in raw_text
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("resp_factory", "expected_status"),
    [
        (
            lambda _r: httpx.Response(
                201,
                json={
                    "code": 0,
                    "creditnote": {
                        "creditnote_id": "ZOHO-CN-OPEN",
                        "creditnote_number": "CN-0002",
                        "status": "open",
                    },
                },
            ),
            "UNCERTAIN",
        ),
        (
            lambda _r: httpx.Response(
                201,
                json={
                    "code": 0,
                    "creditnote": {"creditnote_id": "ZOHO-CN-NONUM", "status": "draft"},
                },
            ),
            "UNCERTAIN",
        ),
        (
            lambda _r: httpx.Response(
                400, json={"code": 36005, "message": "Reference number already exists."}
            ),
            "UNCERTAIN",
        ),
        (lambda _r: httpx.Response(408, json={"message": "Request timeout"}), "UNCERTAIN"),
        (lambda _r: httpx.Response(429, json={"message": "Rate limited"}), "UNCERTAIN"),
        (
            lambda _r: httpx.Response(
                422, json={"code": 4, "message": "Invalid customer_id."}
            ),
            "FAILED",
        ),
    ],
)
def test_uncertain_and_rejected_classifications_and_read_only_reconciliation(
    tmp_path: Path, resp_factory, expected_status: str
) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(
        tmp_path, f"cls_{abs(hash(expected_status))}_{id(resp_factory)}.db"
    )
    try:
        s = _sbx_settings()
        tok = SandboxOAuthTokenManager(
            s,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200, json={"access_token": "sbx-tok", "expires_in": 3600}
                )
            ),
        )
        http = SandboxBooksHttpTransport(s, tok, transport=httpx.MockTransport(resp_factory))
        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="SBXORG123",
            transport=None,
            write_guard=SandboxWriteGovernanceGuard(s),
            http_transport=http,
            settings=s,
        )

        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            att = SandboxDispatchService(db, adapter).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=actor,
            )
            assert att.status == expected_status
            if expected_status == "UNCERTAIN":
                rec = db.scalar(select(ExecutionRecoveryRecord))
                assert rec is not None

                # Read-only GET /creditnotes reconciliation works even with zoho_sandbox_write_enabled=False
                ro_settings = _sbx_settings(zoho_sandbox_write_enabled=False)
                ro_http = SandboxBooksHttpTransport(
                    ro_settings,
                    SandboxOAuthTokenManager(
                        ro_settings,
                        transport=httpx.MockTransport(
                            lambda _r: httpx.Response(
                                200, json={"access_token": "ro-tok", "expires_in": 3600}
                            )
                        ),
                    ),
                    transport=httpx.MockTransport(
                        lambda _r: httpx.Response(
                            200,
                            json={
                                "code": 0,
                                "creditnotes": [
                                    {
                                        "creditnote_id": "ZOHO-CN-MATCH-1",
                                        "reference_number": intent_id,
                                        "customer_id": "ZOHO-CUST-888",
                                        "status": "draft",
                                        "currency_code": "INR",
                                        "total": "123.45",
                                    }
                                ],
                                "page_context": {"page": 1, "per_page": 200, "has_more_page": False},
                            },
                        )
                    ),
                )
                with patch(
                    "app.services.execution.reconciliation_service.get_settings",
                    return_value=ro_settings,
                ):
                    resolved = ExecutionReconciliationService(
                        db
                    ).reconcile_uncertain_from_sandbox(
                        attempt_id=att.attempt_id,
                        http_transport=ro_http,
                        actor=actor,
                    )
                assert resolved.status == "RECONCILED_SUCCEEDED"
                assert resolved.external_reference_id == "ZOHO-CN-MATCH-1"
    finally:
        engine.dispose()


def test_post_success_db_commit_failure_preserves_external_reference_and_fallback(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(
        tmp_path, "split_8e5b.db"
    )
    fb_file = tmp_path / "split_8e5b.jsonl"
    try:
        s = _sbx_settings()
        tok = SandboxOAuthTokenManager(
            s,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200, json={"access_token": "sbx-tok", "expires_in": 3600}
                )
            ),
        )
        http = SandboxBooksHttpTransport(
            s,
            tok,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    201,
                    json={
                        "code": 0,
                        "creditnote": {
                            "creditnote_id": "ZOHO-CN-SPLIT-77",
                            "creditnote_number": "CN-00077",
                            "status": "draft",
                        },
                    },
                )
            ),
        )
        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="SBXORG123",
            transport=None,
            write_guard=SandboxWriteGovernanceGuard(s),
            http_transport=http,
            settings=s,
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
                actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
                with pytest.raises(AppError) as exc:
                    SandboxDispatchService(
                        db, adapter, recovery_store={}, fallback_path=fb_file
                    ).dispatch(
                        intent_id=intent_id,
                        expected_version=ver,
                        expected_snapshot_digest=digest,
                        actor=actor,
                    )
                assert exc.value.code == "post_execution_db_recovery_failed"
                assert "ZOHO-CN-SPLIT-77" in fb_file.read_text(encoding="utf-8")
        finally:
            event.remove(AuditEvent, "before_insert", _fail_both)
            event.remove(ExecutionRecoveryRecord, "before_insert", _fail_both)
    finally:
        engine.dispose()


def _make_uncertain_attempt(tmp_path: Path, name: str):
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(tmp_path, name)
    s = _sbx_settings()
    tok = SandboxOAuthTokenManager(
        s,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        ),
    )
    http = SandboxBooksHttpTransport(
        s, tok, transport=httpx.MockTransport(lambda _r: httpx.Response(503, text="down"))
    )
    adapter = ZohoSandboxExecutionAdapter(
        sandbox_enabled=True,
        organization_id="SBXORG123",
        transport=None,
        write_guard=SandboxWriteGovernanceGuard(s),
        http_transport=http,
        settings=s,
    )
    with factory() as db:
        actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
        att = SandboxDispatchService(db, adapter).dispatch(
            intent_id=intent_id,
            expected_version=ver,
            expected_snapshot_digest=digest,
            actor=actor,
        )
        assert att.status == "UNCERTAIN"
        att_id = att.attempt_id
    return engine, factory, intent_id, att_id


def test_reconcile_pagination_page2_match_and_ro_write_disabled(tmp_path: Path) -> None:
    engine, factory, intent_id, att_id = _make_uncertain_attempt(tmp_path, "pg2_ok.db")
    try:
        methods_seen: list[str] = []

        def _handler(request: httpx.Request) -> httpx.Response:
            methods_seen.append(request.method)
            page = request.url.params.get("page")
            if page == "1":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "creditnotes": [],
                        "page_context": {"page": 1, "per_page": 200, "has_more_page": True},
                    },
                )
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "creditnotes": [
                        {
                            "creditnote_id": "ZOHO-CN-PG2",
                            "reference_number": intent_id,
                            "customer_id": "ZOHO-CUST-888",
                            "status": "draft",
                            "currency_code": "INR",
                            "total": "123.45",
                        }
                    ],
                    "page_context": {"page": 2, "per_page": 200, "has_more_page": False},
                },
            )

        ro_settings = _sbx_settings(zoho_sandbox_write_enabled=False)
        ro_http = SandboxBooksHttpTransport(
            ro_settings,
            SandboxOAuthTokenManager(
                ro_settings,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200, json={"access_token": "ro-tok", "expires_in": 3600}
                    )
                ),
            ),
            transport=httpx.MockTransport(_handler),
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            with patch(
                "app.services.execution.reconciliation_service.get_settings",
                return_value=ro_settings,
            ):
                resolved = ExecutionReconciliationService(db).reconcile_uncertain_from_sandbox(
                    attempt_id=att_id, http_transport=ro_http, actor=actor
                )
            assert resolved.status == "RECONCILED_SUCCEEDED"
            assert resolved.external_reference_id == "ZOHO-CN-PG2"
            assert methods_seen == ["GET", "GET"]
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "scenario",
    ["duplicate_across_pages", "zero_matches", "malformed_page_context", "missing_page_context_p2", "amount_mismatch", "non_inr_currency"],
)
def test_reconcile_keeps_uncertain_on_ambiguity_or_mismatch(
    tmp_path: Path, scenario: str
) -> None:
    engine, factory, intent_id, att_id = _make_uncertain_attempt(
        tmp_path, f"unc_{scenario}.db"
    )
    try:
        def _handler(request: httpx.Request) -> httpx.Response:
            page = request.url.params.get("page")
            if scenario == "duplicate_across_pages":
                cn_id = f"ZOHO-DUP-{page}"
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "creditnotes": [
                            {
                                "creditnote_id": cn_id,
                                "reference_number": intent_id,
                                "customer_id": "ZOHO-CUST-888",
                                "status": "draft",
                                "currency_code": "INR",
                                "total": "123.45",
                            }
                        ],
                        "page_context": {
                            "page": int(page),
                            "per_page": 200,
                            "has_more_page": page == "1",
                        },
                    },
                )
            if scenario == "zero_matches":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "creditnotes": [],
                        "page_context": {"page": 1, "per_page": 200, "has_more_page": False},
                    },
                )
            if scenario == "malformed_page_context":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "creditnotes": [],
                        "page_context": {"page": 1, "has_more_page": "yes"},
                    },
                )
            if scenario == "missing_page_context_p2":
                if page == "1":
                    return httpx.Response(
                        200,
                        json={
                            "code": 0,
                            "creditnotes": [],
                            "page_context": {"page": 1, "per_page": 200, "has_more_page": True},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "creditnotes": [
                            {
                                "creditnote_id": "ZOHO-CN-P2",
                                "reference_number": intent_id,
                                "customer_id": "ZOHO-CUST-888",
                                "status": "draft",
                                "currency_code": "INR",
                                "total": "123.45",
                            }
                        ],
                    },
                )
            total_val = "999.99" if scenario == "amount_mismatch" else "123.45"
            curr_val = "USD" if scenario == "non_inr_currency" else "INR"
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "creditnotes": [
                        {
                            "creditnote_id": "ZOHO-CN-BAD",
                            "reference_number": intent_id,
                            "customer_id": "ZOHO-CUST-888",
                            "status": "draft",
                            "currency_code": curr_val,
                            "total": total_val,
                        }
                    ],
                    "page_context": {"page": 1, "per_page": 200, "has_more_page": False},
                },
            )

        ro_settings = _sbx_settings(zoho_sandbox_write_enabled=False)
        ro_http = SandboxBooksHttpTransport(
            ro_settings,
            SandboxOAuthTokenManager(
                ro_settings,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200, json={"access_token": "ro-tok", "expires_in": 3600}
                    )
                ),
            ),
            transport=httpx.MockTransport(_handler),
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            with patch(
                "app.services.execution.reconciliation_service.get_settings",
                return_value=ro_settings,
            ):
                res = ExecutionReconciliationService(db).reconcile_uncertain_from_sandbox(
                    attempt_id=att_id, http_transport=ro_http, actor=actor
                )
            assert res.status == "UNCERTAIN"
    finally:
        engine.dispose()


def test_payload_builder_rejects_invalid_amounts_currencies_and_mismatches(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, _, _ = _setup_draft_cn_env(tmp_path, "builder_inv.db")
    try:
        settings = _sbx_settings()
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            att = ExecutionLedgerService(db).create_attempt(intent_id=intent_id, actor=actor)
            intent = db.get(ExecutionIntent, att.intent_pk)
            dec = db.get(DecisionRecommendation, intent.decision_pk)
            apr = db.get(FinanceApproval, intent.approval_pk)
            builder = DraftCreditNotePayloadBuilder(db, settings)

            # 1. Amount mismatch across attempt/intent/decision/approval
            att.amount_paise = 99_999
            with pytest.raises(AppError) as exc_mm:
                builder.build(attempt=att)
            assert exc_mm.value.code == "amount_integrity_mismatch"

            # 2. amount_paise = 0, None, -100
            for bad_amt in (0, None, -100):
                att.amount_paise = bad_amt
                intent.amount_paise = bad_amt
                dec.estimated_amount_paise = bad_amt
                apr.approved_amount_paise = bad_amt
                with pytest.raises(AppError) as exc_amt:
                    builder.build(attempt=att)
                assert exc_amt.value.code == "invalid_execution_amount"

            # 3. Non-INR currency
            att.amount_paise = 12_345
            intent.amount_paise = 12_345
            dec.estimated_amount_paise = 12_345
            apr.approved_amount_paise = 12_345
            att.currency = "USD"
            with pytest.raises(AppError) as exc_cur:
                builder.build(attempt=att)
            assert exc_cur.value.code == "unsupported_currency"
    finally:
        engine.dispose()


def test_dispatch_api_create_draft_credit_note_rbac_and_e2e(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(tmp_path, "api_8e5b.db")
    try:
        with factory() as db:
            db.add_all(
                [
                    User(
                        user_id="USR-8E5B-ADM",
                        full_name="Ops Admin",
                        email="adm.8e5b@apex.example.in",
                        password_hash=hash_password("AdminPass123!"),
                        role="OPS_ADMIN",
                        is_active=True,
                    ),
                    User(
                        user_id="USR-8E5B-SUP",
                        full_name="Support Agent",
                        email="sup.8e5b@apex.example.in",
                        password_hash=hash_password("Support123!"),
                        role="SUPPORT_AGENT",
                        is_active=True,
                    ),
                ]
            )
            db.commit()

        s = _sbx_settings()
        tok = SandboxOAuthTokenManager(
            s,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200, json={"access_token": "api-tok", "expires_in": 3600}
                )
            ),
        )
        http = SandboxBooksHttpTransport(
            s,
            tok,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    201,
                    json={
                        "code": 0,
                        "creditnote": {
                            "creditnote_id": "ZOHO-CN-API-1",
                            "creditnote_number": "CN-API-001",
                            "status": "draft",
                        },
                    },
                )
            ),
        )
        app = create_app()
        matching_routes = [
            r
            for r in app.routes
            if getattr(r, "path", None) == "/api/v1/executions/{attempt_id}/reconcile-sandbox"
            and "POST" in (getattr(r, "methods", None) or set())
        ]
        assert len(matching_routes) == 1

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_sandbox_execution_adapter] = (
            lambda: ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="SBXORG123",
                transport=None,
                write_guard=SandboxWriteGovernanceGuard(s),
                http_transport=http,
                settings=s,
            )
        )

        with TestClient(app) as client:
            for email, pw in (
                ("sup.8e5b@apex.example.in", "Support123!"),
                ("adm.8e5b@apex.example.in", "AdminPass123!"),
            ):
                tok_resp = client.post(
                    "/api/v1/auth/login", json={"email": email, "password": pw}
                )
                assert tok_resp.status_code == 200
                headers = {"Authorization": f"Bearer {tok_resp.json()['access_token']}"}
                denied = client.post(
                    "/api/v1/executions/dispatch",
                    json={
                        "intent_id": intent_id,
                        "recommendation_version": ver,
                        "snapshot_digest": digest,
                    },
                    headers=headers,
                )
                assert denied.status_code == 403

            app_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "app.8e5b@apex.example.in", "password": "Approver123!"},
            ).json()["access_token"]
            ok = client.post(
                "/api/v1/executions/dispatch",
                json={
                    "intent_id": intent_id,
                    "recommendation_version": ver,
                    "snapshot_digest": digest,
                },
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            assert ok.status_code == 200
            assert ok.json()["status"] == "SUCCEEDED"
            assert ok.json()["external_reference_id"] == "ZOHO-CN-API-1"
        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_sandbox_http_decodes_decimal_and_preserves_in_sanitize() -> None:
    s = _sbx_settings()
    tok = SandboxOAuthTokenManager(
        s,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"access_token": "tok-dec", "expires_in": 3600})
        ),
    )
    http = SandboxBooksHttpTransport(
        s,
        tok,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                content=b'{"code": 0, "creditnote": {"creditnote_id": "CN-DEC-1", "total": 123.45}}',
                headers={"Content-Type": "application/json"},
            )
        ),
    )
    resp = http.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert resp.status == "OK"
    assert isinstance(resp.payload, dict)
    total_val = resp.payload["creditnote"]["total"]
    assert isinstance(total_val, Decimal)
    assert total_val == Decimal("123.45")

    sanitized = http._sanitize_payload({"amount": Decimal("123.45"), "nested": [Decimal("0.01")]})
    assert isinstance(sanitized["amount"], Decimal)
    assert sanitized["amount"] == Decimal("123.45")
    assert isinstance(sanitized["nested"][0], Decimal)
    assert sanitized["nested"][0] == Decimal("0.01")


def test_reconcile_uncertain_from_sandbox_missing_page_in_page_context_stays_uncertain(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, _, _ = _setup_draft_cn_env(tmp_path, "nopg_8e5b.db")
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            attempt = ExecutionLedgerService(db).create_attempt(
                intent_id=intent_id,
                actor=approver,
            )
            attempt.status = "UNCERTAIN"
            db.commit()

            s = _sbx_settings(write_enabled=False, allowed_actions="credit_note_review")
            tok = SandboxOAuthTokenManager(
                s,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json={"access_token": "tok-pg", "expires_in": 3600})
                ),
            )
            http = SandboxBooksHttpTransport(
                s,
                tok,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200,
                        json={
                            "code": 0,
                            "creditnotes": [
                                {
                                    "creditnote_id": "CN-NOPG-1",
                                    "reference_number": intent_id,
                                    "customer_id": "ZOHO-CUST-888",
                                    "status": "draft",
                                    "currency_code": "INR",
                                    "total": "123.45",
                                }
                            ],
                            "page_context": {"has_more_page": False},
                        },
                    )
                ),
            )
            with patch("app.services.execution.reconciliation_service.get_settings", return_value=s):
                res = ExecutionReconciliationService(db).reconcile_uncertain_from_sandbox(
                    attempt_id=attempt.attempt_id,
                    http_transport=http,
                    actor=approver,
                )
            assert res.status == "UNCERTAIN"
            assert res.external_reference_id is None
    finally:
        engine.dispose()


def test_reconcile_uncertain_from_sandbox_conflicting_candidate_stays_uncertain(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, _, _ = _setup_draft_cn_env(tmp_path, "conf_8e5b.db")
    try:
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            attempt = ExecutionLedgerService(db).create_attempt(
                intent_id=intent_id,
                actor=approver,
            )
            attempt.status = "UNCERTAIN"
            db.commit()

            s = _sbx_settings(write_enabled=False, allowed_actions="credit_note_review")
            tok = SandboxOAuthTokenManager(
                s,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json={"access_token": "tok-cf", "expires_in": 3600})
                ),
            )
            http = SandboxBooksHttpTransport(
                s,
                tok,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(
                        200,
                        json={
                            "code": 0,
                            "creditnotes": [
                                {
                                    "creditnote_id": "CN-VALID-1",
                                    "reference_number": intent_id,
                                    "customer_id": "ZOHO-CUST-888",
                                    "status": "draft",
                                    "currency_code": "INR",
                                    "total": "123.45",
                                },
                                {
                                    "creditnote_id": "CN-CONFLICT-2",
                                    "reference_number": intent_id,
                                    "customer_id": "ZOHO-CUST-888",
                                    "status": "open",
                                    "currency_code": "INR",
                                    "total": "123.45",
                                },
                            ],
                            "page_context": {"page": 1, "per_page": 200, "has_more_page": False},
                        },
                    )
                ),
            )
            with patch("app.services.execution.reconciliation_service.get_settings", return_value=s):
                res = ExecutionReconciliationService(db).reconcile_uncertain_from_sandbox(
                    attempt_id=attempt.attempt_id,
                    http_transport=http,
                    actor=approver,
                )
            assert res.status == "UNCERTAIN"
            assert res.external_reference_id is None
    finally:
        engine.dispose()


def test_reconcile_sandbox_endpoint_rbac_and_end_to_end(tmp_path: Path) -> None:
    engine, factory, intent_id, _, _ = _setup_draft_cn_env(tmp_path, "api_rec_8e5b.db")
    try:
        with factory() as db:
            db.add_all(
                [
                    User(
                        user_id="USR-8E5B-ADM",
                        full_name="Ops Admin",
                        email="adm.8e5b@apex.example.in",
                        password_hash=hash_password("AdminPass123!"),
                        role="OPS_ADMIN",
                        is_active=True,
                    ),
                    User(
                        user_id="USR-8E5B-SUP",
                        full_name="Support Agent",
                        email="sup.8e5b@apex.example.in",
                        password_hash=hash_password("Support123!"),
                        role="SUPPORT_AGENT",
                        is_active=True,
                    ),
                ]
            )
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            attempt = ExecutionLedgerService(db).create_attempt(
                intent_id=intent_id,
                actor=approver,
            )
            attempt.status = "UNCERTAIN"
            db.commit()
            attempt_id = attempt.attempt_id

        s = _sbx_settings(write_enabled=False, allowed_actions="credit_note_review")
        tok = SandboxOAuthTokenManager(
            s,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(200, json={"access_token": "tok-api-rec", "expires_in": 3600})
            ),
        )
        http = SandboxBooksHttpTransport(
            s,
            tok,
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "creditnotes": [
                            {
                                "creditnote_id": "ZOHO-CN-RECON-API-1",
                                "reference_number": intent_id,
                                "customer_id": "ZOHO-CUST-888",
                                "status": "draft",
                                "currency_code": "INR",
                                "total": "123.45",
                            }
                        ],
                        "page_context": {"page": 1, "per_page": 200, "has_more_page": False},
                    },
                )
            ),
        )
        app = create_app()
        matching_routes = [
            r
            for r in app.routes
            if getattr(r, "path", None) == "/api/v1/executions/{attempt_id}/reconcile-sandbox"
            and "POST" in (getattr(r, "methods", None) or set())
        ]
        assert len(matching_routes) == 1

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_sandbox_execution_adapter] = (
            lambda: ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="SBXORG123",
                transport=None,
                write_guard=SandboxWriteGovernanceGuard(s),
                http_transport=http,
                settings=s,
            )
        )

        with TestClient(app) as client:
            for email, pw in (
                ("sup.8e5b@apex.example.in", "Support123!"),
                ("adm.8e5b@apex.example.in", "AdminPass123!"),
            ):
                tok_resp = client.post(
                    "/api/v1/auth/login", json={"email": email, "password": pw}
                )
                assert tok_resp.status_code == 200
                denied = client.post(
                    f"/api/v1/executions/{attempt_id}/reconcile-sandbox",
                    headers={"Authorization": f"Bearer {tok_resp.json()['access_token']}"},
                )
                assert denied.status_code == 403

            app_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "app.8e5b@apex.example.in", "password": "Approver123!"},
            ).json()["access_token"]
            with patch("app.services.execution.reconciliation_service.get_settings", return_value=s):
                ok = client.post(
                    f"/api/v1/executions/{attempt_id}/reconcile-sandbox",
                    headers={"Authorization": f"Bearer {app_tok}"},
                )
            assert ok.status_code == 200
            assert ok.json()["status"] == "RECONCILED_SUCCEEDED"
            assert ok.json()["external_reference_id"] == "ZOHO-CN-RECON-API-1"
        app.dependency_overrides.clear()
    finally:
        engine.dispose()
