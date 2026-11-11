"""Provider response models before conversion to application metrics."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Ga4DailyTraffic:
    """Daily traffic fields supplied by the Google Analytics Data API."""

    metric_date: date
    active_users: int
    sessions: int
    page_views: int


@dataclass(frozen=True)
class SearchConsoleDailyPageMetrics:
    """Daily page fields supplied by the Search Console Search Analytics API."""

    metric_date: date
    page: str
    clicks: int
    impressions: int
    click_through_rate: float
    average_position: float
