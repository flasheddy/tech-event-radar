set shell := ["bash", "-uc"]

alias c := check
alias cf := check-fast
alias o := online
alias t := test
alias i := inspect
alias f := fmt

# Default recipe: run the canonical verification gate.
[group("gate")]
default: check

# Full canonical verification gate: static checks, tests, offline preview, and dataset validation.
[group("gate")]
check: preflight lock lint typecheck secrets test preview validate

# Fast static verification gate: preflight, lint, typecheck, and secret scan.
[group("gate")]
check-fast: preflight lint typecheck secrets

# Run the keyless live pipeline; forwards arguments to the CLI.
[group("pipeline")]
run *args:
    uv run --frozen --no-sync tech-event-radar {{ args }}

# Offline preview against tests/fixtures/developers_events.json; validates the preview output.
[group("pipeline")]
preview:
    rm -f out/preview/events.json
    uv run --frozen --no-sync tech-event-radar --offline --as-of 2026-12-02T05:00:00-08:00 --output out/preview/events.json
    uv run --frozen --no-sync tech-event-radar validate out/preview/events.json

# Validate data/events.json against docs/events.schema.json.
[group("pipeline")]
validate:
    uv run --frozen --no-sync tech-event-radar validate data/events.json --schema docs/events.schema.json

# Render online-only and hybrid events from data/events.json.
[group("radar")]
online:
    #!/usr/bin/env bash
    set -euo pipefail
    if command -v bat >/dev/null 2>&1; then
        jq -r '.events[] | select(.is_online == true or .format == "hybrid") | [.start[0:10], .format, (.topics | join(",")), .title, .source_url] | @tsv' data/events.json | bat -l log -p
    else
        jq -r '.events[] | select(.is_online == true or .format == "hybrid") | [.start[0:10], .format, (.topics | join(",")), .title, .source_url] | @tsv' data/events.json | cat
    fi

# Render all events from data/events.json.
[group("radar")]
all:
    #!/usr/bin/env bash
    set -euo pipefail
    if command -v bat >/dev/null 2>&1; then
        jq -r '.events[] | [.start[0:10], .format, (.topics | join(",")), .title, .source_url] | @tsv' data/events.json | bat -l log -p
    else
        jq -r '.events[] | [.start[0:10], .format, (.topics | join(",")), .title, .source_url] | @tsv' data/events.json | cat
    fi

# Open data/events.json in jless.
[group("radar")]
inspect:
    jless data/events.json

# Run the offline pytest suite; forwards arguments.
[group("test")]
test *args:
    uv run --frozen --no-sync pytest {{ args }}

# Strict typecheck with basedpyright.
[group("test")]
typecheck:
    uv run --frozen --no-sync basedpyright

# Python lint and format check, plus justfile formatting.
[group("verify")]
lint:
    uv run --frozen --no-sync ruff check .
    uv run --frozen --no-sync ruff format --check .
    just --fmt --check

# Host-only markdown lint; intentionally excluded from `check` for CI parity.
[group("verify")]
lint-md:
    rumdl fmt --check README.md data_dictionary.md

# Secret scan with gitleaks.
[group("verify")]
secrets:
    gitleaks dir . --no-banner --redact --log-level warn

# Format Python and the justfile.
[group("toolchain")]
fmt:
    uv run --frozen --no-sync ruff format .
    just --fmt --unstable

# Verify that uv.lock matches pyproject.toml without touching the environment.
[group("toolchain")]
lock:
    uv lock --check

# Fail-closed check for required tools and the JSON Schema contract file.
[group("toolchain")]
preflight:
    #!/usr/bin/env bash
    set -euo pipefail
    failed=0
    for tool in uv gitleaks; do
        if ! command -v "$tool" >/dev/null 2>&1; then
            echo "FAIL: missing required tool '$tool'" >&2
            failed=1
        fi
    done
    if command -v uv >/dev/null 2>&1; then
        for tool in ruff basedpyright; do
            if ! uv run --frozen --no-sync "$tool" --version >/dev/null 2>&1; then
                echo "FAIL: missing project tool '$tool' (run: uv sync --frozen)" >&2
                failed=1
            fi
        done
    fi
    if [[ ! -f docs/events.schema.json ]]; then
        echo "FAIL: missing required contract file 'docs/events.schema.json'" >&2
        failed=1
    fi
    if (( failed != 0 )); then
        echo "VERIFY FAILED: preflight" >&2
        exit 1
    fi
    echo "preflight: tools and contract file ok"

# Sync the exact locked environment.
[group("toolchain")]
sync:
    uv sync --frozen
