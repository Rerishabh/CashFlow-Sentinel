import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.exceptions import AppError
from app.integrations.zoho.sandbox_adapter import ZohoSandboxExecutionAdapter
from app.integrations.zoho.sandbox_credit_note import (
    DraftCreditNoteLineItem,
    DraftCreditNotePayloadBuilder,
    DraftCreditNoteRequest,
)
from app.integrations.zoho.sandbox_governance import SandboxWriteGovernanceGuard
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager
from app.models.user import User
from app.services.execution.dispatch_service import SandboxDispatchService
from tests.test_sandbox_credit_note_8e5b import _sbx_settings, _setup_draft_cn_env


def test_default_empty_gst_settings_emit_zero_gst_keys_and_preserve_extra_forbid(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(tmp_path, "gst_default.db")
    try:
        s = _sbx_settings()
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            oauth_calls = [0]
            captured_bodies: list[bytes] = []

            tok = SandboxOAuthTokenManager(
                s,
                transport=httpx.MockTransport(
                    lambda _r: (
                        oauth_calls.__setitem__(0, oauth_calls[0] + 1)
                        or httpx.Response(200, json={"access_token": "tok-1", "expires_in": 3600})
                    )
                ),
            )

            def _books_handler(req: httpx.Request) -> httpx.Response:
                captured_bodies.append(req.content)
                return httpx.Response(
                    201,
                    json={
                        "code": 0,
                        "creditnote": {
                            "creditnote_id": "ZOHO-CN-DEF-1",
                            "creditnote_number": "CN-DEF-001",
                            "status": "draft",
                        },
                    },
                )

            http = SandboxBooksHttpTransport(s, tok, transport=httpx.MockTransport(_books_handler))
            adapter = ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="SBXORG123",
                transport=None,
                write_guard=SandboxWriteGovernanceGuard(s),
                http_transport=http,
                settings=s,
            )
            attempt = SandboxDispatchService(db, adapter=adapter).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=approver,
            )
            assert attempt.status == "SUCCEEDED"
            assert len(captured_bodies) == 1
            sent = json.loads(captured_bodies[0].decode("utf-8"))
            assert "gst_treatment" not in sent
            assert "gst_no" not in sent
            assert "place_of_supply" not in sent
            assert "tax_id" not in sent["line_items"][0]
            assert "hsn_or_sac" not in sent["line_items"][0]

            with pytest.raises(ValidationError):
                DraftCreditNoteRequest.model_validate({**sent, "unexpected_field": "x"})
            with pytest.raises(ValidationError):
                DraftCreditNoteLineItem.model_validate(
                    {**sent["line_items"][0], "unexpected_line_field": "x"}
                )
    finally:
        engine.dispose()


