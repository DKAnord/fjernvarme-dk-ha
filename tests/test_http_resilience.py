"""Unit tests for shared HTTP resilience, bounded reads, and redirect hardening."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import MagicMock
import urllib.request

import aiohttp
import pytest

from kmd_easy_energy.api.forsyningonline_client import _FORedirectHandler
from kmd_easy_energy.api.http_resilience import (
    RetryPolicy,
    async_request_json,
    async_safe_get_text,
    compute_backoff,
    is_same_origin,
    parse_retry_after,
    read_bounded_bytes,
    strip_cross_origin_headers,
)
from kmd_easy_energy.api.kmd_mitid_auth import _CaptureCodeRedirectHandler
from kmd_easy_energy.api.verdo_client import _VerdoRedirectHandler


class _ChunkedContent:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks

    async def iter_chunked(self, _size: int):
        for chunk in self._chunks:
            yield chunk


class _FakeResponse:
    def __init__(
        self,
        status: int = 200,
        *,
        json_data=None,
        body: bytes | None = None,
        chunks: list[bytes] | None = None,
        headers: dict[str, str] | None = None,
        url: str = "",
    ) -> None:
        self.status = status
        self._json_data = json_data
        self._body = body
        self.content = _ChunkedContent(chunks) if chunks is not None else None
        self.headers = headers or {}
        self.url = url
        self.request_info = MagicMock()
        self.history = ()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise aiohttp.ClientResponseError(
                self.request_info,
                self.history,
                status=self.status,
                message=f"HTTP {self.status}",
            )

    async def read(self) -> bytes:
        return self._body if self._body is not None else b""

    async def json(self, content_type=None):  # noqa: ARG002
        return self._json_data


class _FakeSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str, dict]] = []

    def request(self, method: str, url: str, **kwargs):
        self.calls.append((method.upper(), url, dict(kwargs)))
        return self._handler(method.upper(), url, kwargs)

    def get(self, url: str, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs):
        return self.request("POST", url, **kwargs)


def test_parse_retry_after() -> None:
    assert parse_retry_after(None) is None
    assert parse_retry_after("   ") is None
    assert parse_retry_after("not-a-date") is None
    assert parse_retry_after("3.5") == 3.5
    assert parse_retry_after("99", cap=15.0) == 15.0
    assert parse_retry_after("-2") == 0.0

    future = datetime.now(timezone.utc) + timedelta(seconds=6)
    parsed = parse_retry_after(format_datetime(future), cap=15.0)
    assert parsed is not None
    assert 0.0 <= parsed <= 15.0

    past = datetime.now(timezone.utc) - timedelta(seconds=30)
    assert parse_retry_after(format_datetime(past), cap=15.0) == 0.0


def test_compute_backoff() -> None:
    policy = RetryPolicy(base_delay=0.5, max_delay=4.0, jitter=0.25, retry_after_cap=10.0)
    d0 = compute_backoff(0, policy)
    assert 0.5 <= d0 <= 0.75
    d5 = compute_backoff(5, policy)
    assert 4.0 <= d5 <= 4.25
    assert compute_backoff(1, policy, retry_after=7.0) == 7.0
    assert compute_backoff(1, policy, retry_after=50.0) == 10.0

    zero_policy = RetryPolicy(base_delay=0.0, jitter=0.0, respect_retry_after=False)
    assert compute_backoff(2, zero_policy, retry_after=5.0) == 0.0


@pytest.mark.asyncio
async def test_read_bounded_bytes() -> None:
    ok_resp = _FakeResponse(chunks=[b"abc", b"def"])
    assert await read_bounded_bytes(ok_resp, max_bytes=10) == b"abcdef"

    big_resp = _FakeResponse(chunks=[b"a" * 6, b"b" * 6])
    with pytest.raises(ValueError, match="byte limit"):
        await read_bounded_bytes(big_resp, max_bytes=10)


def test_is_same_origin_and_strip_cross_origin_headers() -> None:
    assert is_same_origin("https://api.example.dk/a", "https://api.example.dk:443/b") is True
    assert is_same_origin("https://api.example.dk/a", "https://other.example.dk/a") is False
    assert is_same_origin("https://api.example.dk/a", "https://api.example.dk:8443/a") is False
    assert is_same_origin("https://api.example.dk/a", "http://api.example.dk/a") is False

    orig = {
        "authorization": "Bearer tok",
        "Cookie": "sid=1",
        "customer-id": "cid-1",
        "Customer-Number": "cnum-1",
        "X-API-Key": "secret",
        "Accept": "application/json",
    }
    same = strip_cross_origin_headers("https://api.example.dk/a", "https://api.example.dk/b", orig)
    assert same == orig
    assert same is not orig

    cross = strip_cross_origin_headers("https://api.example.dk/a", "https://cdn.example.dk/b", orig)
    assert cross == {"Accept": "application/json"}
    assert "authorization" in orig  # caller dict not mutated


@pytest.mark.asyncio
async def test_async_request_json_cross_origin_strips_auth_and_params() -> None:
    def handler(method: str, url: str, _kwargs: dict):
        if url == "https://api.example.dk/start":
            return _FakeResponse(302, headers={"Location": "https://other.example.dk/target"})
        return _FakeResponse(200, json_data={"ok": True})

    session = _FakeSession(handler)
    caller_headers = {
        "Authorization": "Bearer secret",
        "Cookie": "a=b",
        "Customer-Id": "123",
        "Customer-Number": "456",
        "Accept": "application/json",
    }
    res = await async_request_json(
        session,
        "GET",
        "https://api.example.dk/start",
        headers=caller_headers,
        params={"foo": "bar"},
        validate_redirect=lambda u: u,
    )
    assert res == {"ok": True}
    assert len(session.calls) == 2
    _, second_url, second_kwargs = session.calls[1]
    assert second_url == "https://other.example.dk/target"
    assert second_kwargs["headers"] == {"Accept": "application/json"}
    assert "params" not in second_kwargs
    assert "Authorization" in caller_headers


@pytest.mark.asyncio
async def test_async_request_json_same_origin_preserves_auth_and_strips_params() -> None:
    def handler(_method: str, url: str, _kwargs: dict):
        if url == "https://api.example.dk/v1":
            return _FakeResponse(302, headers={"Location": "/v2"})
        return _FakeResponse(200, json_data={"v": 2})

    session = _FakeSession(handler)
    res = await async_request_json(
        session,
        "GET",
        "https://api.example.dk/v1",
        headers={"Authorization": "Bearer secret", "Accept": "application/json"},
        params={"page": "1"},
        validate_redirect=lambda u: u,
    )
    assert res == {"v": 2}
    _, second_url, second_kwargs = session.calls[1]
    assert second_url == "https://api.example.dk/v2"
    assert second_kwargs["headers"] == {
        "Authorization": "Bearer secret",
        "Accept": "application/json",
    }
    assert "params" not in second_kwargs


@pytest.mark.asyncio
async def test_async_request_json_303_post_to_get_strips_body_headers() -> None:
    def handler(method: str, url: str, _kwargs: dict):
        if method == "POST" and url == "https://api.example.dk/submit":
            return _FakeResponse(303, headers={"Location": "https://api.example.dk/result"})
        return _FakeResponse(200, json_data={"done": True})

    session = _FakeSession(handler)
    res = await async_request_json(
        session,
        "POST",
        "https://api.example.dk/submit",
        json={"x": 1},
        headers={
            "Authorization": "Bearer secret",
            "Content-Type": "application/json",
            "Content-Length": "7",
            "Accept": "application/json",
        },
        validate_redirect=lambda u: u,
    )
    assert res == {"done": True}
    second_method, _, second_kwargs = session.calls[1]
    assert second_method == "GET"
    assert "json" not in second_kwargs
    assert "data" not in second_kwargs
    assert second_kwargs["headers"] == {
        "Authorization": "Bearer secret",
        "Accept": "application/json",
    }


@pytest.mark.asyncio
async def test_async_request_json_redirect_errors_and_retries() -> None:
    # Redirect loop raises ClientError without retrying max_attempts times
    loop_session = _FakeSession(
        lambda _m, _u, _k: _FakeResponse(302, headers={"Location": "https://api.example.dk/loop"})
    )
    with pytest.raises(aiohttp.ClientError, match="Too many redirects"):
        await async_request_json(
            loop_session,
            "GET",
            "https://api.example.dk/loop",
            policy=RetryPolicy(max_attempts=3, base_delay=0.0, jitter=0.0),
            validate_redirect=lambda u: u,
            max_redirects=2,
        )
    assert len(loop_session.calls) == 3

    # Missing Location raises ClientError
    no_loc_session = _FakeSession(lambda _m, _u, _k: _FakeResponse(302, headers={}))
    with pytest.raises(aiohttp.ClientError, match="missing Location"):
        await async_request_json(
            no_loc_session,
            "GET",
            "https://api.example.dk/noloc",
            validate_redirect=lambda u: u,
        )

    # Blocked unsafe redirect raises ClientError
    unsafe_session = _FakeSession(
        lambda _m, _u, _k: _FakeResponse(302, headers={"Location": "http://127.0.0.1/admin"})
    )
    with pytest.raises(aiohttp.ClientError, match="Blocked unsafe redirect"):
        await async_request_json(
            unsafe_session,
            "GET",
            "https://api.example.dk/unsafe",
            validate_redirect=lambda _u: None,
        )

    # Transient 429 then 503 then 200 succeeds
    seq = iter(
        [
            _FakeResponse(429, headers={"Retry-After": "0"}),
            _FakeResponse(503),
            _FakeResponse(200, json_data={"recovered": True}),
        ]
    )
    retry_session = _FakeSession(lambda _m, _u, _k: next(seq))
    out = await async_request_json(
        retry_session,
        "GET",
        "https://api.example.dk/flaky",
        policy=RetryPolicy(max_attempts=3, base_delay=0.0, jitter=0.0),
    )
    assert out == {"recovered": True}
    assert len(retry_session.calls) == 3


@pytest.mark.asyncio
async def test_async_safe_get_text_redirect_security() -> None:
    def handler(_method: str, url: str, _kwargs: dict):
        if url == "https://portal.example.dk/doc":
            return _FakeResponse(302, headers={"Location": "https://cdn.other.dk/file.txt"})
        return _FakeResponse(200, body=b"hello", url=url)

    session = _FakeSession(handler)
    caller_hdrs = {
        "Authorization": "Bearer secret",
        "Cookie": "sid=1",
        "User-Agent": "TestAgent",
        "Accept": "text/plain",
    }
    status, text, final_url = await async_safe_get_text(
        session,
        "https://portal.example.dk/doc",
        headers=caller_hdrs,
    )
    assert status == 200
    assert text == "hello"
    assert final_url == "https://cdn.other.dk/file.txt"
    assert session.calls[1][2]["headers"] == {
        "User-Agent": "TestAgent",
        "Accept": "text/plain",
    }
    assert "Authorization" in caller_hdrs

    # Unsafe redirect target is blocked
    bad_session = _FakeSession(
        lambda _m, _u, _k: _FakeResponse(302, headers={"Location": "https://10.0.0.1/secret"})
    )
    with pytest.raises(aiohttp.ClientError, match="Blocked unsafe redirect"):
        await async_safe_get_text(bad_session, "https://portal.example.dk/doc")


@pytest.mark.parametrize(
    "handler_cls",
    [_CaptureCodeRedirectHandler, _VerdoRedirectHandler, _FORedirectHandler],
)
def test_urllib_redirect_handlers_strip_cross_origin_headers(handler_cls) -> None:
    handler = handler_cls()
    orig_req = urllib.request.Request(
        "https://api.example.dk/v1",
        headers={
            "Authorization": "Bearer secret",
            "Cookie": "sid=1",
            "Accept": "application/json",
        },
    )

    cross_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://other.example.dk/next"
    )
    assert cross_req is not None
    cross_keys = {k.lower(): v for k, v in cross_req.header_items()}
    assert "authorization" not in cross_keys
    assert "cookie" not in cross_keys
    assert cross_keys.get("accept") == "application/json"

    same_req = handler.redirect_request(
        orig_req, None, 302, "Found", {}, "https://api.example.dk/v2"
    )
    assert same_req is not None
    same_keys = {k.lower(): v for k, v in same_req.header_items()}
    assert same_keys.get("authorization") == "Bearer secret"
    assert same_keys.get("cookie") == "sid=1"
