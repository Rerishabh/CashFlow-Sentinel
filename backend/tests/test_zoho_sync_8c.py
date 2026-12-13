from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import threading

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.integrations.zoho.books_client import ZohoBooksReadClient
from app.integrations.zoho.oauth import ZohoOAuthManager
from app.integrations.zoho.sync_service import (
    ZohoBooksSyncService,
    compute_external_fingerprint,
)
from app.main import create_app
from app.models.financial import Customer, Invoice
from app.models.user import User
from app.models.zoho import ZohoExternalMapping, ZohoSyncCheckpoint


def _cfg() -> Settings:
    return Settings(
        environment="development",
        zoho_integration_enabled=True,
        zoho_region="in",
        zoho_books_org_id="org-8c-1",
        zoho_client_id="cid-8c",
        zoho_client_secret="sec-8c",
        zoho_refresh_token="ref-8c",
    )


def test_fingerprint_distinguishes_amount_currency_status_reference() -> None:
    base = compute_external_fingerprint(
        amount_paise=10000, currency="INR", status="sent", local_reference="INV-1"
    )
    assert base == compute_external_fingerprint(
        amount_paise=10000, currency="INR", status="sent", local_reference="INV-1"
    )
    assert base != compute_external_fingerprint(
        amount_paise=10001, currency="INR", status="sent", local_reference="INV-1"
    )
    assert base != compute_external_fingerprint(
        amount_paise=10000, currency="USD", status="sent", local_reference="INV-1"
    )
    assert base != compute_external_fingerprint(
        amount_paise=10000, currency="INR", status="void", local_reference="INV-1"
    )
    assert base != compute_external_fingerprint(
        amount_paise=10000, currency="INR", status="sent", local_reference="INV-2"
    )


