"""Keyless developers.events JSON client and payload parser."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from datetime import time as clock_time
from pathlib import Path
from typing import Self, cast
from urllib.parse import urlsplit, urlunsplit

import httpx

from .boundary import validate_https_url
from .enrichment import annotate_event
from .models import (
    DEVELOPERS_EVENTS_URL,
    PACIFIC_TZ,
    Event,
    EventCategory,
    EventFormat,
    EventLanguage,
    EventSource,
    parse_pacific_datetime,
    to_pacific_iso,
)
from .normalization import (
    clean_text,
    detect_event_format,
    normalize_online_address,
)
from .safe_http import DEFAULT_MAX_RESPONSE_BYTES, SafeHttpClient

logger = logging.getLogger(__name__)

USER_AGENT = "tech-event-radar/0.1 (polite event aggregation)"
REQUEST_TIMEOUT_SECONDS = 15.0

_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ONLINE_PLACES = frozenset({"online", "virtual", "remote", "livestream", "live stream"})
_URL_FIELDS = ("url", "hyperlink", "website", "link")
_CFP_URL_FIELDS = ("link", "url")
_UNSAFE_SCHEMES = ("mailto:", "javascript:", "data:", "tel:", "ftp:", "file:")
_EPOCH_MILLISECONDS_THRESHOLD = 100_000_000_000


class DevelopersEventsError(RuntimeError):
    """Base class for developers.events client and payload failures."""


class DevelopersEventsParseError(DevelopersEventsError):
    """Raised when the upstream payload shape is not usable."""


class _RecordSkip(DevelopersEventsParseError):
    """A malformed record that should be counted and skipped."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def _build_http_client(timeout: float = REQUEST_TIMEOUT_SECONDS) -> httpx.Client:
    """Build the collector client without implicit proxy environment routing."""
    return httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        trust_env=False,
    )


