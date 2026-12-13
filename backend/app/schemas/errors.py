from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Structured error payload."""

    code: str
    message: str
    path: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    details: Optional[Any] = None


class ErrorResponse(BaseModel):
    """Standard error envelope."""

    error: ErrorDetail
