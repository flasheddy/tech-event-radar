"""Tests for shared event format normalization."""

from __future__ import annotations

import pytest

from tech_event_radar.models import EventFormat
from tech_event_radar.normalization import detect_event_format


@pytest.mark.parametrize(
    ("title", "venue", "expected"),
    [
        ("Online-Only Webinar", "Online", EventFormat.ONLINE),
        ("Online Seminar: Research Methods", "Online Seminar", EventFormat.ONLINE),
        ("Online Marketing Meetup", "Marketing Hub", EventFormat.IN_PERSON),
        ("Remote Work Meetup", "Campus Lab 1", EventFormat.IN_PERSON),
        ("Virtual Reality Demo", "Campus Lab 1", EventFormat.IN_PERSON),
        ("Hybrid Talk", "Campus Room A 01-011 and online", EventFormat.HYBRID),
        ("Community Meetup", "Campus Lab 1", EventFormat.IN_PERSON),
    ],
)
def test_detect_event_format_classifies_online_markers_and_false_positives(
    title: str,
    venue: str,
    expected: EventFormat,
) -> None:
    assert detect_event_format(title, venue) is expected