class DevelopersEventsClient:
    """Small keyless client for the public developers.events JSON feed."""

    def __init__(
        self,
        url: str = DEVELOPERS_EVENTS_URL,
        *,
        client: httpx.Client | None = None,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        api_host = validate_https_url(url, context="developers.events URL")
        self.url = url
        self._owns_client = client is None
        self._client = client or _build_http_client(timeout)
        self._http = SafeHttpClient(
            self._client,
            allowed_hosts=[api_host],
            max_response_bytes=max_response_bytes,
        )

    def fetch_events(self, *, last_seen_at: datetime | None = None) -> list[Event]:
        """Fetch and normalize the whole public feed."""

        response = self._http.get(self.url, headers={"Accept": "application/json"})
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise DevelopersEventsError(
                f"developers.events returned HTTP {response.status_code}"
            ) from exc
        try:
            payload: object = response.json()
        except ValueError as exc:
            raise DevelopersEventsParseError("developers.events returned invalid JSON") from exc
        return parse_developers_events_payload(payload, last_seen_at=last_seen_at)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def load_developers_events_fixture(
    fixture_path: Path,
    *,
    last_seen_at: datetime | None = None,
) -> list[Event]:
    """Parse a sanitized developers.events fixture for offline runs."""

    try:
        payload: object = json.loads(fixture_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DevelopersEventsParseError(
            f"cannot read developers.events fixture: {fixture_path}"
        ) from exc
    return parse_developers_events_payload(payload, last_seen_at=last_seen_at)


def parse_developers_events_payload(
    payload: object,
    *,
    last_seen_at: datetime | None = None,
) -> list[Event]:
    """Parse developers.events JSON into validated Event models.

    A bare list and common envelope shapes (``events``/``data``/``items``/
    ``results``) are accepted. Individual malformed records are skipped so one
    bad entry cannot fail the whole source; skip counts are reported in one
    summary line per parsed payload.
    """

    reference = last_seen_at or datetime.now(PACIFIC_TZ)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=PACIFIC_TZ)
    reference = reference.astimezone(PACIFIC_TZ)
    last_seen = to_pacific_iso(reference)

    events: list[Event] = []
    skipped: Counter[str] = Counter()
    records = _extract_records(payload)
    for record in records:
        if not isinstance(record, Mapping):
            skipped["not an object"] += 1
            continue
        try:
            events.append(_parse_record(cast(Mapping[str, object], record), last_seen))
        except _RecordSkip as exc:
            skipped[exc.reason] += 1
            continue
        except (DevelopersEventsParseError, ValueError, TypeError, KeyError):
            skipped["invalid record"] += 1
            continue
    _log_parse_summary(len(events), len(records), skipped)
    return events


def _log_parse_summary(parsed: int, total: int, skipped: Counter[str]) -> None:
    """Emit one deterministic log line for the whole payload."""

    if not skipped:
        logger.info("developers.events parsed %d of %d records", parsed, total)
        return
    details = ", ".join(f"{reason}={count}" for reason, count in sorted(skipped.items()))
    logger.warning(
        "developers.events parsed %d of %d records; skipped %d (%s)",
        parsed,
        total,
        sum(skipped.values()),
        details,
    )


def developers_events_source_id(url: str) -> str:
    """Return a stable source id derived from the canonical event URL."""

    canonical = _canonical_url(url)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"url-{digest}"


def _extract_records(payload: object) -> list[object]:
    if isinstance(payload, list):
        return cast(list[object], payload)
    if isinstance(payload, Mapping):
        mapping = cast(Mapping[str, object], payload)
        for key in ("events", "data", "items", "results"):
            value = mapping.get(key)
            if isinstance(value, list):
                return cast(list[object], value)
        if not mapping:
            raise DevelopersEventsParseError("empty developers.events payload")
    raise DevelopersEventsParseError("unexpected developers.events payload shape")


def _parse_record(record: Mapping[str, object], last_seen_at: str) -> Event:
    title = clean_text(
        _string(record.get("name")) or _string(record.get("title")),
        max_length=200,
    )
    if not title:
        raise _RecordSkip("missing name", "record has no name")

    url = _record_url(record)
    if url is None:
        raise _RecordSkip("missing/invalid URL", "record has no valid URL")

    source_id = _string(record.get("id")) or developers_events_source_id(url)

    start_datetime, end_datetime, all_day = _record_temporal(record)

    online_hint = _boolean(record.get("online"))
    venue_name, address, needs_online_marker = _location_fields(
        record,
        online_hint=online_hint,
    )

    description = clean_text(_string(record.get("description")) or _string(record.get("summary")))
    if description is None:
        description = _keyword_text(record)
    if needs_online_marker:
        description = _with_online_marker(description)

    event_format = detect_event_format(
        title,
        venue_name,
        address=address,
        description=description,
    )
    if event_format is EventFormat.ONLINE:
        venue_name = venue_name or "Online"
        address = normalize_online_address(address) or "Online"
    else:
        venue_name = venue_name or address or "Unknown venue"
        address = address or venue_name

    language = _language(_string(record.get("language")) or _string(record.get("lang")))
    if language is None:
        language = EventLanguage.EN

    event = Event(
        id=f"{EventSource.DEVELOPERS_EVENTS.value}:{source_id}",
        source=EventSource.DEVELOPERS_EVENTS,
        source_id=source_id,
        source_url=url,
        title=title,
        description=description,
        category=EventCategory.TECHNOLOGY,
        start=to_pacific_iso(start_datetime),
        end=to_pacific_iso(end_datetime) if end_datetime is not None else None,
        all_day=all_day,
        venue_name=venue_name,
        address=address,
        ticket_url=_http_url(_string(record.get("ticketUrl")) or _string(record.get("ticket_url"))),
        language=language,
        image_url=_http_url(
            _string(record.get("imageUrl"))
            or _string(record.get("image_url"))
            or _string(record.get("image"))
        ),
        format=event_format,
        is_online=event_format is not EventFormat.IN_PERSON,
        last_seen_at=last_seen_at,
    )
    return annotate_event(event)


def _record_url(record: Mapping[str, object]) -> str | None:
    """Return the first usable event URL from common upstream aliases."""

    for key in _URL_FIELDS:
        url = _normalize_http_url(_string(record.get(key)))
        if url is not None:
            return url
    cfp = record.get("cfp")
    if isinstance(cfp, Mapping):
        cfp_mapping = cast(Mapping[str, object], cfp)
        for key in _CFP_URL_FIELDS:
            url = _normalize_http_url(_string(cfp_mapping.get(key)))
            if url is not None:
                return url
    return _normalize_http_url(_string(record.get("cfpUrl")))


def _normalize_http_url(value: str | None) -> str | None:
    """Trim whitespace, add a safe default scheme, and reject non-HTTP URLs."""

    if value is None:
        return None
    candidate = value.strip()
    if not candidate or any(character.isspace() for character in candidate):
        return None
    candidate = _with_default_scheme(candidate)
    if candidate is None:
        return None
    try:
        parts = urlsplit(candidate)
        _ = parts.port
    except ValueError:
        return None
    if not parts.netloc or not parts.hostname:
        return None
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        return None
    scheme = parts.scheme.casefold()
    if scheme not in {"http", "https"}:
        return None
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, parts.fragment))


def _with_default_scheme(candidate: str) -> str | None:
    lowered = candidate.casefold()
    if candidate.startswith("//"):
        return f"https:{candidate}"
    if "://" not in candidate:
        if lowered.startswith(_UNSAFE_SCHEMES):
            return None
        return f"https://{candidate}"
    if not lowered.startswith(("http://", "https://")):
        return None
    return candidate


def _record_temporal(
    record: Mapping[str, object],
) -> tuple[datetime, datetime | None, bool]:
    """Extract start/end from ISO aliases or the live ``date`` epoch list."""

    start_raw = (
        _string(record.get("startDate"))
        or _string(record.get("start_date"))
        or _string(record.get("start"))
    )
    if start_raw:
        end_raw = (
            _string(record.get("endDate"))
            or _string(record.get("end_date"))
            or _string(record.get("end"))
        )
        return _parse_temporal(start_raw, end_raw)

    date_value = record.get("date")
    if isinstance(date_value, (list, tuple)):
        return _parse_epoch_dates(cast("list[object] | tuple[object, ...]", date_value))
    if isinstance(date_value, (int, float)) and not isinstance(date_value, bool):
        return _parse_epoch_dates([date_value])
    date_text = _string(date_value)
    if date_text is not None:
        return _parse_temporal(date_text, None)
    raise _RecordSkip("missing start date", "record has no start date")


