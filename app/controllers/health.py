"""HTTP health endpoint."""

from fastapi import APIRouter, Request, Response, status

from app.core.database import MongoDatabase
from app.models.health import HealthResponse
from app.repository.health_repository import HealthRepository
from app.services.health_service import HealthService

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(request: Request, response: Response) -> HealthResponse:
    """Return application health and actual MongoDB reachability."""

    database: MongoDatabase = request.app.state.database
    result = await HealthService(HealthRepository(database)).get_health()
    if result.status == "degraded":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
