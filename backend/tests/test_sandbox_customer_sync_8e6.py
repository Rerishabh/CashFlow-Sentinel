from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.zoho_books import get_sandbox_customer_sync_deps
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.security import hash_password
from app.database.init_db import init_db
from app.database.session import create_db_engine, get_db
from app.integrations.zoho.sandbox_credit_note import resolve_sandbox_customer_id
from app.integrations.zoho.sandbox_customer_sync import SandboxCustomerSyncService
from app.integrations.zoho.sandbox_http import SandboxBooksHttpTransport
from app.integrations.zoho.sandbox_oauth import SandboxOAuthTokenManager
from app.main import create_app
from app.models.financial import Customer
from app.models.governance import AuditEvent
from app.models.user import User
from app.models.zoho import ZohoExternalMapping, ZohoSyncCheckpoint


def _sbx_sync_settings(**overrides: object) -> Settings:
    data: dict[str, object] = {
        "zoho_sandbox_enabled": True,
        "zoho_sandbox_write_enabled": False,
        "zoho_sandbox_allowed_actions": "sandbox_customer_sync",
        "zoho_sandbox_allowed_hosts": "sandbox-accounts.example.test,sandbox-books.example.test",
        "zoho_sandbox_accounts_url": "https://sandbox-accounts.example.test",
        "zoho_sandbox_books_api_base_url": "https://sandbox-books.example.test/api/v3",
        "zoho_sandbox_client_id": "sbx-client-1",
        "zoho_sandbox_client_secret": "sbx-secret-1",
        "zoho_sandbox_refresh_token": "sbx-refresh-1",
        "zoho_sandbox_organization_id": "SBXORG123",
        # Production settings intentionally different/present to prove isolation
        "zoho_integration_enabled": False,
        "zoho_books_org_id": "PRODORG999",
    }
    data.update(overrides)
    return Settings(**data)


