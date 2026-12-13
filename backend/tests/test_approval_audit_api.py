from collections.abc import Generator
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.financial import Customer, Invoice, Payment
from app.models.user import User
from app.services.intelligence.engine import FinancialIntelligenceEngine
from app.services.investigation.decision_engine import DecisionEngine
from app.services.investigation.investigation_engine import InvestigationEngine


@pytest.fixture
def gov_api_client(tmp_path: Path) -> Generator[tuple[TestClient, sessionmaker, str], None, None]:
    db_path = tmp_path / "gov_api.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        db.add_all(
            [
                User(
                    user_id="USR-5B2-APP",
                    full_name="Finance Approver",
                    email="app@apex.example.in",
                    password_hash=hash_password("Approver123!"),
                    role="FINANCE_APPROVER",
                    is_active=True,
                ),
                User(
                    user_id="USR-5B2-ADM",
                    full_name="Ops Admin",
                    email="adm@apex.example.in",
                    password_hash=hash_password("Admin123!"),
                    role="OPS_ADMIN",
                    is_active=True,
                ),
                User(
                    user_id="USR-5B2-SUP",
                    full_name="Support Agent",
                    email="sup@apex.example.in",
                    password_hash=hash_password("Support123!"),
                    role="SUPPORT_AGENT",
                    is_active=True,
                ),
            ]
        )

        cust = Customer(
            customer_code="CUST-5B2",
            name="Stage 5B2 Logistics",
            email="5b2@example.in",
            phone="+91-80-7777-0001",
        )
        db.add(cust)
        db.flush()

        inv = Invoice(
            invoice_number="INV-5B2-1",
            customer_id=cust.id,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 12, 1),
            currency="INR",
            total_amount_paise=500000,
            paid_amount_paise=750000,
            outstanding_amount_paise=0,
            status="overpaid",
        )
        db.add(inv)
        db.flush()

        db.add(
            Payment(
                payment_reference="PAY-5B2-1",
                invoice_id=inv.id,
                customer_id=cust.id,
                amount_paise=750000,
                currency="INR",
                payment_date=date(2026, 11, 5),
                payment_method="NEFT",
                status="completed",
            )
        )
        db.commit()

        FinancialIntelligenceEngine(db, as_of_date=date(2026, 12, 13)).scan()
        InvestigationEngine(db).run()
        decs = DecisionEngine(db).evaluate_all()
        dec_id = decs[0].decision_id

    def _override_get_db() -> Generator[Session, None, None]:
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as client:
        yield client, factory, dec_id

    app.dependency_overrides.clear()
    engine.dispose()


