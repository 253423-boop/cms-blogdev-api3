"""GraphQL schema for API availability and historical metrics."""

from datetime import date
from enum import Enum

import strawberry
from graphql import GraphQLError
from pydantic import ValidationError
from strawberry.types import Info

from app.models.metrics import MetricRecord, MetricSource
from app.services.metrics_service import MetricsService


@strawberry.enum
class MetricsSource(Enum):
    """Metric record provider names exposed through GraphQL."""

    GA4 = "ga4"
    SEARCH_CONSOLE = "search_console"
    MANUAL = "manual"


@strawberry.type
class Metric:
    """A stored daily metric record."""

    site_id: str
    publication_id: str | None
    metric_date: date
    source: str
    visits: int | None
    users: int | None
    sessions: int | None
    page_views: int | None
    clicks: int | None
    impressions: int | None
    click_through_rate: float | None
    average_position: float | None


def _service(info: Info) -> MetricsService:
    """Retrieve the application service provided by the FastAPI context."""

    return info.context["metrics_service"]


def _to_graphql_metric(metric: MetricRecord) -> Metric:
    """Map the domain model to its GraphQL representation."""

    return Metric(
        site_id=metric.site_id,
        publication_id=metric.publication_id,
        metric_date=metric.metric_date,
        source=metric.source.value,
        visits=metric.visits,
        users=metric.users,
        sessions=metric.sessions,
        page_views=metric.page_views,
        clicks=metric.clicks,
        impressions=metric.impressions,
        click_through_rate=metric.click_through_rate,
        average_position=metric.average_position,
    )


def _validation_error(error: ValidationError | ValueError) -> GraphQLError:
    """Expose validation failures without leaking internal persistence details."""

    return GraphQLError(f"Invalid metric request: {error}")


@strawberry.type
class Query:
    """Root GraphQL read operations."""

    @strawberry.field
    def service_name(self) -> str:
        """Return a static service identifier."""

        return "CMS BlogDev API 3"

    @strawberry.field
    async def site_metrics(
        self,
        info: Info,
        site_id: str,
        start_date: date,
        end_date: date,
        source: MetricsSource | None = None,
    ) -> list[Metric]:
        """Get site-wide metrics within a date range."""

        try:
            records = await _service(info).get_for_site(
                site_id, start_date, end_date, _to_source(source)
            )
        except (ValidationError, ValueError) as error:
            raise _validation_error(error) from error
        return [_to_graphql_metric(record) for record in records]

    @strawberry.field
    async def publication_metrics(
        self,
        info: Info,
        site_id: str,
        publication_id: str,
        start_date: date,
        end_date: date,
        source: MetricsSource | None = None,
    ) -> list[Metric]:
        """Get metrics for one publication within a date range."""

        try:
            records = await _service(info).get_for_publication(
                site_id, publication_id, start_date, end_date, _to_source(source)
            )
        except (ValidationError, ValueError) as error:
            raise _validation_error(error) from error
        return [_to_graphql_metric(record) for record in records]


def _to_source(source: MetricsSource | None) -> MetricSource | None:
    """Convert the GraphQL enum to the provider-agnostic domain enum."""

    return MetricSource(source.value) if source is not None else None


schema = strawberry.Schema(query=Query)
