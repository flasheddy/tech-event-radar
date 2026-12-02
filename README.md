# Tech Event Radar

[![CI](https://github.com/flasheddy/tech-event-radar/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/flasheddy/tech-event-radar/actions/workflows/ci.yml)

Tech Event Radar is a keyless Python pipeline that pulls upcoming `ai-agents`, `data-engineering`, and `backend-systems` events from [developers.events](https://developers.events).
It normalizes and deduplicates them, validates the result with Pydantic and a Draft 2020-12 JSON Schema, and writes `data/events.json`; if collection or filtering yields nothing, the previous snapshot is preserved.
A weekly GitHub Actions job (`.github/workflows/events.yml`) refreshes the snapshot on `main`.

## Quickstart

Prerequisites: Python 3.13+, [uv](https://docs.astral.sh/uv/), and [just](https://github.com/casey/just). `jq`, `bat`, and `jless` are optional and only used by the browsing recipes.

```fish
uv sync --frozen
```

Fetch events and update the snapshot:

```fish
just run
```

Live runs are keyless and use developers.events. Narrow one by topic or drop online-only events:

```fish
just run --topics ai-agents --no-online
```

## Daily usage

Read the generated snapshot:

```fish
just online   # online and hybrid events, via jq and bat
just inspect  # open data/events.json in jless
```

Run offline against the checked-in fixture, or verify the whole project:

```fish
just preview  # offline preview plus schema validation
just check    # full verification gate
```

A preview run ends with:

```text
Wrote 3 events (generated_at=2026-12-02T05:00:00-08:00)
OK: 3 events validated against docs/events.schema.json
```

`just --list` shows every recipe. `tech-event-radar --help` covers the CLI flags (`--offline`, `--topics`, `--no-online`, `--as-of`) and the `validate` subcommand.

## Docker

Build and run the keyless pipeline with a writable output directory:

```fish
docker build -t tech-event-radar .

mkdir -p out/docker
docker run --rm \
  -v "$PWD/out/docker:/app/data" \
  tech-event-radar --output /app/data/events.json
```

The result is `out/docker/events.json`. The image defaults to `--help`, so pass `--output` (or another CLI flag) to start a refresh. `tests/fixtures` and `docs` are not baked into the image; mount them if you use `--offline` or `validate`.

## Project Map

- `data/events.json` — latest generated event snapshot.
- `docs/events.schema.json` and `data_dictionary.md` — output contract and field definitions.
- `src/tech_event_radar/models.py`, `cli.py`, and `exit_codes.py` — `PipelineConfig` defaults and CLI exit-code behavior.
- `src/tech_event_radar/topics.py` and `safe_http.py` — topic rules plus HTTPS, redirect, and response-size guards.
- `justfile` and `.github/workflows/` — task recipes (`just --list`), CI, and the weekly refresh.

## License

MIT. See [LICENSE](LICENSE).
