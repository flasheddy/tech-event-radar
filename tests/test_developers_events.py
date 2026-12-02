"""Offline tests for the keyless developers.events collector."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from tech_event_radar.boundary import BoundaryError
from tech_event_radar.developers_events import (
    DevelopersEventsClient,
    DevelopersEventsError,
    DevelopersEventsParseError,
    developers_events_source_id,
    load_developers_events_fixture,
    parse_developers_events_payload,
)
from tech_event_radar.models import (
    Event,
    EventCategory,
    EventFormat,
    EventLanguage,
    EventSource,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
PACIFIC = ZoneInfo("America/Los_Angeles")
FIXED_NOW = datetime(2026, 12, 2, 5, 0, tzinfo=PACIFIC)
LAST_SEEN_AT = "2026-12-02T05:00:00-08:00"
MockHandler = Callable[[httpx.Request], httpx.Response]


def _mock_client(handler: MockHandler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), timeout=1.0)


def _fixture_events() -> list[Event]:
    return load_developers_events_fixture(
        FIXTURES_DIR / "developers_events.json",
        last_seen_at=FIXED_NOW,
    )


def _find_event(events: list[Event], title: str) -> Event:
    matches = [event for event in events if event.title == title]
    assert len(matches) == 1, f"expected exactly one {title!r}, got {len(matches)}"
    return matches[0]


def test_parse_developers_events_fixture() -> None:
    events = _fixture_events()

    assert len(events) == 4
    assert all(event.source is EventSource.DEVELOPERS_EVENTS for event in events)

    llm = _find_event(events, "LLM Agent Operations Summit")
    assert llm.id == (
        "developers_events:"
        f"{developers_events_source_id('https://ai-summit.example.org/llm-agent-operations')}"
    )
    assert llm.source_id.startswith("url-")
    assert llm.source_url == "https://ai-summit.example.org/llm-agent-operations"
    assert llm.start == "2026-12-06T00:00:00-08:00"
    assert llm.end == "2026-12-06T23:59:59-08:00"
    assert llm.all_day is True
    assert llm.venue_name == "San Francisco"
    assert llm.address == "San Francisco, USA"
    assert llm.category is EventCategory.TECHNOLOGY
    assert llm.topics == ["ai-agents"]
    assert llm.format is EventFormat.IN_PERSON
    assert llm.is_online is False
    assert llm.language is EventLanguage.EN
    assert llm.last_seen_at == LAST_SEEN_AT

    pipeline = _find_event(events, "Pipeline Summit 2026")
    assert pipeline.format is EventFormat.ONLINE
    assert pipeline.is_online is True
    assert pipeline.venue_name == "Online"
    assert pipeline.address == "Online"
    assert pipeline.start == "2026-12-09T00:00:00-08:00"
    assert pipeline.end == "2026-12-10T23:59:59-08:00"
    assert pipeline.description == "data engineering kafka"
    assert pipeline.topics == ["data-engineering"]

    backend = _find_event(events, "Kubernetes Backend Summit")
    assert backend.format is EventFormat.IN_PERSON
    assert backend.is_online is False
    assert backend.venue_name == "San Jose"
    assert backend.address == "San Jose, USA"
    assert backend.topics == ["backend-systems"]

    design = _find_event(events, "Product Design Meetup")
    assert design.topics == []


def test_developers_events_source_ids_are_stable_and_url_based() -> None:
    first = developers_events_source_id("https://example.org/events/ai/")
    second = developers_events_source_id("https://WWW.example.org/events/ai")

    assert first == second
    assert first.startswith("url-")
    assert developers_events_source_id("https://other.example.org/events/ai") != first

    assert [event.id for event in _fixture_events()] == [event.id for event in _fixture_events()]

    payload: object = [
        {
            "id": "conf-42",
            "name": "Explicit ID Conference",
            "url": "https://explicit.example.org/conf-42",
            "startDate": "2026-11-21",
            "city": "San Francisco",
            "country": "USA",
        }
    ]
    events = parse_developers_events_payload(payload, last_seen_at=FIXED_NOW)
    assert events[0].id == "developers_events:conf-42"


@pytest.mark.parametrize(
    "payload",
    [[], {"events": []}, {"data": []}, {"items": []}, {"results": []}],
)
def test_parse_empty_developers_events_payloads(payload: object) -> None:
    assert parse_developers_events_payload(payload, last_seen_at=FIXED_NOW) == []


@pytest.mark.parametrize(
    "payload",
    [None, {}, "not-json", {"events": "not-a-list"}, 42],
)
def test_parse_malformed_developers_events_envelopes(payload: object) -> None:
    with pytest.raises(DevelopersEventsParseError):
        parse_developers_events_payload(payload, last_seen_at=FIXED_NOW)


def test_parse_skips_malformed_records_with_one_summary_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    payload: object = [
        {"name": "Missing URL", "startDate": "2026-11-21"},
        {
            "name": "Bad date",
            "url": "https://example.org/bad-date",
            "startDate": "not-a-date",
        },
        {
            "name": "Backwards",
            "url": "https://example.org/backwards",
            "startDate": "2026-11-21",
            "endDate": "2026-11-20",
        },
        "not-an-object",
        {
            "name": "Valid AI Agents Meetup",
            "url": "https://example.org/valid-ai-agents",
            "startDate": "2026-11-21",
            "city": "San Francisco",
            "country": "USA",
        },
    ]
    caplog.set_level(
        logging.WARNING,
        logger="tech_event_radar.developers_events",
    )

    events = parse_developers_events_payload(payload, last_seen_at=FIXED_NOW)

    assert [event.title for event in events] == ["Valid AI Agents Meetup"]
    summary_lines = [
        record.getMessage()
        for record in caplog.records
        if record.name == "tech_event_radar.developers_events"
    ]
    assert summary_lines == [
        "developers.events parsed 1 of 5 records; skipped 4 "
        "(invalid date=2, missing/invalid URL=1, not an object=1)"
    ]
    assert "Skipping malformed developers.events record" not in caplog.text


@pytest.mark.parametrize(
    ("record", "expected_url"),
    [
        ({"url": " https://example.org/url "}, "https://example.org/url"),
        ({"hyperlink": "https://example.org/hyperlink"}, "https://example.org/hyperlink"),
        ({"website": "//example.org/website"}, "https://example.org/website"),
        ({"link": "example.org/link"}, "https://example.org/link"),
        (
            {"cfp": {"link": " https://example.org/cfp "}},
            "https://example.org/cfp",
        ),
        (
            {"url": "javascript:alert(1)", "hyperlink": "https://example.org/fallback"},
            "https://example.org/fallback",
        ),
        (
            {"url": "https://example.org/bad path", "website": "https://example.org/clean"},
            "https://example.org/clean",
        ),
        (
            {"url": "ftp://example.org/file", "cfp": {"link": "https://example.org/cfp-fallback"}},
            "https://example.org/cfp-fallback",
        ),
    ],
)
def test_record_url_aliases_and_normalization(
    record: dict[str, object],
    expected_url: str,
) -> None:
    payload: object = [
        {
            "name": "AI Agents Meetup",
            "startDate": "2026-11-21",
            **record,
        }
    ]

    events = parse_developers_events_payload(payload, last_seen_at=FIXED_NOW)

    assert len(events) == 1
    assert events[0].source_url == expected_url


def test_parse_live_developers_events_shape() -> None:
    payload: object = [
        {
            "name": "DevFest AI Agents 2026",
            "date": [1795219200000, 1795392000000],
            "hyperlink": " https://gdg.example.org/devfest-ai-agents ",
            "location": "San Francisco (USA)",
            "city": "San Francisco",
            "country": "USA",
            "cfp": {"link": "https://cfp.example.org/devfest"},
            "tags": [
                {"key": "topic", "value": "ai agents"},
                {"key": "tech", "value": "python"},
            ],
        }
    ]

    events = parse_developers_events_payload(payload, last_seen_at=FIXED_NOW)

    assert len(events) == 1
    event = events[0]
    assert event.source_url == "https://gdg.example.org/devfest-ai-agents"
    assert event.start == "2026-11-21T00:00:00-08:00"
    assert event.end == "2026-11-23T23:59:59-08:00"
    assert event.all_day is True
    assert event.description == "ai agents python"
    assert "ai-agents" in event.topics
    assert event.venue_name == "San Francisco"
    assert event.address == "San Francisco, USA"


@pytest.mark.parametrize(
    ("record", "expected_format", "expected_venue", "expected_address"),
    [
        (
            {"online": True, "city": "San Francisco", "country": "USA"},
            EventFormat.HYBRID,
            "San Francisco",
            "San Francisco, USA",
        ),
        ({"online": True}, EventFormat.ONLINE, "Online", "Online"),
        (
            {"online": False, "city": "Online", "country": "Online"},
            EventFormat.ONLINE,
            "Online",
            "Online",
        ),
        (
            {"online": "true", "city": "San Jose", "country": "USA"},
            EventFormat.HYBRID,
            "San Jose",
            "San Jose, USA",
        ),
    ],
)
def test_online_hint_and_venue_detection(
    record: dict[str, object],
    *,
    expected_format: EventFormat,
    expected_venue: str,
    expected_address: str,
) -> None:
    payload: object = [
        {
            "name": "AI Agent Meetup",
            "url": "https://example.org/ai-agents",
            "startDate": "2026-11-21",
            **record,
        }
    ]

    events = parse_developers_events_payload(payload, last_seen_at=FIXED_NOW)

    assert len(events) == 1
    event = events[0]
    assert event.format is expected_format
    assert event.is_online is (expected_format is not EventFormat.IN_PERSON)
    assert event.venue_name == expected_venue
    assert event.address == expected_address
    assert event.topics == ["ai-agents"]


def test_client_fetches_through_the_boundary() -> None:
    payload: object = json.loads(
        (FIXTURES_DIR / "developers_events.json").read_text(encoding="utf-8")
    )
    requested: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request)
        return httpx.Response(200, json=payload)

    client = DevelopersEventsClient(client=_mock_client(handler))
    events = client.fetch_events(last_seen_at=FIXED_NOW)

    assert len(events) == 4
    assert requested[0].url.host == "developers.events"
    assert requested[0].url.path == "/all-events.json"
    assert requested[0].headers["accept"] == "application/json"


@pytest.mark.parametrize(
    "url",
    [
        "http://developers.events/all-events.json",
        "https://127.0.0.1/all-events.json",
        "https://localhost/all-events.json",
        "https://user:pass@developers.events/all-events.json",
    ],
)
def test_client_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(BoundaryError):
        DevelopersEventsClient(url, client=_mock_client(lambda _request: httpx.Response(200)))


def test_client_rejects_invalid_json() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    with pytest.raises(DevelopersEventsParseError):
        DevelopersEventsClient(client=_mock_client(handler)).fetch_events()


def test_client_wraps_http_status_errors() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(DevelopersEventsError, match="HTTP 500"):
        DevelopersEventsClient(client=_mock_client(handler)).fetch_events()


def test_client_disables_environment_proxy_routing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")

    with DevelopersEventsClient() as client:
        assert client._client.trust_env is False
        assert client._client._mounts == {}
