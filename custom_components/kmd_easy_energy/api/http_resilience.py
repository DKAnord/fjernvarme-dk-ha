"""Shared HTTP resilience helpers (timeouts, retries, Retry-After, safe redirects)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
import secrets
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp

from ..util import redact_url, validate_public_https_url

_LOGGER = logging.getLogger(__name__)

DEFAULT_TIMEOUT = aiohttp.ClientTimeout(total=30, connect=10, sock_read=25)
MAX_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB safety guard
TRANSIENT_HTTP_STATUSES = frozenset({429, 502, 503, 504})
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_CROSS_ORIGIN_SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "customer-id",
        "customer-number",
        "x-api-key",
    }
)
_BODY_HEADERS = frozenset({"content-type", "content-length"})
_TRANSIENT_EXCEPTIONS = (
    aiohttp.ServerDisconnectedError,
    aiohttp.ClientConnectionError,
    aiohttp.ClientPayloadError,
    TimeoutError,
)


@dataclass(frozen=True)
class RetryPolicy:
    """Configuration for bounded transient HTTP retries."""

    max_attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 10.0
    jitter: float = 0.25
    retry_statuses: frozenset[int] = TRANSIENT_HTTP_STATUSES
    timeout: aiohttp.ClientTimeout = DEFAULT_TIMEOUT
    max_bytes: int = MAX_RESPONSE_BYTES
    respect_retry_after: bool = True
    retry_after_cap: float = 15.0


DEFAULT_RETRY_POLICY = RetryPolicy()


def _effective_origin(url: str) -> tuple[str, str, int | None] | None:
    try:
        parts = urlsplit(str(url or ""))
        port = parts.port
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").strip().lower().rstrip(".")
    if not scheme or not host:
        return None
    if port is None:
        if scheme == "https":
            port = 443
        elif scheme == "http":
            port = 80
    return (scheme, host, port)


def is_same_origin(url_a: str, url_b: str) -> bool:
    """Return True when two URLs share scheme, host, and effective port."""
    orig_a = _effective_origin(url_a)
    orig_b = _effective_origin(url_b)
    return bool(orig_a is not None and orig_a == orig_b)


def strip_cross_origin_headers(
    old_url: str,
    new_url: str,
    headers: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Return a copy of headers with sensitive auth/session headers stripped on cross-origin hops."""
    if headers is None:
        return None
    if is_same_origin(old_url, new_url):
        return dict(headers)
    return {
        k: v
        for k, v in headers.items()
        if str(k).lower() not in _CROSS_ORIGIN_SENSITIVE_HEADERS
    }


def _strip_body_headers(headers: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if headers is None:
        return None
    return {
        k: v
        for k, v in headers.items()
        if str(k).lower() not in _BODY_HEADERS
    }


def strip_cross_origin_request_headers(
    orig_url: str,
    new_url: str,
    new_req: Any,
) -> Any:
    """Strip sensitive auth/cookie headers from a urllib Request on cross-origin redirect."""
    if (
        new_req is None
        or not isinstance(orig_url, str)
        or not orig_url
        or is_same_origin(orig_url, new_url)
    ):
        return new_req
    for attr in ("headers", "unredirected_hdrs"):
        hdr_map = getattr(new_req, attr, None)
        if isinstance(hdr_map, dict):
            for k in [
                key
                for key in hdr_map
                if str(key).lower() in _CROSS_ORIGIN_SENSITIVE_HEADERS
            ]:
                hdr_map.pop(k, None)
    return new_req


def parse_retry_after(header_value: str | None, *, cap: float = 15.0) -> float | None:
    """Parse an HTTP ``Retry-After`` header (seconds or HTTP-date), capped."""
    if not header_value:
        return None
    raw = str(header_value).strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(0.0, min(secs, cap))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, min(delta, cap))
    except (TypeError, ValueError, OverflowError):
        return None


def compute_backoff(
    attempt: int,
    policy: RetryPolicy,
    retry_after: float | None = None,
) -> float:
    """Compute bounded exponential backoff with random jitter (and Retry-After)."""
    if retry_after is not None and policy.respect_retry_after:
        return max(0.0, min(retry_after, policy.retry_after_cap))
    if policy.base_delay <= 0:
        return 0.0
    exp_delay = min(policy.max_delay, policy.base_delay * (2 ** max(0, attempt)))
    jitter_s = (
        secrets.randbelow(int(policy.jitter * 1000) + 1) / 1000.0
        if policy.jitter > 0
        else 0.0
    )
    return min(policy.max_delay + policy.jitter, exp_delay + jitter_s)


