"""Draft 2020-12 JSON Schema validation for event snapshots."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, FormatChecker

DEFAULT_EVENTS_PATH = Path("data/events.json")
DEFAULT_SCHEMA_PATH = Path("docs/events.schema.json")


class ValidationFailure(ValueError):
    """Raised when the output document violates the JSON Schema."""


def load_schema(schema_path: Path | str = DEFAULT_SCHEMA_PATH) -> dict[str, object]:
    """Load and self-check the Draft 2020-12 schema."""

    path = Path(schema_path)
    raw: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValidationFailure(f"schema at {path} must be a JSON object")
    schema = cast("dict[str, object]", raw)
    Draft202012Validator.check_schema(schema)
    return schema


def validate_document(
    document: object,
    schema: dict[str, object] | None = None,
) -> None:
    """Raise ValidationFailure if the document does not match the schema."""

    active_schema = schema if schema is not None else load_schema()
    validator = Draft202012Validator(
        active_schema,
        format_checker=FormatChecker(),
    )
    validation_errors = validator.iter_errors(  # pyright: ignore[reportUnknownMemberType]
        cast("dict[str, Any]", document)
    )
    errors = sorted(validation_errors, key=lambda error: error.json_path)
    if errors:
        first = errors[0]
        raise ValidationFailure(f"{first.json_path}: {first.message}") from first


def validate_file(
    events_path: Path | str = DEFAULT_EVENTS_PATH,
    schema_path: Path | str = DEFAULT_SCHEMA_PATH,
) -> dict[str, object]:
    """Load, parse, and validate an events document; return it on success."""

    path = Path(events_path)
    document = load_json_object(path)
    validate_document(document, load_schema(schema_path))
    return document


def load_json_object(path: Path) -> dict[str, object]:
    """Load a JSON object from path, wrapping decode errors as ValidationFailure."""

    try:
        raw: object = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationFailure(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValidationFailure(f"{path} must contain a JSON object")
    return cast("dict[str, object]", raw)


__all__ = [
    "DEFAULT_EVENTS_PATH",
    "DEFAULT_SCHEMA_PATH",
    "ValidationFailure",
    "load_json_object",
    "load_schema",
    "validate_document",
    "validate_file",
]
