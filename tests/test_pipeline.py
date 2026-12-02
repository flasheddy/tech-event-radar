"""Offline tests for deduplication, orchestration, and schema validation."""

from __future__ import annotations

from datetime import datetime, tzinfo
from pathlib import Path
from typing import Self, cast
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from tech_event_radar import boundary
from tech_event_radar import validation as validate_module
from tech_event_radar.deduplicator import deduplicate_events
from tech_event_radar.developers_events import developers_events_source_id
from tech_event_radar.models import (
    Event,
    EventCategory,
    EventFormat,
    EventList,
    EventSource,
    PipelineConfig,
)
from tech_event_radar.pipeline import (
    PipelineError,
    _build_source_loaders,
    run_pipeline,
    write_events,
)

PACIFIC = ZoneInfo("America/Los_Angeles")
FIXED_NOW = datetime(2026, 12, 2, 5, 0, tzinfo=PACIFIC)
LAST_SEEN_AT = "2026-12-02T00:00:00-08:00"

DEVELOPERS_LLM_ID = (
    "developers_events:"
    f"{developers_events_source_id('https://ai-summit.example.org/llm-agent-operations')}"
)
DEVELOPERS_DATA_ID = (
    f"developers_events:{developers_events_source_id('https://pipeline-summit.example.org/2026')}"
)
DEVELOPERS_BACKEND_ID = (
    f"developers_events:{developers_events_source_id('https://backend-summit.example.org/2026')}"
)


