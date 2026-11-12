"""Google client, adapter, and synchronization tests using local fakes only."""

import asyncio
from datetime import date
import time
from types import SimpleNamespace

import pytest
import httpx

from app.adapters.google_metrics import ga4_to_metrics, search_console_to_metrics
from app.clients.google.errors import (
    GoogleConfigurationError,
    GoogleConnectionError,
    GoogleRateLimitError,
    GooglePermissionError,
    GoogleSyncInProgressError,
)
from app.clients.google.ga4_client import GoogleAnalyticsClient
from app.clients.google.models import Ga4DailyTraffic, SearchConsoleDailyPageMetrics
from app.clients.google.search_console_client import GoogleSearchConsoleClient
from app.clients.api1_metrics_resolver import Api1MetricsResolverClient
from app.core.config import Settings
from app.models.metrics import MetricSource
from app.services.google_sync_service import GoogleSynchronizationService
from app.services.metrics_service import MetricsService

BLOGDEV_SITE_ID = "00000000-0000-0000-0000-000000000001"
LANDING_SITE_ID = "00000000-0000-0000-0000-000000000002"
GOOGLE_SITE_PROPERTIES = {
    BLOGDEV_SITE_ID: {
        "ga4_property_id": "1001",
        "search_console_site_url": "https://blogdev.local/",
    },
    LANDING_SITE_ID: {
        "ga4_property_id": "2002",
        "search_console_site_url": "https://landing.local/",
    },
}


class FakeGa4Api:
    """Mimics the GA4 SDK method with a recorded request."""

    def __init__(self) -> None:
        self.request = None

    def run_report(self, request):
        self.request = request
        return SimpleNamespace(
            rows=[
                SimpleNamespace(
                    dimension_values=[SimpleNamespace(value="20261026")],
                    metric_values=[
                        SimpleNamespace(value="12"),
                        SimpleNamespace(value="9"),
                        SimpleNamespace(value="18"),
                    ],
                )
            ]
        )


class FakeSearchConsoleApi:
    """Mimics the chained Search Console discovery client."""

    def __init__(self) -> None:
        self.site_url = None
        self.body = None

    def searchanalytics(self):
        return self

    def query(self, siteUrl, body):
        self.site_url = siteUrl
        self.body = body
        return self

    def execute(self):
        return {
            "rows": [
                {
                    "keys": ["2026-10-26", "https://blogdev.local/post-1"],
                    "clicks": 3,
                    "impressions": 10,
                    "ctr": 0.3,
                    "position": 4.5,
                }
            ]
        }


class FakePagedSearchConsoleApi(FakeSearchConsoleApi):
    def __init__(self, responses) -> None:
        super().__init__()
        self.responses = list(responses)
        self.bodies = []

    def query(self, siteUrl, body):
        self.site_url = siteUrl
        self.body = body
        self.bodies.append(body)
        return self

    def execute(self):
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return {"rows": response}


class InMemoryMetricsRepository:
    """Mimics the production identity upsert without contacting MongoDB."""

    def __init__(self) -> None:
        self.records = []

    async def upsert(self, metric):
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


class FakeSyncLeases:
    """Local stand-in for transactional persistence in provider-only tests."""

    def __init__(self, repository) -> None:
        self.repository = repository
        self.active_scopes = set()

    async def acquire(self, site_id, source, start_date, end_date):
        scope = (site_id, source, start_date, end_date)
        if scope in self.active_scopes:
            raise GoogleSyncInProgressError("A Google sync is already active for this scope")
        self.active_scopes.add(scope)
        return scope

    async def renew(self, lease):
        return lease

    async def store(self, lease, records):
        for record in records:
            await self.repository.upsert(record)

    async def release(self, lease):
        self.active_scopes.discard(lease)


class FakeGoogleAnalyticsClient:
    """Returns a declared Google response model without network access."""

    def __init__(self, rows=None, error=None, delay=0) -> None:
        self.rows = rows if rows is not None else [Ga4DailyTraffic(date(2026, 10, 26), 8, 10, 15)]
        self.error = error
        self.delay = delay
        self.active_calls = 0
        self.max_active_calls = 0

    def fetch_daily_traffic(self, site_id, start_date, end_date):
        self.active_calls += 1
        self.max_active_calls = max(self.max_active_calls, self.active_calls)
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.error:
                raise self.error
            return self.rows
        finally:
            self.active_calls -= 1


