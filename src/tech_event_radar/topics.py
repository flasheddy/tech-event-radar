"""Deterministic topic matching for AI, data engineering, and backend events."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .models import EventTopic
from .normalization import contains_phrase, normalize_match_text

TOPIC_ORDER: tuple[EventTopic, ...] = tuple(EventTopic)
SUPPORTED_TOPICS: tuple[str, ...] = tuple(topic.value for topic in TOPIC_ORDER)

_AI_PHRASES = (
    "artificial intelligence",
    "ai",
    "generative ai",
    "genai",
    "gen ai",
    "large language model",
    "large language models",
    "llm",
    "llms",
    "machine learning",
    "deep learning",
    "neural network",
    "neural networks",
    "ai agent",
    "ai agents",
    "llm agent",
    "llm agents",
    "agentic",
    "agentic ai",
    "autonomous agent",
    "autonomous agents",
    "multi agent",
    "multi agent system",
    "multi agent systems",
    "agent orchestration",
    "agent framework",
    "agent workflow",
    "agent workflows",
    "prompt engineering",
    "chatbot",
    "chatbots",
    "rag",
    "retrieval augmented generation",
    "vector database",
    "vector databases",
    "embeddings",
    "fine tuning",
    "fine tune",
    "function calling",
    "tool calling",
    "model context protocol",
    "mcp",
    "copilot",
    "ai assistant",
    "ai assistants",
)
_DATA_PHRASES = (
    "data engineering",
    "data engineer",
    "data engineers",
    "data pipeline",
    "data pipelines",
    "data platform",
    "data platforms",
    "data warehouse",
    "data warehouses",
    "data lake",
    "data lakes",
    "data lakehouse",
    "etl",
    "elt",
    "dbt",
    "apache spark",
    "spark",
    "kafka",
    "apache kafka",
    "airflow",
    "apache airflow",
    "dagster",
    "prefect",
    "flink",
    "apache flink",
    "snowflake",
    "databricks",
    "bigquery",
    "redshift",
    "delta lake",
    "iceberg",
    "data modeling",
    "data modelling",
    "data model",
    "data models",
    "data quality",
    "data governance",
    "data mesh",
    "streaming data",
    "batch processing",
    "stream processing",
    "analytics engineering",
    "sql",
    "nosql",
    "database",
    "databases",
    "pandas",
    "polars",
    "duckdb",
)
_BACKEND_PHRASES = (
    "backend",
    "backends",
    "back end",
    "back ends",
    "backend systems",
    "backend system",
    "server side",
    "server side engineering",
    "distributed systems",
    "distributed system",
    "systems programming",
    "system programming",
    "systems engineering",
    "systems engineer",
    "operating system",
    "operating systems",
    "database internals",
    "microservice",
    "microservices",
    "service mesh",
    "api",
    "apis",
    "api design",
    "api gateway",
    "grpc",
    "graphql",
    "rest api",
    "kubernetes",
    "k8s",
    "docker",
    "container orchestration",
    "observability",
    "sre",
    "site reliability",
    "site reliability engineering",
    "infrastructure as code",
    "terraform",
    "ansible",
    "linux kernel",
    "concurrency",
    "high availability",
    "scalability",
    "performance engineering",
    "low latency",
    "event driven",
    "event driven architecture",
    "message queue",
    "message queues",
    "rabbitmq",
    "nats",
    "redis",
    "postgres",
    "postgresql",
    "mysql",
    "sqlite",
    "mongodb",
    "cassandra",
    "elasticsearch",
    "rust",
    "golang",
    "go developer",
    "go engineer",
    "go backend",
    "go service",
    "go services",
    "go programming",
    "go language",
    "go runtime",
    "go module",
    "go modules",
    "go concurrency",
    "written in go",
    "using go",
    "with go",
    "java",
    "kotlin",
    "scala",
    "cpp",
    "csharp",
    "dotnet",
    "typescript",
    "javascript",
    "zig",
    "erlang",
    "elixir",
    "nodejs",
    "node js",
    "deno",
    "software architecture",
    "systems design",
    "system design",
    "cloud native",
    "cloud infrastructure",
    "devops",
    "platform engineering",
    "platform engineer",
    "serverless",
)
_NON_TECH_AGENT_PHRASES = (
    "real estate agent",
    "real estate agents",
    "estate agent",
    "estate agents",
    "travel agent",
    "travel agents",
    "insurance agent",
    "insurance agents",
    "secret agent",
    "secret agents",
    "booking agent",
    "booking agents",
    "sales agent",
    "sales agents",
    "customer service agent",
    "customer service agents",
    "support agent",
    "support agents",
    "recruitment agent",
    "recruitment agents",
    "recruiting agent",
    "recruiting agents",
    "talent agent",
    "talent agents",
    "literary agent",
    "literary agents",
    "press agent",
    "press agents",
    "ticket agent",
    "ticket agents",
    "buying agent",
    "buying agents",
    "letting agent",
    "letting agents",
)
_AGENT_CONTEXT_PHRASES = (
    "ai",
    "llm",
    "language model",
    "agentic",
    "autonomous",
    "prompt",
    "rag",
    "mcp",
    "model",
    "models",
    "software",
    "code",
    "coding",
    "python",
    "framework",
    "orchestration",
    "multi agent",
    "tool use",
    "function calling",
    "chatbot",
    "deployment",
    "production",
    "architecture",
    "workflow",
    "pipeline",
    "developer",
    "engineering",
    "systems",
)
_GO_FALSE_POSITIVES = (
    "go live",
    "go to",
    "go back",
    "go home",
    "go out",
    "go on",
    "go ahead",
    "go green",
    "go global",
    "go see",
    "go visit",
    "go with",
    "go for",
    "go from",
    "go beyond",
    "go big",
    "go slow",
    "go fast",
    "go around",
    "go through",
    "go over",
    "go up",
    "go down",
    "go in",
    "go into",
    "go to market",
    "on the go",
    "go go",
)
_GO_CONTEXT_PHRASES = (
    "developer",
    "engineer",
    "engineering",
    "backend",
    "programming",
    "language",
    "runtime",
    "module",
    "concurrency",
    "api",
    "service",
    "microservice",
    "code",
    "software",
    "compiler",
    "goroutine",
    "gopher",
    "technology",
    "tech",
    "computer",
    "conference",
    "summit",
    "meetup",
    "workshop",
)
_AGENT_RE = re.compile(r"(?<!\w)agents?(?!\w)")
_GO_RE = re.compile(r"(?<!\w)go(?!\w)")


def _matches_any(text: str, phrases: tuple[str, ...]) -> bool:
    return any(contains_phrase(text, phrase) for phrase in phrases)


def _matches_ai(text: str) -> bool:
    if _matches_any(text, _AI_PHRASES):
        return True
    if _AGENT_RE.search(text) is None:
        return False
    if _matches_any(text, _NON_TECH_AGENT_PHRASES):
        return False
    return _matches_any(text, _AGENT_CONTEXT_PHRASES)


def _matches_backend(text: str) -> bool:
    if _matches_any(text, _BACKEND_PHRASES):
        return True
    if _GO_RE.search(text) is None:
        return False
    if _matches_any(text, _GO_FALSE_POSITIVES):
        return False
    return _matches_any(text, _GO_CONTEXT_PHRASES)


def _matches_topic(topic: EventTopic, text: str) -> bool:
    if topic is EventTopic.AI_AGENTS:
        return _matches_ai(text)
    if topic is EventTopic.DATA_ENGINEERING:
        return _matches_any(text, _DATA_PHRASES)
    return _matches_backend(text)


def _url_match_text(url: str) -> str:
    """Return host labels except the TLD, plus path and query."""

    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return url
    if not host:
        return url
    labels = host.split(".")
    host_text = " ".join(labels[:-1]) if len(labels) > 1 else labels[0]
    return " ".join(part for part in (host_text, parts.path, parts.query) if part)


def match_topics(
    title: str,
    description: str | None = None,
    *,
    category: str | None = None,
    url: str | None = None,
) -> list[str]:
    """Return the canonical topic buckets matched by normalized event fields.

    Matching is case-insensitive and uses word-boundary token/phrase checks
    over title, description, category, and URL. The result follows the
    canonical ``ai-agents``, ``data-engineering``, ``backend-systems`` order
    and is deterministic.
    """

    text = normalize_match_text(
        " ".join(
            part
            for part in (
                title,
                description,
                category,
                _url_match_text(url) if url is not None else None,
            )
            if part
        )
    )
    return [topic.value for topic in TOPIC_ORDER if _matches_topic(topic, text)]


__all__ = [
    "SUPPORTED_TOPICS",
    "TOPIC_ORDER",
    "match_topics",
]