def _make_session_factory(tmp_path: Path, name: str):
    engine = create_db_engine(f"sqlite:///{tmp_path / name}")
    init_db(target_engine=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, factory


def _make_transport(
    settings: Settings,
    books_handler,
    *,
    oauth_counter: list[int] | None = None,
) -> SandboxBooksHttpTransport:
    def _oauth_handler(_req: httpx.Request) -> httpx.Response:
        if oauth_counter is not None:
            oauth_counter[0] += 1
        return httpx.Response(200, json={"access_token": "sbx-tok-1", "expires_in": 3600})

    tok = SandboxOAuthTokenManager(settings, transport=httpx.MockTransport(_oauth_handler))
    return SandboxBooksHttpTransport(settings, tok, transport=httpx.MockTransport(books_handler))


def test_multipage_contacts_sync_deletion_inference_and_org_isolation(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "sync_multipage.db")
    try:
        with factory() as db:
            db.add_all(
                [
                    Customer(
                        customer_code="CUST-001",
                        name="Alpha Freight",
                        email="alpha@example.in",
                        phone="+91-80-1111-0001",
                    ),
                    Customer(
                        customer_code="CUST-002",
                        name="Beta Cargo",
                        email="beta@example.in",
                        phone="+91-80-1111-0002",
                    ),
                ]
            )
            # Pre-existing sandbox mapping that will be absent from the full scan -> deleted
            db.add(
                ZohoExternalMapping(
                    organization_id="SBXORG123",
                    entity_type="customers",
                    zoho_entity_id="ZC-ABSENT",
                    local_reference="CUST-OLD",
                    external_status="active",
                    is_deleted_in_zoho=False,
                    fingerprint="old-fp",
                )
            )
            # Pre-existing production checkpoint and mapping -> must remain untouched
            db.add(
                ZohoSyncCheckpoint(
                    organization_id="PRODORG999",
                    entity_type="customers",
                    last_successful_cursor="2026-01-01T00:00:00Z",
                    fetch_status="success",
                    pages_fetched=1,
                    records_fetched=5,
                )
            )
            db.add(
                ZohoExternalMapping(
                    organization_id="PRODORG999",
                    entity_type="customers",
                    zoho_entity_id="ZC-PROD-1",
                    local_reference="CUST-001",
                    external_status="active",
                    is_deleted_in_zoho=False,
                    fingerprint="prod-fp",
                )
            )
            db.commit()

            s = _sbx_sync_settings()

            def _handler(req: httpx.Request) -> httpx.Response:
                assert req.method == "GET"
                assert req.url.path == "/api/v3/contacts"
                assert req.url.params["organization_id"] == "SBXORG123"
                page = int(req.url.params["page"])
                if page == 1:
                    return httpx.Response(
                        200,
                        json={
                            "code": 0,
                            "contacts": [
                                {
                                    "contact_id": "ZC-1",
                                    "contact_number": "CUST-001",
                                    "contact_name": "Alpha Freight",
                                    "email": "alpha@example.in",
                                    "status": "active",
                                    "currency_code": "INR",
                                }
                            ],
                            "page_context": {"page": 1, "per_page": 200, "has_more_page": True},
                        },
                    )
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "contacts": [
                            {
                                "contact_id": "ZC-2",
                                "contact_number": "CUST-002",
                                "contact_name": "Beta Cargo",
                                "email": "beta@example.in",
                                "status": "active",
                                "currency_code": "INR",
                            }
                        ],
                        "page_context": {"page": 2, "per_page": 200, "has_more_page": False},
                    },
                )

            http = _make_transport(s, _handler)
            outcome = SandboxCustomerSyncService(db, settings=s, http_transport=http).sync_customers(
                actor=None
            )

            assert outcome.fetch_status == "success"
            assert outcome.pages_fetched == 2
            assert outcome.records_fetched == 2
            assert outcome.mappings_created == 2
            assert outcome.deletions_inferred == 1
            assert outcome.checkpoint.organization_id == "SBXORG123"
            assert outcome.checkpoint.last_successful_cursor is not None

            absent = db.scalar(
                select(ZohoExternalMapping).where(
                    ZohoExternalMapping.organization_id == "SBXORG123",
                    ZohoExternalMapping.zoho_entity_id == "ZC-ABSENT",
                )
            )
            assert absent is not None
            assert absent.is_deleted_in_zoho is True

            prod_cp = db.scalar(
                select(ZohoSyncCheckpoint).where(
                    ZohoSyncCheckpoint.organization_id == "PRODORG999",
                    ZohoSyncCheckpoint.entity_type == "customers",
                )
            )
            assert prod_cp is not None
            assert prod_cp.last_successful_cursor == "2026-01-01T00:00:00Z"

            prod_map = db.scalar(
                select(ZohoExternalMapping).where(
                    ZohoExternalMapping.organization_id == "PRODORG999",
                    ZohoExternalMapping.zoho_entity_id == "ZC-PROD-1",
                )
            )
            assert prod_map is not None
            assert prod_map.is_deleted_in_zoho is False

            audit = db.scalar(
                select(AuditEvent).where(AuditEvent.event_type == "zoho_sandbox.customer_sync")
            )
            assert audit is not None
            assert audit.outcome == "recorded"
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "case_name,payload_fn",
    [
        (
            "missing_page_context",
            lambda _p: httpx.Response(200, json={"code": 0, "contacts": []}),
        ),
        (
            "non_bool_has_more",
            lambda _p: httpx.Response(
                200,
                json={"code": 0, "contacts": [], "page_context": {"page": 1, "has_more_page": "false"}},
            ),
        ),
        (
            "missing_page_key",
            lambda _p: httpx.Response(
                200,
                json={"code": 0, "contacts": [], "page_context": {"has_more_page": False}},
            ),
        ),
        (
            "mismatched_page_key",
            lambda _p: httpx.Response(
                200,
                json={"code": 0, "contacts": [], "page_context": {"page": 99, "has_more_page": False}},
            ),
        ),
        (
            "mid_scan_http_error",
            lambda p: httpx.Response(
                200,
                json={
                    "code": 0,
                    "contacts": [{"contact_id": "ZC-1", "status": "active"}],
                    "page_context": {"page": 1, "has_more_page": True},
                },
            )
            if p == 1
            else httpx.Response(503, json={"message": "down"}),
        ),
        (
            "exceeds_max_pages",
            lambda p: httpx.Response(
                200,
                json={
                    "code": 0,
                    "contacts": [],
                    "page_context": {"page": p, "has_more_page": True},
                },
            ),
        ),
    ],
)
def test_incomplete_or_malformed_pagination_aborts_without_advancing_or_deleting(
    tmp_path: Path, case_name: str, payload_fn
) -> None:
    engine, factory = _make_session_factory(tmp_path, f"abort_{case_name}.db")
    try:
        with factory() as db:
            db.add(
                ZohoSyncCheckpoint(
                    organization_id="SBXORG123",
                    entity_type="customers",
                    last_successful_cursor="2026-01-10T00:00:00Z",
                    fetch_status="success",
                    pages_fetched=1,
                    records_fetched=1,
                )
            )
            db.add(
                ZohoExternalMapping(
                    organization_id="SBXORG123",
                    entity_type="customers",
                    zoho_entity_id="ZC-KEEP",
                    local_reference="CUST-KEEP",
                    external_status="active",
                    is_deleted_in_zoho=False,
                    fingerprint="keep-fp",
                )
            )
            db.commit()

            s = _sbx_sync_settings()
            http = _make_transport(s, lambda req: payload_fn(int(req.url.params["page"])))
            outcome = SandboxCustomerSyncService(db, settings=s, http_transport=http).sync_customers(
                actor=None
            )

            assert outcome.fetch_status in {"failed", "partial"}
            assert outcome.checkpoint.last_successful_cursor == "2026-01-10T00:00:00Z"

            kept = db.scalar(
                select(ZohoExternalMapping).where(
                    ZohoExternalMapping.organization_id == "SBXORG123",
                    ZohoExternalMapping.zoho_entity_id == "ZC-KEEP",
                )
            )
            assert kept is not None
            assert kept.is_deleted_in_zoho is False

            # Page-1 contact ZC-1 must NOT be persisted when page 2 fails
            page1_row = db.scalar(
                select(ZohoExternalMapping).where(
                    ZohoExternalMapping.organization_id == "SBXORG123",
                    ZohoExternalMapping.zoho_entity_id == "ZC-1",
                )
            )
            assert page1_row is None

            audit = db.scalar(
                select(AuditEvent).where(AuditEvent.event_type == "zoho_sandbox.customer_sync")
            )
            assert audit is not None
            assert audit.outcome == "recorded"
            assert audit.details_json["fetch_status"] in {"failed", "partial"}
    finally:
        engine.dispose()


