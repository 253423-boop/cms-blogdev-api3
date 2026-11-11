"""Client for daily page metrics from Google Search Console API."""

from datetime import date
from time import sleep
from typing import Any, Callable

from google.api_core import exceptions as google_exceptions
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.clients.google.credentials import get_service_account_credentials
from app.clients.google.errors import (
    GoogleConnectionError,
    GoogleConfigurationError,
    GoogleIntegrationError,
    GooglePermissionError,
    GoogleRateLimitError,
)
from app.clients.google.models import SearchConsoleDailyPageMetrics
from app.core.config import Settings

SEARCH_CONSOLE_READ_SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
MAX_SEARCH_CONSOLE_PAGES = 1_000
MAX_GOOGLE_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 0.25


class GoogleSearchConsoleClient:
    """Retrieves Search Analytics rows by date and page."""

    def __init__(
        self,
        settings: Settings,
        service: Any | None = None,
        service_builder: Callable[..., Any] = build,
        sleeper: Callable[[float], None] = sleep,
        max_pages: int = MAX_SEARCH_CONSOLE_PAGES,
        max_attempts: int = MAX_GOOGLE_ATTEMPTS,
    ) -> None:
        self._settings = settings
        self._service = service
        self._service_builder = service_builder
        self._sleeper = sleeper
        self._max_pages = max_pages
        self._max_attempts = max_attempts

    def fetch_daily_page_metrics(
        self, site_id: str, start_date: date, end_date: date
    ) -> list[SearchConsoleDailyPageMetrics]:
        """Fetch clicks, impressions, CTR, and position grouped by date and page."""

        try:
            site_url = self._settings.google_properties_for_site(site_id).search_console_site_url
        except ValueError as error:
            raise GoogleConfigurationError("Search Console is not configured for this site") from error

        rows: list[dict] = []
        start_row = 0
        for _ in range(self._max_pages):
            body = {
                "startDate": start_date.isoformat(),
                "endDate": end_date.isoformat(),
                "dimensions": ["date", "page"],
                "startRow": start_row,
                "rowLimit": self._settings.google_search_console_row_limit,
            }
            response = self._execute_with_retry(
                lambda: self._get_service().searchanalytics().query(siteUrl=site_url, body=body).execute()
            )
            page_rows = response.get("rows", [])
            rows.extend(page_rows)
            if len(page_rows) < self._settings.google_search_console_row_limit:
                return [_to_metric(row) for row in rows]
            start_row += len(page_rows)
        raise GoogleIntegrationError("Search Console pagination safety limit reached")

    def _get_service(self) -> Any:
        if self._service is None:
            credentials = get_service_account_credentials(
                self._settings, [SEARCH_CONSOLE_READ_SCOPE]
            )
            self._service = self._service_builder(
                "searchconsole", "v1", credentials=credentials, cache_discovery=False
            )
        return self._service

    def _execute_with_retry(self, operation: Callable[[], dict]) -> dict:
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

    status = getattr(getattr(error, "resp", None), "status", None)
    if isinstance(error, google_exceptions.PermissionDenied) or status in {401, 403}:
        return GooglePermissionError("Service account lacks Search Console property access")
    if isinstance(error, google_exceptions.ResourceExhausted) or status == 429:
        return GoogleRateLimitError(
            "Search Console request quota is exhausted", _retry_after_seconds(error)
        )
    if isinstance(error, (google_exceptions.ServiceUnavailable, google_exceptions.DeadlineExceeded)) or (
        isinstance(error, HttpError) and status is not None and status >= 500
    ):
        return GoogleConnectionError("Search Console service is unavailable")
    return GoogleIntegrationError("Search Console request failed")


def _to_metric(row: dict) -> SearchConsoleDailyPageMetrics:
    return SearchConsoleDailyPageMetrics(
        metric_date=date.fromisoformat(row["keys"][0]),
        page=row["keys"][1],
        clicks=int(row["clicks"]),
        impressions=int(row["impressions"]),
        click_through_rate=float(row["ctr"]),
        average_position=float(row["position"]),
    )


def _retry_after_seconds(error: Exception) -> float | None:
    headers = getattr(getattr(error, "resp", None), "headers", {})
    value = headers.get("Retry-After") if headers else None
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None
