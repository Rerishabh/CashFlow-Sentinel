from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.api.v1.executions import get_sandbox_execution_adapter
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine
from app.integrations.zoho.sandbox_adapter import ZohoSandboxExecutionAdapter
from app.integrations.zoho.sandbox_governance import (
    SandboxWriteGovernanceGuard,
    enforce_sandbox_write_gate,
    parse_allowed_sandbox_actions,
)
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager
from app.models.execution import ExecutionAttempt
from app.models.financial import Customer, Invoice, Payment
from app.models.governance import AuditEvent
from app.models.investigation import DecisionRecommendation
from app.models.user import User
from app.services.execution.dispatch_service import SandboxDispatchService
from app.services.execution.preparation_service import ExecutionPreparationService
from app.services.governance.approval_service import ApprovalService
from app.services.governance.validation_service import CatalystValidationService
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


def _base_settings(**overrides: object) -> Settings:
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


def _setup_ready_intent_8e5a3(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        approver = User(
            user_id="USR-8E5A3-APP",
            full_name="Finance Approver",
            email="app.8e5a3@apex.example.in",
            password_hash=hash_password("Approver123!"),
            role="FINANCE_APPROVER",
            is_active=True,
        )
        db.add(approver)
        cust = Customer(
            customer_code="CUST-8E5A3-1",
            name="Stage 8E5A3 Logistics",
            email="cust8e5a3@example.in",
            phone="+91-80-3030-0001",
        )
        db.add(cust)
        db.flush()
        inv = Invoice(
            invoice_number="INV-8E5A3-1",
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
                payment_reference="PAY-8E5A3-1",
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


@pytest.mark.parametrize(
    ("raw_actions", "expected"),
    [
        ("", frozenset()),
        ("  ", frozenset()),
        ("create_draft_credit_note", frozenset({"create_draft_credit_note"})),
        (
            "Credit_Note_Review, create_draft_credit_note ",
            frozenset({"credit_note_review", "create_draft_credit_note"}),
        ),
    ],
)
def test_parse_allowed_sandbox_actions_valid(
    raw_actions: str, expected: frozenset[str]
) -> None:
    assert parse_allowed_sandbox_actions(raw_actions) == expected


@pytest.mark.parametrize(
    "bad_actions",
    ["*", "credit_*", "create-draft", "123_bad", "a", "create draft"],
)
def test_parse_allowed_sandbox_actions_rejects_wildcards_and_malformed(
    bad_actions: str,
) -> None:
    with pytest.raises(AppError) as exc:
        parse_allowed_sandbox_actions(bad_actions)
    assert exc.value.code == "invalid_sandbox_allowed_actions"


@pytest.mark.parametrize(
    ("overrides", "action_type", "attempt_sandbox_mode", "expected_code"),
    [
        ({"zoho_sandbox_enabled": False}, "create_draft_credit_note", True, "sandbox_execution_disabled"),
        ({}, "create_draft_credit_note", False, "sandbox_execution_disabled"),
        ({"zoho_sandbox_write_enabled": False}, "create_draft_credit_note", True, "sandbox_write_disabled"),
        ({"zoho_sandbox_allowed_actions": ""}, "create_draft_credit_note", True, "sandbox_action_not_implemented"),
        ({"zoho_sandbox_allowed_actions": ""}, "credit_note_review", True, "sandbox_action_not_allowed"),
        ({"zoho_sandbox_allowed_actions": "*"}, "create_draft_credit_note", True, "invalid_sandbox_allowed_actions"),
        ({"zoho_sandbox_allowed_actions": "create_draft_credit_note"}, "create_draft", True, "sandbox_action_not_allowed"),
        ({"zoho_sandbox_allowed_actions": "create_draft_credit_note"}, "create_draft_credit_note_v2", True, "sandbox_action_not_allowed"),
        ({"zoho_sandbox_organization_id": ""}, "create_draft_credit_note", True, "invalid_zoho_sandbox_organization_id"),
    ],
)
def test_write_gate_blocks_before_oauth_and_http_transport(
    overrides: dict[str, object],
    action_type: str,
    attempt_sandbox_mode: bool,
    expected_code: str,
) -> None:
    oauth_calls = 0
    http_calls = 0

    def _oauth_handler(_r: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        oauth_calls += 1
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})

    def _http_handler(_r: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"code": 0})

    settings = _base_settings(**overrides)
    token_mgr = SandboxOAuthTokenManager(
        settings, transport=httpx.MockTransport(_oauth_handler)
    )
    http = SandboxBooksHttpTransport(
        settings, token_mgr, transport=httpx.MockTransport(_http_handler)
    )

    with pytest.raises(AppError) as exc_gate:
        enforce_sandbox_write_gate(
            settings=settings,
            action_type=action_type,
            attempt_sandbox_mode=attempt_sandbox_mode,
        )
    assert exc_gate.value.code == expected_code

    if attempt_sandbox_mode:
        with pytest.raises(AppError) as exc_http:
            http.request(
                method="POST",
                path="/creditnotes",
                json_body={"a": 1},
                action_type=action_type,
            )
        assert exc_http.value.code == expected_code

    assert oauth_calls == 0
    assert http_calls == 0


