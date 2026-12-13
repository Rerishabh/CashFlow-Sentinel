from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.user import User


def _setup_client(tmp_path: Path, name: str) -> tuple[TestClient, sessionmaker, object]:
    db_path = tmp_path / name
    test_engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=test_engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    return TestClient(app), session_factory, test_engine


def test_jwt_role_freshness_uses_current_db_role(tmp_path: Path) -> None:
    """Changing a user's DB role must immediately update permissions for existing valid JWTs."""
    client, session_factory, engine = _setup_client(tmp_path, "freshness.db")
    try:
        with session_factory() as db:
            db.add_all(
                [
                    User(
                        user_id="USR-FR-ADMIN",
                        full_name="Primary Admin",
                        email="fr.admin@apex.example.in",
                        password_hash=hash_password("AdminPass123!"),
                        role="OPS_ADMIN",
                        is_active=True,
                    ),
                    User(
                        user_id="USR-FR-USER",
                        full_name="Role Target",
                        email="fr.user@apex.example.in",
                        password_hash=hash_password("UserPass123!"),
                        role="SUPPORT_AGENT",
                        is_active=True,
                    ),
                ]
            )
            db.commit()

        with client:
            admin_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "fr.admin@apex.example.in", "password": "AdminPass123!"},
            ).json()["access_token"]
            user_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "fr.user@apex.example.in", "password": "UserPass123!"},
            ).json()["access_token"]

            user_headers = {"Authorization": f"Bearer {user_tok}"}
            admin_headers = {"Authorization": f"Bearer {admin_tok}"}

            # Initially SUPPORT_AGENT -> /users is 403
            assert client.get("/api/v1/users", headers=user_headers).status_code == 403

            # Upgrade user to OPS_ADMIN while user keeps the SAME JWT (whose claim says SUPPORT_AGENT)
            up = client.patch(
                "/api/v1/users/USR-FR-USER",
                json={"role": "OPS_ADMIN"},
                headers=admin_headers,
            )
            assert up.status_code == 200

            # Existing JWT immediately gains OPS_ADMIN permissions
            assert client.get("/api/v1/users", headers=user_headers).status_code == 200

            # Downgrade user back to SUPPORT_AGENT while user keeps the SAME JWT
            down = client.patch(
                "/api/v1/users/USR-FR-USER",
                json={"role": "SUPPORT_AGENT"},
                headers=admin_headers,
            )
            assert down.status_code == 200

            # Old OPS_ADMIN permissions are immediately revoked
            assert client.get("/api/v1/users", headers=user_headers).status_code == 403
    finally:
        engine.dispose()  # type: ignore[attr-defined]


def test_production_secret_enforcement_and_dev_fallback() -> None:
    """Production must reject missing/weak AUTH_SECRET_KEY; dev generates ephemeral fallback."""
    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY"):
        Settings(environment="production", auth_secret_key="")

    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY"):
        Settings(environment="production", auth_secret_key="changeme")

    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY"):
        Settings(environment="production", auth_secret_key="too-short-secret")

    prod_ok = Settings(environment="production", auth_secret_key="A" * 32)
    assert prod_ok.auth_secret_key == "A" * 32

    dev_fallback = Settings(environment="development", auth_secret_key="")
    assert len(dev_fallback.auth_secret_key) >= 32


def test_concurrent_last_admin_deactivation_prevented(tmp_path: Path) -> None:
    """Two concurrent admins deactivating each other must leave at least 1 active OPS_ADMIN."""
    client, session_factory, engine = _setup_client(tmp_path, "concurrent_admin.db")
    try:
        with session_factory() as db:
            db.add_all(
                [
                    User(
                        user_id="USR-C1",
                        full_name="Admin One",
                        email="c1@apex.example.in",
                        password_hash=hash_password("AdminPass123!"),
                        role="OPS_ADMIN",
                        is_active=True,
                    ),
                    User(
                        user_id="USR-C2",
                        full_name="Admin Two",
                        email="c2@apex.example.in",
                        password_hash=hash_password("AdminPass123!"),
                        role="OPS_ADMIN",
                        is_active=True,
                    ),
                ]
            )
            db.commit()

        with client:
            tok1 = client.post(
                "/api/v1/auth/login",
                json={"email": "c1@apex.example.in", "password": "AdminPass123!"},
            ).json()["access_token"]
            tok2 = client.post(
                "/api/v1/auth/login",
                json={"email": "c2@apex.example.in", "password": "AdminPass123!"},
            ).json()["access_token"]

            barrier = threading.Barrier(2)

            def _deactivate(target_uid: str, token: str) -> int:
                barrier.wait(timeout=5)
                resp = client.patch(
                    f"/api/v1/users/{target_uid}/status",
                    json={"is_active": False},
                    headers={"Authorization": f"Bearer {token}"},
                )
                return resp.status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut1 = pool.submit(_deactivate, "USR-C2", tok1)
                fut2 = pool.submit(_deactivate, "USR-C1", tok2)
                statuses = sorted([fut1.result(), fut2.result()])

            # Either the second request hits last_admin_lockout_forbidden (400)
            # or inactive_user (401) if the first already committed deactivation.
            assert statuses[0] == 200
            assert statuses[1] in (400, 401)

            with session_factory() as db:
                active_admins = db.scalar(
                    select(func.count(User.id)).where(
                        User.role == "OPS_ADMIN", User.is_active.is_(True)
                    )
                )
                assert active_admins == 1
    finally:
        engine.dispose()  # type: ignore[attr-defined]


def test_password_change_and_no_sensitive_leak_on_auth_failure(tmp_path: Path) -> None:
    """Password updates invalidate old password for login and auth failures leak no secrets."""
    client, session_factory, engine = _setup_client(tmp_path, "pw_lifecycle.db")
    try:
        with session_factory() as db:
            db.add(
                User(
                    user_id="USR-PW-ADM",
                    full_name="PW Admin",
                    email="pw.adm@apex.example.in",
                    password_hash=hash_password("InitialPass123!"),
                    role="OPS_ADMIN",
                    is_active=True,
                )
            )
            db.commit()

        with client:
            tok = client.post(
                "/api/v1/auth/login",
                json={"email": "pw.adm@apex.example.in", "password": "InitialPass123!"},
            ).json()["access_token"]
            headers = {"Authorization": f"Bearer {tok}"}

            # Change password
            upd = client.patch(
                "/api/v1/users/USR-PW-ADM",
                json={"password": "UpdatedPass456!"},
                headers=headers,
            )
            assert upd.status_code == 200
            assert "password_hash" not in upd.json()

            # Old password rejected without leaking hash/secrets
            bad_login = client.post(
                "/api/v1/auth/login",
                json={"email": "pw.adm@apex.example.in", "password": "InitialPass123!"},
            )
            assert bad_login.status_code == 401
            assert "pbkdf2" not in bad_login.text

            # New password succeeds
            good_login = client.post(
                "/api/v1/auth/login",
                json={"email": "pw.adm@apex.example.in", "password": "UpdatedPass456!"},
            )
            assert good_login.status_code == 200
    finally:
        engine.dispose()  # type: ignore[attr-defined]
