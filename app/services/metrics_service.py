"""Use cases for recording and reading historical metrics."""

from datetime import date

from app.models.metrics import MetricQuery, MetricRecord, MetricSource
from app.repository.metrics_repository import MetricsRepository


class MetricsService:
    """Coordinates validation models and the metric persistence port."""

    def __init__(self, repository: MetricsRepository) -> None:
        self._repository = repository

    async def record(self, metric: MetricRecord) -> MetricRecord:
        """Persist an idempotent metric record supplied by an ingestion adapter."""

        return await self._repository.upsert(metric)

    async def get_for_site(
        self,
        site_id: str,
        start_date: date,
        end_date: date,
        source: MetricSource | None = None,
    ) -> list[MetricRecord]:
        """Get site-wide records matching an inclusive date range."""

        query = MetricQuery(
            site_id=site_id,
            start_date=start_date,
            end_date=end_date,
            source=source,
        )
        return await self._repository.find_for_site(query)

    async def get_for_publication(
        self,
        site_id: str,
        publication_id: str,
        start_date: date,
        end_date: date,
        source: MetricSource | None = None,
    ) -> list[MetricRecord]:
        """Get records for one publication matching an inclusive date range."""

        if not publication_id.strip():
            raise ValueError("publication_id must not be empty")
        query = MetricQuery(
            site_id=site_id,
            start_date=start_date,
            end_date=end_date,
            source=source,
        )
        return await self._repository.find_for_publication(query, publication_id)
