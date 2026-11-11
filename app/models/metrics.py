"""Validated domain models for daily site metrics."""

from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MetricSource(str, Enum):
    """Systems that can provide metric records."""

    GA4 = "ga4"
    SEARCH_CONSOLE = "search_console"
    MANUAL = "manual"


class MetricRecord(BaseModel):
    """Metrics for one site or publication on one calendar day."""

    model_config = ConfigDict(str_strip_whitespace=True)

    site_id: str = Field(min_length=1, max_length=100)
    publication_id: str | None = Field(default=None, min_length=1, max_length=100)
    metric_date: date
    source: MetricSource
    visits: int | None = Field(default=None, ge=0)
    users: int | None = Field(default=None, ge=0)
    sessions: int | None = Field(default=None, ge=0)
    page_views: int | None = Field(default=None, ge=0)
    clicks: int | None = Field(default=None, ge=0)
    impressions: int | None = Field(default=None, ge=0)
    click_through_rate: float | None = Field(default=None, ge=0, le=1)
    average_position: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def has_a_metric_value(self) -> "MetricRecord":
        """Reject empty daily records that convey no measurement."""

        values = (
            self.visits,
            self.users,
            self.sessions,
            self.page_views,
            self.clicks,
            self.impressions,
            self.click_through_rate,
            self.average_position,
        )
        if not any(value is not None for value in values):
            raise ValueError("At least one metric value is required")
        return self


class MetricQuery(BaseModel):
    """Validated filters for historical metric queries."""

    model_config = ConfigDict(str_strip_whitespace=True)

    site_id: str = Field(min_length=1, max_length=100)
    start_date: date
    end_date: date
    source: MetricSource | None = None

    @model_validator(mode="after")
    def has_valid_date_range(self) -> "MetricQuery":
        """Ensure ranges are ordered and inclusive."""

        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        return self
