"""Health-check application service."""

from app.models.health import HealthResponse
from app.repository.health_repository import HealthRepository


class HealthService:
    """Builds the service health representation."""

    def __init__(self, repository: HealthRepository) -> None:
        self._repository = repository

    async def get_health(self) -> HealthResponse:
        """Report application health without exposing connection details."""

        is_available = await self._repository.is_database_available()
        return HealthResponse(
            status="ok" if is_available else "degraded",
            database="connected" if is_available else "unavailable",
        )