class FakeSearchConsoleClient:
    """Returns declared Search Console rows without network access."""

    def __init__(self, rows=None) -> None:
        self.rows = rows if rows is not None else [
            SearchConsoleDailyPageMetrics(
                date(2026, 10, 26), "https://blogdev.local/post-1", 3, 10, 0.3, 4.5
            )
        ]

    def fetch_daily_page_metrics(self, site_id, start_date, end_date):
        return self.rows


def test_ga4_client_maps_mocked_response() -> None:
    """The GA4 client requests date traffic dimensions and maps SDK rows."""

    api = FakeGa4Api()
    client = GoogleAnalyticsClient(Settings(google_site_properties=GOOGLE_SITE_PROPERTIES), client=api)

    records = client.fetch_daily_traffic(BLOGDEV_SITE_ID, date(2026, 10, 26), date(2026, 10, 26))

    assert records == [Ga4DailyTraffic(date(2026, 10, 26), 12, 9, 18)]
    assert api.request.property == "properties/1001"
    assert [metric.name for metric in api.request.metrics] == [
        "activeUsers",
        "sessions",
        "screenPageViews",
    ]


def test_google_site_configuration_keeps_blogdev_and_landing_independent() -> None:
    settings = Settings(google_site_properties=GOOGLE_SITE_PROPERTIES)

    assert settings.google_properties_for_site(BLOGDEV_SITE_ID).ga4_property_id == "1001"
    assert settings.google_properties_for_site(LANDING_SITE_ID).search_console_site_url == "https://landing.local/"
    with pytest.raises(ValueError, match="distinct GA4"):
        Settings(
            google_site_properties={
                BLOGDEV_SITE_ID: GOOGLE_SITE_PROPERTIES[BLOGDEV_SITE_ID],
                LANDING_SITE_ID: {
                    "ga4_property_id": "1001",
                    "search_console_site_url": "https://landing.local/",
                },
            }
        )
    with pytest.raises(ValueError, match="not configured"):
        settings.google_properties_for_site("00000000-0000-0000-0000-000000000003")


def test_search_console_client_maps_mocked_page_response() -> None:
    """The Search Console client requests date/page rows and maps response fields."""

    api = FakeSearchConsoleApi()
    client = GoogleSearchConsoleClient(
        Settings(google_site_properties=GOOGLE_SITE_PROPERTIES), service=api
    )

    records = client.fetch_daily_page_metrics(BLOGDEV_SITE_ID, date(2026, 10, 26), date(2026, 10, 26))

    assert records == [
        SearchConsoleDailyPageMetrics(
            date(2026, 10, 26), "https://blogdev.local/post-1", 3, 10, 0.3, 4.5
        )
    ]
    assert api.site_url == "https://blogdev.local/"
    assert api.body["dimensions"] == ["date", "page"]


def test_search_console_client_paginates_and_retries_only_transient_errors() -> None:
    row = lambda page: {
        "keys": ["2026-10-26", f"https://blogdev.local/{page}"],
        "clicks": 1,
        "impressions": 2,
        "ctr": 0.5,
        "position": 3,
    }
    api = FakePagedSearchConsoleApi([[row("a"), row("b")], [row("c"), row("d")], [row("e")]])
    client = GoogleSearchConsoleClient(
        Settings(google_site_properties=GOOGLE_SITE_PROPERTIES, google_search_console_row_limit=2),
        service=api,
        sleeper=lambda _: None,
    )
    assert len(client.fetch_daily_page_metrics(BLOGDEV_SITE_ID, date(2026, 10, 26), date(2026, 10, 26))) == 5
    assert [body["startRow"] for body in api.bodies] == [0, 2, 4]

    delays = []
    retrying = FakePagedSearchConsoleApi([GoogleRateLimitError("quota", 1.5), []])
    client = GoogleSearchConsoleClient(
        Settings(google_site_properties=GOOGLE_SITE_PROPERTIES),
        service=retrying,
        sleeper=delays.append,
    )
    assert client.fetch_daily_page_metrics(BLOGDEV_SITE_ID, date(2026, 10, 26), date(2026, 10, 26)) == []
    assert delays == [1.5]

    permanent = FakePagedSearchConsoleApi([GooglePermissionError("denied")])
    client = GoogleSearchConsoleClient(
        Settings(google_site_properties=GOOGLE_SITE_PROPERTIES),
        service=permanent,
        sleeper=lambda _: pytest.fail("permission errors must not retry"),
    )
    with pytest.raises(GooglePermissionError):
        client.fetch_daily_page_metrics(BLOGDEV_SITE_ID, date(2026, 10, 26), date(2026, 10, 26))
    assert len(permanent.bodies) == 1


