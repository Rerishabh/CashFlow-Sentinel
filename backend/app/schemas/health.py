from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Health-check response schema."""

    status: Literal["healthy", "degraded"]
    service: str
    company: str
    version: str
    environment: str
    database: Literal["connected", "disconnected"]
    timestamp: datetime
