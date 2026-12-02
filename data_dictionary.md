# Data Dictionary

`data/events.json` is the only exported artifact. It is a UTF-8 JSON object built from Pydantic models, so every record is validated before writing. The repository's `just validate` and `just preview` recipes additionally check it against `docs/events.schema.json` (Draft 2020-12) through the `validate` subcommand, which uses `jsonschema`.

Timestamps are ISO 8601 with an America/Los_Angeles offset. All examples are synthetic.

## Top level

| Field | Type | Nullable | Description |
| :--- | :--- | :--- | :--- |
| `generated_at` | `string` (date-time) | no | Time of the run, for example `2026-11-23T05:00:00-08:00`. |
| `events` | `array<event>` | no | Topic-filtered, deduplicated events, possibly empty only when no output is written. |

## `event`

| Field | Type | Nullable | Description | Example |
| :--- | :--- | :--- | :--- | :--- |
| `id` | `string` | no | Stable `<source>:<source_id>` identity. | `developers_events:url-1a2b3c4d5e6f7a8b` |
| `source` | `string` | no | Always `developers_events`. | `developers_events` |
| `source_id` | `string` | no | ID or URL-derived stable key from the source. | `url-1a2b3c4d5e6f7a8b` |
| `source_url` | `string` (URI) | no | Canonical source page; `https://` or `http://`. | `https://ai-summit.example.org/llm-agent-operations` |
| `title` | `string` | no | Event title, 1–200 characters. | `AI Agent Hackathon` |
| `description` | `string` | yes | Plain text, no HTML, at most 500 characters. | `Build autonomous AI agents with Python.` |
| `category` | `string` | no | Always `technology`. | `technology` |
| `start` | `string` (date-time) | no | Start in America/Los_Angeles with offset. | `2026-11-18T18:00:00-08:00` |
| `end` | `string` (date-time) | yes | End in America/Los_Angeles with offset. | `2026-11-18T21:00:00-08:00` |
| `all_day` | `boolean` | no | Whether the event is all-day. | `false` |
| `venue_name` | `string` | no | Venue display name; `Online` for online-only events. | `Innovation Hub` |
| `address` | `string` | no | Street, ZIP, and city; `Online` for online-only events. | `123 Market Street, San Francisco, CA 94105` |
| `ticket_url` | `string` (URI) | yes | Ticket page; `https://` or `http://`. | `https://ai-summit.example.org/tickets` |
| `language` | `string` | yes | `en` or `null`. | `en` |
| `image_url` | `string` (URI) | yes | Event image; `https://` or `http://`. | `https://cdn.example/image.jpg` |
| `topics` | `array<string>` | no | Matched buckets in canonical order: `ai-agents`, `data-engineering`, `backend-systems`. Output events have at least one. | `["ai-agents"]` |
| `format` | `string` | no | `in_person`, `hybrid`, or `online`. Hybrid events have a physical venue; `online` means online-only. | `hybrid` |
| `is_online` | `boolean` | no | True for `hybrid` and `online` formats. | `true` |
| `last_seen_at` | `string` (date-time) | no | Time of the run that last saw this event. | `2026-12-02T05:00:00-08:00` |

## Contract rules

- `additionalProperties` is `false` at every level.
- `id`, `source`, and `source_id` are consistent: `id == source + ":" + source_id`.
- Topic matching is deterministic and case-insensitive. It uses word-boundary token and phrase checks over the normalized title, description, category, and URL, then applies false-positive guards such as rejecting `go` in `go live` and rejecting non-technical `agent` roles.
- Format and topic filtering run after normalization and before deduplication. Events outside the configured window are dropped.
- `include_online=True` keeps online-only events. `include_online=False` drops only online-only events; hybrid events with a physical venue are kept.
- Physical and hybrid duplicates within `developers.events` are removed by normalized `(title, start, venue_name)`.
- Online-only duplicates use a deterministic fallback key `(normalized_title, start, canonical_url_or_host)` because they have no physical venue.
- `developers.events` records use a stable URL-derived `source_id`; date-only values and live epoch date arrays become all-day events. An upstream `online` flag marks an event `online` or `hybrid` when a physical city is present.
- If the source fails or every event is filtered out, a previous valid snapshot is preserved instead of writing an empty file.

## Source configuration

| Setting | Default | Description |
| :--- | :--- | :--- |
| `developers_events_url` | `https://developers.events/all-events.json` | Default keyless public JSON feed. Set to `None` to disable live collection. Offline runs use `tests/fixtures/developers_events.json` instead of the network. |

Default live runs are keyless and use only `developers_events`.