async def read_bounded_bytes(
    resp: Any,
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> bytes:
    """Read response bytes safely with an upper size limit.

    Compatible with both real ``aiohttp.ClientResponse`` objects and lightweight
    unit-test mocks implementing ``read()`` or ``text()``.
    """
    content = getattr(resp, "content", None)
    if content is not None and hasattr(content, "iter_chunked"):
        chunks: list[bytes] = []
        total = 0
        async for chunk in content.iter_chunked(65536):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response exceeded {max_bytes} byte limit")
            chunks.append(chunk)
        return b"".join(chunks)
    if hasattr(resp, "read") and callable(resp.read):
        data = await resp.read()
        if isinstance(data, str):
            data = data.encode("utf-8")
        if len(data) > max_bytes:
            raise ValueError(f"Response exceeded {max_bytes} byte limit")
        return bytes(data)
    if hasattr(resp, "text") and callable(resp.text):
        txt = await resp.text()
        data = str(txt).encode("utf-8")
        if len(data) > max_bytes:
            raise ValueError(f"Response exceeded {max_bytes} byte limit")
        return data
    return b""


async def _decode_json_response(resp: Any, max_bytes: int) -> Any:
    """Decode JSON from real aiohttp responses or minimal test mocks."""
    content = getattr(resp, "content", None)
    if content is not None and hasattr(content, "iter_chunked"):
        raw = await read_bounded_bytes(resp, max_bytes=max_bytes)
        if not raw:
            return None
        return json.loads(raw.decode("utf-8", errors="replace"))
    if hasattr(resp, "json") and callable(resp.json):
        try:
            return await resp.json(content_type=None)
        except TypeError:
            return await resp.json()
    raw = await read_bounded_bytes(resp, max_bytes=max_bytes)
    return json.loads(raw.decode("utf-8", errors="replace")) if raw else None


def _response_headers(resp: Any) -> dict[str, str]:
    raw = getattr(resp, "headers", None)
    if raw is None:
        return {}
    try:
        return {str(k).lower(): str(v) for k, v in raw.items()}
    except Exception:  # noqa: BLE001
        return {}


async def async_request_json(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    *,
    policy: RetryPolicy = DEFAULT_RETRY_POLICY,
    allow_redirects: bool = True,
    validate_redirect: Callable[[str], str | None] | None = None,
    max_redirects: int = 5,
    **kwargs: Any,
) -> Any:
    """Execute an aiohttp request with retries on 429/5xx/transient errors and return JSON.

    Raises ``aiohttp.ClientResponseError`` on non-retryable 4xx/5xx responses so
    existing callers catching ``aiohttp.ClientResponseError`` continue working.
    """
    req_kwargs = dict(kwargs)
    req_kwargs.setdefault("timeout", policy.timeout)

    max_attempts = max(1, int(policy.max_attempts))
    for attempt in range(max_attempts):
        cur_method = method
        cur_url = url
        cur_kwargs = dict(req_kwargs)
        try:
            for hop in range(max_redirects + 1):
                call_kwargs = dict(cur_kwargs)
                if validate_redirect is not None:
                    call_kwargs["allow_redirects"] = False
                elif not allow_redirects:
                    call_kwargs["allow_redirects"] = False

                fn = getattr(session, cur_method.lower(), None)
                if fn is not None and cur_method.lower() in ("get", "post", "put") and not hasattr(session, "_prefer_request"):
                    # Use session.get/post/put when available so tests patching session.get/post work seamlessly.
                    cm = fn(cur_url, **call_kwargs)
                else:
                    cm = session.request(cur_method, cur_url, **call_kwargs)

                async with cm as resp:
                    status = int(getattr(resp, "status", 200))
                    hdrs = _response_headers(resp)

                    if validate_redirect is not None and status in _REDIRECT_STATUSES:
                        loc = hdrs.get("location")
                        if not loc:
                            raise aiohttp.ClientError(
                                f"Redirect HTTP {status} missing Location header"
                            )
                        if hop >= max_redirects:
                            raise aiohttp.ClientError("Too many redirects")
                        next_url = urljoin(cur_url, loc)
                        validated = validate_redirect(next_url)
                        if not validated:
                            raise aiohttp.ClientError(
                                f"Blocked unsafe redirect to {redact_url(next_url)[:120]}"
                            )
                        if cur_kwargs.get("headers") is not None:
                            cur_kwargs["headers"] = strip_cross_origin_headers(
                                cur_url, validated, cur_kwargs.get("headers")
                            )
                        cur_kwargs.pop("params", None)
                        cur_url = validated
                        if status == 303 or (status in (301, 302) and cur_method.upper() == "POST"):
                            cur_method = "GET"
                            cur_kwargs.pop("data", None)
                            cur_kwargs.pop("json", None)
                            if cur_kwargs.get("headers") is not None:
                                cur_kwargs["headers"] = _strip_body_headers(
                                    cur_kwargs.get("headers")
                                )
                        continue

                    if status in policy.retry_statuses and attempt + 1 < max_attempts:
                        retry_after = parse_retry_after(
                            hdrs.get("retry-after"),
                            cap=policy.retry_after_cap,
                        )
                        delay = compute_backoff(attempt, policy, retry_after=retry_after)
                        _LOGGER.debug(
                            "HTTP %s for %s (attempt %d/%d); retrying in %.2fs",
                            status,
                            redact_url(cur_url)[:120],
                            attempt + 1,
                            max_attempts,
                            delay,
                        )
                        if delay > 0:
                            await asyncio.sleep(delay)
                        break  # break redirect loop -> next retry attempt

                    resp.raise_for_status()
                    if status == 204:
                        return None
                    return await _decode_json_response(resp, policy.max_bytes)
        except _TRANSIENT_EXCEPTIONS as err:
            if attempt + 1 < max_attempts:
                delay = compute_backoff(attempt, policy)
                _LOGGER.debug(
                    "Transient %s for %s (attempt %d/%d); retrying in %.2fs",
                    type(err).__name__,
                    redact_url(cur_url)[:120],
                    attempt + 1,
                    max_attempts,
                    delay,
                )
                if delay > 0:
                    await asyncio.sleep(delay)
                continue
            raise
    return None  # pragma: no cover


async def async_safe_get_text(
    session: aiohttp.ClientSession,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: aiohttp.ClientTimeout = DEFAULT_TIMEOUT,
    max_redirects: int = 5,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> tuple[int, str, str]:
    """GET a public HTTPS URL validating every redirect hop against SSRF rules.

    Returns ``(status, text, final_url)``.
    """
    cur_url = validate_public_https_url(url)
    if not cur_url:
        raise aiohttp.ClientError("Blocked unsafe URL")

    cur_headers = dict(headers) if headers is not None else None
    for hop in range(max_redirects + 1):
        call_kwargs: dict[str, Any] = {
            "headers": cur_headers,
            "timeout": timeout,
            "allow_redirects": False,
        }
        try:
            cm = session.get(cur_url, **call_kwargs)
        except TypeError:
            # Compatibility with simple test mocks that don't accept allow_redirects.
            call_kwargs.pop("allow_redirects", None)
            cm = session.get(cur_url, **call_kwargs)

        async with cm as resp:
            status = int(getattr(resp, "status", 200))
            hdrs = _response_headers(resp)
            if status in _REDIRECT_STATUSES:
                loc = hdrs.get("location")
                if not loc or hop >= max_redirects:
                    return status, "", cur_url
                next_url = urljoin(cur_url, loc)
                validated = validate_public_https_url(next_url)
                if not validated:
                    raise aiohttp.ClientError(
                        f"Blocked unsafe redirect to {redact_url(next_url)[:120]}"
                    )
                cur_headers = strip_cross_origin_headers(cur_url, validated, cur_headers)
                cur_url = validated
                continue
            final_url = str(getattr(resp, "url", "") or cur_url)
            if final_url != cur_url and not validate_public_https_url(final_url):
                raise aiohttp.ClientError(
                    f"Blocked unsafe redirect destination {redact_url(final_url)[:120]}"
                )
            raw = await read_bounded_bytes(resp, max_bytes=max_bytes)
            return status, raw.decode("utf-8", errors="replace"), final_url
    raise aiohttp.ClientError("Too many redirects")
