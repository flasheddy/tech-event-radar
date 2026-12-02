"""Unit tests for the CLI boundary and canonical exit codes."""

from __future__ import annotations

import json
import logging
from datetime import datetime, tzinfo
from importlib.metadata import version
from pathlib import Path
from typing import Self

import pytest

from tech_event_radar.cli import main
from tech_event_radar.exit_codes import (
    EXIT_EMPTY_BATCH,
    EXIT_EX_USAGE,
    EXIT_SCHEMA_ERROR,
    EXIT_SUCCESS,
    EXIT_UNAVAILABLE,
)


class _FutureDateTime(datetime):
    """Clock stub that sits far outside the fixture window."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        return cls(2030, 1, 1, 12, 0, tzinfo=tz)


def test_canonical_exit_code_values() -> None:
    assert {
        EXIT_SUCCESS,
        EXIT_SCHEMA_ERROR,
        EXIT_EMPTY_BATCH,
        EXIT_EX_USAGE,
        EXIT_UNAVAILABLE,
    } == {0, 1, 3, 64, 69}


def test_invalid_arguments_map_to_ex_usage() -> None:
    assert main(["--definitely-not-an-option"]) == EXIT_EX_USAGE


def test_version_reports_installed_package_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == EXIT_SUCCESS
    assert capsys.readouterr().out.strip() == (f"tech-event-radar {version('tech-event-radar')}")


def test_offline_cli_with_fixed_reference_overwrites_stale_output(tmp_path: Path) -> None:
    output_path = tmp_path / "events.json"
    output_path.write_text(
        '{"generated_at": "2026-11-30T15:10:51-08:00", "events": []}',
        encoding="utf-8",
    )

    exit_code = main(
        [
            "--offline",
            "--as-of",
            "2026-12-02T05:00:00-08:00",
            "--output",
            str(output_path),
        ]
    )

    assert exit_code == EXIT_SUCCESS
    document = json.loads(output_path.read_text(encoding="utf-8"))
    assert document["generated_at"] == "2026-12-02T05:00:00-08:00"
    assert len(document["events"]) == 3


def test_offline_cli_without_as_of_pins_fixture_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("tech_event_radar.pipeline.datetime", _FutureDateTime)
    output_path = tmp_path / "events.json"

    exit_code = main(["--offline", "--output", str(output_path)])

    assert exit_code == EXIT_SUCCESS
    document = json.loads(output_path.read_text(encoding="utf-8"))
    assert document["generated_at"] == "2026-12-02T05:00:00-08:00"
    assert len(document["events"]) == 3


def test_empty_batch_exits_quietly_without_output(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    output_path = tmp_path / "events.json"
    caplog.set_level(logging.ERROR)

    exit_code = main(
        [
            "--offline",
            "--as-of",
            "2030-01-01T00:00:00-08:00",
            "--output",
            str(output_path),
        ]
    )

    assert exit_code == EXIT_EMPTY_BATCH
    assert not output_path.exists()
    assert "Event pipeline produced no usable events" in caplog.text
    assert "Traceback" not in caplog.text


def test_validate_subcommand_accepts_pipeline_output(tmp_path: Path) -> None:
    output_path = tmp_path / "events.json"
    schema_path = Path(__file__).resolve().parent.parent / "docs" / "events.schema.json"

    assert (
        main(
            [
                "--offline",
                "--as-of",
                "2026-12-02T05:00:00-08:00",
                "--output",
                str(output_path),
            ]
        )
        == EXIT_SUCCESS
    )
    assert (
        main(
            [
                "validate",
                str(output_path),
                "--schema",
                str(schema_path),
            ]
        )
        == EXIT_SUCCESS
    )


def test_validate_subcommand_rejects_invalid_document(tmp_path: Path) -> None:
    output_path = tmp_path / "events.json"
    output_path.write_text(
        '{"generated_at": "2026-12-02T05:00:00-08:00", "events": [{}]}',
        encoding="utf-8",
    )
    schema_path = Path(__file__).resolve().parent.parent / "docs" / "events.schema.json"

    assert (
        main(
            [
                "validate",
                str(output_path),
                "--schema",
                str(schema_path),
            ]
        )
        == EXIT_SCHEMA_ERROR
    )


def test_validate_subcommand_reports_missing_file(tmp_path: Path) -> None:
    schema_path = Path(__file__).resolve().parent.parent / "docs" / "events.schema.json"

    assert (
        main(
            [
                "validate",
                str(tmp_path / "missing.json"),
                "--schema",
                str(schema_path),
            ]
        )
        == EXIT_SCHEMA_ERROR
    )