def test_non_fallthrough_customer_matching_rules(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "match_rules.db")
    try:
        with factory() as db:
            db.add_all(
                [
                    Customer(
                        customer_code="CUST-UNIQUE",
                        name="Unique Logistics",
                        email="unique@example.in",
                        phone="+91-80-2222-0001",
                    ),
                    Customer(
                        customer_code="CUST-DUP-1",
                        name="Shared Name Co",
                        email="dup1@example.in",
                        phone="+91-80-2222-0002",
                    ),
                    Customer(
                        customer_code="CUST-DUP-2",
                        name="Shared Name Co",
                        email="dup2@example.in",
                        phone="+91-80-2222-0003",
                    ),
                ]
            )
            db.commit()

            s = _sbx_sync_settings()
            contacts = [
                # Populated non-matching contact_number must NOT fall back to email/name
                {
                    "contact_id": "ZC-NOFALLBACK-NUM",
                    "contact_number": "WRONG-CODE",
                    "email": "unique@example.in",
                    "contact_name": "Unique Logistics",
                    "status": "active",
                },
                # Populated non-matching email must NOT fall back to name
                {
                    "contact_id": "ZC-NOFALLBACK-EMAIL",
                    "contact_number": "",
                    "email": "wrong@example.in",
                    "contact_name": "Unique Logistics",
                    "status": "active",
                },
                # Unique email matches when contact_number is empty (case-insensitive)
                {
                    "contact_id": "ZC-EMAIL-OK",
                    "contact_number": "",
                    "email": "UNIQUE@EXAMPLE.IN",
                    "contact_name": "Other Name",
                    "status": "active",
                },
                # Unique name matches when contact_number and email are empty
                {
                    "contact_id": "ZC-NAME-OK",
                    "contact_number": "",
                    "email": "",
                    "contact_name": "Unique Logistics",
                    "status": "active",
                },
                # Ambiguous name leaves local_reference=None
                {
                    "contact_id": "ZC-NAME-AMBIG",
                    "contact_number": "",
                    "email": "",
                    "contact_name": "Shared Name Co",
                    "status": "active",
                },
            ]
            http = _make_transport(
                s,
                lambda _r: httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "contacts": contacts,
                        "page_context": {"page": 1, "has_more_page": False},
                    },
                ),
            )
            SandboxCustomerSyncService(db, settings=s, http_transport=http).sync_customers(actor=None)

            rows = {
                m.zoho_entity_id: m.local_reference
                for m in db.scalars(
                    select(ZohoExternalMapping).where(
                        ZohoExternalMapping.organization_id == "SBXORG123"
                    )
                ).all()
            }
            assert rows["ZC-NOFALLBACK-NUM"] is None
            assert rows["ZC-NOFALLBACK-EMAIL"] is None
            assert rows["ZC-EMAIL-OK"] == "CUST-UNIQUE"
            assert rows["ZC-NAME-OK"] == "CUST-UNIQUE"
            assert rows["ZC-NAME-AMBIG"] is None
    finally:
        engine.dispose()


