"""Disabled-by-default orchestration for future Google metric synchronization."""

import asyncio
from collections.abc import Callable
from datetime import date, timedelta

from app.adapters.google_metrics import ga4_to_metrics, search_console_to_metrics
from app.clients.google.errors import GoogleConfigurationError
from app.clients.google.ga4_client import GoogleAnalyticsClient
from app.clients.google.search_console_client import GoogleSearchConsoleClient
from app.clients.api1_metrics_resolver import Api1MetricsResolverClient
from app.core.config import Settings
from app.models.metrics import MetricQuery, MetricRecord, MetricSource
from app.repository.google_sync_lease_repository import GoogleSyncLeaseRepository
from app.services.metrics_service import MetricsService


class GoogleSynchronizationService:
    """Coordinates explicit Google sync requests; it schedules nothing by itself."""

    def __init__(
        self,
        settings: Settings,
        metrics_service: MetricsService,
        ga4_client: GoogleAnalyticsClient,
        search_console_client: GoogleSearchConsoleClient,
        url_resolver: Api1MetricsResolverClient | None = None,
        sync_leases: GoogleSyncLeaseRepository | None = None,
    ) -> None:
        self._settings = settings
        self._metrics_service = metrics_service
        self._ga4_client = ga4_client
        self._search_console_client = search_console_client
        self._url_resolver = url_resolver
        self._sync_leases = sync_leases
        self._sync_lock = asyncio.Lock()

    async def sync(
        self,
        source: MetricSource,
        site_id: str,
        start_date: date,
        end_date: date,
        page_to_publication_id: Callable[[str], str | None] | None = None,
    ) -> int:
        """Run one validated, serialized provider sync without exposing a transport API."""

        self._validate_request(source, site_id, start_date, end_date)
        self._ensure_enabled()
        if self._sync_leases is None:
            raise GoogleConfigurationError("Google synchronization requires transactional lease storage")

        # The local lock reduces duplicate work in one process; MongoDB leases cover all processes.
        async with self._sync_lock:
            lease = await self._sync_leases.acquire(site_id, source, start_date, end_date)
            try:
                if source is MetricSource.GA4:
                    rows = await asyncio.to_thread(
                        self._ga4_client.fetch_daily_traffic, site_id, start_date, end_date
                    )
                    lease = await self._sync_leases.renew(lease)
                    records = ga4_to_metrics(site_id, rows)
                else:
                    rows = await asyncio.to_thread(
                        self._search_console_client.fetch_daily_page_metrics,
                        site_id,
                        start_date,
                        end_date,
                    )
                    if rows and self._url_resolver is not None:
                        resolutions = await asyncio.to_thread(
                            self._url_resolver.resolve, site_id, [row.page for row in rows]
                        )
                        page_to_publication_id = resolutions.get
                    lease = await self._sync_leases.renew(lease)
                    records = search_console_to_metrics(site_id, rows, page_to_publication_id)
                await self._sync_leases.store(lease, records)
                return len(records)
            finally:
                await self._sync_leases.release(lease)

    async def sync_ga4(self, site_id: str, start_date: date, end_date: date) -> int:
        """Persist GA4 records only after a future authorized caller enables sync."""

        return await self.sync(MetricSource.GA4, site_id, start_date, end_date)

    def scheduled_window(self, reference_date: date) -> tuple[date, date]:
        """Build a future scheduler's inclusive lookback window without running it."""

        return (
            reference_date - timedelta(days=self._settings.google_sync_lookback_days - 1),
            reference_date,
        )

    async def sync_search_console(
        self,
        site_id: str,
        start_date: date,
        end_date: date,
        page_to_publication_id: Callable[[str], str | None] | None = None,
    ) -> int:
        """Persist Search Console records after a future authorized sync trigger."""

        return await self.sync(
            MetricSource.SEARCH_CONSOLE,
            site_id,
            start_date,
            end_date,
            page_to_publication_id,
        )

    @staticmethod
    def _validate_request(
        source: MetricSource, site_id: str, start_date: date, end_date: date
    ) -> None:
        """Reject invalid internal sync requests before contacting a provider."""

        if source not in {MetricSource.GA4, MetricSource.SEARCH_CONSOLE}:
            raise ValueError("source must be GA4 or SEARCH_CONSOLE")
        MetricQuery(site_id=site_id, start_date=start_date, end_date=end_date, source=source)

    def _ensure_enabled(self) -> None:
        if not self._settings.google_sync_enabled:
            raise GoogleConfigurationError(
                "Google synchronization is disabled; enable it only in phase 3B"
            )
