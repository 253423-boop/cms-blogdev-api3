"""Environment-based application settings."""

from functools import lru_cache
import ipaddress
import re
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class GoogleSiteProperties(BaseModel):
    """Independent Google resources assigned to one API 1 site UUID."""

    ga4_property_id: str
    search_console_site_url: str

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("ga4_property_id")
    @classmethod
    def validate_ga4_property_id(cls, value: str) -> str:
        normalized = value.removeprefix("properties/")
        if not normalized.isdecimal() or not normalized:
            raise ValueError("GA4 property IDs must be numeric.")
        return normalized

    @field_validator("search_console_site_url")
    @classmethod
    def validate_search_console_site_url(cls, value: str) -> str:
        if value.startswith("sc-domain:"):
            if not value.removeprefix("sc-domain:"):
                raise ValueError("Search Console domain properties must include a domain.")
            return value.casefold()
        parsed = urlsplit(value)
        # Accept HTTPS URL-prefix properties: root origins (path '' or '/') and
        # subfolder paths (e.g. '/blogdev-ivanna/') as registered in Search Console.
        # Query strings and fragments are always rejected regardless of path depth.
        if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError(
                "Search Console site properties must be HTTPS URL-prefix properties or sc-domain properties."
            )
        # Normalize: lowercase host, ensure the path ends with exactly one slash.
        normalized_path = parsed.path.rstrip("/") + "/" if parsed.path else "/"
        return f"https://{parsed.netloc.casefold()}{normalized_path}"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables or a local .env file."""

    app_name: str = "CMS BlogDev API 3"
    app_env: str = "development"
    debug: bool = False
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_database: str = "cms_blogdev_metrics"
    mongodb_server_selection_timeout_ms: int = 5000
    api3_service_token: SecretStr
    api1_base_url: str | None = None
    api1_metrics_resolver_token: SecretStr | None = None
    api1_metrics_resolver_timeout_seconds: float = Field(default=10, gt=0, le=60)
    google_application_credentials: str | None = None
    google_application_credentials_json: SecretStr | None = None
    google_site_properties: dict[str, GoogleSiteProperties] = Field(default_factory=dict)
    google_sync_enabled: bool = False
    google_sync_lookback_days: int = Field(default=7, ge=1, le=90)
    google_search_console_row_limit: int = Field(default=25000, ge=1, le=25000)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    @field_validator("api3_service_token", mode="before")
    @classmethod
    def validate_api3_service_token(cls, value: object) -> object:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43,}", value):
            raise ValueError(
                "API3_SERVICE_TOKEN debe ser un token opaco Base64URL de al menos 256 bits."
            )
        return value

    @field_validator("api1_base_url")
    @classmethod
    def validate_api1_base_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("API1_BASE_URL debe ser un origen HTTP(S) sin ruta, consulta ni fragmento.")
        if parsed.scheme == "http":
            try:
                is_loopback = ipaddress.ip_address(parsed.hostname or "").is_loopback
            except ValueError:
                is_loopback = parsed.hostname == "localhost"
            if not is_loopback:
                raise ValueError("API1_BASE_URL debe usar HTTPS excepto para destinos loopback locales.")
        return value.rstrip("/")

    @field_validator("google_site_properties", mode="before")
    @classmethod
    def normalize_google_site_keys(cls, value: object) -> object:
        if not isinstance(value, dict):
            raise ValueError("Google site properties must be an object keyed by site UUID.")
        normalized: dict[str, object] = {}
        for site_id, properties in value.items():
            try:
                canonical_site_id = str(UUID(str(site_id)))
            except ValueError as error:
                raise ValueError("Google site configuration keys must be API 1 site UUIDs.") from error
            if canonical_site_id in normalized:
                raise ValueError("Each API 1 site may have only one Google configuration.")
            normalized[canonical_site_id] = properties
        return normalized

    @model_validator(mode="after")
    def validate_debug_security(self) -> "Settings":
        if self.app_env.casefold() == "production" and self.debug:
            raise ValueError("DEBUG debe ser false en produccion.")
        ga4_property_ids: set[str] = set()
        search_console_properties: set[str] = set()
        for site_id, properties in self.google_site_properties.items():
            if properties.ga4_property_id in ga4_property_ids:
                raise ValueError("Each site must use a distinct GA4 property.")
            if properties.search_console_site_url in search_console_properties:
                raise ValueError("Each site must use a distinct Search Console property.")
            ga4_property_ids.add(properties.ga4_property_id)
            search_console_properties.add(properties.search_console_site_url)
        return self

    def google_properties_for_site(self, site_id: str) -> GoogleSiteProperties:
        """Return the explicit provider mapping for a site, never a shared fallback."""

        try:
            return self.google_site_properties[str(UUID(site_id))]
        except (KeyError, ValueError) as error:
            raise ValueError("Google properties are not configured for this site.") from error


@lru_cache
def get_settings() -> Settings:
    """Return one immutable settings instance per process."""

    return Settings()
