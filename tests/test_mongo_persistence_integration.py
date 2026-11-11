"""Real MongoDB persistence integration tests for the isolated test container."""

import asyncio
from datetime import date

from app.controllers.graphql.schema import schema
from app.core.database import MongoDatabase
from app.models.metrics import MetricQuery, MetricRecord, MetricSource
from app.repository.metrics_repository import MetricsRepository
from app.services.metrics_service import MetricsService
from tests.mongo_test_environment import (
    assert_isolated_mongo_test_target,
    configure_isolated_mongo_test_environment,
)


def _repository(monkeypatch):
    settings = configure_isolated_mongo_test_environment(monkeypatch)
    assert_isolated_mongo_test_target(settings)
    database = MongoDatabase(settings)
    database.connect()
    return MetricsRepository(database), database


async def _reset(repository: MetricsRepository) -> None:
    await repository._collection.drop()


def test_mongo_upsert_is_idempotent_and_creates_unique_identity_index(monkeypatch) -> None:
    """One provider/day identity is replaced atomically instead of duplicated."""

    async def scenario() -> None:
        repository, database = _repository(monkeypatch)
        try:
            await _reset(repository)
            original = MetricRecord(
                site_id="site-a",
                metric_date=date(2026, 10, 10),
                source=MetricSource.GA4,
                users=12,
                sessions=15,
                page_views=18,
            )
            replacement = original.model_copy(update={"users": 20, "sessions": 22})

            await repository.upsert(original)
            stored = await repository.upsert(replacement)

            assert stored.users == 20
            assert await repository._collection.count_documents({}) == 1
            index = (await repository._collection.index_information())["daily_metric_identity"]
            assert index["unique"] is True
            assert index["key"] == [
                ("site_id", 1),
                ("publication_id", 1),
                ("metric_date", 1),
                ("source", 1),
            ]
        finally:
            await _reset(repository)
            database.close()

    asyncio.run(scenario())


def test_mongo_queries_isolate_sites_publications_and_inclusive_dates(monkeypatch) -> None:
    """Repository reads do not mix sites, publication scopes, or dates."""

    async def scenario() -> None:
        repository, database = _repository(monkeypatch)
        try:
            await _reset(repository)
            records = [
                MetricRecord(
                    site_id="site-a",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.GA4,
                    users=12,
                ),
                MetricRecord(
                    site_id="site-a",
                    metric_date=date(2026, 10, 11),
                    source=MetricSource.GA4,
                    users=13,
                ),
                MetricRecord(
                    site_id="site-a",
                    publication_id="publication-a",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.SEARCH_CONSOLE,
                    clicks=3,
                ),
                MetricRecord(
                    site_id="site-a",
                    publication_id="publication-b",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.SEARCH_CONSOLE,
                    clicks=8,
                ),
                MetricRecord(
                    site_id="site-b",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.GA4,
                    users=99,
                ),
            ]
            for record in records:
                await repository.upsert(record)

            day_ten = MetricQuery(
                site_id="site-a", start_date=date(2026, 10, 10), end_date=date(2026, 10, 10)
            )
            inclusive_range = MetricQuery(
                site_id="site-a", start_date=date(2026, 10, 10), end_date=date(2026, 10, 11)
            )
            empty_range = MetricQuery(
                site_id="site-a", start_date=date(2026, 10, 12), end_date=date(2026, 10, 12)
            )

            site_metrics = await repository.find_for_site(day_ten)
            publication_metrics = await repository.find_for_publication(day_ten, "publication-a")
            assert [(metric.site_id, metric.publication_id, metric.users) for metric in site_metrics] == [
                ("site-a", None, 12)
            ]
            assert [metric.publication_id for metric in publication_metrics] == ["publication-a"]
            assert [metric.metric_date for metric in await repository.find_for_site(inclusive_range)] == [
                date(2026, 10, 10),
                date(2026, 10, 11),
            ]
            assert await repository.find_for_site(empty_range) == []
        finally:
            await _reset(repository)
            database.close()

    asyncio.run(scenario())


def test_graphql_serializes_metrics_read_from_real_mongodb(monkeypatch) -> None:
    """Strawberry returns API 1-compatible records persisted in the isolated database."""

    async def scenario() -> None:
        repository, database = _repository(monkeypatch)
        try:
            await _reset(repository)
            await repository.upsert(
                MetricRecord(
                    site_id="site-a",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.GA4,
                    users=12,
                    sessions=15,
                    page_views=18,
                )
            )
            await repository.upsert(
                MetricRecord(
                    site_id="site-a",
                    publication_id="publication-a",
                    metric_date=date(2026, 10, 10),
                    source=MetricSource.SEARCH_CONSOLE,
                    clicks=3,
                    impressions=10,
                    click_through_rate=0.3,
                    average_position=4.5,
                )
            )
            query = """
            query Metrics($siteId: String!, $publicationId: String!, $startDate: Date!, $endDate: Date!) {
              siteMetrics(siteId: $siteId, startDate: $startDate, endDate: $endDate) {
                metricDate publicationId source users sessions pageViews clicks impressions
                clickThroughRate averagePosition
              }
              publicationMetrics(siteId: $siteId, publicationId: $publicationId, startDate: $startDate, endDate: $endDate) {
                metricDate publicationId source users sessions pageViews clicks impressions
                clickThroughRate averagePosition
              }
            }
        """
            result = await schema.execute(
                query,
                variable_values={
                    "siteId": "site-a",
                    "publicationId": "publication-a",
                    "startDate": "2026-10-10",
                    "endDate": "2026-10-10",
                },
                context_value={"metrics_service": MetricsService(repository)},
            )

            assert result.errors is None
            assert result.data == {
            "siteMetrics": [
                {
                    "metricDate": "2026-10-10",
                    "publicationId": None,
                    "source": "ga4",
                    "users": 12,
                    "sessions": 15,
                    "pageViews": 18,
                    "clicks": None,
                    "impressions": None,
                    "clickThroughRate": None,
                    "averagePosition": None,
                }
            ],
            "publicationMetrics": [
                {
                    "metricDate": "2026-10-10",
                    "publicationId": "publication-a",
                    "source": "search_console",
                    "users": None,
                    "sessions": None,
                    "pageViews": None,
                    "clicks": 3,
                    "impressions": 10,
                    "clickThroughRate": 0.3,
                    "averagePosition": 4.5,
                }
            ],
            }
        finally:
            await _reset(repository)
            database.close()

    asyncio.run(scenario())
