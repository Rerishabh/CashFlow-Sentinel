"""Development-only user setup script.

SECURITY NOTICE:
- Refuses to execute when ENVIRONMENT == 'production'.
- Never hardcodes publicly accessible default administrator credentials.
- Reads passwords from DEV_OPS_ADMIN_PASSWORD / DEV_SUPPORT_PASSWORD /
  DEV_APPROVER_PASSWORD environment variables, or generates random one-time
  passwords at runtime and prints them to stdout for local development only.
"""

import os
import secrets

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import SessionLocal
from app.models.user import User


def main() -> None:
    settings = get_settings()
    if settings.environment.lower() == "production":
        raise RuntimeError("seed_users is strictly disabled in production environments.")

    init_db()
    specs = [
        (
            "USR-DEV-ADMIN",
            "Dev Ops Administrator",
            "ops.admin@apexlogistics.local",
            "OPS_ADMIN",
            "DEV_OPS_ADMIN_PASSWORD",
        ),
        (
            "USR-DEV-SUPPORT",
            "Dev Support Agent",
            "support.agent@apexlogistics.local",
            "SUPPORT_AGENT",
            "DEV_SUPPORT_PASSWORD",
        ),
        (
            "USR-DEV-APPROVER",
            "Dev Finance Approver",
            "finance.approver@apexlogistics.local",
            "FINANCE_APPROVER",
            "DEV_APPROVER_PASSWORD",
        ),
    ]

    with SessionLocal() as db:
        for uid, name, email, role, env_var in specs:
            existing = db.scalar(select(User).where(User.email == email))
            if existing is not None:
                print(f"[SKIP] {email} ({role}) already exists.")
                continue
            raw_password = os.environ.get(env_var) or secrets.token_urlsafe(12)
            user = User(
                user_id=uid,
                full_name=name,
                email=email,
                password_hash=hash_password(raw_password),
                role=role,
                is_active=True,
            )
            db.add(user)
            db.commit()
            print(f"[CREATED] email={email} role={role} password={raw_password}")


if __name__ == "__main__":
    main()
