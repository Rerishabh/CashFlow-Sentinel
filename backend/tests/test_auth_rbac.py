from collections.abc import Generator
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.security import _b64url_encode, hash_password, verify_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.user import User


@pytest.fixture
def auth_client(tmp_path: Path) -> Generator[tuple[TestClient, sessionmaker], None, None]:
    db_path = tmp_path / "auth_test.db"
    test_engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=test_engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    with session_factory() as db:
        db.add_all(
            [
                User(
                    user_id="USR-ADMIN-1",
                    full_name="Ops Admin One",
                    email="admin@apex.example.in",
                    password_hash=hash_password("AdminPass123!"),
                    role="OPS_ADMIN",
                    is_active=True,
                ),
                User(
                    user_id="USR-SUP-1",
                    full_name="Support Agent One",
                    email="support@apex.example.in",
                    password_hash=hash_password("SupportPass123!"),
                    role="SUPPORT_AGENT",
                    is_active=True,
                ),
                User(
                    user_id="USR-FIN-1",
                    full_name="Finance Approver One",
                    email="approver@apex.example.in",
                    password_hash=hash_password("ApproverPass123!"),
                    role="FINANCE_APPROVER",
                    is_active=True,
                ),
                User(
                    user_id="USR-INACTIVE-1",
                    full_name="Inactive User",
                    email="inactive@apex.example.in",
                    password_hash=hash_password("InactivePass123!"),
                    role="SUPPORT_AGENT",
                    is_active=False,
                ),
            ]
        )
        db.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as client:
        yield client, session_factory

    app.dependency_overrides.clear()
    test_engine.dispose()


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return str(resp.json()["access_token"])


def test_password_hashing_and_verification() -> None:
    pw_hash = hash_password("StrongPassword99!")
    assert pw_hash.startswith("pbkdf2_sha256$")
    assert "StrongPassword99!" not in pw_hash
    assert verify_password("StrongPassword99!", pw_hash) is True
    assert verify_password("WrongPassword!", pw_hash) is False


def test_login_success_invalid_unknown_and_inactive(
    auth_client: tuple[TestClient, sessionmaker],
) -> None:
    client, _ = auth_client

    # Successful login
    ok_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@apex.example.in", "password": "AdminPass123!"},
    )
    assert ok_resp.status_code == 200
    data = ok_resp.json()
    assert "access_token" in data
    assert data["user"]["email"] == "admin@apex.example.in"
    assert data["user"]["role"] == "OPS_ADMIN"
    assert "password_hash" not in data["user"]

    # Invalid password
    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@apex.example.in", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.json()["error"]["code"] == "invalid_credentials"

    # Unknown email
    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@apex.example.in", "password": "AdminPass123!"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["error"]["code"] == "invalid_credentials"

    # Inactive user
    inactive = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive@apex.example.in", "password": "InactivePass123!"},
    )
    assert inactive.status_code == 401
    assert inactive.json()["error"]["code"] == "inactive_user"


def test_protected_endpoints_require_valid_non_expired_token_and_logout_revokes(
    auth_client: tuple[TestClient, sessionmaker],
) -> None:
    client, _ = auth_client

    # Unauthenticated request -> 401
    assert client.get("/api/v1/customers").status_code == 401
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/users").status_code == 401

    # Invalid token -> 401
    bad_tok = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not.a.valid.token"},
    )
    assert bad_tok.status_code == 401

    # Expired token -> 401 token_expired
    settings = get_settings()
    now = datetime.now(timezone.utc)
    header_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload_b64 = _b64url_encode(
        json.dumps(
            {
                "sub": "USR-ADMIN-1",
                "role": "OPS_ADMIN",
                "jti": "expired-jti-1",
                "iat": int((now - timedelta(hours=2)).timestamp()),
                "exp": int((now - timedelta(hours=1)).timestamp()),
            }
        ).encode()
    )
    sig = hmac.new(
        settings.auth_secret_key.encode("utf-8"),
        f"{header_b64}.{payload_b64}".encode("ascii"),
        hashlib.sha256,
    ).digest()
    expired_token = f"{header_b64}.{payload_b64}.{_b64url_encode(sig)}"

    exp_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert exp_resp.status_code == 401
    assert exp_resp.json()["error"]["code"] == "token_expired"

    # Valid login -> /auth/me works -> logout revokes token -> /auth/me returns 401
    token = _login(client, "support@apex.example.in", "SupportPass123!")
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    revoked_resp = client.get("/api/v1/auth/me", headers=headers)
    assert revoked_resp.status_code == 401
    assert revoked_resp.json()["error"]["code"] == "token_revoked"