def test_google_clients_reject_missing_configuration_before_network_access() -> None:
    """No client attempts authentication when required provider fields are absent."""

    with pytest.raises(GoogleConfigurationError, match="GA4"):
        GoogleAnalyticsClient(Settings(_env_file=None)).fetch_daily_traffic(
            BLOGDEV_SITE_ID, date.today(), date.today()
        )
    with pytest.raises(GoogleConfigurationError, match="Search Console"):
        GoogleSearchConsoleClient(Settings(_env_file=None)).fetch_daily_page_metrics(
            BLOGDEV_SITE_ID, date.today(), date.today()
        )


def test_adapters_keep_provider_values_and_aggregate_unmapped_pages() -> None:
    """Adapters neither fabricate visits nor misuse URLs as publication identifiers."""

    ga4_records = ga4_to_metrics(
        "site-1", [Ga4DailyTraffic(date(2026, 10, 26), 8, 10, 15)]
    )
    search_records = search_console_to_metrics(
        "site-1",
        [
            SearchConsoleDailyPageMetrics(date(2026, 10, 26), "page-a", 2, 10, 0.2, 3),
            SearchConsoleDailyPageMetrics(date(2026, 10, 26), "page-b", 1, 5, 0.2, 7),
        ],
    )

    assert ga4_records[0].visits is None
    assert ga4_records[0].users == 8
    assert search_records[0].publication_id is None
    assert search_records[0].clicks == 3
    assert search_records[0].impressions == 15
    assert search_records[0].click_through_rate == 0.2
    assert round(search_records[0].average_position, 2) == 4.33


def test_synchronization_is_disabled_by_default_and_can_be_mocked() -> None:
    """Sync requires an explicit enable flag and stores only mocked provider values."""

    repository = InMemoryMetricsRepository()
    metrics_service = MetricsService(repository)
    disabled = GoogleSynchronizationService(
        Settings(), metrics_service, FakeGoogleAnalyticsClient(), FakeSearchConsoleClient()
    )

    with pytest.raises(GoogleConfigurationError, match="disabled"):
        asyncio.run(disabled.sync_ga4("site-1", date.today(), date.today()))

    enabled = GoogleSynchronizationService(
        Settings(google_sync_enabled=True, google_sync_lookback_days=3),
        metrics_service,
        FakeGoogleAnalyticsClient(),
        FakeSearchConsoleClient(),
        sync_leases=FakeSyncLeases(repository),
    )
    stored_count = asyncio.run(
        enabled.sync_ga4("site-1", date(2026, 10, 26), date(2026, 10, 26))
    )

    assert stored_count == 1
    assert repository.records[0].source == MetricSource.GA4
    assert enabled.scheduled_window(date(2026, 10, 26)) == (
        date(2026, 10, 24),
        date(2026, 10, 26),
    )


def test_manual_sync_separates_sources_and_upserts_repeated_data() -> None:
    """Provider rows retain their distinct fields and repeated syncs do not duplicate them."""

    repository = InMemoryMetricsRepository()
    service = GoogleSynchronizationService(
        Settings(google_sync_enabled=True),
        MetricsService(repository),
        FakeGoogleAnalyticsClient(),
        FakeSearchConsoleClient(),
        sync_leases=FakeSyncLeases(repository),
    )

    async def scenario() -> tuple[int, int, int]:
        ga4_first = await service.sync(
            MetricSource.GA4, "site-1", date(2026, 10, 26), date(2026, 10, 26)
        )
        ga4_second = await service.sync_ga4(
            "site-1", date(2026, 10, 26), date(2026, 10, 26)
        )
        search_console = await service.sync_search_console(
            "site-1", date(2026, 10, 26), date(2026, 10, 26)
        )
        return ga4_first, ga4_second, search_console

    assert asyncio.run(scenario()) == (1, 1, 1)
    assert len(repository.records) == 2
    ga4_record = next(record for record in repository.records if record.source is MetricSource.GA4)
    search_record = next(
        record for record in repository.records if record.source is MetricSource.SEARCH_CONSOLE
    )
    assert (ga4_record.users, ga4_record.sessions, ga4_record.page_views) == (8, 10, 15)
    assert ga4_record.clicks is None
    assert (search_record.clicks, search_record.impressions) == (3, 10)
    assert search_record.users is None


