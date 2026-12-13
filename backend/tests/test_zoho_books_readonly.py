from collections.abc import Generator
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.integrations.zoho.books_client import ZohoBooksReadClient
from app.integrations.zoho.mapper import decimal_to_paise, map_zoho_invoice
from app.integrations.zoho.oauth import ZohoOAuthManager
from app.integrations.zoho.reconciliation import ZohoBooksReconciliationService
from app.main import create_app
from app.models.financial import Customer, Invoice
from app.models.user import User


def _zoho_cfg() -> Settings:
    return Settings(
        environment="development",
        zoho_integration_enabled=True,
        zoho_region="in",
        zoho_books_org_id="org-demo-1",
        zoho_client_id="cid-demo",
        zoho_client_secret="secret-demo",
        zoho_refresh_token="refresh-demo",
    )


def test_decimal_to_paise_precision_and_non_inr_currency() -> None:
    # Classic float-hazard values must convert cleanly via Decimal
    assert decimal_to_paise("19.99") == (1999, None)
    assert decimal_to_paise("0.10") == (10, None)
    assert decimal_to_paise("84500.15") == (8450015, None)
    assert decimal_to_paise("0.00") == (0, None)

    assert decimal_to_paise("-10.00")[0] is None
    assert decimal_to_paise("not-a-number")[0] is None
    assert decimal_to_paise(None)[0] is None

    # Non-INR currency must never be silently converted to INR
    usd_inv = map_zoho_invoice(
        {
            "invoice_id": "Z-INV-USD",
            "invoice_number": "INV-USD-1",
            "total": "100.00",
            "currency_code": "USD",
            "status": "sent",
        }
    )
    assert usd_inv["currency_supported"] is False
    assert usd_inv["amount_paise"] is None
    assert any("USD" in w for w in usd_inv["mapping_warnings"])


def test_pagination_429_retry_and_401_token_invalidation() -> None:
    cfg = _zoho_cfg()
    oauth = ZohoOAuthManager(
        settings=cfg,
        transport=lambda _u, _d, _t: {"access_token": "tok-1", "expires_in": 3600},
    )
    sleeps: list[float] = []
    call_log: list[tuple[str, int]] = []
    attempt_state = {"inv_calls": 0}

    def _get_transport(url: str, _hdrs: dict, params: dict, _timeout: float):
        page = int(params.get("page", 1))
        call_log.append((url.rsplit("/", 1)[-1], page))

        if url.endswith("/invoices"):
            attempt_state["inv_calls"] += 1
            if attempt_state["inv_calls"] == 1:
                return 429, {"Retry-After": "0.2"}, {}
            if attempt_state["inv_calls"] == 2:
                return 503, {}, {}
            if page == 1:
                return (
                    200,
                    {},
                    {
                        "invoices": [{"invoice_id": "Z1", "invoice_number": "INV-1", "total": "100.00", "currency_code": "INR"}],
                        "page_context": {"has_more_page": True},
                    },
                )
            return (
                200,
                {},
                {
                    "invoices": [{"invoice_id": "Z2", "invoice_number": "INV-2", "total": "200.00", "currency_code": "INR"}],
                    "page_context": {"has_more_page": False},
                },
            )
        if url.endswith("/contacts"):
            return 401, {}, {}
        return 200, {}, {}

    client = ZohoBooksReadClient(
        oauth_manager=oauth,
        settings=cfg,
        transport=_get_transport,
        sleep_fn=sleeps.append,
        max_retries=2,
    )

    inv_res = client.list_invoices()
    assert inv_res.fetch_status == "success"
    assert inv_res.pages_fetched == 2
    assert inv_res.records_fetched == 2
    assert sleeps == [0.2, 0.5]

    # 401 invalidates cached token & marks reconnect_required
    cust_res = client.list_customers()
    assert cust_res.fetch_status == "failed"
    assert cust_res.authentication_state == "reconnect_required"
    assert oauth._cached_access_token is None


