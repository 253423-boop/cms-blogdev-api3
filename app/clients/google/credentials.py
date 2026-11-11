"""Service-account credential construction for Google APIs."""

from pathlib import Path

from google.auth.credentials import Credentials
from google.oauth2 import service_account

from app.clients.google.errors import GoogleConfigurationError
from app.core.config import Settings


def get_service_account_credentials(settings: Settings, scopes: list[str]) -> Credentials:
    """Load scoped service-account credentials from the configured local path."""

    configured_path = settings.google_application_credentials
    if not configured_path:
        raise GoogleConfigurationError("GOOGLE_APPLICATION_CREDENTIALS is not configured")

    credential_path = Path(configured_path)
    if not credential_path.is_file():
        raise GoogleConfigurationError("Configured Google credential file was not found")

    try:
        return service_account.Credentials.from_service_account_file(
            credential_path, scopes=scopes
        )
    except Exception as error:
        raise GoogleConfigurationError("Google service-account credentials are invalid") from error
