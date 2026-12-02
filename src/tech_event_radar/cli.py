"""Command-line interface for the event aggregation pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import NoReturn, cast

from tech_event_radar.exit_codes import (
    EXIT_EMPTY_BATCH,
    EXIT_EX_USAGE,
    EXIT_SCHEMA_ERROR,
    EXIT_SUCCESS,
    EXIT_UNAVAILABLE,
)
from tech_event_radar.models import PipelineConfig
from tech_event_radar.topics import SUPPORTED_TOPICS
from tech_event_radar.validation import (
    DEFAULT_EVENTS_PATH,
    DEFAULT_SCHEMA_PATH,
    ValidationFailure,
    validate_file,
)

logger = logging.getLogger("tech_event_radar.cli")


class _UsageArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"error: {message}\n")
        raise SystemExit(EXIT_EX_USAGE)


def _package_version() -> str:
    """Return the installed distribution version, with a source-tree fallback."""
    try:
        return version("tech-event-radar")
    except PackageNotFoundError:
        return "0.0.0+unknown"


def _build_parser() -> _UsageArgumentParser:
    parser = _UsageArgumentParser(
        prog="tech-event-radar",
        description=(
            "Collect, normalize, topic-filter, deduplicate, and validate "
            "AI, data engineering, and backend/systems events."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {_package_version()}",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help=(
            "Use sanitized fixtures in tests/fixtures instead of network requests. "
            "Pins the fixture reference timestamp unless --as-of is given."
        ),
    )
    parser.add_argument(
        "--as-of",
        type=datetime.fromisoformat,
        default=None,
        metavar="ISO8601",
        help=(
            "Reference timestamp for the collection window "
            "(default: now, or the fixture date with --offline)."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output path (default: data/events.json).",
    )
    parser.add_argument(
        "--no-online",
        action="store_false",
        dest="include_online",
        default=True,
        help="Drop online-only events; hybrid events with a venue are kept.",
    )
    parser.add_argument(
        "--topics",
        nargs="+",
        choices=SUPPORTED_TOPICS,
        default=None,
        metavar="TOPIC",
        help=("Topic buckets to keep (default: ai-agents, data-engineering, backend-systems)."),
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Logging verbosity (default: INFO).",
    )
    subparsers = parser.add_subparsers(dest="command")
    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate an events JSON file against docs/events.schema.json.",
    )
    validate_parser.add_argument(
        "events",
        nargs="?",
        default=str(DEFAULT_EVENTS_PATH),
        help="events JSON file to validate (default: data/events.json)",
    )
    validate_parser.add_argument(
        "--schema",
        default=str(DEFAULT_SCHEMA_PATH),
        help="JSON Schema file (default: docs/events.schema.json)",
    )
    return parser


def _run_validate(args: argparse.Namespace) -> int:
    try:
        document = validate_file(args.events, args.schema)
    except (OSError, ValidationFailure) as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return EXIT_SCHEMA_ERROR

    events = document.get("events")
    count = len(cast("list[object]", events)) if isinstance(events, list) else 0
    print(f"OK: {count} events validated against {args.schema}")
    return EXIT_SUCCESS


def main(argv: Sequence[str] | None = None) -> int:
    """Run the pipeline and return a canonical exit code."""
    parser = _build_parser()
    try:
        args = parser.parse_args(None if argv is None else list(argv))
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_EX_USAGE

    if getattr(args, "command", None) == "validate":
        return _run_validate(args)

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    from pydantic import ValidationError

    from tech_event_radar.pipeline import PipelineError, run_pipeline

    try:
        config = PipelineConfig(
            include_online=args.include_online,
            topics=(tuple(args.topics) if args.topics is not None else PipelineConfig().topics),
        )
        event_list = run_pipeline(
            config=config,
            offline=args.offline,
            output_path=args.output,
            now=args.as_of,
        )
    except ValidationError:
        logger.exception("Event output failed Pydantic validation")
        return EXIT_SCHEMA_ERROR
    except PipelineError as exc:
        logger.error("Event pipeline produced no usable events: %s", exc)
        return EXIT_EMPTY_BATCH
    except OSError:
        logger.exception("Event pipeline could not write its output")
        return EXIT_UNAVAILABLE
    except Exception:
        logger.exception("Event pipeline failed")
        return EXIT_UNAVAILABLE

    if not event_list.events:
        logger.error("Event pipeline produced zero events")
        return EXIT_EMPTY_BATCH

    print(f"Wrote {len(event_list.events)} events (generated_at={event_list.generated_at})")
    return EXIT_SUCCESS


if __name__ == "__main__":
    raise SystemExit(main())
