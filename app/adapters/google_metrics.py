"""Adapters from Google response models to persisted metric records."""

from collections import defaultdict
from collections.abc import Callable

from app.clients.google.models import Ga4DailyTraffic, SearchConsoleDailyPageMetrics
from app.models.metrics import MetricRecord, MetricSource


def ga4_to_metrics(site_id: str, rows: list[Ga4DailyTraffic]) -> list[MetricRecord]:
    """Map GA4 daily traffic to site-level records without inventing visits."""

    return [
        MetricRecord(
            site_id=site_id,
            metric_date=row.metric_date,
            source=MetricSource.GA4,
            users=row.active_users,
            sessions=row.sessions,
            page_views=row.page_views,
        )
        for row in rows
    ]


def search_console_to_metrics(
    site_id: str,
    rows: list[SearchConsoleDailyPageMetrics],
    page_to_publication_id: Callable[[str], str | None] | None = None,
) -> list[MetricRecord]:
    """Map Search Console rows, preserving pages only when CMS mapping is known.

    Without a page resolver, rows are aggregated daily at site level. This avoids
    treating an external URL as a CMS publication identifier.
    """

    grouped: dict = defaultdict(list)
    for row in rows:
        grouped[row.metric_date].append(row)

    records = [
        _aggregate_search_console_day(site_id, metric_date, daily_rows)
        for metric_date, daily_rows in grouped.items()
    ]
    if page_to_publication_id is None:
        return records

    by_publication: dict = defaultdict(list)
    for row in rows:
        if (publication_id := page_to_publication_id(row.page)) is not None:
            by_publication[(row.metric_date, publication_id)].append(row)
    return records + [
        _aggregate_search_console_day(site_id, metric_date, daily_rows, publication_id)
        for (metric_date, publication_id), daily_rows in by_publication.items()
    ]


def _aggregate_search_console_day(
    site_id: str, metric_date, rows: list[SearchConsoleDailyPageMetrics], publication_id: str | None = None
) -> MetricRecord:
    """Calculate valid site-level CTR and position from page-level source rows."""

    clicks = sum(row.clicks for row in rows)
    impressions = sum(row.impressions for row in rows)
    total_impressions = sum(row.impressions for row in rows)
    weighted_position = sum(row.average_position * row.impressions for row in rows)
    return MetricRecord(
        site_id=site_id,
        publication_id=publication_id,
        metric_date=metric_date,
        source=MetricSource.SEARCH_CONSOLE,
        clicks=clicks,
        impressions=impressions,
        click_through_rate=clicks / impressions if impressions else 0,
        average_position=weighted_position / total_impressions if total_impressions else 0,
    )
