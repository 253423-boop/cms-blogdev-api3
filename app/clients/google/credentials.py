"""Service-account credential construction for Google APIs."""

import json
from pathlib import Path

from google.auth.credentials import Credentials
from google.oauth2 import service_account

from app.clients.google.errors import GoogleConfigurationError
from app.core.config import Settings

RENDER_SECRETS_DIR = Path("/etc/secrets")


def resolve_credential_file(configured_path: str | None) -> Path | None:
    """Resolve credentials file from explicit configuration or Render Secret Files."""
    if configured_path:
        candidate = Path(configured_path)
        if candidate.is_file():
            return candidate
        raise GoogleConfigurationError(
            f"Configured Google credential file was not found: {configured_path}"
        )

    # Auto-detect inside Render Secret Files directory if present
    if RENDER_SECRETS_DIR.is_dir():
        for known_name in (
            "google-credentials.json",
            "cms-blogdev-metricas.json",
            "credentials.json",
        ):
            target = RENDER_SECRETS_DIR / known_name
            if target.is_file():
                return target
        json_files = sorted(RENDER_SECRETS_DIR.glob("*.json"))
        if len(json_files) == 1:
            return json_files[0]

    return None


def get_service_account_credentials(settings: Settings, scopes: list[str]) -> Credentials:
    """Load scoped service-account credentials from file path, Render Secret Files, or inline JSON."""
    file_path = resolve_credential_file(settings.google_application_credentials)
    if file_path is not None:
        try:
            return service_account.Credentials.from_service_account_file(
                file_path, scopes=scopes
            )
        except Exception as error:
            raise GoogleConfigurationError("Google service-account credentials are invalid") from error

    if settings.google_application_credentials_json is not None:
        raw_json = settings.google_application_credentials_json.get_secret_value()
        try:
            info = json.loads(raw_json)
        except Exception as error:
            raise GoogleConfigurationError("GOOGLE_APPLICATION_CREDENTIALS_JSON contains invalid JSON") from error

        if not isinstance(info, dict):
            raise GoogleConfigurationError("GOOGLE_APPLICATION_CREDENTIALS_JSON must be a JSON object")

        try:
            return service_account.Credentials.from_service_account_info(
                info, scopes=scopes
            )
        except Exception as error:
            raise GoogleConfigurationError("Google service-account credentials are invalid") from error

    raise GoogleConfigurationError(
        "GOOGLE_APPLICATION_CREDENTIALS (file path) or GOOGLE_APPLICATION_CREDENTIALS_JSON is not configured"
    )
