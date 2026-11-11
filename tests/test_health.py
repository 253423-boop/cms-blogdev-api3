"""Health endpoint tests."""

from fastapi.testclient import TestClient


def test_health_reports_degraded_when_mongodb_is_unavailable(
    client: TestClient, monkeypatch
) -> None:
    """The endpoint must not claim database availability when ping fails."""

    async def unavailable() -> bool:
        return False

    monkeypatch.setattr(client.app.state.database, "ping", unavailable)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}


def test_health_reports_ok_when_mongodb_is_available(
    client: TestClient, monkeypatch
) -> None:
    async def available() -> bool:
        return True

    monkeypatch.setattr(client.app.state.database, "ping", available)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}
