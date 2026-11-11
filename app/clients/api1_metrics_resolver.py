"""Authenticated API 1 client for resolving Search Console URLs."""

from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.clients.google.errors import (
    GoogleConfigurationError,
    GoogleConnectionError,
    GoogleIntegrationError,
    GooglePermissionError,
)
from app.core.config import Settings


class _Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    publicacion_id: UUID | None


class _ResolutionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sitio_id: UUID
    resoluciones: list[_Resolution]


class Api1MetricsResolverClient:
    """Resolve unique public URLs in one bounded API 1 request."""

    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport

    def resolve(self, site_id: str, urls: list[str]) -> dict[str, str | None]:
        if not urls:
            return {}
        if not self._settings.api1_base_url or not self._settings.api1_metrics_resolver_token:
            raise GoogleConfigurationError("API 1 metrics resolver is not configured")
        unique_urls = list(dict.fromkeys(urls))
        try:
            with httpx.Client(
                base_url=self._settings.api1_base_url,
                timeout=httpx.Timeout(self._settings.api1_metrics_resolver_timeout_seconds),
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                response = client.post(
                    "/interno/metricas/resolver-urls",
                    json={"sitio_id": site_id, "urls": unique_urls},
                    headers={
                        "Authorization": "Bearer "
                        + self._settings.api1_metrics_resolver_token.get_secret_value()
                    },
                )
        except httpx.TimeoutException as error:
            raise GoogleConnectionError("API 1 metrics resolver timed out") from error
        except httpx.RequestError as error:
            raise GoogleConnectionError("API 1 metrics resolver is unavailable") from error
        if response.status_code in {401, 403}:
            raise GooglePermissionError("API 1 metrics resolver rejected service credentials")
        if response.status_code != 200 or response.is_redirect:
            raise GoogleIntegrationError("API 1 metrics resolver request failed")
        try:
            payload = _ResolutionResponse.model_validate(response.json())
        except (ValueError, ValidationError, TypeError) as error:
            raise GoogleIntegrationError("API 1 metrics resolver returned an invalid response") from error
        if str(payload.sitio_id) != site_id or [item.url for item in payload.resoluciones] != unique_urls:
            raise GoogleIntegrationError("API 1 metrics resolver returned an inconsistent response")
        return {item.url: str(item.publicacion_id) if item.publicacion_id else None for item in payload.resoluciones}
