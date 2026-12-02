"""Unit tests for the vendored stdlib boundary primitives."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tech_event_radar import boundary
from tech_event_radar.boundary import (
    BoundaryError,
    atomic_write_text,
    normalize_host,
    validate_https_url,
)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("example.com", "example.com"),
        ("EXAMPLE.COM.", "example.com"),
        ("münich.example", "xn--mnich-kva.example"),
        ("example.рф", "example.xn--p1ai"),
        ("xn--e1afmkfd.xn--p1ai", "xn--e1afmkfd.xn--p1ai"),
        ("example.xn--p1ai", "example.xn--p1ai"),
        ("8.8.8.8", "8.8.8.8"),
        ("2001:4860:4860::8888", "2001:4860:4860::8888"),
    ],
)
def test_normalize_host_accepts_public_hosts(host: str, expected: str) -> None:
    assert normalize_host(host) == expected


@pytest.mark.parametrize(
    "host",
    [
        "",
        "localhost",
        "app.localhost",
        "10.0.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "::1",
        "fe80::1",
        "::ffff:127.0.0.1",
        "0.0.0.0",
        "127.1",
        "2130706433",
        "bad_host.example",
        "-bad.example",
        f"{'a' * 64}.example",
        "example.xn--",
        "bad_host.xn--p1ai",
    ],
)
def test_normalize_host_rejects_unsafe_or_invalid_hosts(host: str) -> None:
    with pytest.raises(BoundaryError):
        normalize_host(host)


@pytest.mark.parametrize(
    "host",
    [
        "intranet",
        "metadata",
        "example",
        "xn--p1ai",
        "foo.local",
        "foo.internal",
        "service.home.arpa",
    ],
)
def test_normalize_host_rejects_single_label_and_private_suffix_hosts(host: str) -> None:
    with pytest.raises(BoundaryError):
        normalize_host(host)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", "127.0.0.1"),
        ("::1", "::1"),
    ],
)
def test_normalize_host_can_allow_private_hosts(host: str, expected: str) -> None:
    assert normalize_host(host, reject_private=False) == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://Example.COM:443/path?q=1#frag", "example.com"),
        ("https://münich.example/item", "xn--mnich-kva.example"),
        ("https://example.рф/item", "example.xn--p1ai"),
        ("https://8.8.8.8", "8.8.8.8"),
        ("https://[2001:4860:4860::8888]:443/", "2001:4860:4860::8888"),
    ],
)
def test_validate_https_url_accepts_public_https(url: str, expected: str) -> None:
    assert validate_https_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "ftp://example.com",
        "https://user:pass@example.com",
        "https://user@example.com",
        "https://example.com:bad",
        "https://example.com:0",
        "https://example.com:70000",
        "https:///path",
        "https://127.0.0.1",
        "https://[::ffff:127.0.0.1]/",
        "https://localhost",
        "https://",
        "not a url",
    ],
)
def test_validate_https_url_rejects_unsafe_urls(url: str) -> None:
    with pytest.raises(BoundaryError):
        validate_https_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://intranet/",
        "https://metadata/",
        "https://example/",
        "https://foo.local/",
        "https://foo.internal/",
        "https://service.home.arpa/",
    ],
)
def test_validate_https_url_rejects_private_suffix_urls(url: str) -> None:
    with pytest.raises(BoundaryError):
        validate_https_url(url)


@pytest.mark.parametrize(
    ("url", "allowed", "expected"),
    [
        ("https://Example.com/item", {"example.com"}, "example.com"),
        ("https://münich.example", {"xn--mnich-kva.example"}, "xn--mnich-kva.example"),
    ],
)
def test_validate_https_url_enforces_allowlist(url: str, allowed: set[str], expected: str) -> None:
    assert validate_https_url(url, allowed_hosts=allowed) == expected


@pytest.mark.parametrize("allowed", [{"other.example"}, set[str]()])
def test_validate_https_url_rejects_non_allowlisted_host(allowed: set[str]) -> None:
    with pytest.raises(BoundaryError, match="allowlisted"):
        validate_https_url("https://example.com/item", allowed_hosts=allowed)


def test_atomic_write_text_creates_parent_directories(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "report.txt"
    assert atomic_write_text(target, "hello\n") == target
    assert target.read_text(encoding="utf-8") == "hello\n"


def test_atomic_write_overwrites_and_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "report.txt"
    target.write_text("old", encoding="utf-8")
    atomic_write_text(target, "new")
    assert target.read_text(encoding="utf-8") == "new"
    assert [path.name for path in tmp_path.iterdir()] == [target.name]


def test_atomic_write_cleans_temp_on_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "report.txt"
    target.write_text("old", encoding="utf-8")

    def fail_replace(_source: os.PathLike[str] | str, _destination: os.PathLike[str] | str) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr(boundary.os, "replace", fail_replace)
    with pytest.raises(OSError, match="injected"):
        atomic_write_text(target, "new")
    assert target.read_text(encoding="utf-8") == "old"
    assert [path.name for path in tmp_path.iterdir()] == [target.name]


def test_atomic_write_cleans_temp_on_base_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "report.txt"

    def interrupt_replace(
        _source: os.PathLike[str] | str, _destination: os.PathLike[str] | str
    ) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(boundary.os, "replace", interrupt_replace)
    with pytest.raises(KeyboardInterrupt):
        atomic_write_text(target, "new")
    assert list(tmp_path.iterdir()) == []
