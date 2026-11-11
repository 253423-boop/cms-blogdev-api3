"""Client for daily traffic data from Google Analytics Data API."""

from datetime import date, datetime
from time import sleep
from typing import Callable

from google.analytics.data_v1beta import BetaAnalyticsDataClient
from google.analytics.data_v1beta.types import DateRange, Dimension, Metric, RunReportRequest
from google.api_core import exceptions as google_exceptions

from app.clients.google.credentials import get_service_account_credentials
from app.clients.google.errors import (
    GoogleConnectionError,
    GoogleConfigurationError,
    GoogleIntegrationError,
    GooglePermissionError,
    GoogleRateLimitError,
)
from app.clients.google.models import Ga4DailyTraffic
from app.core.config import Settings

GA4_READ_SCOPE = "https://www.googleapis.com/auth/analytics.readonly"
MAX_GOOGLE_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.25


class GoogleAnalyticsClient:
    """Retrieves daily GA4 traffic without coupling it to storage or API delivery."""

    def __init__(
        self,
        settings: Settings,
        client: BetaAnalyticsDataClient | None = None,
        sleeper: Callable[[float], None] = sleep,
        max_attempts: int = MAX_GOOGLE_ATTEMPTS,
    ) -> None:
        self._settings = settings
        self._client = client
        self._sleeper = sleeper
        self._max_attempts = max_attempts

    def fetch_daily_traffic(
        self, site_id: str, start_date: date, end_date: date
    ) -> list[Ga4DailyTraffic]:
        """Fetch active users, sessions, and page views grouped by GA4 date."""

        try:
            property_id = self._settings.google_properties_for_site(site_id).ga4_property_id
        except ValueError as error:
            raise GoogleConfigurationError("GA4 is not configured for this site") from error

        response = self._execute_with_retry(
            lambda: self._get_client().run_report(
                RunReportRequest(
                    property=f"properties/{property_id.removeprefix('properties/')}",
                    dimensions=[Dimension(name="date")],
                    metrics=[
                        Metric(name="activeUsers"),
                        Metric(name="sessions"),
                        Metric(name="screenPageViews"),
                    ],
                    date_ranges=[
                        DateRange(start_date=start_date.isoformat(), end_date=end_date.isoformat())
                    ],
                )
            )
        )

        return [
            Ga4DailyTraffic(
                metric_date=_parse_ga4_date(row.dimension_values[0].value),
                active_users=int(row.metric_values[0].value),
                sessions=int(row.metric_values[1].value),
                page_views=int(row.metric_values[2].value),
            )
            for row in response.rows
        ]

    def _get_client(self) -> BetaAnalyticsDataClient:
        if self._client is None:
            credentials = get_service_account_credentials(self._settings, [GA4_READ_SCOPE])
            self._client = BetaAnalyticsDataClient(credentials=credentials)
        return self._client

    def _execute_with_retry(self, operation: Callable[[], object]):
        for attempt in range(self._max_attempts):
            try:
                return operation()
            except GoogleIntegrationError as error:
                translated = error
            except Exception as error:
                translated = _translate_error(error)
            if not isinstance(translated, (GoogleConnectionError, GoogleRateLimitError)):
                raise translated
            if attempt == self._max_attempts - 1:
                raise translated
            delay = getattr(translated, "retry_after_seconds", None)
            self._sleeper(delay if delay is not None else RETRY_BACKOFF_SECONDS * (2**attempt))
        raise AssertionError("unreachable")


def _translate_error(error: Exception) -> GoogleIntegrationError:
    """Normalize Google library failures while avoiding sensitive error details."""

    if isinstance(error, google_exceptions.PermissionDenied):
        return GooglePermissionError("Service account lacks GA4 property access")
    if isinstance(error, google_exceptions.ResourceExhausted):
        return GoogleRateLimitError("GA4 request quota is exhausted")
    if isinstance(error, (google_exceptions.ServiceUnavailable, google_exceptions.DeadlineExceeded)):
        return GoogleConnectionError("GA4 service is unavailable")
    return GoogleIntegrationError("GA4 request failed")


def _parse_ga4_date(value: str) -> date:
    """Accept the compact YYYYMMDD format returned by the GA4 date dimension."""

    return datetime.strptime(value, "%Y%m%d").date()
