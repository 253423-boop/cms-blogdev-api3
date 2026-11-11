"""HTTP contract tests between API 1's real client and API 3's GraphQL schema."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
import importlib.util
from pathlib import Path
import socket
import sys
from threading import Thread
import time
from types import ModuleType, SimpleNamespace
from uuid import UUID

from fastapi import Depends, FastAPI, Request
from pydantic import SecretStr
import httpx
import pytest
from strawberry.fastapi import GraphQLRouter
import uvicorn

from app.controllers.dependencies import require_api3_service
from app.controllers.graphql.schema import schema
from app.models.metrics import MetricRecord, MetricSource
from app.services.metrics_service import MetricsService


SITE_ID = UUID("00000000-0000-0000-0000-000000000001")
PUBLICATION_ID = UUID("00000000-0000-0000-0000-000000000002")
OTHER_PUBLICATION_ID = UUID("00000000-0000-0000-0000-000000000003")
OTHER_SITE_ID = UUID("00000000-0000-0000-0000-000000000004")
START = datetime(2026, 10, 10, tzinfo=timezone.utc)
END = datetime(2026, 10, 10, tzinfo=timezone.utc)


class InMemoryContractRepository:
    """Repository double that mirrors the API 3 read contract without MongoDB."""

    def __init__(self, records: list[MetricRecord]) -> None:
        self.records = records
        self.failure: Exception | None = None

    async def find_for_site(self, query) -> list[MetricRecord]:
        if self.failure is not None:
            raise self.failure
        return [
            record
            for record in self.records
            if record.site_id == query.site_id
            and record.publication_id is None
            and query.start_date <= record.metric_date <= query.end_date
            and (query.source is None or record.source == query.source)
        ]

    async def find_for_publication(self, query, publication_id: str) -> list[MetricRecord]:
        if self.failure is not None:
            raise self.failure
        return [
            record
            for record in self.records
            if record.site_id == query.site_id
            and record.publication_id == publication_id
            and query.start_date <= record.metric_date <= query.end_date
            and (query.source is None or record.source == query.source)
        ]


@dataclass(frozen=True)
class Api1ClientSettings:
    """The subset of API 1 settings consumed by its API 3 integration client."""

    api3_base_url: str | None
    api3_service_token: SecretStr | None
    api3_http_timeout_seconds: float = 1


def _load_api1_metrics_client() -> ModuleType:
    source = (
        Path(__file__).resolve().parents[2]
        / "cms-blogdev-api1"
        / "app"
        / "integrations"
        / "api3_metricas.py"
    )
    spec = importlib.util.spec_from_file_location("api1_metrics_contract", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def api1_metrics_client() -> ModuleType:
    return _load_api1_metrics_client()


def _records() -> list[MetricRecord]:
    return [
        MetricRecord(
            site_id=str(SITE_ID),
            metric_date=date(2026, 10, 10),
            source=MetricSource.GA4,
            users=12,
            sessions=15,
            page_views=18,
        ),
        MetricRecord(
            site_id=str(SITE_ID),
            publication_id=str(PUBLICATION_ID),
            metric_date=date(2026, 10, 10),
            source=MetricSource.SEARCH_CONSOLE,
            clicks=3,
            impressions=10,
            click_through_rate=0.3,
            average_position=4.5,
        ),
        MetricRecord(
            site_id=str(SITE_ID),
            publication_id=str(OTHER_PUBLICATION_ID),
            metric_date=date(2026, 10, 10),
            source=MetricSource.SEARCH_CONSOLE,
            clicks=8,
            impressions=20,
            click_through_rate=0.4,
            average_position=3.0,
        ),
        MetricRecord(
            site_id=str(OTHER_SITE_ID),
            metric_date=date(2026, 10, 10),
            source=MetricSource.GA4,
            users=99,
        ),
        MetricRecord(
            site_id=str(SITE_ID),
            metric_date=date(2026, 10, 9),
            source=MetricSource.GA4,
            users=7,
        ),
    ]


def _create_http_app(repository: InMemoryContractRepository) -> FastAPI:
    app = FastAPI()
    app.state.metrics_service = MetricsService(repository)
    app.state.graphql_requests = []

    @app.middleware("http")
    async def capture_graphql_request(request: Request, call_next):
        if request.url.path == "/graphql" and request.method == "POST":
            app.state.graphql_requests.append(await request.json())
        return await call_next(request)

    async def get_context(request: Request):
        return {"metrics_service": request.app.state.metrics_service}

    app.include_router(
        GraphQLRouter(
            schema,
            context_getter=get_context,
            dependencies=[Depends(require_api3_service)],
        ),
        prefix="/graphql",
    )
    return app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


@pytest.fixture
def api3_http_server() -> tuple[str, InMemoryContractRepository, FastAPI]:
    repository = InMemoryContractRepository(_records())
    app = _create_http_app(repository)
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
    )
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 5
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server.started, "API 3 HTTP contract server did not start"
    try:
        yield base_url, repository, app
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        assert not thread.is_alive(), "API 3 HTTP contract server did not stop"


def _settings(base_url: str, token: str) -> Api1ClientSettings:
    return Api1ClientSettings(base_url, SecretStr(token))


def _configured_token() -> str:
    from app.core.config import get_settings

    return get_settings().api3_service_token.get_secret_value()


def test_real_http_contract_uses_api1_queries_and_validates_provider_records(
    api1_metrics_client: ModuleType,
    api3_http_server: tuple[str, InMemoryContractRepository, FastAPI],
) -> None:
    """API 1's unchanged client reaches API 3 through an actual local HTTP server."""

    base_url, _, app = api3_http_server
    settings = _settings(base_url, _configured_token())

    site_metrics = api1_metrics_client.fetch_site_metrics(
        settings=settings, sitio_id=SITE_ID, inicio=START, fin=END
    )
    publication_metrics = api1_metrics_client.fetch_publication_metrics(
        settings=settings,
        sitio_id=SITE_ID,
        publicacion_id=PUBLICATION_ID,
        inicio=START,
        fin=END,
    )

    assert site_metrics == [
        api1_metrics_client.DailyMetric(
            metric_date=date(2026, 10, 10),
            publication_id=None,
            source="ga4",
            users=12,
            sessions=15,
            page_views=18,
        )
    ]
    assert publication_metrics == [
        api1_metrics_client.DailyMetric(
            metric_date=date(2026, 10, 10),
            publication_id=str(PUBLICATION_ID),
            source="search_console",
            clicks=3,
            impressions=10,
            click_through_rate=0.3,
            average_position=4.5,
        )
    ]
    assert [request["query"] for request in app.state.graphql_requests] == [
        api1_metrics_client.SITE_METRICS_QUERY,
        api1_metrics_client.PUBLICATION_METRICS_QUERY,
    ]


