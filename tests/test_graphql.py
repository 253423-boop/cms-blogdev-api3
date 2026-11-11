"""GraphQL endpoint tests."""

import pytest
from fastapi.testclient import TestClient


def test_graphql_service_name_query(
    client: TestClient, graphql_headers: dict[str, str]
) -> None:
    """An authenticated GraphQL query confirms router and schema availability."""

    response = client.post(
        "/graphql", json={"query": "{ serviceName }"}, headers=graphql_headers
    )

    assert response.status_code == 200
    assert response.json() == {"data": {"serviceName": "CMS BlogDev API 3"}}


@pytest.mark.parametrize(
    "headers",
    [None, {"Authorization": "Basic invalid"}, {"Authorization": "Bearer incorrect"}],
)
def test_graphql_rejects_invalid_service_credentials(
    client: TestClient, headers: dict[str, str] | None
) -> None:
    """Missing, malformed, and incorrect credentials always fail closed."""

    response = client.post("/graphql", json={"query": "{ serviceName }"}, headers=headers)

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json() == {"detail": "Unauthorized"}


def test_graphql_get_and_introspection_require_service_credentials(client: TestClient) -> None:
    """GraphiQL, GET queries, and introspection cannot bypass bearer authentication."""

    graphiql_response = client.get("/graphql")
    introspection_response = client.post(
        "/graphql", json={"query": "{ __typename }"}
    )

    assert graphiql_response.status_code == 401
    assert introspection_response.status_code == 401