def _parse_epoch_dates(
    values: list[object] | tuple[object, ...],
) -> tuple[datetime, datetime | None, bool]:
    """Treat the live epoch-millisecond date array as an all-day range."""

    if not values:
        raise _RecordSkip("missing start date", "record has no start date")
    dates: list[datetime] = []
    for value in values[:2]:
        parsed = _epoch_datetime(value)
        if parsed is None:
            raise _RecordSkip("invalid date", "record has an invalid date")
        dates.append(parsed)
    start_datetime = datetime.combine(
        dates[0].date(),
        clock_time.min,
        tzinfo=PACIFIC_TZ,
    )
    end_datetime = None
    if len(dates) == 2:
        end_datetime = datetime.combine(
            dates[1].date(),
            clock_time(23, 59, 59),
            tzinfo=PACIFIC_TZ,
        )
        if end_datetime < start_datetime:
            raise _RecordSkip("invalid date", "end date precedes start date")
    return start_datetime, end_datetime, True


def _epoch_datetime(value: object) -> datetime | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
    else:
        return None
    seconds = number / 1000 if abs(number) >= _EPOCH_MILLISECONDS_THRESHOLD else number
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _parse_temporal(
    start_raw: str,
    end_raw: str | None,
) -> tuple[datetime, datetime | None, bool]:
    all_day = _DATE_ONLY_RE.fullmatch(start_raw.strip()) is not None
    try:
        start_datetime = parse_pacific_datetime(start_raw)
        end_datetime = parse_pacific_datetime(end_raw) if end_raw else None
    except (ValueError, TypeError) as exc:
        raise _RecordSkip("invalid date", f"record has an invalid date: {exc}") from exc

    if all_day:
        start_datetime = datetime.combine(
            start_datetime.date(),
            clock_time.min,
            tzinfo=PACIFIC_TZ,
        )
    if end_datetime is not None and (
        all_day or _DATE_ONLY_RE.fullmatch((end_raw or "").strip()) is not None
    ):
        end_datetime = datetime.combine(
            end_datetime.date(),
            clock_time(23, 59, 59),
            tzinfo=PACIFIC_TZ,
        )
    if end_datetime is not None and end_datetime < start_datetime:
        raise _RecordSkip("invalid date", "end date precedes start date")
    return start_datetime, end_datetime, all_day


def _location_fields(
    record: Mapping[str, object],
    *,
    online_hint: bool,
) -> tuple[str, str, bool]:
    """Return venue, address, and whether a hybrid online marker is needed."""

    city = clean_text(_string(record.get("city")))
    country = clean_text(_string(record.get("country")))
    city_is_physical = city is not None and not _is_online_place(city)

    if online_hint and city_is_physical:
        venue_name = city or ""
        address = ", ".join(part for part in (city, country) if part)
        return venue_name, address or venue_name, True
    if online_hint or _is_online_place(city) or _is_online_place(country):
        return "Online", "Online", False

    venue_name = city or ""
    address = ", ".join(part for part in (city, country) if part) or venue_name
    return venue_name, address, False


def _canonical_url(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return url.strip()
    netloc = (parts.netloc or "").casefold()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", netloc, path, parts.query, ""))


def _with_online_marker(description: str | None) -> str:
    return clean_text(" ".join(part for part in ("Online", description) if part)) or "Online"


def _is_online_place(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().casefold() in _ONLINE_PLACES


def _keyword_text(record: Mapping[str, object]) -> str | None:
    parts: list[str] = []
    for key in ("tags", "keywords", "topics"):
        value = record.get(key)
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, list):
            for entry in cast(list[object], value):
                if isinstance(entry, Mapping):
                    entry_mapping = cast(Mapping[str, object], entry)
                    text = _string(entry_mapping.get("value")) or _string(entry_mapping.get("key"))
                else:
                    text = _string(entry)
                if text is not None:
                    parts.append(text)
    return clean_text(" ".join(parts))


def _string(value: object) -> str | None:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _boolean(value: object) -> bool:
    if value is True:
        return True
    if isinstance(value, str):
        return value.strip().casefold() in {"true", "yes", "1"}
    if isinstance(value, int) and not isinstance(value, bool):
        return value == 1
    return False


def _language(value: str | None) -> EventLanguage | None:
    if value is None:
        return None
    normalized = value.strip().casefold()
    if normalized.startswith("en") or normalized == "english":
        return EventLanguage.EN
    return None


def _http_url(value: str | None) -> str | None:
    if value is not None and value.startswith(("http://", "https://")):
        return value
    return None
