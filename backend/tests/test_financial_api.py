from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.auth_deps import get_current_user
from app.database.init_db import init_db
from app.database.seed_demo import seed_demo_data
from app.database.session import create_db_engine, get_db
from app.main import create_app
from app.models.user import User


@pytest.fixture
def seeded_client(tmp_path: Path) -> Generator[TestClient, None, None]:
    """Provide a TestClient backed by an isolated seeded SQLite database."""
    db_path = tmp_path / "api_test.db"
    test_engine = create_db_engine(f"sqlite:///{db_path}")
    init_db(target_engine=test_engine)
    test_session_local = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    with test_session_local() as db:
        seed_demo_data(db)

    def _override_get_db() -> Generator[Session, None, None]:
        db = test_session_local()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: User(
        user_id="USR-TEST-ADMIN",
        full_name="Test Admin",
        email="test@example.in",
        password_hash="unused",
        role="OPS_ADMIN",
        is_active=True,
    )

    with TestClient(app) as client:
        yield client

    app.dependency_overrides.clear()
    test_engine.dispose()


@pytest.mark.parametrize(
    ("endpoint", "expected_total"),
    [
        ("/api/v1/customers", 10),
        ("/api/v1/invoices", 20),
        ("/api/v1/payments", 25),
        ("/api/v1/disputes", 8),
        ("/api/v1/cases", 10),
    ],
)
def test_list_and_detail_endpoints(
    seeded_client: TestClient, endpoint: str, expected_total: int
) -> None:
    """List endpoints should return seeded totals and detail endpoints should return item 1."""
    list_resp = seeded_client.get(f"{endpoint}?page=1&page_size=5")
    assert list_resp.status_code == 200
    payload = list_resp.json()
    assert payload["total"] == expected_total
    assert payload["page"] == 1
    assert payload["page_size"] == 5
    assert len(payload["items"]) == 5

    first_id = payload["items"][0]["id"]
    detail_resp = seeded_client.get(f"{endpoint}/{first_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["id"] == first_id


def test_pagination_second_page(seeded_client: TestClient) -> None:
    """Pagination should return non-overlapping slices on subsequent pages."""
    page1 = seeded_client.get("/api/v1/invoices?page=1&page_size=7").json()
    page2 = seeded_client.get("/api/v1/invoices?page=2&page_size=7").json()

    assert page1["total"] == 20
    assert page1["total_pages"] == 3
    assert len(page1["items"]) == 7
    assert len(page2["items"]) == 7

    ids_page1 = {item["id"] for item in page1["items"]}
    ids_page2 = {item["id"] for item in page2["items"]}
    assert ids_page1.isdisjoint(ids_page2)


@pytest.mark.parametrize(
    "endpoint",
    [
        "/api/v1/customers/99999",
        "/api/v1/invoices/99999",
        "/api/v1/payments/99999",
        "/api/v1/disputes/99999",
        "/api/v1/cases/99999",
    ],
)
def test_missing_record_returns_structured_404(seeded_client: TestClient, endpoint: str) -> None:
    """Requesting a non-existent ID should return structured 404 JSON."""
    resp = seeded_client.get(endpoint)
    assert resp.status_code == 404
    data = resp.json()
    assert data["error"]["code"] == "not_found"
    assert data["error"]["path"] == endpoint


def test_write_methods_are_not_exposed(seeded_client: TestClient) -> None:
    """Stage 2 endpoints must remain strictly read-only."""
    for endpoint in (
        "/api/v1/customers",
        "/api/v1/invoices",
        "/api/v1/payments",
        "/api/v1/disputes",
        "/api/v1/cases",
    ):
        resp = seeded_client.post(endpoint, json={})
        assert resp.status_code == 405