def test_manual_sync_accepts_empty_responses_and_rejects_invalid_requests() -> None:
    """Empty provider data is successful, while invalid input never reaches a client."""

    repository = InMemoryMetricsRepository()
    ga4_client = FakeGoogleAnalyticsClient(rows=[])
    service = GoogleSynchronizationService(
        Settings(google_sync_enabled=True),
        MetricsService(repository),
        ga4_client,
        FakeSearchConsoleClient(rows=[]),
        sync_leases=FakeSyncLeases(repository),
    )

    async def scenario() -> tuple[int, int]:
        ga4_count = await service.sync_ga4("site-1", date(2026, 10, 26), date(2026, 10, 26))
        search_count = await service.sync_search_console(
            "site-1", date(2026, 10, 26), date(2026, 10, 26)
        )
        return ga4_count, search_count

    assert asyncio.run(scenario()) == (0, 0)
    assert repository.records == []
    with pytest.raises(ValueError, match="source"):
        asyncio.run(
            service.sync(MetricSource.MANUAL, "site-1", date(2026, 10, 26), date(2026, 10, 26))
        )
    with pytest.raises(ValueError, match="end_date"):
        asyncio.run(service.sync_ga4("site-1", date(2026, 10, 27), date(2026, 10, 26)))


def test_manual_sync_serializes_provider_calls_and_preserves_google_errors() -> None:
    """Overlapping calls serialize safely and provider failures remain controlled errors."""

    repository = InMemoryMetricsRepository()
    ga4_client = FakeGoogleAnalyticsClient(delay=0.02)
    service = GoogleSynchronizationService(
        Settings(google_sync_enabled=True),
        MetricsService(repository),
        ga4_client,
        FakeSearchConsoleClient(),
        sync_leases=FakeSyncLeases(repository),
    )

    async def concurrent_sync() -> None:
        await asyncio.gather(
            service.sync_ga4("site-1", date(2026, 10, 26), date(2026, 10, 26)),
            service.sync_ga4("site-1", date(2026, 10, 26), date(2026, 10, 26)),
        )

    asyncio.run(concurrent_sync())
    assert ga4_client.max_active_calls == 1
    assert len(repository.records) == 1

    failing = GoogleSynchronizationService(
        Settings(google_sync_enabled=True),
        MetricsService(InMemoryMetricsRepository()),
        FakeGoogleAnalyticsClient(error=GoogleConnectionError("GA4 service is unavailable")),
        FakeSearchConsoleClient(),
        sync_leases=FakeSyncLeases(InMemoryMetricsRepository()),
    )
    with pytest.raises(GoogleConnectionError, match="unavailable"):
        asyncio.run(failing.sync_ga4("site-1", date(2026, 10, 26), date(2026, 10, 26)))


def test_search_console_adapter_keeps_site_totals_and_groups_resolved_publications() -> None:
    rows = [
        SearchConsoleDailyPageMetrics(date(2026, 10, 26), "https://site/a/", 2, 10, 0.2, 3),
        SearchConsoleDailyPageMetrics(date(2026, 10, 26), "https://site/a?x=1", 1, 5, 0.2, 7),
        SearchConsoleDailyPageMetrics(date(2026, 10, 26), "https://site/", 4, 20, 0.2, 2),
    ]
    records = search_console_to_metrics(
        "site-1", rows, lambda page: "post-1" if "/a" in page else None
    )

    site_record = next(record for record in records if record.publication_id is None)
    publication_record = next(record for record in records if record.publication_id == "post-1")
    assert (site_record.clicks, site_record.impressions) == (7, 35)
    assert round(site_record.click_through_rate, 4) == 0.2
    assert round(site_record.average_position, 4) == round((30 + 35 + 40) / 35, 4)
    assert (publication_record.clicks, publication_record.impressions) == (3, 15)
    assert round(publication_record.average_position, 4) == round((30 + 35) / 15, 4)


