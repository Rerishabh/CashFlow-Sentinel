import logging

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import AppError
from app.integrations.zoho.sandbox_http import (
    SandboxBooksHttpTransport,
    validate_sandbox_relative_path,
)
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager


def _sandbox_settings() -> Settings:
    return Settings(
        zoho_sandbox_enabled=True,
        zoho_sandbox_write_enabled=True,
        zoho_sandbox_allowed_actions="credit_note_review",
        zoho_sandbox_allowed_hosts="sandbox-accounts.example.test,sandbox-books.example.test",
        zoho_sandbox_accounts_url="https://sandbox-accounts.example.test",
        zoho_sandbox_books_api_base_url="https://sandbox-books.example.test/api/v3",
        zoho_sandbox_client_id="sbx-client-1",
        zoho_sandbox_client_secret="sbx-secret-never-leak",
        zoho_sandbox_refresh_token="sbx-refresh-never-leak",
        zoho_sandbox_organization_id="SBXORG123",
        zoho_sandbox_connect_timeout_seconds=2.5,
        zoho_sandbox_read_timeout_seconds=7.5,
    )


def _token_mgr(settings: Settings) -> SandboxOAuthTokenManager:
    return SandboxOAuthTokenManager(
        settings,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={"access_token": "sbx-access-token-never-leak", "expires_in": 3600},
            )
        ),
    )


@pytest.mark.parametrize(
    ("bad_base_url", "allowed", "expected_code"),
    [
        ("https://books.zoho.com/api/v3", "books.zoho.com", "production_zoho_host_forbidden"),
        ("https://books.zoho.in/api/v3", "books.zoho.in", "production_zoho_host_forbidden"),
        ("https://www.zohoapis.com/books/v3", "www.zohoapis.com", "production_zoho_host_forbidden"),
        ("https://evil.example.test/api/v3", "sandbox-books.example.test", "unallowlisted_sandbox_host"),
        ("http://sandbox-books.example.test/api/v3", "sandbox-books.example.test", "invalid_sandbox_url"),
    ],
)
def test_rejects_production_unallowlisted_and_non_https_base_urls(
    bad_base_url: str, allowed: str, expected_code: str
) -> None:
    settings = _sandbox_settings()
    settings.zoho_sandbox_books_api_base_url = bad_base_url
    settings.zoho_sandbox_allowed_hosts = f"sandbox-accounts.example.test,{allowed}"

    http = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )
    with pytest.raises(AppError) as exc:
        http.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert exc.value.code == expected_code


@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        "creditnotes",
        "//evil.example.test/creditnotes",
        "https://evil.example.test/creditnotes",
        "/../secret",
        "/creditnotes/%2e%2e/secret",
        "/creditnotes/%252e%252e/secret",
        "/creditnotes?organization_id=OTHER",
        "/creditnotes#frag",
        "/credit notes",
    ],
)
def test_rejects_invalid_relative_paths(bad_path: str) -> None:
    with pytest.raises(AppError) as exc:
        validate_sandbox_relative_path(bad_path)
    assert exc.value.code == "invalid_sandbox_path"


@pytest.mark.parametrize("bad_method", ["DELETE", "PUT", "PATCH", "HEAD", "OPTIONS"])
def test_rejects_disallowed_http_methods(bad_method: str) -> None:
    settings = _sandbox_settings()
    http = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={})),
    )
    with pytest.raises(AppError) as exc:
        http.request(method=bad_method, path="/creditnotes", action_type="credit_note_review")
    assert exc.value.code == "disallowed_sandbox_http_method"


@pytest.mark.parametrize("redirect_code", [301, 302, 307])
def test_redirects_never_followed_and_marked_uncertain(redirect_code: int) -> None:
    calls = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(redirect_code, headers={"Location": "https://evil.example.test"})

    settings = _sandbox_settings()
    http = SandboxBooksHttpTransport(
        settings, _token_mgr(settings), transport=httpx.MockTransport(_handler)
    )
    res = http.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res.status == "UNCERTAIN"
    assert res.http_status == redirect_code
    assert calls == 1


