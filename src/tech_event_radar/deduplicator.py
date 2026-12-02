"""Deterministic semantic deduplication."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from urllib.parse import urlsplit

from .models import Event, EventFormat, parse_pacific_datetime, to_pacific_iso

_DEDUPLICATION_KEY = tuple[str, str, str]
_KEY_SEPARATOR_RE = re.compile(r"[^\w]+", flags=re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")


def _normalize_key(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("_", " ")
    text = _KEY_SEPARATOR_RE.sub(" ", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def normalize_title(title: str) -> str:
    """Normalize a title for semantic comparison."""

    return _normalize_key(title)


def normalize_start(start: str) -> str:
    """Normalize a start timestamp to America/Los_Angeles minute precision."""

    return to_pacific_iso(start)[:16]


def normalize_venue(venue_name: str) -> str:
    """Normalize a venue name for semantic comparison."""

    return _normalize_key(venue_name)


def canonical_url_or_host(url: str) -> str:
    """Return a deterministic scheme-less canonical URL, falling back to the host."""

    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").casefold()
    except ValueError:
        return _normalize_key(url)
    if host.startswith("www."):
        host = host[4:]
    path = _WHITESPACE_RE.sub("", parts.path).rstrip("/").casefold()
    if not host:
        return _normalize_key(url)
    return f"{host}{path}" if path else host


def deduplication_key(event: Event) -> _DEDUPLICATION_KEY:
    """Return the deduplication key for an event.

    Physical and hybrid events use ``(title, start, venue)``. Online-only
    events use ``(title, start, canonical_url_or_host)`` because they have no
    physical venue to compare.
    """

    title = normalize_title(event.title)
    start = normalize_start(event.start)
    if event.format is EventFormat.ONLINE:
        return (title, start, canonical_url_or_host(event.source_url))
    return (title, start, normalize_venue(event.venue_name))


def deduplicate_events(events: Iterable[Event]) -> list[Event]:
    """Collapse duplicate ids and semantic duplicates.

    Duplicate records are ordered by ``id`` so the retained record is stable
    across runs. Physical and online keys are tracked separately so an online
    record cannot collide with a venue record. The final list is chronological
    by ``(start, id)``.
    """

    ordered = sorted(events, key=lambda event: event.id)
    kept_physical: dict[_DEDUPLICATION_KEY, Event] = {}
    kept_online: dict[_DEDUPLICATION_KEY, Event] = {}
    seen_ids: set[str] = set()

    for event in ordered:
        if event.id in seen_ids:
            continue
        target = kept_online if event.format is EventFormat.ONLINE else kept_physical
        key = deduplication_key(event)
        if key in target:
            continue
        target[key] = event
        seen_ids.add(event.id)

    kept = [*kept_physical.values(), *kept_online.values()]
    return sorted(
        kept,
        key=lambda event: (parse_pacific_datetime(event.start), event.id),
    )