def test_duplicate_local_reference_and_inactive_deleted_block_resolution(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "ambig_deleted.db")
    try:
        with factory() as db:
            db.add(
                Customer(
                    customer_code="CUST-AMB",
                    name="Ambiguous Co",
                    email="amb@example.in",
                    phone="+91-80-3333-0001",
                )
            )
            db.add(
                Customer(
                    customer_code="CUST-INACT",
                    name="Inactive Co",
                    email="inact@example.in",
                    phone="+91-80-3333-0002",
                )
            )
            db.commit()

            s = _sbx_sync_settings()
            http = _make_transport(
                s,
                lambda _r: httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "contacts": [
                            {
                                "contact_id": "ZC-AMB-1",
                                "contact_number": "CUST-AMB",
                                "status": "active",
                            },
                            {
                                "contact_id": "ZC-AMB-2",
                                "contact_number": "CUST-AMB",
                                "status": "active",
                            },
                            {
                                "contact_id": "ZC-INACT-1",
                                "contact_number": "CUST-INACT",
                                "status": "inactive",
                            },
                        ],
                        "page_context": {"page": 1, "has_more_page": False},
                    },
                ),
            )
            SandboxCustomerSyncService(db, settings=s, http_transport=http).sync_customers(actor=None)

            with pytest.raises(AppError) as exc_amb:
                resolve_sandbox_customer_id(
                    db, organization_id="SBXORG123", customer_code="CUST-AMB"
                )
            assert exc_amb.value.code == "ambiguous_zoho_customer_mapping"

            inact_row = db.scalar(
                select(ZohoExternalMapping).where(
                    ZohoExternalMapping.zoho_entity_id == "ZC-INACT-1"
                )
            )
            assert inact_row is not None
            assert inact_row.is_deleted_in_zoho is True

            with pytest.raises(AppError) as exc_miss:
                resolve_sandbox_customer_id(
                    db, organization_id="SBXORG123", customer_code="CUST-INACT"
                )
            assert exc_miss.value.code == "missing_zoho_customer_mapping"
    finally:
        engine.dispose()


def test_sandbox_customer_sync_governance_write_disabled_and_allowlist(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "gov_8e6.db")
    try:
        with factory() as db:
            # Missing from allowlist -> 403 before OAuth
            s_denied = _sbx_sync_settings(zoho_sandbox_allowed_actions="credit_note_review")
            oauth_calls = [0]
            http_denied = _make_transport(
                s_denied,
                lambda _r: httpx.Response(200, json={"code": 0, "contacts": [], "page_context": {"page": 1, "has_more_page": False}}),
                oauth_counter=oauth_calls,
            )
            with pytest.raises(AppError) as exc:
                SandboxCustomerSyncService(
                    db, settings=s_denied, http_transport=http_denied
                ).sync_customers(actor=None)
            assert exc.value.status_code == 403
            assert exc.value.code == "sandbox_action_not_allowed"
            assert oauth_calls[0] == 0

            # Allowlisted with zoho_sandbox_write_enabled=False -> succeeds
            s_ok = _sbx_sync_settings(
                zoho_sandbox_write_enabled=False,
                zoho_sandbox_allowed_actions="sandbox_customer_sync",
            )
            http_ok = _make_transport(
                s_ok,
                lambda _r: httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "contacts": [],
                        "page_context": {"page": 1, "has_more_page": False},
                    },
                ),
            )
            res = SandboxCustomerSyncService(
                db, settings=s_ok, http_transport=http_ok
            ).sync_customers(actor=None)
            assert res.fetch_status == "success"
    finally:
        engine.dispose()


