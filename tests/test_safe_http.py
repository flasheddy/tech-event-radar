"""Tests for the validated HTTP client boundary."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import httpx
import pytest

from tech_event_radar.boundary import BoundaryError
from tech_event_radar.safe_http import (
    DEFAULT_MAX_RESPONSE_BYTES,
    MAX_REDIRECTS,
    SafeHttpClient,
)

MockHandler = Callable[[httpx.Request], httpx.Response]


class _GuardedStream(httpx.SyncByteStream):
    """Byte stream that records whether the response body was consumed."""

    def __init__(self, chunks: tuple[bytes, ...]) -> None:
        self._chunks = chunks
        self.iterated = False

    def __iter__(self) -> Iterator[bytes]:
        self.iterated = True
        yield from self._chunks


def _mock_client(handler: MockHandler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), timeout=1.0)


def _safe_client(
    handler: MockHandler,
    *,
    host: str = "api.example.com",
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
) -> SafeHttpClient:
    return SafeHttpClient(
        _mock_client(handler),
        allowed_hosts=[host],
        max_response_bytes=max_response_bytes,
    )


def test_safe_client_follows_allowlisted_redirect() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/next"})
        return httpx.Response(200, text="ok")

    response = _safe_client(handler).get("https://api.example.com/start")

    assert response.text == "ok"
    assert seen == ["https://api.example.com/start", "https://api.example.com/next"]


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/steal",
        "http://api.example.com/next",
        "https://127.0.0.1/next",
        "https://localhost/next",
        "//169.254.169.254/latest/meta-data",
    ],
)
def test_safe_client_rejects_unsafe_redirect(location: str) -> None:
    responses: list[httpx.Response] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        response = httpx.Response(302, headers={"Location": location})
        responses.append(response)
        return response

    with pytest.raises(BoundaryError):
        _safe_client(handler).get("https://api.example.com/start")

    assert responses[0].is_closed


def test_safe_client_rejects_redirect_without_location() -> None:
    responses: list[httpx.Response] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        response = httpx.Response(302)
        responses.append(response)
        return response

    with pytest.raises(BoundaryError, match="Location"):
        _safe_client(handler).get("https://api.example.com/start")

    assert responses[0].is_closed


@pytest.mark.parametrize(
    "location",
    ["https://[::1", "//[::1", "http://[::1"],
)
def test_safe_client_rejects_malformed_redirect_url(location: str) -> None:
    responses: list[httpx.Response] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        response = httpx.Response(302, headers={"Location": location})
        responses.append(response)
        return response

    with pytest.raises(BoundaryError, match="malformed"):
        _safe_client(handler).get("https://api.example.com/start")

    assert responses[0].is_closed


def test_safe_client_wraps_urljoin_value_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "/next"})

    def failing_urljoin(base: str, location: str) -> str:
        raise ValueError(f"cannot join {location!r} against {base!r}")

    monkeypatch.setattr("tech_event_radar.safe_http.urljoin", failing_urljoin)

    with pytest.raises(BoundaryError, match="malformed"):
        _safe_client(handler).get("https://api.example.com/start")


def test_safe_client_strips_sensitive_headers_on_cross_host_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://cdn.example.com/next"})
        return httpx.Response(200, text="ok")

    client = SafeHttpClient(
        _mock_client(handler),
        allowed_hosts=["api.example.com", "cdn.example.com"],
    )
    headers = {
        "Authorization": "Bearer unit-test-token",
        "Cookie": "session=unit-test",
        "Accept": "text/html",
    }
    response = client.get("https://api.example.com/start", headers=headers)

    assert response.text == "ok"
    assert seen[0].headers["authorization"] == "Bearer unit-test-token"
    assert seen[0].headers["cookie"] == "session=unit-test"
    assert "authorization" not in seen[1].headers
    assert "cookie" not in seen[1].headers
    assert seen[1].headers["accept"] == "text/html"
    assert headers == {
        "Authorization": "Bearer unit-test-token",
        "Cookie": "session=unit-test",
        "Accept": "text/html",
    }


def test_safe_client_strips_client_level_sensitive_headers_on_cross_host_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://cdn.example.com/next"})
        return httpx.Response(200, text="ok")

    http = httpx.Client(
        transport=httpx.MockTransport(handler),
        timeout=1.0,
        headers={
            "Authorization": "Bearer client-default",
            "Cookie": "session=client-default",
            "Proxy-Authorization": "Basic proxy-secret",
            "X-Client": "aggregator",
        },
    )
    client = SafeHttpClient(http, allowed_hosts=["api.example.com", "cdn.example.com"])

    response = client.get("https://api.example.com/start")

    assert response.text == "ok"
    assert seen[0].headers["authorization"] == "Bearer client-default"
    assert seen[0].headers["cookie"] == "session=client-default"
    assert "authorization" not in seen[1].headers
    assert "cookie" not in seen[1].headers
    assert "proxy-authorization" not in seen[1].headers
    assert seen[1].headers["x-client"] == "aggregator"


def test_safe_client_strips_client_level_auth_on_cross_host_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://cdn.example.com/next"})
        return httpx.Response(200, text="ok")

    http = httpx.Client(
        transport=httpx.MockTransport(handler),
        timeout=1.0,
        auth=("api-user", "api-password"),
    )
    client = SafeHttpClient(http, allowed_hosts=["api.example.com", "cdn.example.com"])

    response = client.get("https://api.example.com/start")

    assert response.text == "ok"
    assert seen[0].headers["authorization"].startswith("Basic ")
    assert "authorization" not in seen[1].headers


def test_safe_client_per_request_headers_override_client_defaults() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="ok")

    http = httpx.Client(
        transport=httpx.MockTransport(handler),
        timeout=1.0,
        headers={"Authorization": "Bearer client-default", "X-Client": "aggregator"},
    )
    client = SafeHttpClient(http, allowed_hosts=["api.example.com"])

    client.get(
        "https://api.example.com/start",
        headers={"Authorization": "Bearer request-level"},
    )

    assert seen[0].headers["authorization"] == "Bearer request-level"
    assert seen[0].headers["x-client"] == "aggregator"


def test_safe_client_keeps_sensitive_headers_on_same_host_redirect() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/next"})
        return httpx.Response(200, text="ok")

    response = _safe_client(handler).get(
        "https://api.example.com/start",
        headers={"Authorization": "Bearer unit-test-token", "Cookie": "session=unit-test"},
    )

    assert response.text == "ok"
    assert seen[1].headers["authorization"] == "Bearer unit-test-token"
    assert seen[1].headers["cookie"] == "session=unit-test"


def test_safe_client_rejects_redirect_loops() -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "/start"})

    with pytest.raises(BoundaryError, match="too many redirects"):
        _safe_client(handler).get("https://api.example.com/start")

    assert len(requests) == MAX_REDIRECTS + 1


def test_safe_client_defaults_to_ten_mib_response_cap() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    client = SafeHttpClient(_mock_client(handler), allowed_hosts=["api.example.com"])

    assert DEFAULT_MAX_RESPONSE_BYTES == 10 * 1024 * 1024
    assert client.max_response_bytes == DEFAULT_MAX_RESPONSE_BYTES


@pytest.mark.parametrize("max_response_bytes", [0, -1])
def test_safe_client_rejects_non_positive_response_cap(max_response_bytes: int) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with pytest.raises(BoundaryError, match="max_response_bytes"):
        SafeHttpClient(
            _mock_client(handler),
            allowed_hosts=["api.example.com"],
            max_response_bytes=max_response_bytes,
        )


def test_safe_client_accepts_response_at_byte_cap() -> None:
    body = b"x" * 32

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body)

    response = _safe_client(handler, max_response_bytes=len(body)).get(
        "https://api.example.com/start"
    )

    assert response.content == body


def test_safe_client_rejects_streamed_response_over_byte_cap() -> None:
    stream = _GuardedStream((b"x" * 8, b"x" * 8, b"x" * 8))

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream)

    with pytest.raises(BoundaryError, match="max_response_bytes"):
        _safe_client(handler, max_response_bytes=16).get("https://api.example.com/start")

    assert stream.iterated


def test_safe_client_rejects_declared_oversized_response_before_reading() -> None:
    stream = _GuardedStream((b"x" * 32,))

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "32"}, stream=stream)

    with pytest.raises(BoundaryError, match="max_response_bytes"):
        _safe_client(handler, max_response_bytes=16).get("https://api.example.com/start")

    assert not stream.iterated


def test_safe_client_rejects_non_allowlisted_initial_url_without_requesting() -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        return httpx.Response(200)

    with pytest.raises(BoundaryError, match="allowlisted"):
        _safe_client(handler).get("https://evil.example/start")

    assert requests == []


@pytest.mark.parametrize(
    "url",
    ["http://api.example.com/start", "https://127.0.0.1/start", "https://localhost/start"],
)
def test_safe_client_rejects_unsafe_initial_url(url: str) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with pytest.raises(BoundaryError):
        _safe_client(handler).get(url)


@pytest.mark.parametrize("host", ["", "localhost", "127.0.0.1", "::1"])
def test_safe_client_rejects_private_or_empty_allowlist(host: str) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    with pytest.raises(BoundaryError):
        SafeHttpClient(_mock_client(handler), allowed_hosts=[host])