def test_role_based_access_restrictions(
    auth_client: tuple[TestClient, sessionmaker],
) -> None:
    client, _ = auth_client

    sup_headers = {
        "Authorization": f"Bearer {_login(client, 'support@apex.example.in', 'SupportPass123!')}"
    }
    fin_headers = {
        "Authorization": f"Bearer {_login(client, 'approver@apex.example.in', 'ApproverPass123!')}"
    }
    adm_headers = {
        "Authorization": f"Bearer {_login(client, 'admin@apex.example.in', 'AdminPass123!')}"
    }

    # SUPPORT_AGENT & FINANCE_APPROVER can read financials, investigations, decisions
    for headers in (sup_headers, fin_headers):
        assert client.get("/api/v1/customers", headers=headers).status_code == 200
        assert client.get("/api/v1/investigations", headers=headers).status_code == 200
        assert client.get("/api/v1/decisions", headers=headers).status_code == 200
        # Denied user management & engine execution
        assert client.get("/api/v1/users", headers=headers).status_code == 403
        assert client.post("/api/v1/users", json={}, headers=headers).status_code == 403
        assert client.post("/api/v1/intelligence/scan", headers=headers).status_code == 403
        assert client.post("/api/v1/investigations/run", headers=headers).status_code == 403

    # OPS_ADMIN can access user management
    assert client.get("/api/v1/users", headers=adm_headers).status_code == 200


def test_user_management_and_admin_lockout_protection(
    auth_client: tuple[TestClient, sessionmaker],
) -> None:
    client, _ = auth_client
    adm_headers = {
        "Authorization": f"Bearer {_login(client, 'admin@apex.example.in', 'AdminPass123!')}"
    }

    # Self-deactivation blocked
    self_deact = client.patch(
        "/api/v1/users/USR-ADMIN-1/status",
        json={"is_active": False},
        headers=adm_headers,
    )
    assert self_deact.status_code == 400
    assert self_deact.json()["error"]["code"] == "self_deactivation_forbidden"

    # Demoting last active OPS_ADMIN blocked
    last_demote = client.patch(
        "/api/v1/users/USR-ADMIN-1",
        json={"role": "SUPPORT_AGENT"},
        headers=adm_headers,
    )
    assert last_demote.status_code == 400
    assert last_demote.json()["error"]["code"] == "last_admin_lockout_forbidden"

    # Create a new user
    create_resp = client.post(
        "/api/v1/users",
        json={
            "full_name": "Second Admin",
            "email": "admin2@apex.example.in",
            "password": "SecondAdmin123!",
            "role": "OPS_ADMIN",
            "is_active": True,
        },
        headers=adm_headers,
    )
    assert create_resp.status_code == 201
    new_uid = create_resp.json()["user_id"]
    assert "password_hash" not in create_resp.json()

    # Update new user's name & role
    upd_resp = client.patch(
        f"/api/v1/users/{new_uid}",
        json={"full_name": "Updated Second Admin", "role": "SUPPORT_AGENT"},
        headers=adm_headers,
    )
    assert upd_resp.status_code == 200
    assert upd_resp.json()["full_name"] == "Updated Second Admin"
    assert upd_resp.json()["role"] == "SUPPORT_AGENT"

    # Deactivate & reactivate non-admin user
    deact_resp = client.patch(
        f"/api/v1/users/{new_uid}/status",
        json={"is_active": False},
        headers=adm_headers,
    )
    assert deact_resp.status_code == 200
    assert deact_resp.json()["is_active"] is False

    # Deactivated user can no longer log in
    deact_login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin2@apex.example.in", "password": "SecondAdmin123!"},
    )
    assert deact_login.status_code == 401
