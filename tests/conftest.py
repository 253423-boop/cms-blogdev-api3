"""Test client fixtures."""

import os
from secrets import token_urlsafe

import pytest
from fastapi.testclient import TestClient

# This process-only token is never persisted or used outside the test suite.
os.environ["API3_SERVICE_TOKEN"] = token_urlsafe(32)

from app.main import create_app


@pytest.fixture
def client() -> TestClient:
    """Provide an application client with lifespan handling."""

    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture
def graphql_headers() -> dict[str, str]:
    """Return the service credentials required by the local GraphQL router."""

    return {"Authorization": f"Bearer {os.environ['API3_SERVICE_TOKEN']}"}