class _FutureDateTime(datetime):
    """Clock stub that sits far outside the fixture window."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        return cls(2030, 1, 1, 12, 0, tzinfo=tz)


def _event(
    source_id: str,
    *,
    title: str = "Platform Engineering Summit",
    start: str = "2026-12-02T18:15:00-08:00",
    venue_name: str = "Campus Lab 1",
    address: str = "123 Market Street, San Francisco, CA 94105",
    source_url: str | None = None,
    category: EventCategory = EventCategory.TECHNOLOGY,
    event_format: EventFormat = EventFormat.IN_PERSON,
    topics: list[str] | None = None,
) -> Event:
    source = EventSource.DEVELOPERS_EVENTS
    resolved_source_url = source_url or f"https://example.org/{source.value}/{source_id}"
    return Event(
        id=f"{source.value}:{source_id}",
        source=source,
        source_id=source_id,
        source_url=resolved_source_url,
        title=title,
        description="Synthetic event for deterministic deduplication tests.",
        category=category,
        start=start,
        end=None,
        all_day=False,
        venue_name=venue_name,
        address=address,
        language=None,
        topics=topics or [],
        format=event_format,
        is_online=event_format is not EventFormat.IN_PERSON,
        last_seen_at=LAST_SEEN_AT,
    )


def _failing_loader() -> list[Event]:
    raise RuntimeError("simulated upstream failure")


def test_event_source_rejects_unknown_source() -> None:
    raw = _event("source-contract").model_dump(mode="json")
    raw["source"] = "unknown_source"
    raw["id"] = "unknown_source:source-contract"
    with pytest.raises(ValidationError):
        Event.model_validate(raw)


def test_deduplicator_merges_duplicate_physical_records() -> None:
    first = _event(
        "url-platform-engineering-a",
        title="  Platform Engineering Summit  ",
        start="2026-12-02T18:15:59-08:00",
        venue_name="campus,  lab 1",
    )
    duplicate = _event(
        "url-platform-engineering-b",
        title="Platform Engineering Summit",
        start="2026-12-02T18:15:00-08:00",
        venue_name="Campus Lab 1",
        category=EventCategory.TECHNOLOGY,
    )

    merged = deduplicate_events([duplicate, first])

    assert len(merged) == 1
    assert merged[0].id == first.id
    assert merged[0].source is EventSource.DEVELOPERS_EVENTS
    assert len(deduplicate_events([first, first])) == 1

    other_venue = _event(
        "url-platform-engineering-c",
        title="Platform Engineering Summit",
        start="2026-12-02T18:15:00-08:00",
        venue_name="Campus Lab 2",
    )
    assert len(deduplicate_events([first, other_venue])) == 2


def test_deduplicator_online_fallback_uses_canonical_url() -> None:
    first = _event(
        "url-building-llm-agents",
        title="Building LLM Agents",
        venue_name="Online",
        address="Online",
        source_url="https://www.events.example.org/ai-agents/",
        event_format=EventFormat.ONLINE,
    )
    duplicate = _event(
        "url-building-llm-agents-copy",
        title="  Building   LLM Agents  ",
        venue_name="Online",
        address="Online",
        source_url="https://events.example.org/ai-agents",
        event_format=EventFormat.ONLINE,
    )

    merged = deduplicate_events([duplicate, first])

    assert len(merged) == 1
    assert merged[0].id == first.id

    different_url = _event(
        "url-building-llm-agents-other",
        title="Building LLM Agents",
        venue_name="Online",
        address="Online",
        source_url="https://other.example.org/building-llm-agents",
        event_format=EventFormat.ONLINE,
    )
    assert len(deduplicate_events([first, different_url])) == 2


def test_event_format_flag_is_derived_and_validated() -> None:
    online = _event(
        "online-1",
        title="Online LLM Agents",
        venue_name="Online",
        address="Online",
        event_format=EventFormat.ONLINE,
    )
    assert online.is_online is True

    raw = online.model_dump()
    raw["is_online"] = False
    with pytest.raises(ValidationError):
        Event.model_validate(raw)

    with pytest.raises(ValidationError):
        _event("bad-topic", topics=["unknown-topic"])


def test_pipeline_offline_end_to_end_and_schema_validation(tmp_path: Path) -> None:
    output_path = tmp_path / "data" / "events.json"

    event_list = run_pipeline(offline=True, output_path=output_path, now=FIXED_NOW)

    assert output_path.is_file()
    assert event_list.generated_at == "2026-12-02T05:00:00-08:00"
    assert len(event_list.events) == 3

    document = validate_module.validate_file(output_path)
    assert document["generated_at"] == "2026-12-02T05:00:00-08:00"
    raw_events = cast(list[dict[str, object]], document["events"])
    assert len(raw_events) == 3

    sources = {str(event["source"]) for event in raw_events}
    assert sources == {"developers_events"}

    ids = {str(event["id"]) for event in raw_events}
    assert ids == {DEVELOPERS_LLM_ID, DEVELOPERS_DATA_ID, DEVELOPERS_BACKEND_ID}

    assert sum(1 for event in event_list.events if event.format is EventFormat.ONLINE) == 1
    assert not any(event.format is EventFormat.HYBRID for event in event_list.events)
    assert all(event.topics for event in event_list.events)
    assert all(
        set(event.topics).issubset({"ai-agents", "data-engineering", "backend-systems"})
        for event in event_list.events
    )

    agents = next(event for event in raw_events if event["id"] == DEVELOPERS_LLM_ID)
    assert agents["source"] == "developers_events"
    assert agents["topics"] == ["ai-agents"]
    assert agents["format"] == "in_person"
    assert agents["is_online"] is False

    developer_event = next(event for event in raw_events if event["id"] == DEVELOPERS_BACKEND_ID)
    assert developer_event["source"] == "developers_events"
    assert developer_event["topics"] == ["backend-systems"]
    assert developer_event["all_day"] is True
    assert developer_event["format"] == "in_person"


def test_pipeline_offline_without_reference_uses_fixture_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tech_event_radar.pipeline.datetime", _FutureDateTime)
    output_path = tmp_path / "events.json"

    event_list = run_pipeline(offline=True, output_path=output_path)

    assert event_list.generated_at == "2026-12-02T05:00:00-08:00"
    assert len(event_list.events) == 3
    assert output_path.is_file()


def test_pipeline_include_online_false_drops_only_online_only_events(tmp_path: Path) -> None:
    output_path = tmp_path / "events.json"

    event_list = run_pipeline(
        config=PipelineConfig(include_online=False),
        offline=True,
        output_path=output_path,
        now=FIXED_NOW,
    )

    assert len(event_list.events) == 2
    assert all(event.format is not EventFormat.ONLINE for event in event_list.events)
    assert {event.id for event in event_list.events} == {
        DEVELOPERS_LLM_ID,
        DEVELOPERS_BACKEND_ID,
    }


def test_pipeline_include_online_false_keeps_hybrid_with_venue(tmp_path: Path) -> None:
    hybrid = _event(
        "hybrid-1",
        title="Hybrid AI Agents",
        venue_name="Campus Lab 1",
        event_format=EventFormat.HYBRID,
    )
    physical = _event(
        "physical-1",
        title="Physical Data Engineering",
        venue_name="Campus Lab 2",
    )
    online = _event(
        "online-1",
        title="Online Backend Systems",
        venue_name="Online",
        address="Online",
        event_format=EventFormat.ONLINE,
    )

    event_list = run_pipeline(
        config=PipelineConfig(include_online=False),
        source_loaders={EventSource.DEVELOPERS_EVENTS: lambda: [online, hybrid, physical]},
        output_path=tmp_path / "events.json",
        now=FIXED_NOW,
    )

    assert {event.id for event in event_list.events} == {hybrid.id, physical.id}
    assert next(event for event in event_list.events if event.id == hybrid.id).format is (
        EventFormat.HYBRID
    )


@pytest.mark.parametrize(
    ("topics", "expected_ids"),
    [
        (("ai-agents",), {DEVELOPERS_LLM_ID}),
        (("data-engineering",), {DEVELOPERS_DATA_ID}),
        (("backend-systems",), {DEVELOPERS_BACKEND_ID}),
    ],
)
def test_pipeline_topic_filtering(
    tmp_path: Path,
    topics: tuple[str, ...],
    expected_ids: set[str],
) -> None:
    output_path = tmp_path / "events.json"

    event_list = run_pipeline(
        config=PipelineConfig(topics=topics),
        offline=True,
        output_path=output_path,
        now=FIXED_NOW,
    )

    assert {event.id for event in event_list.events} == expected_ids
    assert all(set(event.topics).intersection(topics) for event in event_list.events)


def test_default_live_loaders_are_keyless() -> None:
    loaders = _build_source_loaders(
        PipelineConfig(),
        offline=False,
        last_seen_at=FIXED_NOW,
    )

    assert set(loaders) == {EventSource.DEVELOPERS_EVENTS}


def test_pipeline_fault_isolation_and_last_valid_file_preservation(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    output_path = tmp_path / "data" / "events.json"
    initial = run_pipeline(offline=True, output_path=output_path, now=FIXED_NOW)
    before = output_path.read_bytes()

    preserved = run_pipeline(
        source_loaders={EventSource.DEVELOPERS_EVENTS: _failing_loader},
        output_path=output_path,
        now=FIXED_NOW,
    )

    assert "developers_events" in caplog.text
    assert output_path.read_bytes() == before
    assert preserved.model_dump() == initial.model_dump()
    validate_module.validate_file(output_path)

    with pytest.raises(PipelineError):
        run_pipeline(
            source_loaders={EventSource.DEVELOPERS_EVENTS: _failing_loader},
            output_path=tmp_path / "missing" / "events.json",
            now=FIXED_NOW,
        )


def test_pipeline_preserves_previous_snapshot_when_all_events_are_filtered(
    tmp_path: Path,
) -> None:
    output_path = tmp_path / "events.json"
    initial = run_pipeline(offline=True, output_path=output_path, now=FIXED_NOW)
    before = output_path.read_bytes()

    off_topic = _event(
        "off-topic",
        title="Go Live: Summer Concert",
        venue_name="Harbor Stage",
        address="456 Market Street, San Francisco, CA 94105",
    )
    preserved = run_pipeline(
        source_loaders={EventSource.DEVELOPERS_EVENTS: lambda: [off_topic]},
        output_path=output_path,
        now=FIXED_NOW,
    )

    assert output_path.read_bytes() == before
    assert preserved.model_dump() == initial.model_dump()

    with pytest.raises(PipelineError):
        run_pipeline(
            source_loaders={EventSource.DEVELOPERS_EVENTS: lambda: [off_topic]},
            output_path=tmp_path / "missing" / "events.json",
            now=FIXED_NOW,
        )


def test_write_events_preserves_previous_file_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output_path = tmp_path / "events.json"
    output_path.write_text("previous\n", encoding="utf-8")
    event_list = EventList(generated_at=LAST_SEEN_AT)

    def fail_replace(_source: object, _destination: object) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr(boundary.os, "replace", fail_replace)
    with pytest.raises(OSError, match="injected replace failure"):
        write_events(event_list, output_path)

    assert output_path.read_text(encoding="utf-8") == "previous\n"
    assert [path.name for path in tmp_path.iterdir()] == [output_path.name]


def test_write_events_rejects_directory_target(tmp_path: Path) -> None:
    output_path = tmp_path / "events.json"
    output_path.mkdir()

    with pytest.raises(IsADirectoryError):
        write_events(EventList(generated_at=LAST_SEEN_AT), output_path)


def test_write_events_rejects_file_parent(tmp_path: Path) -> None:
    parent = tmp_path / "data"
    parent.write_text("not a directory", encoding="utf-8")

    with pytest.raises(NotADirectoryError):
        write_events(EventList(generated_at=LAST_SEEN_AT), parent / "events.json")