def test_api1_resolver_client_batches_urls_and_rejects_invalid_or_unauthorized_responses() -> None:
    token = "r" * 43
    settings = Settings(
        api1_base_url="http://127.0.0.1:8000",
        api1_metrics_resolver_token=token,
    )
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "sitio_id": "00000000-0000-0000-0000-000000000001",
                "resoluciones": [
                    {"url": "https://site/a/", "publicacion_id": "00000000-0000-0000-0000-000000000002"},
                    {"url": "https://site/", "publicacion_id": None},
                ],
            },
            request=request,
        )

    client = Api1MetricsResolverClient(settings, httpx.MockTransport(handler))
    resolved = client.resolve(
        "00000000-0000-0000-0000-000000000001", ["https://site/a/", "https://site/", "https://site/a/"]
    )
    assert resolved["https://site/a/"] == "00000000-0000-0000-0000-000000000002"
    assert resolved["https://site/"] is None
    assert captured[0].headers["authorization"] == f"Bearer {token}"

    def unauthorized(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, request=request)

    with pytest.raises(Exception, match="credentials"):
        Api1MetricsResolverClient(settings, httpx.MockTransport(unauthorized)).resolve(
            "00000000-0000-0000-0000-000000000001", ["https://site/"]
        )


def test_search_console_resolution_failure_writes_nothing() -> None:
    class FailingResolver:
        def resolve(self, site_id, urls):
            raise GoogleConnectionError("API 1 metrics resolver is unavailable")

    repository = InMemoryMetricsRepository()
    service = GoogleSynchronizationService(
        Settings(google_sync_enabled=True),
        MetricsService(repository),
        FakeGoogleAnalyticsClient(),
        FakeSearchConsoleClient(),
        FailingResolver(),
        sync_leases=FakeSyncLeases(repository),
    )
    with pytest.raises(GoogleConnectionError, match="unavailable"):
        asyncio.run(service.sync_search_console("site-1", date(2026, 10, 26), date(2026, 10, 26)))
    assert repository.records == []


def test_credentials_rejects_missing_configuration() -> None:
    from app.clients.google.credentials import get_service_account_credentials

    settings = Settings(_env_file=None, api3_service_token="x" * 43, google_application_credentials=None)
    with pytest.raises(GoogleConfigurationError, match="not configured"):
        get_service_account_credentials(settings, ["scope1"])


def test_credentials_rejects_nonexistent_file() -> None:
    from app.clients.google.credentials import get_service_account_credentials

    settings = Settings(
        _env_file=None,
        api3_service_token="x" * 43,
        google_application_credentials="/non/existent/path.json",
    )
    with pytest.raises(GoogleConfigurationError, match="not found"):
        get_service_account_credentials(settings, ["scope1"])


def test_credentials_loads_from_render_secret_file(tmp_path, monkeypatch) -> None:
    import app.clients.google.credentials as creds_module
    from app.clients.google.credentials import get_service_account_credentials

    fake_secret_dir = tmp_path / "secrets"
    fake_secret_dir.mkdir()
    secret_file = fake_secret_dir / "cms-blogdev-metricas.json"
    secret_file.write_text('{"type": "service_account"}', encoding="utf-8")

    monkeypatch.setattr(creds_module, "RENDER_SECRETS_DIR", fake_secret_dir)
    monkeypatch.setattr(
        creds_module.service_account.Credentials,
        "from_service_account_file",
        lambda path, scopes: f"creds_from_file:{path}:{scopes[0]}",
    )

    settings = Settings(_env_file=None, api3_service_token="x" * 43, google_application_credentials=None)
    result = get_service_account_credentials(settings, ["https://example.com/scope"])
    assert result == f"creds_from_file:{secret_file}:https://example.com/scope"


def test_credentials_loads_from_json_string(monkeypatch) -> None:
    import app.clients.google.credentials as creds_module
    from app.clients.google.credentials import get_service_account_credentials

    monkeypatch.setattr(
        creds_module.service_account.Credentials,
        "from_service_account_info",
        lambda info, scopes: f"creds_from_json:{info.get('project_id')}:{scopes[0]}",
    )

    settings = Settings(
        _env_file=None,
        api3_service_token="x" * 43,
        google_application_credentials=None,
        google_application_credentials_json='{"project_id": "test-project-123"}',
    )
    result = get_service_account_credentials(settings, ["https://example.com/scope"])
    assert result == "creds_from_json:test-project-123:https://example.com/scope"


def test_credentials_rejects_invalid_json_string() -> None:
    from app.clients.google.credentials import get_service_account_credentials

    settings = Settings(
        _env_file=None,
        api3_service_token="x" * 43,
        google_application_credentials=None,
        google_application_credentials_json="not-valid-json",
    )
    with pytest.raises(GoogleConfigurationError, match="invalid JSON"):
        get_service_account_credentials(settings, ["scope1"])


