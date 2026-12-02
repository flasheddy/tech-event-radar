"""Shared text cleaning, format, and taxonomy helpers."""

from __future__ import annotations

import html as html_lib
import re
import unicodedata

from .models import EventFormat

SOFT_HYPHEN = "\u00ad"
NO_BREAK_SPACE = "\xa0"

_HTML_TAG_RE = re.compile(r"(?s)<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_MATCH_SEPARATOR_RE = re.compile(r"[^\w]+", flags=re.UNICODE)
_ONLINE_MARKERS = (
    "online",
    "online seminar",
    "online workshop",
    "online event",
    "online conference",
    "online meeting",
    "webinar",
    "zoom",
    "zoom meeting",
    "virtual",
    "remote",
    "livestream",
    "live stream",
)
_ONLINE_FALSE_POSITIVES = (
    "online marketing",
    "online advertising",
    "online presence",
    "online reputation",
    "online business",
    "remote work",
    "remote teams",
    "remote team",
    "remote leadership",
    "remote culture",
    "remote workforce",
    "remote jobs",
    "remote careers",
    "virtual reality",
)
_HYBRID_MARKERS = (
    "hybrid",
    "and online",
    "online and",
    "in person and online",
)
_PHYSICAL_VENUE_MARKERS = (
    "room",
    "campus",
    "street",
    "building",
    "hall",
    "auditorium",
    "library",
    "lab",
    "hub",
    "office",
    "center",
    "centre",
    "conference",
    "university",
    "arena",
    "theater",
    "stage",
    "foyer",
    "atrium",
    "studio",
)
_NON_PHYSICAL_VENUE_WORDS = (
    "event",
    "events",
    "conference",
    "meeting",
    "session",
    "workshop",
    "seminar",
    "talk",
    "webinar",
    "livestream",
    "live",
    "stream",
    "remote",
    "virtual",
)


def clean_text(value: str | None, *, max_length: int = 500) -> str | None:
    """Strip markup, soft hyphens, and NBSPs, then collapse whitespace."""

    if value is None:
        return None
    text = _HTML_TAG_RE.sub(" ", value)
    text = html_lib.unescape(text)
    text = text.replace(SOFT_HYPHEN, "").replace(NO_BREAK_SPACE, " ")
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if not text:
        return None
    if len(text) <= max_length:
        return text
    if max_length <= 3:
        return text[:max_length]

    cutoff = max_length - 3
    candidate = text[:cutoff]
    if " " in candidate:
        candidate = candidate.rsplit(" ", 1)[0]
    candidate = candidate.rstrip(" ,;:-\u2013\u2014")
    if not candidate:
        candidate = text[:cutoff]
    return f"{candidate}..."


def normalize_match_text(value: str | None) -> str:
    """Normalize text for deterministic word-boundary phrase matching."""

    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", value).casefold()
    text = re.sub(r"(?<!\w)c\+\+(?!\w)", " cpp ", text)
    text = re.sub(r"(?<!\w)c#(?!\w)", " csharp ", text)
    text = re.sub(r"(?<![\w.])\.net(?!\w)", " dotnet ", text)
    text = text.replace("_", " ")
    text = _MATCH_SEPARATOR_RE.sub(" ", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def contains_phrase(text: str, phrase: str) -> bool:
    """Return whether a normalized phrase occurs on word boundaries."""

    normalized_phrase = normalize_match_text(phrase)
    if not normalized_phrase:
        return False
    pattern = rf"(?<!\w){re.escape(normalized_phrase)}(?!\w)"
    return re.search(pattern, text) is not None


def _strip_phrases(text: str, phrases: tuple[str, ...]) -> str:
    residual = text
    for phrase in phrases:
        pattern = rf"(?<!\w){re.escape(normalize_match_text(phrase))}(?!\w)"
        residual = re.sub(pattern, " ", residual)
    return _WHITESPACE_RE.sub(" ", residual).strip()


def _is_online_only_venue(venue_text: str) -> bool:
    return bool(venue_text) and not _strip_phrases(
        venue_text,
        (*_ONLINE_MARKERS, *_NON_PHYSICAL_VENUE_WORDS),
    )


def _has_physical_venue(venue_text: str) -> bool:
    if not venue_text:
        return False
    if re.search(r"(?<!\w)\d{4}(?!\w)", venue_text):
        return True
    if any(contains_phrase(venue_text, marker) for marker in _PHYSICAL_VENUE_MARKERS):
        return True
    return bool(_strip_phrases(venue_text, (*_ONLINE_MARKERS, *_NON_PHYSICAL_VENUE_WORDS)))


def detect_event_format(
    title: str,
    venue_name: str,
    *,
    address: str | None = None,
    description: str | None = None,
) -> EventFormat:
    """Classify an event as in-person, hybrid, or online-only.

    A hybrid event must have a physical venue. Online markers on a physical
    venue make the event hybrid; online markers without a physical venue make
    it online-only.
    """

    normalized_venue = normalize_match_text(venue_name)
    normalized_address = normalize_match_text(address)
    combined = normalize_match_text(
        " ".join(part for part in (title, description, venue_name, address) if part)
    )
    combined = _strip_phrases(combined, _ONLINE_FALSE_POSITIVES)

    has_online = any(contains_phrase(combined, marker) for marker in _ONLINE_MARKERS)
    has_hybrid = any(contains_phrase(combined, marker) for marker in _HYBRID_MARKERS)
    if not has_online and not has_hybrid:
        return EventFormat.IN_PERSON
    if _is_online_only_venue(normalized_venue):
        return EventFormat.ONLINE

    has_physical = _has_physical_venue(normalized_venue) or _has_physical_venue(normalized_address)
    return EventFormat.HYBRID if has_physical else EventFormat.ONLINE


def normalize_online_address(address: str) -> str:
    """Keep a street address, but replace a bare city or marker with Online."""

    if "," in address or re.search(r"(?<!\w)\d{4}(?!\w)", address):
        return address
    return "Online"
