import logging

import httpx
import pytest

from app.core.config import Settings
from app.core.exceptions import AppError
from app.integrations.zoho.sandbox_oauth import (
    SandboxOAuthTokenManager,
    validate_sandbox_url,
)


def _valid_sandbox_settings() -> Settings:
    return Settings(
        zoho_sandbox_enabled=True,
        zoho_sandbox_allowed_hosts="sandbox-accounts.example.test,sandbox-books.example.test",
        zoho_sandbox_accounts_url="https://sandbox-accounts.example.test",
        zoho_sandbox_books_api_base_url="https://sandbox-books.example.test/books/v3",
        zoho_sandbox_client_id="sbx-client-1",
        zoho_sandbox_client_secret="sbx-secret-never-log",
        zoho_sandbox_refresh_token="sbx-refresh-never-log",
        zoho_sandbox_organization_id="SBXORG123",
    )


def test_fail_closed_when_sandbox_missing_or_only_production_populated() -> None:
    with pytest.raises(AppError) as exc_off:
        SandboxOAuthTokenManager(Settings()).get_access_token()
    assert exc_off.value.code == "sandbox_execution_disabled"

    prod_only = Settings(
        zoho_sandbox_enabled=True,
        zoho_integration_enabled=True,
        zoho_region="in",
        zoho_accounts_url="https://accounts.zoho.in",
        zoho_books_api_base_url="https://books.zoho.in/api/v3",
        zoho_books_org_id="PRODORG999",
        zoho_client_id="prod-client",
        zoho_client_secret="prod-secret",
        zoho_refresh_token="prod-refresh",
    )
    with pytest.raises(AppError) as exc_org:
        SandboxOAuthTokenManager(prod_only).get_access_token()
    assert exc_org.value.code == "invalid_zoho_sandbox_organization_id"

    prod_only.zoho_sandbox_organization_id = "SBXORG123"
    with pytest.raises(AppError) as exc_creds:
        SandboxOAuthTokenManager(prod_only).get_access_token()
    assert exc_creds.value.code == "missing_sandbox_oauth_credentials"