def test_reconciliation_preserves_local_data_and_last_successful_run(tmp_path: Path) -> None:
    db_path = tmp_path / "zoho_rec.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    try:
        with factory() as db:
            cust = Customer(
                customer_code="CUST-Z-1",
                name="Local Cust",
                email="local@example.in",
                phone="+91-80-1111-1111",
                status="active",
            )
            db.add(cust)
            db.flush()
            inv = Invoice(
                invoice_number="INV-Z-1",
                customer_id=cust.id,
                invoice_date=date(2026, 11, 1),
                due_date=date(2026, 12, 1),
                currency="INR",
                total_amount_paise=500000,
                paid_amount_paise=0,
                outstanding_amount_paise=500000,
                status="issued",
            )
            db.add(inv)
            db.commit()

            cfg = _zoho_cfg()
            oauth = ZohoOAuthManager(
                settings=cfg,
                transport=lambda _u, _d, _t: {"access_token": "tok-1", "expires_in": 3600},
            )

            # Run 1: Successful fetch with an amount mismatch on INV-Z-1 (5500.00 vs 5000.00)
            def _ok_transport(url: str, _hdrs: dict, _params: dict, _timeout: float):
                if "organizations/" in url:
                    return 200, {}, {"organization": {"organization_id": "org-demo-1", "name": "Apex"}}
                if url.endswith("/contacts"):
                    return 200, {}, {"contacts": [{"contact_id": "ZC1", "contact_number": "CUST-Z-1", "contact_name": "Local Cust", "status": "active", "currency_code": "INR"}], "page_context": {"has_more_page": False}}
                if url.endswith("/invoices"):
                    return 200, {}, {"invoices": [{"invoice_id": "ZI1", "invoice_number": "INV-Z-1", "total": "5500.00", "currency_code": "INR", "status": "issued"}], "page_context": {"has_more_page": False}}
                return 200, {}, {"page_context": {"has_more_page": False}}

            svc1 = ZohoBooksReconciliationService(
                db, client=ZohoBooksReadClient(oauth_manager=oauth, settings=cfg, transport=_ok_transport)
            )
            snap1 = svc1.run_reconciliation(actor=None)
            assert snap1.fetch_status == "success"
            assert snap1.reconciliation_status == "completed"
            assert snap1.is_last_successful is True
            assert any(
                d["category"] == "amount_mismatch" and d["amount_difference_paise"] == 50000
                for d in snap1.discrepancies
            )

            # Local invoice must NOT be overwritten
            db.refresh(inv)
            assert inv.total_amount_paise == 500000

            # Run 2: Partial failure (invoices fail with 503) -> snap1 remains is_last_successful=True
            def _partial_transport(url: str, _hdrs: dict, _params: dict, _timeout: float):
                if url.endswith("/invoices"):
                    return 503, {}, {}
                return _ok_transport(url, _hdrs, _params, _timeout)

            svc2 = ZohoBooksReconciliationService(
                db,
                client=ZohoBooksReadClient(
                    oauth_manager=oauth,
                    settings=cfg,
                    transport=_partial_transport,
                    sleep_fn=lambda _s: None,
                    max_retries=0,
                ),
            )
            snap2 = svc2.run_reconciliation(actor=None)
            assert snap2.fetch_status == "partial"
            assert snap2.reconciliation_status == "partial"
            assert snap2.is_last_successful is False

            db.refresh(snap1)
            assert snap1.is_last_successful is True
    finally:
        engine.dispose()


def test_zoho_books_api_rbac_and_read_only_endpoints(tmp_path: Path) -> None:
    db_path = tmp_path / "zoho_books_api.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        db.add_all(
            [
                User(
                    user_id="USR-ZB-SUP",
                    full_name="Support",
                    email="zb.sup@apex.example.in",
                    password_hash=hash_password("Support123!"),
                    role="SUPPORT_AGENT",
                    is_active=True,
                ),
                User(
                    user_id="USR-ZB-ADM",
                    full_name="Admin",
                    email="zb.adm@apex.example.in",
                    password_hash=hash_password("Admin123!"),
                    role="OPS_ADMIN",
                    is_active=True,
                ),
            ]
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
            sup_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "zb.sup@apex.example.in", "password": "Support123!"},
            ).json()["access_token"]
            adm_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "zb.adm@apex.example.in", "password": "Admin123!"},
            ).json()["access_token"]

            sup_h = {"Authorization": f"Bearer {sup_tok}"}
            adm_h = {"Authorization": f"Bearer {adm_tok}"}

            # SUPPORT_AGENT can read preview/reconciliation endpoints, denied 403 on run
            for path in (
                "/api/v1/integrations/zoho/books/organization",
                "/api/v1/integrations/zoho/books/customers",
                "/api/v1/integrations/zoho/books/invoices",
                "/api/v1/integrations/zoho/books/payments",
                "/api/v1/integrations/zoho/books/credit-notes",
                "/api/v1/integrations/zoho/books/refunds",
                "/api/v1/integrations/zoho/books/reconciliation",
            ):
                assert client.get(path, headers=sup_h).status_code == 200

            assert (
                client.post(
                    "/api/v1/integrations/zoho/books/reconciliation/run", headers=sup_h
                ).status_code
                == 403
            )

            # OPS_ADMIN can run read-only reconciliation (even when Zoho disabled -> failed status, 0 outbound calls)
            run_resp = client.post(
                "/api/v1/integrations/zoho/books/reconciliation/run", headers=adm_h
            )
            assert run_resp.status_code == 200
            assert run_resp.json()["fetch_status"] == "failed"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
