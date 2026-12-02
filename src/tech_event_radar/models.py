"""Pydantic data contracts and shared configuration for the event pipeline."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Self, cast
from zoneinfo import ZoneInfo

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

PACIFIC_TZ = ZoneInfo("America/Los_Angeles")

ISO_DATETIME_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2})$"
HTTP_URL_PATTERN = r"^https?://\S+$"

DEVELOPERS_EVENTS_URL = "https://developers.events/all-events.json"


class EventTopic(StrEnum):
    """Supported topic buckets for AI, data, and systems events."""

    AI_AGENTS = "ai-agents"
    DATA_ENGINEERING = "data-engineering"
    BACKEND_SYSTEMS = "backend-systems"


DEFAULT_TOPICS: tuple[str, ...] = tuple(topic.value for topic in EventTopic)


class EventFormat(StrEnum):
    """Delivery format of a normalized event."""

    IN_PERSON = "in_person"
    HYBRID = "hybrid"
    ONLINE = "online"


class EventSource(StrEnum):
    """Supported upstream event sources."""

    DEVELOPERS_EVENTS = "developers_events"


class EventCategory(StrEnum):
    """Category reported by the output schema."""

    TECHNOLOGY = "technology"


class EventLanguage(StrEnum):
    """Language reported by the output schema."""

    EN = "en"


def parse_pacific_datetime(value: datetime | str) -> datetime:
    """Parse a date/datetime and normalize it to America/Los_Angeles.

    Naive values are interpreted as Pacific local time. Date-only strings are
    accepted and become midnight on that date.
    """

    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=PACIFIC_TZ)
    return parsed.astimezone(PACIFIC_TZ)


def to_pacific_iso(value: datetime | str) -> str:
    """Format an instant as ISO 8601 with a numeric America/Los_Angeles offset."""

    return parse_pacific_datetime(value).isoformat(timespec="seconds")


def _supported_topics() -> set[str]:
    return {topic.value for topic in EventTopic}


class Event(BaseModel):
    """One normalized event, matching docs/events.schema.json."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^developers_events:.+$")
    source: EventSource
    source_id: str = Field(min_length=1)
    source_url: str = Field(pattern=HTTP_URL_PATTERN)
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    category: EventCategory
    start: str = Field(pattern=ISO_DATETIME_PATTERN)
    end: str | None = Field(default=None, pattern=ISO_DATETIME_PATTERN)
    all_day: bool
    venue_name: str = Field(min_length=1)
    address: str = Field(min_length=1)
    ticket_url: str | None = Field(default=None, pattern=HTTP_URL_PATTERN)
    language: EventLanguage | None = None
    image_url: str | None = Field(default=None, pattern=HTTP_URL_PATTERN)
    topics: list[str] = Field(default_factory=list)
    format: EventFormat = EventFormat.IN_PERSON
    is_online: bool = False
    last_seen_at: str = Field(pattern=ISO_DATETIME_PATTERN)

    @model_validator(mode="before")
    @classmethod
    def _derive_online_flag(cls, data: object) -> object:
        """Derive ``is_online`` from ``format`` when callers omit it."""

        if not isinstance(data, dict):
            return data
        mapping = cast("dict[str, object]", data)
        if "is_online" in mapping:
            return mapping
        raw_format = mapping.get("format")
        if not isinstance(raw_format, str):
            return mapping
        try:
            event_format = EventFormat(raw_format)
        except ValueError:
            return mapping
        return {**mapping, "is_online": event_format is not EventFormat.IN_PERSON}

    @field_validator("topics")
    @classmethod
    def _validate_topics(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - _supported_topics())
        if unknown:
            raise ValueError(f"unsupported topics: {', '.join(unknown)}")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _validate_stable_id(self) -> Self:
        expected = f"{self.source.value}:{self.source_id}"
        if self.id != expected:
            raise ValueError(f"id must equal {expected!r}, got {self.id!r}")
        return self

    @model_validator(mode="after")
    def _validate_temporal_order(self) -> Self:
        if self.end is not None and parse_pacific_datetime(self.end) < parse_pacific_datetime(
            self.start
        ):
            raise ValueError("end must not be before start")
        return self

    @model_validator(mode="after")
    def _validate_online_flag(self) -> Self:
        expected = self.format is not EventFormat.IN_PERSON
        if self.is_online != expected:
            raise ValueError("is_online must be true for hybrid and online events")
        return self


class EventList(BaseModel):
    """Top-level output document written to data/events.json."""

    model_config = ConfigDict(extra="forbid")

    generated_at: str = Field(pattern=ISO_DATETIME_PATTERN)
    events: list[Event] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> Self:
        ids = [event.id for event in self.events]
        if len(ids) != len(set(ids)):
            raise ValueError("event ids must be unique")
        return self


class PipelineConfig(BaseModel):
    """Runtime settings for collection, filtering, and output."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    window_days: int = Field(default=30, ge=1)
    include_online: bool = True
    topics: tuple[str, ...] = DEFAULT_TOPICS

    developers_events_url: str | None = Field(
        default=DEVELOPERS_EVENTS_URL,
        pattern=HTTP_URL_PATTERN,
    )
    output_path: str = Field(default="data/events.json", min_length=1)

    @field_validator("topics")
    @classmethod
    def _validate_topics(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("topics must not be empty")
        unknown = sorted(set(value) - _supported_topics())
        if unknown:
            raise ValueError(f"unsupported topics: {', '.join(unknown)}")
        return tuple(dict.fromkeys(value))
