"""Deterministic topic matching and false-positive guard tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tech_event_radar.models import (
    DEVELOPERS_EVENTS_URL,
    EventSource,
    PipelineConfig,
)
from tech_event_radar.topics import SUPPORTED_TOPICS, match_topics


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("AI Agents in Production", None, ["ai-agents"]),
        ("Building LLM Agents with Python", None, ["ai-agents"]),
        ("Multi-Agent Orchestration", None, ["ai-agents"]),
        ("Software Agents", None, ["ai-agents"]),
        ("Data Engineering with dbt", None, ["data-engineering"]),
        ("Kafka Streaming Pipelines", None, ["data-engineering"]),
        ("Data Warehouse Modeling", None, ["data-engineering"]),
        ("Backend Systems at Scale", None, ["backend-systems"]),
        ("Scaling Backends", None, ["backend-systems"]),
        ("Systems Engineering Meetup", None, ["backend-systems"]),
        ("Kubernetes and Observability", None, ["backend-systems"]),
        ("Go Developer Meetup", None, ["backend-systems"]),
        ("Rust and Distributed Systems", None, ["backend-systems"]),
        ("C# and .NET Backends", None, ["backend-systems"]),
        ("TypeScript Microservices", None, ["backend-systems"]),
        ("API Design for Microservices", None, ["backend-systems"]),
        (
            "Monthly Meetup",
            "Hands-on dbt models and data quality checks.",
            ["data-engineering"],
        ),
        (
            "Data Pipelines for AI Agents",
            None,
            ["ai-agents", "data-engineering"],
        ),
        (
            "Backend for LLM Agents",
            None,
            ["ai-agents", "backend-systems"],
        ),
    ],
)
def test_match_topics_accepts_tech_events(
    title: str,
    description: str | None,
    expected: list[str],
) -> None:
    assert match_topics(title, description) == expected


@pytest.mark.parametrize(
    "title",
    [
        "Go Live: Summer Concert",
        "Go to Market Workshop",
        "Go Home for the Holidays",
        "On the Go Networking",
        "Real Estate Agent Networking",
        "Real Estate Agents Networking",
        "Travel Agent Info Session",
        "Insurance Agent Career Night",
        "Customer Support Agent Training",
        "Support Agents with Software",
        "Secret Agent Film Night",
        "Systems Thinking Workshop",
        "Said the Whale in Concert",
        "Django and Friends",
        "Google Cloud Community Day",
    ],
)
def test_match_topics_rejects_false_positives(title: str) -> None:
    assert match_topics(title) == []


def test_match_topics_uses_category_and_url() -> None:
    assert match_topics("Monthly Meetup", category="data engineering") == ["data-engineering"]
    assert match_topics(
        "Monthly Meetup",
        url="https://example.org/events/ai-agents/",
    ) == ["ai-agents"]
    assert match_topics("Monthly Meetup", url="https://example.org/e/1005") == []
    assert match_topics("Monthly Meetup", url="https://example.ai/event") == []
    assert match_topics(
        "Monthly Meetup",
        url="https://ai-agents.example.org/events/",
    ) == ["ai-agents"]


def test_match_topics_is_deterministic_and_canonically_ordered() -> None:
    first = match_topics("Backend systems for AI agents with data pipelines")
    second = match_topics("Backend systems for AI agents with data pipelines")

    assert first == second
    assert first == ["ai-agents", "data-engineering", "backend-systems"]


def test_pipeline_config_defaults() -> None:
    config = PipelineConfig()

    assert set(PipelineConfig.model_fields) == {
        "window_days",
        "include_online",
        "topics",
        "developers_events_url",
        "output_path",
    }
    assert config.window_days == 30
    assert config.include_online is True
    assert config.topics == ("ai-agents", "data-engineering", "backend-systems")
    assert config.topics == SUPPORTED_TOPICS
    assert config.developers_events_url == DEVELOPERS_EVENTS_URL
    assert PipelineConfig(developers_events_url=None).developers_events_url is None
    assert config.output_path == "data/events.json"
    assert list(EventSource) == [EventSource.DEVELOPERS_EVENTS]


@pytest.mark.parametrize(
    "topics",
    [
        (),
        ("unknown-topic",),
        ("ai-agents", "ai-agents"),
        ("ai-agents", "ai-agents", "data-engineering"),
    ],
)
def test_pipeline_config_topics_validation(topics: tuple[str, ...]) -> None:
    if topics in ((), ("unknown-topic",)):
        with pytest.raises(ValidationError, match="topics"):
            PipelineConfig(topics=topics)
    else:
        assert PipelineConfig(topics=topics).topics == tuple(dict.fromkeys(topics))
