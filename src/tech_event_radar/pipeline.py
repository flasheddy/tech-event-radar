"""Fault-isolated orchestration and atomic events.json writer."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from datetime import time as clock_time
from pathlib import Path

from .boundary import atomic_write_text
from .deduplicator import deduplicate_events
from .developers_events import DevelopersEventsClient, load_developers_events_fixture
from .enrichment import annotate_events
from .models import (
    PACIFIC_TZ,
    Event,
    EventFormat,
    EventList,
    EventSource,
    PipelineConfig,
    parse_pacific_datetime,
    to_pacific_iso,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = PROJECT_ROOT / "tests" / "fixtures"
# Fixture timestamps cluster around this instant. Pin offline runs to it so a
# direct `--offline` invocation stays inside the fixture window as wall-clock
# time advances.
OFFLINE_REFERENCE = datetime(2026, 12, 2, 5, 0, tzinfo=PACIFIC_TZ)

SourceLoader = Callable[[], Sequence[Event]]


class PipelineError(RuntimeError):
    """Raised when no events can be produced and no prior output is available."""


def run_pipeline(
    config: PipelineConfig | None = None,
    *,
    offline: bool = False,
    output_path: Path | str | None = None,
    now: datetime | None = None,
    source_loaders: Mapping[EventSource, SourceLoader] | None = None,
) -> EventList:
    """Run the source independently, deduplicate, and write the output file."""

    cfg = config or PipelineConfig()
    if now is not None:
        reference = now
    elif offline:
        reference = OFFLINE_REFERENCE
    else:
        reference = datetime.now(PACIFIC_TZ)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=PACIFIC_TZ)
    reference = reference.astimezone(PACIFIC_TZ)
    generated_at = to_pacific_iso(reference)

    destination = _resolve_output_path(cfg, output_path)
    loaders = (
        dict(source_loaders)
        if source_loaders is not None
        else _build_source_loaders(cfg, offline=offline, last_seen_at=reference)
    )

    collected: list[Event] = []
    for source, loader in loaders.items():
        try:
            source_events = list(loader())
        except Exception:
            logger.exception("Source %s failed", source.value)
            continue

        usable = _select_usable_events(
            source_events,
            reference=reference,
            config=cfg,
        )
        logger.info(
            "Source %s returned %d events (%d usable)",
            source.value,
            len(source_events),
            len(usable),
        )
        collected.extend(usable)

    unique_events = deduplicate_events(collected)
    if not unique_events:
        previous = _read_previous(destination)
        if previous is not None:
            logger.warning(
                "Source failed or yielded no usable events; preserving %s",
                destination,
            )
            return previous
        raise PipelineError(
            "the source failed or yielded no usable events and no previous output exists"
        )

    event_list = EventList(generated_at=generated_at, events=unique_events)
    write_events(event_list, destination)
    logger.info("Wrote %d unique events to %s", len(unique_events), destination)
    return event_list


def write_events(event_list: EventList, output_path: Path | str) -> Path:
    """Atomically write a validated EventList document as UTF-8 JSON."""

    destination = Path(output_path)
    _validate_output_destination(destination)
    payload = event_list.model_dump(mode="json")
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return atomic_write_text(destination, text)


def _select_usable_events(
    events: Sequence[Event],
    *,
    reference: datetime,
    config: PipelineConfig,
) -> list[Event]:
    """Normalize metadata, then apply format, topic, and window filters."""

    selected: list[Event] = []
    for annotated in annotate_events(events):
        if annotated.format is EventFormat.ONLINE and not config.include_online:
            continue
        if not set(annotated.topics).intersection(config.topics):
            continue
        if not _is_within_window(annotated, reference, config.window_days):
            continue
        selected.append(annotated)
    return selected


def _validate_output_destination(destination: Path) -> None:
    if destination.is_dir():
        raise IsADirectoryError(f"output path is a directory: {destination}")
    parent = destination.parent
    if parent.exists() and not parent.is_dir():
        raise NotADirectoryError(f"output parent is not a directory: {parent}")


def _resolve_output_path(
    config: PipelineConfig,
    output_path: Path | str | None,
) -> Path:
    candidate = Path(config.output_path if output_path is None else output_path)
    return candidate if candidate.is_absolute() else Path.cwd() / candidate


def _is_within_window(event: Event, reference: datetime, window_days: int) -> bool:
    window_start = datetime.combine(reference.date(), clock_time.min, tzinfo=PACIFIC_TZ)
    window_end = window_start + timedelta(days=window_days)
    start = parse_pacific_datetime(event.start)
    return window_start <= start <= window_end


def _read_previous(path: Path) -> EventList | None:
    if not path.is_file():
        return None
    try:
        return EventList.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("Previous output at %s is not a valid event document", path)
        return None


def _build_source_loaders(
    config: PipelineConfig,
    *,
    offline: bool,
    last_seen_at: datetime,
) -> dict[EventSource, SourceLoader]:
    if offline:
        return _offline_loaders(last_seen_at)

    loaders: dict[EventSource, SourceLoader] = {}
    developers_url = config.developers_events_url
    if developers_url is not None:

        def load_developers_events() -> list[Event]:
            with DevelopersEventsClient(developers_url) as client:
                return client.fetch_events(last_seen_at=last_seen_at)

        loaders[EventSource.DEVELOPERS_EVENTS] = load_developers_events

    return loaders


def _offline_loaders(last_seen_at: datetime) -> dict[EventSource, SourceLoader]:
    def load_developers_events() -> list[Event]:
        return load_developers_events_fixture(
            FIXTURES_DIR / "developers_events.json",
            last_seen_at=last_seen_at,
        )

    return {EventSource.DEVELOPERS_EVENTS: load_developers_events}