def test_valid_customer_matched_business_gst_serializes_and_succeeds(tmp_path: Path) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(tmp_path, "gst_biz.db")
    try:
        s = _sbx_settings(
            zoho_sandbox_gst_customer_code="CUST-8E5B-1",
            zoho_sandbox_gst_treatment="business_gst",
            zoho_sandbox_gst_no="29ABCDE1234F1Z5",
            zoho_sandbox_place_of_supply="KA",
            zoho_sandbox_tax_id="TAX-IGST-18",
            zoho_sandbox_hsn_or_sac="996511",
        )
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            captured_bodies: list[bytes] = []

            tok = SandboxOAuthTokenManager(
                s,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json={"access_token": "tok-gst", "expires_in": 3600})
                ),
            )
            http = SandboxBooksHttpTransport(
                s,
                tok,
                transport=httpx.MockTransport(
                    lambda req: (
                        captured_bodies.append(req.content)
                        or httpx.Response(
                            201,
                            json={
                                "code": 0,
                                "creditnote": {
                                    "creditnote_id": "ZOHO-CN-GST-1",
                                    "creditnote_number": "CN-GST-001",
                                    "status": "draft",
                                },
                            },
                        )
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
            attempt = SandboxDispatchService(db, adapter=adapter).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=approver,
            )
            assert attempt.status == "SUCCEEDED"
            sent = json.loads(captured_bodies[0].decode("utf-8"))
            assert sent["gst_treatment"] == "business_gst"
            assert sent["gst_no"] == "29ABCDE1234F1Z5"
            assert sent["place_of_supply"] == "KA"
            assert sent["line_items"][0]["tax_id"] == "TAX-IGST-18"
            assert sent["line_items"][0]["hsn_or_sac"] == "996511"
    finally:
        engine.dispose()


@pytest.mark.parametrize("treatment", ["consumer", "business_none", "overseas"])
def test_valid_non_gstin_treatments_succeed_without_gst_no(
    tmp_path: Path, treatment: str
) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(
        tmp_path, f"gst_{treatment}.db"
    )
    try:
        s = _sbx_settings(
            zoho_sandbox_gst_customer_code="CUST-8E5B-1",
            zoho_sandbox_gst_treatment=treatment,
            zoho_sandbox_gst_no="",
            zoho_sandbox_place_of_supply="MH",
        )
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            captured_bodies: list[bytes] = []
            tok = SandboxOAuthTokenManager(
                s,
                transport=httpx.MockTransport(
                    lambda _r: httpx.Response(200, json={"access_token": "tok-ng", "expires_in": 3600})
                ),
            )
            http = SandboxBooksHttpTransport(
                s,
                tok,
                transport=httpx.MockTransport(
                    lambda req: (
                        captured_bodies.append(req.content)
                        or httpx.Response(
                            201,
                            json={
                                "code": 0,
                                "creditnote": {
                                    "creditnote_id": f"ZOHO-CN-{treatment}",
                                    "creditnote_number": f"CN-{treatment}",
                                    "status": "draft",
                                },
                            },
                        )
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
            attempt = SandboxDispatchService(db, adapter=adapter).dispatch(
                intent_id=intent_id,
                expected_version=ver,
                expected_snapshot_digest=digest,
                actor=approver,
            )
            assert attempt.status == "SUCCEEDED"
            sent = json.loads(captured_bodies[0].decode("utf-8"))
            assert sent["gst_treatment"] == treatment
            assert "gst_no" not in sent
            assert sent["place_of_supply"] == "MH"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "case_name,gst_overrides",
    [
        (
            "customer_mismatch",
            {
                "zoho_sandbox_gst_customer_code": "OTHER-CUST-999",
                "zoho_sandbox_gst_treatment": "consumer",
            },
        ),
        (
            "global_gst_without_customer_code",
            {
                "zoho_sandbox_gst_customer_code": "",
                "zoho_sandbox_gst_treatment": "consumer",
            },
        ),
        (
            "customer_code_without_treatment",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "",
            },
        ),
        (
            "business_gst_missing_gst_no",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "business_gst",
                "zoho_sandbox_gst_no": "",
            },
        ),
        (
            "consumer_with_gst_no",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "consumer",
                "zoho_sandbox_gst_no": "29ABCDE1234F1Z5",
            },
        ),
        (
            "unsupported_gst_treatment",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "sez_exempt",
            },
        ),
        (
            "malformed_gst_no",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "business_gst",
                "zoho_sandbox_gst_no": "INVALID-GSTIN",
            },
        ),
        (
            "malformed_place_of_supply",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "consumer",
                "zoho_sandbox_place_of_supply": "Karnataka",
            },
        ),
        (
            "malformed_hsn_or_sac",
            {
                "zoho_sandbox_gst_customer_code": "CUST-8E5B-1",
                "zoho_sandbox_gst_treatment": "consumer",
                "zoho_sandbox_hsn_or_sac": "99A5",
            },
        ),
    ],
)
def test_invalid_gst_config_fails_closed_before_oauth_and_http(
    tmp_path: Path, case_name: str, gst_overrides: dict[str, object]
) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(
        tmp_path, f"gst_fail_{case_name}.db"
    )
    try:
        s = _sbx_settings(**gst_overrides)
        oauth_calls = [0]
        http_calls = [0]

        tok = SandboxOAuthTokenManager(
            s,
            transport=httpx.MockTransport(
                lambda _r: (
                    oauth_calls.__setitem__(0, oauth_calls[0] + 1)
                    or httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
                )
            ),
        )
        http = SandboxBooksHttpTransport(
            s,
            tok,
            transport=httpx.MockTransport(
                lambda _r: (
                    http_calls.__setitem__(0, http_calls[0] + 1)
                    or httpx.Response(201, json={"code": 0})
                )
            ),
        )
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            adapter = ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="SBXORG123",
                transport=None,
                write_guard=SandboxWriteGovernanceGuard(s),
                http_transport=http,
                settings=s,
            )
            with pytest.raises(AppError) as exc:
                SandboxDispatchService(db, adapter=adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=approver,
                )
            assert exc.value.status_code == 422
            assert exc.value.code == "invalid_sandbox_gst_config"
            assert oauth_calls[0] == 0
            assert http_calls[0] == 0
    finally:
        engine.dispose()


def test_write_disabled_still_blocks_post_creditnotes_with_valid_gst_config(
    tmp_path: Path,
) -> None:
    engine, factory, intent_id, ver, digest = _setup_draft_cn_env(tmp_path, "gst_wdis.db")
    try:
        s = _sbx_settings(
            zoho_sandbox_write_enabled=False,
            zoho_sandbox_gst_customer_code="CUST-8E5B-1",
            zoho_sandbox_gst_treatment="business_gst",
            zoho_sandbox_gst_no="29ABCDE1234F1Z5",
            zoho_sandbox_place_of_supply="KA",
        )
        oauth_calls = [0]
        http_calls = [0]

        tok = SandboxOAuthTokenManager(
            s,
            transport=httpx.MockTransport(
                lambda _r: (
                    oauth_calls.__setitem__(0, oauth_calls[0] + 1)
                    or httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
                )
            ),
        )
        http = SandboxBooksHttpTransport(
            s,
            tok,
            transport=httpx.MockTransport(
                lambda _r: (
                    http_calls.__setitem__(0, http_calls[0] + 1)
                    or httpx.Response(201, json={"code": 0})
                )
            ),
        )
        with factory() as db:
            approver = db.scalar(select(User).where(User.email == "app.8e5b@apex.example.in"))
            adapter = ZohoSandboxExecutionAdapter(
                sandbox_enabled=True,
                organization_id="SBXORG123",
                transport=None,
                write_guard=SandboxWriteGovernanceGuard(s),
                http_transport=http,
                settings=s,
            )
            with pytest.raises(AppError) as exc:
                SandboxDispatchService(db, adapter=adapter).dispatch(
                    intent_id=intent_id,
                    expected_version=ver,
                    expected_snapshot_digest=digest,
                    actor=approver,
                )
            assert exc.value.status_code == 409
            assert exc.value.code == "sandbox_write_disabled"
            assert oauth_calls[0] == 0
            assert http_calls[0] == 0
    finally:
        engine.dispose()