def test_sandbox_customer_sync_endpoint_rbac(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "rbac_8e6.db")
    try:
        with factory() as db:
            db.add_all(
                [
                    User(
                        user_id="USR-8E6-SUP",
                        full_name="Support Agent",
                        email="sup.8e6@apex.example.in",
                        password_hash=hash_password("Support123!"),
                        role="SUPPORT_AGENT",
                        is_active=True,
                    ),
                    User(
                        user_id="USR-8E6-ADM",
                        full_name="Ops Admin",
                        email="adm.8e6@apex.example.in",
                        password_hash=hash_password("AdminPass123!"),
                        role="OPS_ADMIN",
                        is_active=True,
                    ),
                    User(
                        user_id="USR-8E6-APP",
                        full_name="Finance Approver",
                        email="app.8e6@apex.example.in",
                        password_hash=hash_password("Approver123!"),
                        role="FINANCE_APPROVER",
                        is_active=True,
                    ),
                    Customer(
                        customer_code="CUST-API-1",
                        name="API Sync Customer",
                        email="api.cust@example.in",
                        phone="+91-80-4444-0001",
                    ),
                ]
            )
            db.commit()

        s = _sbx_sync_settings()
        http = _make_transport(
            s,
            lambda _r: httpx.Response(
                200,
                json={
                    "code": 0,
                    "contacts": [
                        {
                            "contact_id": "ZC-API-1",
                            "contact_number": "CUST-API-1",
                            "status": "active",
                            "currency_code": "INR",
                        }
                    ],
                    "page_context": {"page": 1, "has_more_page": False},
                },
            ),
        )

        app = create_app()

        def _override_db() -> Generator[Session, None, None]:
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = _override_db
        app.dependency_overrides[get_sandbox_customer_sync_deps] = lambda: (s, http)

        with TestClient(app) as client:
            sup_tok = client.post(
                "/api/v1/auth/login",
                json={"email": "sup.8e6@apex.example.in", "password": "Support123!"},
            ).json()["access_token"]
            denied = client.post(
                "/api/v1/integrations/zoho/books/sandbox/customers/sync",
                headers={"Authorization": f"Bearer {sup_tok}"},
            )
            assert denied.status_code == 403

            for email, pw in (
                ("adm.8e6@apex.example.in", "AdminPass123!"),
                ("app.8e6@apex.example.in", "Approver123!"),
            ):
                tok = client.post(
                    "/api/v1/auth/login", json={"email": email, "password": pw}
                ).json()["access_token"]
                ok = client.post(
                    "/api/v1/integrations/zoho/books/sandbox/customers/sync",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert ok.status_code == 200
                body = ok.json()
                assert body["organization_id"] == "SBXORG123"
                assert body["fetch_status"] == "success"
                assert body["records_fetched"] == 1
        app.dependency_overrides.clear()
    finally:
        engine.dispose()


def test_concurrent_first_run_sqlite_checkpoint_initialization(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "concurrent_init.db")
    try:
        with factory() as db:
            db.add(
                Customer(
                    customer_code="CUST-CONC-1",
                    name="Concurrent Co",
                    email="conc@example.in",
                    phone="+91-80-5555-0001",
                )
            )
            db.commit()

        s = _sbx_sync_settings()
        barrier = Barrier(2)

        def _worker() -> str:
            http = _make_transport(
                s,
                lambda _r: httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "contacts": [
                            {
                                "contact_id": "ZC-CONC-1",
                                "contact_number": "CUST-CONC-1",
                                "status": "active",
                                "currency_code": "INR",
                            }
                        ],
                        "page_context": {"page": 1, "has_more_page": False},
                    },
                ),
            )
            with factory() as session:
                barrier.wait(timeout=5)
                res = SandboxCustomerSyncService(
                    session, settings=s, http_transport=http
                ).sync_customers(actor=None)
                return res.fetch_status

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _i: _worker(), range(2)))

        assert statuses == ["success", "success"]
        with factory() as db:
            cps = list(
                db.scalars(
                    select(ZohoSyncCheckpoint).where(
                        ZohoSyncCheckpoint.organization_id == "SBXORG123",
                        ZohoSyncCheckpoint.entity_type == "customers",
                    )
                ).all()
            )
            assert len(cps) == 1
            maps = list(
                db.scalars(
                    select(ZohoExternalMapping).where(
                        ZohoExternalMapping.organization_id == "SBXORG123",
                        ZohoExternalMapping.entity_type == "customers",
                    )
                ).all()
            )
            assert len(maps) == 1
            assert maps[0].zoho_entity_id == "ZC-CONC-1"
    finally:
        engine.dispose()