@pytest.mark.parametrize(
    "exc_to_raise",
    [httpx.ReadTimeout("read timed out"), httpx.ConnectError("connect failed")],
)
def test_timeouts_and_connect_errors_return_uncertain_with_zero_retries(
    exc_to_raise: httpx.HTTPError,
) -> None:
    calls = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise exc_to_raise

    settings = _sandbox_settings()
    http = SandboxBooksHttpTransport(
        settings, _token_mgr(settings), transport=httpx.MockTransport(_handler)
    )
    res = http.request(
        method="GET",
        path="/creditnotes",
        action_type="credit_note_review",
    )
    assert res.status == "UNCERTAIN"
    assert res.http_status is None
    assert calls == 1


@pytest.mark.parametrize("http_5xx", [500, 502, 503])
def test_5xx_returns_uncertain_with_zero_retries(http_5xx: int) -> None:
    calls = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(http_5xx, text="Upstream failure")

    settings = _sandbox_settings()
    http = SandboxBooksHttpTransport(
        settings, _token_mgr(settings), transport=httpx.MockTransport(_handler)
    )
    res = http.request(
        method="GET",
        path="/creditnotes",
        action_type="credit_note_review",
    )
    assert res.status == "UNCERTAIN"
    assert res.http_status == http_5xx
    assert calls == 1


def test_2xx_body_validation_and_valid_json_object_ok() -> None:
    settings = _sandbox_settings()

    # Non-JSON 200 -> UNCERTAIN
    http_text = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, text="not-json")),
    )
    assert http_text.request(method="GET", path="/creditnotes", action_type="credit_note_review").status == "UNCERTAIN"

    # Empty 201 -> UNCERTAIN
    http_empty = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(lambda _r: httpx.Response(201, content=b"")),
    )
    assert http_empty.request(method="GET", path="/creditnotes", action_type="credit_note_review").status == "UNCERTAIN"

    # Non-object JSON 200 -> UNCERTAIN
    http_list = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=["not-dict"])),
    )
    assert http_list.request(method="GET", path="/creditnotes", action_type="credit_note_review").status == "UNCERTAIN"

    # Valid JSON object -> OK + verifies org_id, auth header, idempotency header
    def _ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["organization_id"] == "SBXORG123"
        assert request.headers["Authorization"] == "Zoho-oauthtoken sbx-access-token-never-leak"
        assert request.headers["X-Idempotency-Key"] == "idem-123"
        return httpx.Response(201, json={"code": 0, "creditnote": {"creditnote_id": "CN-SBX-1"}})

    http_ok = SandboxBooksHttpTransport(
        settings, _token_mgr(settings), transport=httpx.MockTransport(_ok_handler)
    )
    res = http_ok.request(
        method="GET",
        path="/creditnotes/CN-SBX-1",
        action_type="credit_note_review",
        idempotency_key="idem-123",
    )
    assert res.status == "OK"
    assert res.http_status == 201
    assert res.payload == {"code": 0, "creditnote": {"creditnote_id": "CN-SBX-1"}}


@pytest.mark.parametrize("http_4xx", [400, 401, 403, 422])
def test_4xx_returns_rejected_and_redacts_secrets_and_tokens(
    http_4xx: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    settings = _sandbox_settings()

    def _err_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            http_4xx,
            json={
                "message": (
                    "Rejected Authorization: Zoho-oauthtoken sbx-access-token-never-leak "
                    "secret=sbx-secret-never-leak refresh=sbx-refresh-never-leak"
                )
            },
        )

    http = SandboxBooksHttpTransport(
        settings, _token_mgr(settings), transport=httpx.MockTransport(_err_handler)
    )
    res = http.request(
        method="GET",
        path="/creditnotes",
        action_type="credit_note_review",
    )
    assert res.status == "REJECTED"
    assert res.http_status == http_4xx
    for forbidden in (
        "sbx-access-token-never-leak",
        "sbx-secret-never-leak",
        "sbx-refresh-never-leak",
    ):
        assert forbidden not in res.sanitized_message
        assert forbidden not in caplog.text


