"""Safe, provider-specific errors for Google integration boundaries."""


class GoogleIntegrationError(Exception):
    """Base error that never includes credentials or request payloads."""


class GoogleConfigurationError(GoogleIntegrationError):
    """Required provider configuration or credentials are unavailable."""


class GooglePermissionError(GoogleIntegrationError):
    """The service account lacks access to the requested Google property."""


class GoogleConnectionError(GoogleIntegrationError):
    """A Google API request could not reach the provider."""


class GoogleRateLimitError(GoogleIntegrationError):
    """The provider rejected a request because a quota was exhausted."""

    def __init__(self, message: str, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class GoogleSyncInProgressError(GoogleIntegrationError):
    """Another process currently owns the requested synchronization scope."""


class GoogleSyncLeaseLostError(GoogleIntegrationError):
    """The current process may no longer safely commit its synchronization."""


class GoogleTransactionUnavailableError(GoogleIntegrationError):
    """MongoDB cannot provide the atomic import guarantee required for sync."""