def test_postgresql_advisory_xact_lock_and_conflict_safe_checkpoint_init(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "pg_sim.db")
    try:
        s = _sbx_sync_settings()
        http = _make_transport(
            s,
            lambda _r: httpx.Response(
                200,
                json={"code": 0, "contacts": [], "page_context": {"page": 1, "has_more_page": False}},
            ),
        )
        pg_dialect = postgresql.dialect()
        with factory() as db:
            svc = SandboxCustomerSyncService(db, settings=s, http_transport=http)
            events: list[str] = []
            cp_row = ZohoSyncCheckpoint(
                organization_id="SBXORG123",
                entity_type="customers",
                fetch_status="not_run",
            )
            scalar_calls = [0]

            mock_db = MagicMock()
            mock_db.bind.dialect.name = "postgresql"

            def _exec(stmt, params=None):
                sql_str = str(stmt.compile(dialect=pg_dialect))
                if "pg_advisory_xact_lock" in sql_str:
                    assert isinstance(params, dict)
                    k1, k2 = params["k1"], params["k2"]
                    assert isinstance(k1, int) and -(2**31) <= k1 < 2**31
                    assert isinstance(k2, int) and -(2**31) <= k2 < 2**31
                    events.append("advisory_lock")

            def _scalar(stmt):
                compiled_sql = str(stmt.compile(dialect=pg_dialect))
                scalar_calls[0] += 1
                if scalar_calls[0] == 1:
                    assert "FOR UPDATE" in compiled_sql.upper()
                    events.append("select_for_update_1")
                    return None
                events.append("checkpoint_lookup")
                return cp_row

            def _scalars(stmt):
                compiled_sql = str(stmt.compile(dialect=pg_dialect))
                res = MagicMock()
                if "zoho_sync_checkpoints" in compiled_sql:
                    assert "FOR UPDATE" in compiled_sql.upper()
                    events.append("select_for_update_2")
                    res.all.return_value = [cp_row]
                else:
                    events.append("mappings_lookup")
                    res.all.return_value = []
                return res

            def _begin_nested():
                events.append("begin_nested")
                ctx = MagicMock()
                ctx.__enter__.return_value = None
                ctx.__exit__.return_value = False
                return ctx

            def _flush():
                events.append("flush_integrity_error")
                raise IntegrityError("insert", {}, Exception("duplicate key"))

            def _commit():
                events.append("commit")

            mock_db.execute.side_effect = _exec
            mock_db.scalar.side_effect = _scalar
            mock_db.scalars.side_effect = _scalars
            mock_db.begin_nested.side_effect = _begin_nested
            mock_db.flush.side_effect = _flush
            mock_db.commit.side_effect = _commit
            svc.db = mock_db

            outcome = svc.sync_customers(actor=None)

            assert outcome.fetch_status == "success"
            assert events[:5] == [
                "advisory_lock",
                "select_for_update_1",
                "begin_nested",
                "flush_integrity_error",
                "select_for_update_2",
            ]
            assert events.index("advisory_lock") < events.index("checkpoint_lookup")
            assert events[-1] == "commit"
            assert events.count("commit") == 1
    finally:
        engine.dispose()


def test_empty_sandbox_organization_id_fails_closed_before_http(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "empty_org.db")
    try:
        with factory() as db:
            s = _sbx_sync_settings(zoho_sandbox_organization_id="   ")
            oauth_calls = [0]
            http_calls = [0]

            def _books(_r: httpx.Request) -> httpx.Response:
                http_calls[0] += 1
                return httpx.Response(200, json={"code": 0, "contacts": []})

            http = _make_transport(s, _books, oauth_counter=oauth_calls)
            with pytest.raises(AppError) as exc:
                SandboxCustomerSyncService(db, settings=s, http_transport=http).sync_customers(
                    actor=None
                )
            assert exc.value.status_code == 422
            assert exc.value.code == "invalid_zoho_sandbox_organization_id"
            assert oauth_calls[0] == 0
            assert http_calls[0] == 0
    finally:
        engine.dispose()


def test_missing_contact_id_skipped_with_warning(tmp_path: Path) -> None:
    engine, factory = _make_session_factory(tmp_path, "missing_cid.db")
    try:
        with factory() as db:
            s = _sbx_sync_settings()
            http = _make_transport(
                s,
                lambda _r: httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "contacts": [
                            {"contact_number": "CUST-NO-ID", "status": "active"},
                            {"contact_id": "   ", "contact_number": "CUST-BLANK-ID"},
                        ],
                        "page_context": {"page": 1, "has_more_page": False},
                    },
                ),
            )
            outcome = SandboxCustomerSyncService(db, settings=s, http_transport=http).sync_customers(
                actor=None
            )
            assert outcome.fetch_status == "success"
            assert outcome.records_fetched == 2
            assert outcome.mappings_created == 0
            assert len(outcome.warnings) == 2
            assert all("contact_id" in w for w in outcome.warnings)
    finally:
        engine.dispose()
