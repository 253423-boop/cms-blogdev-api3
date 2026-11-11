"""REST controller for triggering Google metrics synchronization."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.clients.api1_metrics_resolver import Api1MetricsResolverClient
from app.clients.google.errors import (
    GoogleConfigurationError,
    GoogleConnectionError,
    GooglePermissionError,
    GoogleRateLimitError,
    GoogleSyncInProgressError,
    GoogleTransactionUnavailableError,
)
from app.clients.google.ga4_client import GoogleAnalyticsClient
from app.clients.google.search_console_client import GoogleSearchConsoleClient
from app.core.config import get_settings
from app.core.database import MongoDatabase
from app.models.metrics import MetricSource
from app.models.sync import ProviderSyncDetail, SyncRequest, SyncResponse, SyncSourceOption
from app.repository.google_sync_lease_repository import GoogleSyncLeaseRepository
from app.repository.metrics_repository import MetricsRepository
from app.services.google_sync_service import GoogleSynchronizationService
from app.services.metrics_service import MetricsService

router = APIRouter(prefix="/sync", tags=["sync"])


def get_google_sync_service(request: Request) -> GoogleSynchronizationService:
    """Dependency provider for GoogleSynchronizationService wired to app state."""

    settings = get_settings()
    database: MongoDatabase = request.app.state.database
    metrics_service: MetricsService = request.app.state.metrics_service
    metrics_repo = MetricsRepository(database)
    sync_leases = GoogleSyncLeaseRepository(database, metrics_repo)

    return GoogleSynchronizationService(
        settings=settings,
        metrics_service=metrics_service,
        ga4_client=GoogleAnalyticsClient(settings),
        search_console_client=GoogleSearchConsoleClient(settings),
        url_resolver=Api1MetricsResolverClient(settings),
        sync_leases=sync_leases,
    )


@router.post("", response_model=SyncResponse)
async def trigger_sync(
    payload: SyncRequest,
    sync_service: Annotated[GoogleSynchronizationService, Depends(get_google_sync_service)],
) -> SyncResponse:
    """Execute on-demand metrics synchronization for GA4 and/or Search Console."""

    if payload.start_date is not None and payload.end_date is not None:
        start_date = payload.start_date
        end_date = payload.end_date
    else:
        start_date, end_date = sync_service.scheduled_window(date.today())

    sources_to_sync: list[MetricSource] = []
    if payload.source == SyncSourceOption.GA4:
        sources_to_sync = [MetricSource.GA4]
    elif payload.source == SyncSourceOption.SEARCH_CONSOLE:
        sources_to_sync = [MetricSource.SEARCH_CONSOLE]
    elif payload.source == SyncSourceOption.ALL:
        sources_to_sync = [MetricSource.GA4, MetricSource.SEARCH_CONSOLE]

    details: list[ProviderSyncDetail] = []
    total_records = 0

    for source in sources_to_sync:
        try:
            records_count = await sync_service.sync(
                source=source,
                site_id=payload.site_id,
                start_date=start_date,
                end_date=end_date,
            )
            details.append(
                ProviderSyncDetail(
                    source=source.value,
                    records_synced=records_count,
                    status="completed",
                )
            )
            total_records += records_count
        except GoogleSyncInProgressError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Synchronization already in progress for source '{source.value}': {exc}",
            ) from exc
        except GoogleConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Configuration error for source '{source.value}': {exc}",
            ) from exc
        except GoogleRateLimitError as exc:
            headers = {}
            if exc.retry_after_seconds is not None:
                headers["Retry-After"] = str(int(exc.retry_after_seconds))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for source '{source.value}': {exc}",
                headers=headers,
            ) from exc
        except GooglePermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Permission error from provider '{source.value}': {exc}",
            ) from exc
        except GoogleConnectionError as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=f"Connection error reaching provider '{source.value}': {exc}",
            ) from exc
        except GoogleTransactionUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Storage transaction unavailable for source '{source.value}': {exc}",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

    return SyncResponse(
        site_id=payload.site_id,
        start_date=start_date,
        end_date=end_date,
        total_records=total_records,
        details=details,
    )