def test_malicious_4xx_non_json_and_nested_2xx_payload_sanitization(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    settings = _sandbox_settings()

    # 1. Non-JSON 400 with raw secrets in body -> raw body never echoed or logged
    http_html = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                400,
                text="<html>RAW_SECRET_LEAK sbx-access-token-never-leak</html>",
            )
        ),
    )
    res_html = http_html.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res_html.status == "UNCERTAIN"
    assert "RAW_SECRET_LEAK" not in res_html.sanitized_message
    assert "sbx-access-token-never-leak" not in res_html.sanitized_message
    assert "RAW_SECRET_LEAK" not in caplog.text

    # 2. Malicious 422 JSON with Bearer/Authorization/token values -> redacted
    http_json_err = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                422,
                json={"message": "Authorization=xyz123 Bearer abc999"},
            )
        ),
    )
    res_json_err = http_json_err.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res_json_err.status == "REJECTED"
    assert "xyz123" not in res_json_err.sanitized_message
    assert "abc999" not in res_json_err.sanitized_message

    # 3. 200 OK JSON with nested sensitive fields in dicts & arrays -> redacted while preserving business fields
    http_ok = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "code": 0,
                    "creditnote": {"creditnote_id": "CN-SBX-55", "status": "draft"},
                    "debug": {
                        "Authorization": "Zoho-oauthtoken sbx-access-token-never-leak",
                        "nested": [
                            {"refresh_token": "sbx-refresh-never-leak"},
                            {"note": "Echo Zoho-oauthtoken sbx-access-token-never-leak"},
                        ],
                    },
                },
            )
        ),
    )
    res_ok = http_ok.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res_ok.status == "OK"
    assert res_ok.payload is not None
    assert res_ok.payload["creditnote"] == {"creditnote_id": "CN-SBX-55", "status": "draft"}
    assert res_ok.payload["debug"]["Authorization"] == "[REDACTED]"
    assert res_ok.payload["debug"]["nested"][0]["refresh_token"] == "[REDACTED]"
    assert "sbx-access-token-never-leak" not in str(res_ok.payload)
    assert "sbx-refresh-never-leak" not in str(res_ok.payload)


def test_invalid_inputs_zero_outbound_calls_org_override_blocked_and_timeouts() -> None:
    calls = 0
    captured_timeouts: list[object] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        captured_timeouts.append(request.extensions.get("timeout"))
        assert request.url.params["organization_id"] == "SBXORG123"
        assert request.url.params["page"] == "2"
        return httpx.Response(200, json={"code": 0})

    # Invalid base URL, path, method, and org ID all make ZERO outbound Books calls
    bad_url_settings = _sandbox_settings()
    bad_url_settings.zoho_sandbox_books_api_base_url = "https://books.zoho.com/api/v3"
    http_bad_url = SandboxBooksHttpTransport(
        bad_url_settings, _token_mgr(bad_url_settings), transport=httpx.MockTransport(_handler)
    )
    with pytest.raises(AppError):
        http_bad_url.request(method="GET", path="/creditnotes", action_type="credit_note_review")

    good_settings = _sandbox_settings()
    http_good = SandboxBooksHttpTransport(
        good_settings, _token_mgr(good_settings), transport=httpx.MockTransport(_handler)
    )
    with pytest.raises(AppError):
        http_good.request(method="GET", path="/../evil", action_type="credit_note_review")
    with pytest.raises(AppError):
        http_good.request(method="DELETE", path="/creditnotes", action_type="credit_note_review")

    bad_org_settings = _sandbox_settings()
    bad_org_settings.zoho_sandbox_organization_id = "bad org!"
    http_bad_org = SandboxBooksHttpTransport(
        bad_org_settings, _token_mgr(good_settings), transport=httpx.MockTransport(_handler)
    )
    with pytest.raises(AppError):
        http_bad_org.request(method="GET", path="/creditnotes", action_type="credit_note_review")

    assert calls == 0

    # Caller-supplied organization_id cannot override configured sandbox org ID, and timeouts match
    res = http_good.request(
        method="GET",
        path="/creditnotes",
        action_type="credit_note_review",
        params={"organization_id": "ATTACKER_ORG", "page": "2"},
    )
    assert res.status == "OK"
    assert calls == 1
    assert captured_timeouts[0] == {
        "connect": 2.5,
        "read": 7.5,
        "write": 2.5,
        "pool": 2.5,
    }