def test_real_http_contract_preserves_scope_dates_and_empty_results(
    api1_metrics_client: ModuleType,
    api3_http_server: tuple[str, InMemoryContractRepository, FastAPI],
) -> None:
    """Site, publication, and date filters prevent cross-site metric disclosure."""

    base_url, _, _ = api3_http_server
    settings = _settings(base_url, _configured_token())

    other_publication = api1_metrics_client.fetch_publication_metrics(
        settings=settings,
        sitio_id=SITE_ID,
        publicacion_id=OTHER_PUBLICATION_ID,
        inicio=START,
        fin=END,
    )
    empty_site = api1_metrics_client.fetch_site_metrics(
        settings=settings,
        sitio_id=SITE_ID,
        inicio=datetime(2026, 10, 11, tzinfo=timezone.utc),
        fin=datetime(2026, 10, 11, tzinfo=timezone.utc),
    )
    other_site = api1_metrics_client.fetch_site_metrics(
        settings=settings, sitio_id=OTHER_SITE_ID, inicio=START, fin=END
    )

    assert [metric.publication_id for metric in other_publication] == [str(OTHER_PUBLICATION_ID)]
    assert empty_site == []
    assert [metric.users for metric in other_site] == [99]


def test_real_http_contract_maps_api3_authentication_and_graphql_errors(
    api1_metrics_client: ModuleType,
    api3_http_server: tuple[str, InMemoryContractRepository, FastAPI],
) -> None:
    """API 1 safely maps API 3 HTTP authentication and GraphQL execution failures."""

    base_url, repository, _ = api3_http_server
    with pytest.raises(api1_metrics_client.API3MetricsError) as unauthorized:
        api1_metrics_client.fetch_site_metrics(
            settings=_settings(base_url, "x" * 43), sitio_id=SITE_ID, inicio=START, fin=END
        )
    assert unauthorized.value.status_code == 502

    repository.failure = ValueError("controlled repository failure")
    with pytest.raises(api1_metrics_client.API3MetricsError) as graphql_error:
        api1_metrics_client.fetch_site_metrics(
            settings=_settings(base_url, _configured_token()),
            sitio_id=SITE_ID,
            inicio=START,
            fin=END,
        )
    assert graphql_error.value.status_code == 502


def test_simulated_api1_client_rejects_invalid_api3_payload_and_unavailable_service(
    api1_metrics_client: ModuleType,
) -> None:
    """Malformed API 3 data and connection failures remain safely unavailable to API 1."""

    def invalid_payload(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"siteMetrics": [{"source": "GA4"}]}}, request=request)

    with pytest.raises(api1_metrics_client.API3MetricsError) as malformed:
        api1_metrics_client.fetch_site_metrics(
            settings=_settings("https://api3.test", _configured_token()),
            sitio_id=SITE_ID,
            inicio=START,
            fin=END,
            transport=httpx.MockTransport(invalid_payload),
        )
    assert malformed.value.status_code == 502

    def unavailable_service(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("API 3 is unavailable", request=request)

    with pytest.raises(api1_metrics_client.API3MetricsError) as unavailable:
        api1_metrics_client.fetch_site_metrics(
            settings=_settings("https://api3.test", _configured_token()),
            sitio_id=SITE_ID,
            inicio=START,
            fin=END,
            transport=httpx.MockTransport(unavailable_service),
        )
    assert unavailable.value.status_code == 502
