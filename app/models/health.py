"""Health-check response model."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Current application and database availability."""

    status: Literal["ok", "degraded"]
    database: Literal["connected", "unavailable"]