def test_write_gate_passes_only_when_explicitly_enabled_and_allowlisted() -> None:
    settings = _base_settings()
    org_id = enforce_sandbox_write_gate(
        settings=settings,
        action_type="credit_note_review",
        attempt_sandbox_mode=True,
    )
    assert org_id == "SBXORG123"


def test_dispatch_blocked_by_write_gate_never_touches_oauth_or_transport_and_audits(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e5a3(
        tmp_path, "dispatch_gate.db"
    )
    oauth_calls = 0
    transport_calls = 0

    def _oauth_handler(_r: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        oauth_calls += 1
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})

    def _transport(_payload: dict[str, object]) -> dict[str, object]:
        nonlocal transport_calls
        transport_calls += 1
        return {"status": "succeeded", "external_reference_id": "SHOULD-NOT-RUN"}

    try:
        # Intent action_type is 'refund_review', NOT in allowed_actions ('create_draft_credit_note')
        settings = _base_settings(zoho_sandbox_allowed_actions="create_draft_credit_note")
        _ = SandboxOAuthTokenManager(
            settings, transport=httpx.MockTransport(_oauth_handler)
        )
        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id=settings.zoho_sandbox_organization_id,
            transport=_transport,
            write_guard=SandboxWriteGovernanceGuard(settings),
        )

        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5a3@apex.example.in"))
            assert actor is not None
            with pytest.raises(AppError) as exc:
                SandboxDispatchService(db, adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc.value.code == "sandbox_action_not_allowed"
            assert oauth_calls == 0
            assert transport_calls == 0
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0
            evt = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_id == intent_id,
                    AuditEvent.event_type == "execution_dispatch.blocked_write_gate",
                )
            )
            assert evt is not None
            assert evt.outcome == "denied"
    finally:
        engine.dispose()


@pytest.mark.parametrize("bad_action", [None, "", "   ", 123])
def test_sandbox_http_transport_requires_non_empty_string_action_type(
    bad_action: object,
) -> None:
    oauth_calls = 0
    http_calls = 0

    def _oauth(_r: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        oauth_calls += 1
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})

    def _http(_r: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"code": 0})

    settings = _base_settings()
    token_mgr = SandboxOAuthTokenManager(settings, transport=httpx.MockTransport(_oauth))
    http = SandboxBooksHttpTransport(settings, token_mgr, transport=httpx.MockTransport(_http))

    with pytest.raises(AppError) as exc:
        http.request(
            method="GET",
            path="/creditnotes",
            action_type=bad_action,  # type: ignore[arg-type]
        )
    assert exc.value.code == "sandbox_action_not_allowed"
    assert oauth_calls == 0
    assert http_calls == 0


