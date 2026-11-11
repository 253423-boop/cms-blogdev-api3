"""Shared HTTP security dependencies."""

import hmac
from typing import Annotated

from fastapi import HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import get_settings


api3_service_bearer = HTTPBearer(auto_error=False, scheme_name="API3ServiceBearer")


def require_api3_service(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(api3_service_bearer)],
) -> None:
    """Require the shared API 1-to-API 3 bearer token for every GraphQL operation."""

    expected_token = get_settings().api3_service_token.get_secret_value()
    provided_token = (
        credentials.credentials
        if credentials is not None and credentials.scheme.casefold() == "bearer"
        else ""
    )
    if not hmac.compare_digest(provided_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
            headers={"WWW-Authenticate": "Bearer"},
        )
