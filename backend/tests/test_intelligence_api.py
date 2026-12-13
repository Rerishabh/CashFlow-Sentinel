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
def intel_client(tmp_path: Path) -> Generator[TestClient, None, None]:
    """Provide a TestClient backed by an isolated seeded SQLite database."""
    db_path = tmp_path / "intel_api.db"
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


def test_intelligence_scan_results_and_summary(intel_client: TestClient) -> None:
    """POST /scan, GET /results, GET /results/{id}, and GET /summary should work end-to-end."""
    scan_resp = intel_client.post(
        "/api/v1/intelligence/scan",
        json={"as_of_date": "2026-12-13"},
    )
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert scan_data["scan_run"]["status"] == "completed"
    assert scan_data["scan_run"]["total_findings"] > 0
    assert len(scan_data["results"]) == scan_data["scan_run"]["total_findings"]

    # Validate structure of a finding
    first = scan_data["results"][0]
    for field in (
        "detection_id",
        "rule_code",
        "severity",
        "title",
        "description",
        "detected_amount_paise",
        "currency",
        "evidence_references",
        "confidence",
        "recommended_action",
        "detected_at",
    ):
        assert field in first
    assert first["currency"] == "INR"
    assert isinstance(first["detected_amount_paise"], int)

    # List results
    list_resp = intel_client.get("/api/v1/intelligence/results?page=1&page_size=50")
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] == scan_data["scan_run"]["total_findings"]

    # Filter by rule_code
    dup_resp = intel_client.get(
        "/api/v1/intelligence/results?rule_code=RULE_1_DUPLICATE_PAYMENT"
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["total"] >= 1

    # Detail lookup
    det_id = first["detection_id"]
    detail_resp = intel_client.get(f"/api/v1/intelligence/results/{det_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["detection_id"] == det_id

    # Missing detection_id -> structured 404
    missing_resp = intel_client.get("/api/v1/intelligence/results/DET-DOES-NOT-EXIST")
    assert missing_resp.status_code == 404
    assert missing_resp.json()["error"]["code"] == "not_found"

    # Summary endpoint
    summary_resp = intel_client.get("/api/v1/intelligence/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert summary["total_findings"] == scan_data["scan_run"]["total_findings"]
    assert summary["currency"] == "INR"
    assert isinstance(summary["by_severity"], dict)
    assert isinstance(summary["by_rule"], dict)
    assert summary["latest_scan"]["scan_reference"] == scan_data["scan_run"]["scan_reference"]
