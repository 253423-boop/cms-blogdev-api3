"""Metric domain, service, and GraphQL operation tests."""

import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.models.metrics import MetricRecord, MetricSource
from app.services.metrics_service import MetricsService


class InMemoryMetricsRepository:
    """Small repository double that preserves the production repository contract."""

    def __init__(self) -> None:
        self.records: list[MetricRecord] = []

    async def upsert(self, metric: MetricRecord) -> MetricRecord:
        self.records = [
            record
            for record in self.records
            if (
                record.site_id,
                record.publication_id,
                record.metric_date,
                record.source,
            )
            != (
                metric.site_id,
                metric.publication_id,
                metric.metric_date,
                metric.source,
            )
        ]
        self.records.append(metric)
        return metric

    async def find_for_site(self, query) -> list[MetricRecord]:
        return [
            record
            for record in self.records
            if record.site_id == query.site_id
            and record.publication_id is None
            and query.start_date <= record.metric_date <= query.end_date
            and (query.source is None or record.source == query.source)
        ]

    async def find_for_publication(self, query, publication_id: str) -> list[MetricRecord]:
        return [
            record
            for record in self.records
            if record.site_id == query.site_id
            and record.publication_id == publication_id
            and query.start_date <= record.metric_date <= query.end_date
            and (query.source is None or record.source == query.source)
        ]


def test_metric_record_requires_a_value() -> None:
    """Empty records cannot be stored as meaningful metrics."""

    with pytest.raises(ValidationError, match="At least one metric value is required"):
        MetricRecord(
            site_id="site-1",
            metric_date=date(2026, 10, 26),
            source=MetricSource.MANUAL,
        )


def test_metrics_service_filters_publication_and_dates() -> None:
    """The service delegates validated date and publication filtering."""

    repository = InMemoryMetricsRepository()
    service = MetricsService(repository)

    async def scenario() -> list[MetricRecord]:
        await service.record(
            MetricRecord(
                site_id="site-1",
                publication_id="post-1",
                metric_date=date(2026, 10, 10),
                source=MetricSource.MANUAL,
                visits=12,
            )
        )
        await service.record(
            MetricRecord(
                site_id="site-1",
                publication_id="post-2",
                metric_date=date(2026, 10, 10),
                source=MetricSource.MANUAL,
                visits=99,
            )
        )
        return await service.get_for_publication(
            "site-1", "post-1", date(2026, 10, 1), date(2026, 10, 31)
        )

    records = asyncio.run(scenario())

    assert [record.visits for record in records] == [12]


