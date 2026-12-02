"""HTTPS client wrapper that enforces the network boundary on every hop."""

from __future__ import annotations

from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from urllib.parse import urljoin

import httpx

from .boundary import BoundaryError, normalize_host, validate_https_url

MAX_REDIRECTS = 5
DEFAULT_MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_SENSITIVE_HEADERS = frozenset({"authorization", "cookie", "proxy-authorization"})
_BODY_FRAMING_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})

RequestParams = Mapping[str, str | float | int]
RequestHeaders = Mapping[str, str]


def _merge_headers(
    defaults: httpx.Headers,
    overrides: RequestHeaders | None,
) -> httpx.Headers:
    """Combine client-default and per-request headers, request values winning."""
    merged = httpx.Headers(defaults)
    if overrides is not None:
        for name, value in overrides.items():
            merged[name] = value
    return merged


def _drop_sensitive_headers(headers: httpx.Headers) -> None:
    """Remove credentials from a prepared request before it leaves its host."""
    for name in _SENSITIVE_HEADERS:
        if name in headers:
            del headers[name]


def _declared_content_length(response: httpx.Response) -> int | None:
    """Return a trustworthy non-negative Content-Length, if one is present."""
    value = response.headers.get("Content-Length")
    if value is None:
        return None
    try:
        length = int(value)
    except ValueError:
        return None
    return length if length >= 0 else None


def _response_too_large(max_response_bytes: int) -> BoundaryError:
    return BoundaryError(f"response body exceeds max_response_bytes ({max_response_bytes} bytes)")


class SafeHttpClient:
    """GET-only client that re-validates every URL, including redirect targets."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        allowed_hosts: Iterable[str],
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        hosts = frozenset(normalize_host(host, context="allowed host") for host in allowed_hosts)
        if not hosts:
            raise BoundaryError("at least one allowed host is required")
        if max_response_bytes < 1:
            raise BoundaryError("max_response_bytes must be positive")
        self._client = client
        self._allowed_hosts = hosts
        self._max_response_bytes = max_response_bytes

    @property
    def max_response_bytes(self) -> int:
        """Return the maximum body size accepted from any response."""
        return self._max_response_bytes

    def get(
        self,
        url: str,
        *,
        params: RequestParams | None = None,
        headers: RequestHeaders | None = None,
    ) -> httpx.Response:
        """Fetch ``url``, following redirects only across allowlisted HTTPS hosts."""

        current_url = url
        current_params = params
        # Merge client defaults up front so per-request values win. httpx
        # re-applies client headers while building each hop, so credentials are
        # stripped from the prepared request rather than only from this mapping.
        request_headers = _merge_headers(self._client.headers, headers)
        cross_host = False
        for _ in range(MAX_REDIRECTS + 1):
            current_host = validate_https_url(
                current_url,
                context="request URL",
                allowed_hosts=self._allowed_hosts,
            )
            request = self._client.build_request(
                "GET",
                current_url,
                params=current_params,
                headers=request_headers,
            )
            if cross_host:
                _drop_sensitive_headers(request.headers)
            try:
                with self._stream(request, strip_auth=cross_host) as response:
                    current_params = None
                    if response.status_code not in _REDIRECT_STATUS_CODES:
                        return self._read_response(response)
                    location = response.headers.get("Location")
                    if not location:
                        raise BoundaryError(
                            f"redirect status {response.status_code} has no Location header"
                        )
                    try:
                        current_url = urljoin(current_url, location)
                    except ValueError as exc:
                        raise BoundaryError(f"redirect URL {location!r} is malformed") from exc
            except (httpx.InvalidURL, httpx.RemoteProtocolError) as exc:
                # httpx parses Location even with follow_redirects=False when it
                # builds next_request, so malformed locations surface here.
                raise BoundaryError(
                    f"upstream HTTP request or response is malformed: {exc}"
                ) from exc
            redirect_host = validate_https_url(
                current_url,
                context="redirect URL",
                allowed_hosts=self._allowed_hosts,
            )
            if redirect_host != current_host:
                cross_host = True
        raise BoundaryError(f"too many redirects (limit {MAX_REDIRECTS})")

    @contextmanager
    def _stream(
        self,
        request: httpx.Request,
        *,
        strip_auth: bool,
    ) -> Generator[httpx.Response]:
        """Stream a prepared request, optionally suppressing client-level auth."""
        response = (
            self._client.send(
                request,
                stream=True,
                follow_redirects=False,
                auth=None,
            )
            if strip_auth
            else self._client.send(request, stream=True, follow_redirects=False)
        )
        try:
            yield response
        finally:
            response.close()

    def _read_response(self, response: httpx.Response) -> httpx.Response:
        """Buffer a response body, aborting as soon as the byte cap is crossed."""
        declared_length = _declared_content_length(response)
        if declared_length is not None and declared_length > self._max_response_bytes:
            raise _response_too_large(self._max_response_bytes)

        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > self._max_response_bytes:
                raise _response_too_large(self._max_response_bytes)

        headers = httpx.Headers(
            [
                (name, value)
                for name, value in response.headers.multi_items()
                if name.lower() not in _BODY_FRAMING_HEADERS
            ]
        )
        return httpx.Response(
            response.status_code,
            headers=headers,
            content=bytes(body),
            request=response.request,
        )