@pytest.mark.parametrize(
    ("bad_url", "allowed", "expected_code"),
    [
        ("http://sandbox-accounts.example.test", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://user:pass@sandbox-accounts.example.test", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/../oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/%2e%2e/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/%2E%2E/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/%2e%2E/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/%252e%252e/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/%2525252525252e%2525252525252e/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/v1%2foauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/v1%2Foauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/v1%252foauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/v1%5coauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/v1%5Coauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test/v1%255coauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://[::1]/oauth", "::1", "invalid_sandbox_url"),
        ("https://[2001:db8::1]:443/oauth", "2001:db8::1", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test:/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test:0443/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test:443:80/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://@sandbox-accounts.example.test/oauth", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test:8443", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test:abc", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test:99999", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test?foo=bar", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://sandbox-accounts.example.test#frag", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://SANDBOX-ACCOUNTS.example.test", "sandbox-accounts.example.test", "invalid_sandbox_url"),
        ("https://accounts.zoho.com", "accounts.zoho.com", "production_zoho_host_forbidden"),
        ("https://accounts.zoho.in", "accounts.zoho.in", "production_zoho_host_forbidden"),
        ("https://books.zoho.com", "books.zoho.com", "production_zoho_host_forbidden"),
        ("https://books.zoho.in", "books.zoho.in", "production_zoho_host_forbidden"),
        ("https://www.zohoapis.com", "www.zohoapis.com", "production_zoho_host_forbidden"),
        ("https://evil.example.test", "sandbox-accounts.example.test", "unallowlisted_sandbox_host"),
        ("https://sub.sandbox-accounts.example.test", "*.sandbox-accounts.example.test", "unallowlisted_sandbox_host"),
    ],
)
def test_validate_sandbox_url_rejects_unsafe_and_production_hosts(
    bad_url: str, allowed: str, expected_code: str
) -> None:
    with pytest.raises(AppError) as exc:
        validate_sandbox_url(bad_url, allowed_hosts=allowed, label="ZOHO_SANDBOX_ACCOUNTS_URL")
    assert exc.value.code == expected_code


def test_sandbox_oauth_token_caching_and_credential_rotation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0
    now = {"t": 1000.0}
    settings = _valid_sandbox_settings()

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url == httpx.URL("https://sandbox-accounts.example.test/oauth/v2/token")
        return httpx.Response(
            200,
            json={"access_token": f"sbx-access-tok-{calls}", "expires_in": 300},
        )

    mgr = SandboxOAuthTokenManager(
        settings,
        transport=httpx.MockTransport(_handler),
        clock=lambda: now["t"],
        refresh_buffer_seconds=60,
    )

    # 1. Initial fetch + cached reuse
    assert mgr.get_access_token() == "sbx-access-tok-1"
    assert mgr.get_access_token() == "sbx-access-tok-1"
    assert calls == 1

    # Verify cache keys contain opaque 64-hex fingerprint, never raw secrets or HMAC key
    keys_1 = list(mgr._cache.keys())
    assert len(keys_1) == 1
    fp1 = keys_1[0][3]
    assert len(fp1) == 64
    assert "sbx-secret-never-log" not in str(keys_1[0])
    assert "sbx-refresh-never-log" not in str(keys_1[0])
    assert mgr._cache_hmac_key.hex() not in str(keys_1[0])

    # Independent manager instance uses an independent random HMAC key
    other_mgr = SandboxOAuthTokenManager(
        _valid_sandbox_settings(),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                200, json={"access_token": "other-tok", "expires_in": 300}
            )
        ),
        clock=lambda: now["t"],
        refresh_buffer_seconds=60,
    )
    other_mgr.get_access_token()
    fp_other = next(iter(other_mgr._cache.keys()))[3]
    assert other_mgr._cache_hmac_key != mgr._cache_hmac_key
    assert fp_other != fp1

    # 2. Client-secret rotation invalidates cache and fetches new token
    settings.zoho_sandbox_client_secret = "sbx-secret-rotated-2"
    assert mgr.get_access_token() == "sbx-access-tok-2"
    assert calls == 2
    assert len(mgr._cache) == 1

    # 3. Refresh-token rotation invalidates cache and fetches new token
    settings.zoho_sandbox_refresh_token = "sbx-refresh-rotated-3"
    assert mgr.get_access_token() == "sbx-access-tok-3"
    assert calls == 3
    assert len(mgr._cache) == 1

    # 4. Expiry refresh
    now["t"] = 1250.0
    assert mgr.get_access_token() == "sbx-access-tok-4"
    assert calls == 4

    # 5. Error path never leaks secrets or fingerprints in exception or logs
    caplog.set_level(logging.WARNING)
    err_settings = _valid_sandbox_settings()
    err_mgr = SandboxOAuthTokenManager(
        err_settings,
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(401, json={"error": "invalid_client"})
        ),
    )
    with pytest.raises(AppError) as exc_err:
        err_mgr.get_access_token()
    assert exc_err.value.code == "sandbox_oauth_rejected"
    for forbidden in (
        "sbx-secret-never-log",
        "sbx-refresh-never-log",
        fp1,
        err_mgr._cache_hmac_key.hex(),
    ):
        assert forbidden not in exc_err.value.message
        assert forbidden not in caplog.text


@pytest.mark.parametrize(
    ("payload", "expected_code"),
    [
        (["not", "an", "object"], "sandbox_oauth_invalid_response"),
        ("string-body", "sandbox_oauth_invalid_response"),
        (123, "sandbox_oauth_invalid_response"),
        ({"access_token": 123, "expires_in": 300}, "sandbox_oauth_missing_token"),
        ({"access_token": "   ", "expires_in": 300}, "sandbox_oauth_missing_token"),
        ({"access_token": "tok-1"}, "sandbox_oauth_invalid_expires_in"),
        ({"access_token": "tok-1", "expires_in": None}, "sandbox_oauth_invalid_expires_in"),
        ({"access_token": "tok-1", "expires_in": True}, "sandbox_oauth_invalid_expires_in"),
        ({"access_token": "tok-1", "expires_in": 0}, "sandbox_oauth_invalid_expires_in"),
        ({"access_token": "tok-1", "expires_in": -10}, "sandbox_oauth_invalid_expires_in"),
        ({"access_token": "tok-1", "expires_in": 3.5}, "sandbox_oauth_invalid_expires_in"),
        ({"access_token": "tok-1", "expires_in": "300"}, "sandbox_oauth_invalid_expires_in"),
    ],
)
def test_sandbox_oauth_rejects_malformed_json_and_invalid_expires_in_without_caching(
    payload: object, expected_code: str
) -> None:
    mgr = SandboxOAuthTokenManager(
        _valid_sandbox_settings(),
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=payload)),
    )
    with pytest.raises(AppError) as exc:
        mgr.get_access_token()
    assert exc.value.code == expected_code
    assert mgr._cache == {}
