"""Cross-origin redirect origin checks and sensitive header stripping helpers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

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


def _effective_origin(url: str) -> tuple[str, str, int | None] | None:
    """Extract normalized ``(scheme, host, effective_port)`` for origin comparison."""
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
    """Strip entity body headers after a POST -> GET redirect downgrade."""
    if headers is None:
        return None
    return {
        k: v
        for k, v in headers.items()
        if str(k).lower() not in _BODY_HEADERS
    }


def sanitize_redirect_hop(
    status: int,
    method: str,
    old_url: str,
    new_url: str,
    req_kwargs: dict[str, Any],
) -> str:
    """Sanitize in-place request kwargs across redirect hops and return next HTTP method."""
    if req_kwargs.get("headers") is not None:
        req_kwargs["headers"] = strip_cross_origin_headers(
            old_url, new_url, req_kwargs.get("headers")
        )
    req_kwargs.pop("params", None)
    if status == 303 or (status in (301, 302) and method.upper() == "POST"):
        req_kwargs.pop("data", None)
        req_kwargs.pop("json", None)
        if req_kwargs.get("headers") is not None:
            req_kwargs["headers"] = _strip_body_headers(req_kwargs.get("headers"))
        return "GET"
    return method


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
