from datetime import datetime, timezone

from fastapi import APIRouter

from app.core.config import get_settings
from app.database.session import check_database_connection
from app.schemas.health import HealthResponse

router = APIRouter(tags=["Health"])


@router.get("/health", response_model=HealthResponse, summary="Service health check")
def get_health() -> HealthResponse:
    """Return service and database health status."""
    settings = get_settings()
    db_connected = check_database_connection()
    return HealthResponse(
        status="healthy" if db_connected else "degraded",
        service=settings.app_name,
        company=settings.company_name,
        version=settings.app_version,
        environment=settings.environment,
        database="connected" if db_connected else "disconnected",
        timestamp=datetime.now(timezone.utc),
    )