def test_checkpoint_safety_idempotency_and_deletion_rules(tmp_path: Path) -> None:
    db_path = tmp_path / "sync_8c.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    try:
        with factory() as db:
            cust = Customer(
                customer_code="CUST-8C-1",
                name="Local 8C",
                email="8c@example.in",
                phone="+91-80-1234-5678",
                status="active",
            )
            db.add(cust)
            db.flush()
            inv = Invoice(
                invoice_number="INV-8C-1",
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

            cfg = _cfg()
            oauth = ZohoOAuthManager(
                settings=cfg,
                transport=lambda _u, _d, _t: {"access_token": "tok", "expires_in": 3600},
            )

            mode = {"step": 1}

            def _transport(url: str, _hdrs: dict, params: dict, _timeout: float):
                page = int(params.get("page", 1))
                if mode["step"] == 1:
                    # Complete success with 2 invoices
                    if url.endswith("/invoices"):
                        return (
                            200,
                            {},
                            {
                                "invoices": [
                                    {"invoice_id": "ZI-1", "invoice_number": "INV-8C-1", "total": "5000.00", "currency_code": "INR", "status": "sent"},
                                    {"invoice_id": "ZI-2", "invoice_number": "INV-8C-2", "total": "2500.00", "currency_code": "INR", "status": "sent"},
                                ],
                                "page_context": {"has_more_page": False},
                            },
                        )
                elif mode["step"] == 2:
                    # Partial failure on page 2 of invoices -> must NOT advance cursor or delete ZI-2
                    if url.endswith("/invoices"):
                        if page == 1:
                            return (
                                200,
                                {},
                                {
                                    "invoices": [
                                        {"invoice_id": "ZI-1", "invoice_number": "INV-8C-1", "total": "6000.00", "currency_code": "INR", "status": "sent"}
                                    ],
                                    "page_context": {"has_more_page": True},
                                },
                            )
                        return 503, {}, {}
                elif mode["step"] == 3:
                    # Complete authoritative full refresh with ZI-2 absent & ZI-1 voided
                    if url.endswith("/invoices"):
                        return (
                            200,
                            {},
                            {
                                "invoices": [
                                    {"invoice_id": "ZI-1", "invoice_number": "INV-8C-1", "total": "6000.00", "currency_code": "INR", "status": "void"}
                                ],
                                "page_context": {"has_more_page": False},
                            },
                        )
                return 200, {}, {"page_context": {"has_more_page": False}}

            client = ZohoBooksReadClient(
                oauth_manager=oauth,
                settings=cfg,
                transport=_transport,
                sleep_fn=lambda _s: None,
                max_retries=0,
            )
            svc = ZohoBooksSyncService(db, client=client, settings=cfg)

            # 1. Initial complete sync
            out1 = svc.run_incremental_sync(actor=None, entity_types=["invoices"])
            cp1 = out1.checkpoints[0]
            assert cp1.fetch_status == "success"
            assert cp1.last_successful_cursor is not None
            saved_cursor = cp1.last_successful_cursor
            assert out1.mappings_created == 2

            # 2. Idempotent repeat sync with unchanged records
            out1_repeat = svc.run_incremental_sync(actor=None, entity_types=["invoices"])
            assert out1_repeat.mappings_created == 0
            assert out1_repeat.mappings_updated == 0
            assert out1_repeat.mappings_unchanged == 2
            saved_cursor = out1_repeat.checkpoints[0].last_successful_cursor

            # 3. Partial fetch failure preserves last_successful_cursor and does NOT delete ZI-2
            mode["step"] = 2
            out2 = svc.run_incremental_sync(actor=None, entity_types=["invoices"])
            cp2 = out2.checkpoints[0]
            assert cp2.fetch_status == "partial"
            assert cp2.last_successful_cursor == saved_cursor
            assert cp2.last_attempted_cursor != saved_cursor
            zi2 = db.scalar(
                select(ZohoExternalMapping).where(ZohoExternalMapping.zoho_entity_id == "ZI-2")
            )
            assert zi2 is not None
            assert zi2.is_deleted_in_zoho is False

            # 4. Complete authoritative refresh marks absent ZI-2 and voided ZI-1 as deleted without overwriting local Invoice
            mode["step"] = 3
            out3 = svc.run_incremental_sync(
                actor=None, entity_types=["invoices"], full_refresh=True
            )
            assert out3.checkpoints[0].fetch_status == "success"
            db.refresh(zi2)
            assert zi2.is_deleted_in_zoho is True

            zi1 = db.scalar(
                select(ZohoExternalMapping).where(ZohoExternalMapping.zoho_entity_id == "ZI-1")
            )
            assert zi1 is not None
            assert zi1.external_status == "void"
            assert zi1.is_deleted_in_zoho is True

            # Local invoice remains untouched
            db.refresh(inv)
            assert inv.total_amount_paise == 500000
            assert inv.status == "issued"
    finally:
        engine.dispose()


def test_concurrent_sync_protection_and_history_api(tmp_path: Path) -> None:
    db_path = tmp_path / "conc_sync_8c.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with factory() as db:
        db.add_all(
            [
                User(
                    user_id="USR-8C-SUP",
                    full_name="Support",
                    email="8c.sup@apex.example.in",
                    password_hash=hash_password("Support123!"),
                    role="SUPPORT_AGENT",
                    is_active=True,
                ),
                User(
                    user_id="USR-8C-ADM",
                    full_name="Admin",
                    email="8c.adm@apex.example.in",
                    password_hash=hash_password("Admin123!"),
                    role="OPS_ADMIN",
                    is_active=True,
                ),
            ]
        )
        db.commit()

    # Concurrent sync jobs on same org_id serialize cleanly via DB lock
    cfg = _cfg()
    oauth = ZohoOAuthManager(
        settings=cfg,
        transport=lambda _u, _d, _t: {"access_token": "tok", "expires_in": 3600},
    )
    barrier = threading.Barrier(2)

    def _run_worker() -> str:
        with factory() as db:
            client = ZohoBooksReadClient(
                oauth_manager=oauth,
                settings=cfg,
                transport=lambda _u, _h, _p, _t: (
                    200,
                    {},
                    {
                        "invoices": [
                            {
                                "invoice_id": "ZI-CONC-1",
                                "invoice_number": "INV-CONC-1",
                                "total": "100.00",
                                "currency_code": "INR",
                                "status": "sent",
                            }
                        ],
                        "page_context": {"has_more_page": False},
                    },
                ),
            )
            barrier.wait(timeout=5)
            out = ZohoBooksSyncService(db, client=client, settings=cfg).run_incremental_sync(
                actor=None, entity_types=["invoices"]
            )
            return out.reconciliation.run_reference

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_run_worker)
            f2 = pool.submit(_run_worker)
            refs = {f1.result(), f2.result()}
        assert len(refs) == 2

        with factory() as db:
            assert db.scalar(select(func.count(ZohoSyncCheckpoint.id))) == 1
            assert db.scalar(select(func.count(ZohoExternalMapping.id))) == 1

        # API history pagination, detail, checkpoints, and RBAC
        def _override_get_db() -> Generator[Session, None, None]:
            db = factory()
            try:
                yield db
            finally:
                db.close()

        app = create_app()
        app.dependency_overrides[get_db] = _override_get_db
        with TestClient(app) as client:
            sup_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "8c.sup@apex.example.in", "password": "Support123!"},
            ).json()["access_token"]
            adm_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "8c.adm@apex.example.in", "password": "Admin123!"},
            ).json()["access_token"]
            sup_h = {"Authorization": f"Bearer {sup_tok}"}
            adm_h = {"Authorization": f"Bearer {adm_tok}"}

            # SUPPORT_AGENT can read checkpoints & history, denied 403 on POST /sync/run
            cps_resp = client.get("/api/v1/integrations/zoho/books/sync/checkpoints", headers=sup_h)
            assert cps_resp.status_code == 200
            assert len(cps_resp.json()) == 1

            hist_resp = client.get(
                "/api/v1/integrations/zoho/books/reconciliation/history?page=1&page_size=10",
                headers=sup_h,
            )
            assert hist_resp.status_code == 200
            assert hist_resp.json()["total"] == 2
            run_id = hist_resp.json()["items"][0]["run_reference"]

            detail_resp = client.get(
                f"/api/v1/integrations/zoho/books/reconciliation/history/{run_id}",
                headers=sup_h,
            )
            assert detail_resp.status_code == 200
            assert detail_resp.json()["run_reference"] == run_id
            assert (
                client.get(
                    "/api/v1/integrations/zoho/books/reconciliation/history/ZREC-MISSING",
                    headers=sup_h,
                ).status_code
                == 404
            )

            assert (
                client.post("/api/v1/integrations/zoho/books/sync/run", headers=sup_h).status_code
                == 403
            )
            assert (
                client.post("/api/v1/integrations/zoho/books/sync/run", headers=adm_h).status_code
                == 200
            )
        app.dependency_overrides.clear()
    finally:
        engine.dispose()