@pytest.mark.parametrize(
    ("header_or_assignment", "secret_val"),
    [
        ("Authorization: Zoho-oauthtoken TOP_ZOHO_SECRET", "TOP_ZOHO_SECRET"),
        ("Authorization: Bearer TOP_BEARER_SECRET", "TOP_BEARER_SECRET"),
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("Authorization=TOP_EQ_SECRET", "TOP_EQ_SECRET"),
        ("client_secret=CS_ASSIGN_SECRET", "CS_ASSIGN_SECRET"),
        ("refresh_token=RT_ASSIGN_SECRET", "RT_ASSIGN_SECRET"),
    ],
)
def test_authorization_variants_and_secret_assignments_redacted_everywhere(
    header_or_assignment: str,
    secret_val: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    settings = _sandbox_settings()

    # 1. Inside 200 OK nested JSON string values (preserving creditnote_id, status, code, business text)
    http_ok = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "code": 0,
                    "creditnote": {
                        "creditnote_id": "CN-SBX-77",
                        "status": "draft",
                        "notes": f"Credit note created; {header_or_assignment}",
                    },
                    "nested": [{"info": f"detail {header_or_assignment}"}],
                },
            )
        ),
    )
    res_ok = http_ok.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res_ok.status == "OK"
    assert res_ok.payload is not None
    assert res_ok.payload["code"] == 0
    assert res_ok.payload["creditnote"]["creditnote_id"] == "CN-SBX-77"
    assert res_ok.payload["creditnote"]["status"] == "draft"
    assert "Credit note created;" in res_ok.payload["creditnote"]["notes"]
    assert secret_val not in str(res_ok.payload)
    assert secret_val not in caplog.text

    # 2. Inside 422 REJECTED error message
    http_err = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(422, json={"message": f"Failed: {header_or_assignment}"})
        ),
    )
    res_err = http_err.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res_err.status == "REJECTED"
    assert secret_val not in res_err.sanitized_message
    assert secret_val not in caplog.text


def test_normalized_sensitive_keys_redacted_while_business_fields_preserved() -> None:
    settings = _sandbox_settings()
    http_ok = SandboxBooksHttpTransport(
        settings,
        _token_mgr(settings),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200,
                json={
                    "code": 0,
                    "status": "draft",
                    "creditnote_id": "CN-SBX-88",
                    "customer_id": "CUST-99",
                    "invoice_number": "INV-1001",
                    "accessToken": "raw-camel-access",
                    "refreshToken": "raw-camel-refresh",
                    "clientSecret": "raw-camel-secret",
                    "access-token": "raw-kebab-access",
                    "authorizationHeader": "raw-auth-header",
                    "apiKey": "raw-api-key",
                    "X-Auth-Token": "raw-x-auth",
                },
            )
        ),
    )
    res = http_ok.request(method="GET", path="/creditnotes", action_type="credit_note_review")
    assert res.status == "OK"
    assert res.payload is not None
    assert res.payload["code"] == 0
    assert res.payload["status"] == "draft"
    assert res.payload["creditnote_id"] == "CN-SBX-88"
    assert res.payload["customer_id"] == "CUST-99"
    assert res.payload["invoice_number"] == "INV-1001"
    for k in (
        "accessToken",
        "refreshToken",
        "clientSecret",
        "access-token",
        "authorizationHeader",
        "apiKey",
        "X-Auth-Token",
    ):
        assert res.payload[k] == "[REDACTED]"
