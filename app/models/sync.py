"""Validated request and response models for metric synchronization endpoints."""

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SyncSourceOption(str, Enum):
    """Target provider sources for on-demand synchronization."""

    GA4 = "ga4"
    SEARCH_CONSOLE = "search_console"
    ALL = "all"


class SyncRequest(BaseModel):
    """Payload to trigger an on-demand metric synchronization."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    site_id: str = Field(min_length=1, max_length=100, description="Site UUID in API 1")
    source: SyncSourceOption = Field(
        default=SyncSourceOption.ALL,
        description="Provider to synchronize ('ga4', 'search_console', or 'all')",
    )
    start_date: date | None = Field(
        default=None, description="Start date (inclusive). If omitted, uses default lookback window."
    )
    end_date: date | None = Field(
        default=None, description="End date (inclusive). If omitted, uses default lookback window."
    )

    @model_validator(mode="after")
    def validate_date_range(self) -> "SyncRequest":
        """Ensure date bounds are paired and ordered."""

        if (self.start_date is None) != (self.end_date is None):
            raise ValueError("start_date and end_date must either both be provided or both be omitted.")
        if self.start_date is not None and self.end_date is not None:
            if self.end_date < self.start_date:
                raise ValueError("end_date must be on or after start_date.")
        return self


class ProviderSyncDetail(BaseModel):
    """Outcome details for a single provider synchronization."""

    model_config = ConfigDict(str_strip_whitespace=True)

    source: str
    records_synced: int
    status: str
    error: str | None = None


class SyncResponse(BaseModel):
    """Summary response returned after executing synchronization."""

    model_config = ConfigDict(str_strip_whitespace=True)

    site_id: str
    start_date: date
    end_date: date
    total_records: int
    details: list[ProviderSyncDetail]
