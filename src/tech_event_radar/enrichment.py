"""Attach deterministic format and topic metadata to normalized events."""

from __future__ import annotations

from collections.abc import Iterable

from .models import Event, EventFormat
from .normalization import detect_event_format
from .topics import match_topics


def annotate_event(event: Event) -> Event:
    """Return a copy of ``event`` with recomputed format and topic metadata."""

    event_format = detect_event_format(
        event.title,
        event.venue_name,
        address=event.address,
        description=event.description,
    )
    topics = match_topics(
        event.title,
        event.description,
        category=event.category.value,
        url=event.source_url,
    )
    return event.model_copy(
        update={
            "format": event_format,
            "is_online": event_format is not EventFormat.IN_PERSON,
            "topics": topics,
        }
    )


def annotate_events(events: Iterable[Event]) -> list[Event]:
    """Annotate every event while preserving input order."""

    return [annotate_event(event) for event in events]


__all__ = ["annotate_event", "annotate_events"]