def test_adapter_without_write_guard_fails_closed_and_iterable_parsing(
    tmp_path: Path,
) -> None:
    # 1. Iterable parsing validation
    assert parse_allowed_sandbox_actions(
        ["Credit_Note_Review", " create_draft_credit_note "]
    ) == frozenset({"credit_note_review", "create_draft_credit_note"})

    for bad_iter in (["credit_note_review", None], [123], [["nested"]], None):
        with pytest.raises(AppError) as exc_iter:
            parse_allowed_sandbox_actions(bad_iter)  # type: ignore[arg-type]
        assert exc_iter.value.code == "invalid_sandbox_allowed_actions"

    # 2. ZohoSandboxExecutionAdapter with write_guard=None fails closed with 0 transport calls
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e5a3(
        tmp_path, "no_guard.db"
    )
    calls = 0

    def _transport(_p: dict[str, object]) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {"status": "succeeded", "external_reference_id": "SHOULD-NOT-RUN"}

    try:
        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id="SBXORG123",
            transport=_transport,
            write_guard=None,
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5a3@apex.example.in"))
            with pytest.raises(AppError) as exc_ng:
                SandboxDispatchService(db, adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc_ng.value.code == "sandbox_governance_missing"
            assert calls == 0
    finally:
        engine.dispose()


def test_get_sandbox_execution_adapter_never_falls_back_to_production_org_id() -> None:
    prod_fallback_settings = Settings(
        zoho_sandbox_enabled=True,
        zoho_sandbox_write_enabled=True,
        zoho_sandbox_allowed_actions="refund_review",
        zoho_sandbox_organization_id="",
        zoho_books_org_id="PRODORG999",
    )
    with patch("app.api.v1.executions.get_settings", return_value=prod_fallback_settings):
        adapter = get_sandbox_execution_adapter()
    assert adapter.organization_id == ""
    with pytest.raises(AppError) as exc:
        adapter.validate_write_gate(action_type="refund_review", attempt_sandbox_mode=True)
    assert exc.value.code == "invalid_zoho_sandbox_organization_id"


@pytest.mark.parametrize("bad_org", ["", "   ", "bad org!"])
def test_validate_sandbox_config_rejects_missing_or_invalid_org_id(
    bad_org: str,
) -> None:
    adapter = ZohoSandboxExecutionAdapter(
        sandbox_enabled=True,
        organization_id=bad_org,
        transport=lambda _p: {"status": "succeeded"},
        write_guard=SandboxWriteGovernanceGuard(_base_settings()),
    )
    with pytest.raises(AppError) as exc:
        adapter.validate_sandbox_config(attempt_sandbox_mode=True)
    assert exc.value.status_code == 422
    assert exc.value.code == "invalid_zoho_sandbox_organization_id"


def test_action_to_method_to_path_binding_enforced_before_oauth() -> None:
    oauth_calls = 0
    http_calls = 0

    def _oauth(_r: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        oauth_calls += 1
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})

    def _http(_r: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"code": 0})

    settings = _base_settings(
        zoho_sandbox_allowed_actions="credit_note_review,create_draft_credit_note"
    )
    token_mgr = SandboxOAuthTokenManager(settings, transport=httpx.MockTransport(_oauth))
    http = SandboxBooksHttpTransport(settings, token_mgr, transport=httpx.MockTransport(_http))

    # 1. POST /creditnotes with credit_note_review -> 403 sandbox_method_not_allowed_for_action
    with pytest.raises(AppError) as exc_post:
        http.request(
            method="POST",
            path="/creditnotes",
            action_type="credit_note_review",
            json_body={"a": 1},
        )
    assert exc_post.value.code == "sandbox_method_not_allowed_for_action"

    # 2. POST /creditnotes with create_draft_credit_note -> 409 sandbox_action_not_implemented
    #    both when present in AND when absent from ZOHO_SANDBOX_ALLOWED_ACTIONS
    for allowed in ("credit_note_review,create_draft_credit_note", "credit_note_review"):
        s_cdcn = _base_settings(zoho_sandbox_allowed_actions=allowed)
        http_cdcn = SandboxBooksHttpTransport(
            s_cdcn,
            SandboxOAuthTokenManager(s_cdcn, transport=httpx.MockTransport(_oauth)),
            transport=httpx.MockTransport(_http),
        )
        with pytest.raises(AppError) as exc_cdcn:
            http_cdcn.request(
                method="POST",
                path="/creditnotes",
                action_type="create_draft_credit_note",
                json_body={"a": 1},
            )
        assert exc_cdcn.value.code == "sandbox_action_not_implemented"

    # 3. Unrelated or extra-segment paths with credit_note_review -> 403 sandbox_path_not_allowed_for_action
    for bad_path in ("/bills", "/invoices", "/creditnotes/123/void", "/creditnotes/"):
        with pytest.raises(AppError) as exc_path:
            http.request(method="GET", path=bad_path, action_type="credit_note_review")
        assert exc_path.value.code == "sandbox_path_not_allowed_for_action"

    assert oauth_calls == 0
    assert http_calls == 0

    # 4. Valid GET /creditnotes and GET /creditnotes/CN-SBX-1 succeed
    res_list = http.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    res_detail = http.request(
        method="GET", path="/creditnotes/CN-SBX-1", action_type="credit_note_review"
    )
    assert res_list.status == "OK"
    assert res_detail.status == "OK"
    assert oauth_calls == 1
    assert http_calls == 2