def _login_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_approval_api_rbac_amount_guard_stale_and_duplicate(
    gov_api_client: tuple[TestClient, sessionmaker, str],
) -> None:
    client, factory, dec_id = gov_api_client
    app_headers = _login_headers(client, "app@apex.example.in", "Approver123!")
    adm_headers = _login_headers(client, "adm@apex.example.in", "Admin123!")
    sup_headers = _login_headers(client, "sup@apex.example.in", "Support123!")

    dec = client.get(f"/api/v1/decisions/{dec_id}", headers=app_headers).json()
    ver = dec["recommendation_version"]
    digest = dec["snapshot_digest"]

    # 1. SUPPORT_AGENT & OPS_ADMIN cannot approve or reject -> 403
    assert (
        client.post(f"/api/v1/decisions/{dec_id}/approve", json={}, headers=sup_headers).status_code
        == 403
    )
    assert (
        client.post(f"/api/v1/decisions/{dec_id}/approve", json={}, headers=adm_headers).status_code
        == 403
    )

    # 2. Approval amount cannot be manipulated (extra_forbidden -> 422)
    tamper_resp = client.post(
        f"/api/v1/decisions/{dec_id}/approve",
        json={"approved_amount_paise": 99999999},
        headers=app_headers,
    )
    assert tamper_resp.status_code == 422

    # 3. Stale recommendation version -> 409
    stale_ver = client.post(
        f"/api/v1/decisions/{dec_id}/approve",
        json={"expected_version": ver + 5, "expected_snapshot_digest": digest},
        headers=app_headers,
    )
    assert stale_ver.status_code == 409
    assert stale_ver.json()["error"]["code"] == "stale_recommendation_version"

    # 4. Changed snapshot digest -> 409
    bad_dig = client.post(
        f"/api/v1/decisions/{dec_id}/approve",
        json={"expected_version": ver, "expected_snapshot_digest": "0" * 64},
        headers=app_headers,
    )
    assert bad_dig.status_code == 409
    assert bad_dig.json()["error"]["code"] == "snapshot_digest_mismatch"

    # 5. Successful approval
    ok = client.post(
        f"/api/v1/decisions/{dec_id}/approve",
        json={"expected_version": ver, "expected_snapshot_digest": digest, "reason": "Verified"},
        headers=app_headers,
    )
    assert ok.status_code == 200
    apr = ok.json()
    assert apr["outcome"] == "approved"
    assert apr["approved_amount_paise"] == 250000
    assert apr["is_valid"] is True
    assert apr["is_stale"] is False

    # 6. Duplicate approval conflict -> 409
    dup = client.post(
        f"/api/v1/decisions/{dec_id}/approve",
        json={"expected_version": ver, "expected_snapshot_digest": digest},
        headers=app_headers,
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "duplicate_approval_blocked"

    # 7. Approvals list & detail endpoints
    apr_list = client.get("/api/v1/approvals", headers=app_headers)
    assert apr_list.status_code == 200
    assert apr_list.json()["total"] == 1

    apr_detail = client.get(
        f"/api/v1/approvals/{apr['approval_reference']}", headers=sup_headers
    )
    assert apr_detail.status_code == 200
    assert apr_detail.json()["is_valid"] is True

    # 8. Inactive Finance Approver denied -> 401
    with factory() as db:
        u = db.scalar(select(User).where(User.user_id == "USR-5B2-APP"))
        assert u is not None
        u.is_active = False
        db.commit()

    assert (
        client.post(f"/api/v1/decisions/{dec_id}/approve", json={}, headers=app_headers).status_code
        == 401
    )


def test_rejection_and_audit_api_pagination_and_rbac(
    gov_api_client: tuple[TestClient, sessionmaker, str],
) -> None:
    client, _, dec_id = gov_api_client
    app_headers = _login_headers(client, "app@apex.example.in", "Approver123!")
    sup_headers = _login_headers(client, "sup@apex.example.in", "Support123!")

    # Missing rejection reason -> 422
    assert (
        client.post(
            f"/api/v1/decisions/{dec_id}/reject",
            json={"reason": ""},
            headers=app_headers,
        ).status_code
        == 422
    )

    # Successful rejection
    rej = client.post(
        f"/api/v1/decisions/{dec_id}/reject",
        json={"reason": "Offset against upcoming shipment."},
        headers=app_headers,
    )
    assert rej.status_code == 200
    assert rej.json()["outcome"] == "rejected"
    assert rej.json()["reason"] == "Offset against upcoming shipment."

    # Audit API RBAC: SUPPORT_AGENT denied -> 403; FINANCE_APPROVER allowed -> 200
    assert client.get("/api/v1/audit-events", headers=sup_headers).status_code == 403
    audit_resp = client.get(
        "/api/v1/audit-events?page=1&page_size=10&outcome=allowed&event_type=decision.rejected",
        headers=app_headers,
    )
    assert audit_resp.status_code == 200
    data = audit_resp.json()
    assert data["total"] >= 1
    assert data["items"][0]["event_type"] == "decision.rejected"
    assert data["items"][0]["actor_email"] == "app@apex.example.in"

    # No write methods on /audit-events
    assert client.post("/api/v1/audit-events", json={}, headers=app_headers).status_code == 405
    assert client.delete("/api/v1/audit-events", headers=app_headers).status_code == 405
