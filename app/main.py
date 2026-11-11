"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from strawberry.fastapi import GraphQLRouter

from app.controllers.dependencies import require_api3_service
from app.controllers.graphql.schema import schema
from app.controllers.health import router as health_router
from app.controllers.sync import router as sync_router
from app.core.config import get_settings
from app.core.database import MongoDatabase
from app.repository.metrics_repository import MetricsRepository
from app.services.metrics_service import MetricsService


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize and close external infrastructure clients."""

    database = MongoDatabase(get_settings())
    database.connect()
    app.state.database = database
    app.state.metrics_service = MetricsService(MetricsRepository(database))
    yield
    database.close()


def create_app() -> FastAPI:
    """Create the API application for serving and testing."""

    settings = get_settings()
    app = FastAPI(title=settings.app_name, debug=settings.debug, lifespan=lifespan)
    app.include_router(health_router)
    async def get_context(request: Request):
        return {"metrics_service": request.app.state.metrics_service}

    app.include_router(
        GraphQLRouter(
            schema,
            context_getter=get_context,
            dependencies=[Depends(require_api3_service)],
        ),
        prefix="/graphql",
    )
    app.include_router(
        sync_router,
        prefix="/api",
        dependencies=[Depends(require_api3_service)],
    )
    return app


app = create_app()