def test_unregistered_allowlisted_action_rejected_before_oauth() -> None:
    oauth_calls = 0
    http_calls = 0

    def _oauth(_r: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        oauth_calls += 1
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})

    def _http(_r: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"code": 0})

    settings = _base_settings(zoho_sandbox_allowed_actions="refund_review")
    token_mgr = SandboxOAuthTokenManager(settings, transport=httpx.MockTransport(_oauth))
    http = SandboxBooksHttpTransport(settings, token_mgr, transport=httpx.MockTransport(_http))

    with pytest.raises(AppError) as exc:
        http.request(method="GET", path="/creditnotes", action_type="refund_review")
    assert exc.value.status_code == 403
    assert exc.value.code == "sandbox_action_not_allowed"
    assert oauth_calls == 0
    assert http_calls == 0


def test_dispatch_with_real_oauth_and_http_mocks_blocks_before_oauth(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_ready_intent_8e5a3(
        tmp_path, "e2e_gate.db"
    )
    oauth_calls = 0
    http_calls = 0

    def _oauth(_r: httpx.Request) -> httpx.Response:
        nonlocal oauth_calls
        oauth_calls += 1
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})

    def _http(_r: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={"code": 0})

    try:
        settings = _base_settings(zoho_sandbox_allowed_actions="create_draft_credit_note")
        token_mgr = SandboxOAuthTokenManager(
            settings, transport=httpx.MockTransport(_oauth)
        )
        http_client = SandboxBooksHttpTransport(
            settings, token_mgr, transport=httpx.MockTransport(_http)
        )

        def _http_backed_transport(payload: dict[str, object]) -> dict[str, object]:
            res = http_client.request(
                method="POST",
                path="/creditnotes",
                action_type=str(payload["action_type"]),
                json_body=payload,
            )
            return {"status": "succeeded" if res.status == "OK" else "failed"}

        adapter = ZohoSandboxExecutionAdapter(
            sandbox_enabled=True,
            organization_id=settings.zoho_sandbox_organization_id,
            transport=_http_backed_transport,
            write_guard=SandboxWriteGovernanceGuard(settings),
        )
        with factory() as db:
            actor = db.scalar(select(User).where(User.email == "app.8e5a3@apex.example.in"))
            with pytest.raises(AppError) as exc:
                SandboxDispatchService(db, adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=actor,
                )
            assert exc.value.code == "sandbox_action_not_allowed"
            assert oauth_calls == 0
            assert http_calls == 0
            assert db.scalar(select(func.count(ExecutionAttempt.id))) == 0
            evt = db.scalar(
                select(AuditEvent).where(
                    AuditEvent.entity_id == intent_id,
                    AuditEvent.event_type == "execution_dispatch.blocked_write_gate",
                )
            )
            assert evt is not None
    finally:
        engine.dispose()
