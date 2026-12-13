from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.integrations.zoho.oauth import ZohoAuthError, ZohoOAuthManager
from app.integrations.zoho.regions import ZohoConfigError, resolve_zoho_endpoints
from app.main import create_app
from app.models.user import User


def _zoho_settings(*, enabled: bool = True, region: str = "in") -> Settings:
    return Settings(
        environment="development",
        zoho_integration_enabled=enabled,
        zoho_region=region,
        zoho_books_org_id="fake-org-001",
        zoho_client_id="fake-client-id-001",
        zoho_client_secret="fake-super-secret-value",
        zoho_refresh_token="fake-refresh-token-value",
        zoho_token_refresh_buffer_seconds=60,
    )


def test_regional_endpoint_resolution_and_production_validation() -> None:
    for region, expected_host in (
        ("in", "https://accounts.zoho.in"),
        ("com", "https://accounts.zoho.com"),
        ("eu", "https://accounts.zoho.eu"),
        ("com.au", "https://accounts.zoho.com.au"),
        ("jp", "https://accounts.zoho.jp"),
    ):
        ep = resolve_zoho_endpoints(region)
        assert ep.accounts_url == expected_host
        assert ep.books_api_base_url.startswith("https://www.zohoapis.")

    with pytest.raises(ZohoConfigError):
        resolve_zoho_endpoints("invalid-region")

    with pytest.raises(ZohoConfigError):
        resolve_zoho_endpoints("in", accounts_override="http://insecure.example.com")

    # Production requires region and credentials when enabled
    with pytest.raises(ValidationError, match="ZOHO_REGION"):
        Settings(
            environment="production",
            auth_secret_key="A" * 32,
            zoho_integration_enabled=True,
            zoho_region="",
        )

    with pytest.raises(ValidationError, match="Missing required Zoho configuration"):
        Settings(
            environment="production",
            auth_secret_key="A" * 32,
            zoho_integration_enabled=True,
            zoho_region="in",
            zoho_client_id="",
        )


def test_disabled_integration_makes_zero_outbound_calls() -> None:
    calls = 0

    def _transport(_url: str, _data: dict[str, str], _timeout: float) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {"access_token": "never-called", "expires_in": 3600}

    mgr = ZohoOAuthManager(settings=_zoho_settings(enabled=False), transport=_transport)
    with pytest.raises(ZohoAuthError) as exc_info:
        mgr.get_access_token()
    assert exc_info.value.code == "zoho_integration_disabled"
    assert calls == 0


def test_token_fetch_cached_reuse_near_expiry_refresh_and_concurrency() -> None:
    now = 1000.0
    calls = 0
    lock = threading.Lock()

    def _clock() -> float:
        return now

    def _transport(_url: str, _data: dict[str, str], _timeout: float) -> dict[str, object]:
        nonlocal calls
        time_sleep = 0.02
        threading.Event().wait(time_sleep)
        with lock:
            calls += 1
            return {"access_token": f"tok-{calls}", "expires_in": 300}

    mgr = ZohoOAuthManager(settings=_zoho_settings(), transport=_transport, clock=_clock)

    # Concurrent initial fetch shares ONE refresh call
    barrier = threading.Barrier(4)

    def _worker() -> str:
        barrier.wait(timeout=5)
        return mgr.get_access_token()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: _worker(), range(4)))

    assert calls == 1
    assert all(r == "tok-1" for r in results)

    # Cached reuse before buffer window (1000 + 300 - 60 = 1240)
    now = 1200.0
    assert mgr.get_access_token() == "tok-1"
    assert calls == 1

    # Near expiry (now >= 1240) triggers refresh
    now = 1245.0
    assert mgr.get_access_token() == "tok-2"
    assert calls == 2


def test_invalid_refresh_token_blocks_retries_and_never_leaks_secrets() -> None:
    calls = 0

    def _transport(_url: str, _data: dict[str, str], _timeout: float) -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {"error": "invalid_grant"}

    cfg = _zoho_settings()
    mgr = ZohoOAuthManager(settings=cfg, transport=_transport)

    with pytest.raises(ZohoAuthError) as exc1:
        mgr.get_access_token()
    assert exc1.value.code == "invalid_grant"
    assert exc1.value.requires_reconnect is True
    assert "fake-super-secret-value" not in exc1.value.message
    assert "fake-refresh-token-value" not in exc1.value.message
    assert calls == 1

    # Subsequent call does NOT stampede Zoho endpoint
    with pytest.raises(ZohoAuthError) as exc2:
        mgr.get_access_token()
    assert exc2.value.code == "zoho_reconnect_required"
    assert calls == 1


def test_zoho_status_endpoint_rbac_and_no_secret_exposure(tmp_path: Path) -> None:
    db_path = tmp_path / "zoho_status.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        db.add(
            User(
                user_id="USR-ZOHO-SUP",
                full_name="Support User",
                email="zoho.sup@apex.example.in",
                password_hash=hash_password("Support123!"),
                role="SUPPORT_AGENT",
                is_active=True,
            )
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(app) as client:
            # Unauthenticated -> 401
            assert client.get("/api/v1/integrations/zoho/status").status_code == 401

            tok = client.post(
                "/api/v1/auth/login",
                json={"email": "zoho.sup@apex.example.in", "password": "Support123!"},
            ).json()["access_token"]
            resp = client.get(
                "/api/v1/integrations/zoho/status",
                headers={"Authorization": f"Bearer {tok}"},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["integration_enabled"] is False
            assert data["connection_state"] == "disabled"
            assert "client_secret" not in data
            assert "refresh_token" not in data
            assert "access_token" not in data
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