def test_graphql_records_and_queries_metrics(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """GraphQL reads records stored by the internal metrics service."""

    repository = InMemoryMetricsRepository()
    repository.records.append(
        MetricRecord(
            site_id="site-1",
            publication_id="post-1",
            metric_date=date(2026, 10, 26),
            source=MetricSource.MANUAL,
            visits=42,
            page_views=65,
        )
    )
    client.app.state.metrics_service = MetricsService(repository)

    query = """
        query {
          publicationMetrics(
            siteId: "site-1"
            publicationId: "post-1"
            startDate: "2026-10-01"
            endDate: "2026-10-31"
          ) {
            metricDate
            visits
            pageViews
          }
        }
    """
    response = client.post("/graphql", json={"query": query}, headers=graphql_headers)

    assert response.status_code == 200
    assert response.json() == {
        "data": {
            "publicationMetrics": [
                {"metricDate": "2026-10-26", "visits": 42, "pageViews": 65}
            ]
        }
    }


def test_graphql_metrics_keep_site_and_publication_scopes_separate(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """Site queries exclude publication rows while publication queries stay site-scoped."""

    repository = InMemoryMetricsRepository()
    repository.records.extend(
        [
            MetricRecord(
                site_id="site-1",
                metric_date=date(2026, 10, 10),
                source=MetricSource.GA4,
                users=12,
                sessions=15,
                page_views=18,
            ),
            MetricRecord(
                site_id="site-1",
                publication_id="post-1",
                metric_date=date(2026, 10, 10),
                source=MetricSource.SEARCH_CONSOLE,
                clicks=3,
                impressions=10,
                click_through_rate=0.3,
                average_position=4.5,
            ),
            MetricRecord(
                site_id="site-1",
                publication_id="post-2",
                metric_date=date(2026, 10, 10),
                source=MetricSource.SEARCH_CONSOLE,
                clicks=8,
                impressions=20,
                click_through_rate=0.4,
                average_position=3.0,
            ),
            MetricRecord(
                site_id="site-2",
                metric_date=date(2026, 10, 10),
                source=MetricSource.GA4,
                users=99,
            ),
            MetricRecord(
                site_id="site-1",
                metric_date=date(2026, 10, 9),
                source=MetricSource.GA4,
                users=7,
            ),
        ]
    )
    client.app.state.metrics_service = MetricsService(repository)

    site_query = """
        query SiteMetrics($siteId: String!, $startDate: Date!, $endDate: Date!) {
          siteMetrics(siteId: $siteId, startDate: $startDate, endDate: $endDate) {
            metricDate publicationId source users sessions pageViews clicks impressions
            clickThroughRate averagePosition
          }
        }
    """
    publication_query = """
        query PublicationMetrics($siteId: String!, $publicationId: String!, $startDate: Date!, $endDate: Date!) {
          publicationMetrics(siteId: $siteId, publicationId: $publicationId, startDate: $startDate, endDate: $endDate) {
            metricDate publicationId source users sessions pageViews clicks impressions
            clickThroughRate averagePosition
          }
        }
    """
    period = {"siteId": "site-1", "startDate": "2026-10-10", "endDate": "2026-10-10"}

    site_response = client.post(
        "/graphql", json={"query": site_query, "variables": period}, headers=graphql_headers
    )
    publication_response = client.post(
        "/graphql",
        json={
            "query": publication_query,
            "variables": {**period, "publicationId": "post-1"},
        },
        headers=graphql_headers,
    )
    empty_response = client.post(
        "/graphql",
        json={
            "query": site_query,
            "variables": {**period, "startDate": "2026-10-11", "endDate": "2026-10-11"},
        },
        headers=graphql_headers,
    )

    assert site_response.status_code == 200
    assert site_response.json() == {
        "data": {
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
            ]
        }
    }
    assert publication_response.status_code == 200
    assert publication_response.json()["data"]["publicationMetrics"] == [
        {
            "metricDate": "2026-10-10",
            "publicationId": "post-1",
            "source": "search_console",
            "users": None,
            "sessions": None,
            "pageViews": None,
            "clicks": 3,
            "impressions": 10,
            "clickThroughRate": 0.3,
            "averagePosition": 4.5,
        }
    ]
    assert empty_response.status_code == 200
    assert empty_response.json() == {"data": {"siteMetrics": []}}


def test_graphql_serializes_api1_source_values_in_lowercase(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """GraphQL returns the lowercase provider literals validated by API 1."""

    repository = InMemoryMetricsRepository()
    repository.records.extend(
        [
            MetricRecord(
                site_id="site-1",
                metric_date=date(2026, 10, 10),
                source=MetricSource.GA4,
                users=12,
            ),
            MetricRecord(
                site_id="site-1",
                metric_date=date(2026, 10, 11),
                source=MetricSource.SEARCH_CONSOLE,
                clicks=3,
            ),
            MetricRecord(
                site_id="site-1",
                metric_date=date(2026, 10, 12),
                source=MetricSource.MANUAL,
                visits=1,
            ),
        ]
    )
    client.app.state.metrics_service = MetricsService(repository)

    response = client.post(
        "/graphql",
        json={
            "query": """
                query SiteMetrics($siteId: String!, $startDate: Date!, $endDate: Date!) {
                  siteMetrics(siteId: $siteId, startDate: $startDate, endDate: $endDate) {
                    metricDate publicationId source users sessions pageViews clicks impressions
                    clickThroughRate averagePosition
                  }
                }
            """,
            "variables": {
                "siteId": "site-1",
                "startDate": "2026-10-10",
                "endDate": "2026-10-12",
            },
        },
        headers=graphql_headers,
    )

    assert response.status_code == 200
    assert [metric["source"] for metric in response.json()["data"]["siteMetrics"]] == [
        "ga4",
        "search_console",
        "manual",
    ]
