"""Tests for the on-demand metric synchronization REST endpoint."""

from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.clients.google.errors import (
    GoogleConfigurationError,
    GoogleSyncInProgressError,
)
from app.controllers.sync import get_google_sync_service
from app.models.metrics import MetricSource


VALID_SITE_ID = "32ccad9c-7664-49b9-9b74-c06c6cca03e7"


def test_sync_requires_valid_bearer_token(client: TestClient) -> None:
    """Missing or invalid authorization headers must return 401."""

    response = client.post("/api/sync", json={"site_id": VALID_SITE_ID})
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}

    bad_auth = client.post(
        "/api/sync",
        json={"site_id": VALID_SITE_ID},
        headers={"Authorization": "Bearer bad-token"},
    )
    assert bad_auth.status_code == 401


@pytest.mark.parametrize(
    "payload, expected_status",
    [
        ({}, 422),  # Missing site_id
        ({"site_id": ""}, 422),  # Empty site_id
        ({"site_id": VALID_SITE_ID, "start_date": "2026-11-01"}, 422),  # start without end
        ({"site_id": VALID_SITE_ID, "end_date": "2026-11-05"}, 422),  # end without start
        (
            {"site_id": VALID_SITE_ID, "start_date": "2026-11-10", "end_date": "2026-11-01"},
            422,
        ),  # end before start
        ({"site_id": VALID_SITE_ID, "source": "invalid_source"}, 422),  # invalid source
    ],
)
def test_sync_validates_payload_schema(
    client: TestClient, graphql_headers: dict[str, str], payload: dict, expected_status: int
) -> None:
    """Malformed or invalid requests must be rejected with 422."""

    response = client.post("/api/sync", json=payload, headers=graphql_headers)
    assert response.status_code == expected_status


def test_sync_returns_409_when_lease_in_progress(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """When a sync lease is already active, endpoint returns 409 Conflict."""

    mock_service = MagicMock()
    mock_service.scheduled_window.return_value = (date(2026, 11, 1), date(2026, 11, 7))
    mock_service.sync = AsyncMock(
        side_effect=GoogleSyncInProgressError("A Google sync is already active for this scope")
    )

    client.app.dependency_overrides[get_google_sync_service] = lambda: mock_service
    try:
        response = client.post(
            "/api/sync",
            json={"site_id": VALID_SITE_ID, "source": "ga4"},
            headers=graphql_headers,
        )
        assert response.status_code == 409
        assert "already in progress" in response.json()["detail"]
    finally:
        client.app.dependency_overrides.pop(get_google_sync_service, None)


def test_sync_returns_400_when_sync_disabled_or_misconfigured(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """When google_sync_enabled is false or configuration is invalid, returns 400."""

    mock_service = MagicMock()
    mock_service.scheduled_window.return_value = (date(2026, 11, 1), date(2026, 11, 7))
    mock_service.sync = AsyncMock(
        side_effect=GoogleConfigurationError("Google synchronization is disabled")
    )

    client.app.dependency_overrides[get_google_sync_service] = lambda: mock_service
    try:
        response = client.post(
            "/api/sync",
            json={"site_id": VALID_SITE_ID},
            headers=graphql_headers,
        )
        assert response.status_code == 400
        assert "Configuration error" in response.json()["detail"]
    finally:
        client.app.dependency_overrides.pop(get_google_sync_service, None)


def test_sync_executes_successfully_for_single_source(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """Successful sync returns 200 with synced count and details."""

    mock_service = MagicMock()
    mock_service.sync = AsyncMock(return_value=15)

    client.app.dependency_overrides[get_google_sync_service] = lambda: mock_service
    try:
        response = client.post(
            "/api/sync",
            json={
                "site_id": VALID_SITE_ID,
                "source": "ga4",
                "start_date": "2026-11-01",
                "end_date": "2026-11-07",
            },
            headers=graphql_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["site_id"] == VALID_SITE_ID
        assert data["start_date"] == "2026-11-01"
        assert data["end_date"] == "2026-11-07"
        assert data["total_records"] == 15
        assert len(data["details"]) == 1
        assert data["details"][0]["source"] == "ga4"
        assert data["details"][0]["records_synced"] == 15
        assert data["details"][0]["status"] == "completed"

        mock_service.sync.assert_awaited_once_with(
            source=MetricSource.GA4,
            site_id=VALID_SITE_ID,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 7),
        )
    finally:
        client.app.dependency_overrides.pop(get_google_sync_service, None)


def test_sync_executes_successfully_for_all_sources_with_default_window(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """When source='all' and dates are omitted, defaults to scheduled_window and syncs both providers."""

    mock_service = MagicMock()
    mock_service.scheduled_window.return_value = (date(2026, 11, 3), date(2026, 11, 9))
    # Returns 10 for GA4 and 25 for Search Console
    mock_service.sync = AsyncMock(side_effect=[10, 25])

    client.app.dependency_overrides[get_google_sync_service] = lambda: mock_service
    try:
        response = client.post(
            "/api/sync",
            json={"site_id": VALID_SITE_ID, "source": "all"},
            headers=graphql_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert data["site_id"] == VALID_SITE_ID
        assert data["start_date"] == "2026-11-03"
        assert data["end_date"] == "2026-11-09"
        assert data["total_records"] == 35
        assert len(data["details"]) == 2
        assert data["details"][0]["source"] == "ga4"
        assert data["details"][0]["records_synced"] == 10
        assert data["details"][1]["source"] == "search_console"
        assert data["details"][1]["records_synced"] == 25
        assert mock_service.sync.await_count == 2
    finally:
        client.app.dependency_overrides.pop(get_google_sync_service, None)
