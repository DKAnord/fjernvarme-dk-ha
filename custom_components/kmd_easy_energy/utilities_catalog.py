"""Single async-warmed cached loader for bundled utilities.json."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import tariff as _tariff

_LOGGER = logging.getLogger(__name__)
_UTILITIES_PATH = Path(__file__).parent / "utilities.json"
DEFAULT_PORTAL_URL = "https://minvarme.kredslob.dk/"

_FALLBACK_UTILITIES: list[dict[str, Any]] = [
    {
        "id": "kredslob",
        "name": "Kredsløb",
        "city": "Aarhus",
        "portal_url": DEFAULT_PORTAL_URL,
        "status": "confirmed",
        "tier": "confirmed",
        "notes": "Confirmed working.",
    }
]

_CATALOG_CACHE: list[dict[str, Any]] | None = None


def invalidate_cache() -> None:
    """Clear the process-lifetime catalog cache (intended for tests)."""
    global _CATALOG_CACHE
    _CATALOG_CACHE = None


def cached_utilities() -> list[dict[str, Any]] | None:
    """Return the already-warmed utilities list without touching disk."""
    if _CATALOG_CACHE is not None:
        return _CATALOG_CACHE
    t_cached = _tariff.cached_utilities()
    if t_cached is not None:
        return t_cached
    return None


def load_utilities() -> list[dict[str, Any]]:
    """Synchronously load utilities.json (call in executor) and warm tariff cache."""
    global _CATALOG_CACHE
    if _CATALOG_CACHE is not None:
        return _CATALOG_CACHE
    items = _tariff.load_utilities()
    if items:
        _CATALOG_CACHE = [u for u in items if isinstance(u, dict)]
        return _CATALOG_CACHE
    try:
        data = json.loads(_UTILITIES_PATH.read_text(encoding="utf-8"))
        raw = data.get("utilities") or data.get("verified_or_high_confidence") or []
        _CATALOG_CACHE = [u for u in raw if isinstance(u, dict)]
    except (OSError, json.JSONDecodeError) as err:
        _LOGGER.warning("Could not load utilities.json: %s", err)
        _CATALOG_CACHE = []
    return _CATALOG_CACHE


def load_utilities_for_flow() -> list[dict[str, Any]]:
    """Return utilities with non-empty name, falling back to Kredsløb on error."""
    items = [u for u in load_utilities() if u.get("name")]
    return items if items else [dict(u) for u in _FALLBACK_UTILITIES]


async def async_load_utilities(hass: Any | None = None) -> list[dict[str, Any]]:
    """Return cached utilities immediately or warm them via hass executor once."""
    warm = cached_utilities()
    if warm is not None:
        return warm
    if hass is not None and callable(getattr(hass, "async_add_executor_job", None)):
        return await hass.async_add_executor_job(load_utilities)
    return load_utilities()


async def async_load_utilities_for_flow(hass: Any | None = None) -> list[dict[str, Any]]:
    """Async variant of ``load_utilities_for_flow`` for ConfigFlow steps."""
    items = [u for u in await async_load_utilities(hass) if u.get("name")]
    return items if items else [dict(u) for u in _FALLBACK_UTILITIES]


def find_utility_meta(
    utility_id: str | None,
    utility_name: str | None = None,
    *,
    utilities: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Look up utility metadata by id or name using cached or provided utilities."""
    items = utilities if utilities is not None else cached_utilities()
    if items is None:
        items = load_utilities()
    target_id = (utility_id or "").strip().lower()
    target_name = (utility_name or "").strip().lower()
    if not target_id and not target_name:
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        if (target_id and str(item.get("id", "")).strip().lower() == target_id) or (
            target_name and str(item.get("name", "")).strip().lower() == target_name
        ):
            return item
    return None


def resolve_portal_url(
    utility_name: str | None,
    utility_id: str | None = None,
    *,
    utilities: list[dict[str, Any]] | None = None,
    default: str = DEFAULT_PORTAL_URL,
) -> str:
    """Resolve portal_url for a utility from cached utilities.json."""
    item = find_utility_meta(utility_id, utility_name, utilities=utilities)
    if item:
        raw_url = str(item.get("portal_url") or "").split("(")[0].strip()
        if raw_url.startswith("http"):
            return raw_url
    return default


def _norm_host(url: str | None) -> str:
    host = (urlparse(str(url or "").strip()).hostname or "").lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def resolve_kmd_oidc_hints(
    utility_id: str | None,
    utility_name: str | None = None,
    portal_url: str | None = None,
    *,
    utilities: list[dict[str, Any]] | None = None,
) -> tuple[str | None, str | None]:
    """Return ``(kmd_utility_code, kmd_login_type)`` from utilities.json when safe to use.

    Skips catalog hints when ``portal_url`` points at a different host than the
    catalog entry (e.g. user manually overrode portal_url to another portal).
    """
    item = find_utility_meta(utility_id, utility_name, utilities=utilities)
    if not item:
        return (None, None)
    code = str(item.get("kmd_utility_code") or "").strip() or None
    login_type = str(item.get("kmd_login_type") or "").strip().lower() or None
    if not code and not login_type:
        return (None, None)
    if portal_url:
        cat_url = str(item.get("portal_url") or "").split("(")[0].strip()
        cat_host = _norm_host(cat_url)
        cur_host = _norm_host(portal_url)
        if cat_host and cur_host and cat_host != cur_host:
            return (None, None)
    return (code, login_type)
