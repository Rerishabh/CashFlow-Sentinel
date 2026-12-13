from fastapi.testclient import TestClient


def test_health_check_returns_healthy(client: TestClient) -> None:
    """GET /api/v1/health should return 200 with healthy service and DB status."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "CashFlow Sentinel"
    assert data["company"] == "Apex Logistics Pvt. Ltd."
    assert data["database"] == "connected"
    assert "timestamp" in data
    assert "version" in data


def test_structured_not_found_error(client: TestClient) -> None:
    """Unknown routes should return the structured error envelope."""
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == 404

    data = response.json()
    assert "error" in data
    assert data["error"]["code"] == "http_404"
    assert data["error"]["path"] == "/api/v1/does-not-exist"
    assert "message" in data["error"]
