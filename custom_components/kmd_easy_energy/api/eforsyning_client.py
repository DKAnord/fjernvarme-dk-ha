"""Async client for E|Forsyning (eforsyning.dk / dff-edb.dk supplier API).

DERIVED WORK NOTICE
This file is derived from kpoppel/homeassistant-eforsyning
(https://github.com/kpoppel/homeassistant-eforsyning, file
custom_components/eforsyning/pyeforsyning/eforsyning.py, upstream commit
1e982e1), Copyright kpoppel and contributors, licensed under the Apache
License, Version 2.0. A copy of that license is shipped next to this file as
LICENSE-eforsyning-Apache-2.0.txt (also http://www.apache.org/licenses/LICENSE-2.0).

Changes were made: this is an independent async (aiohttp) reimplementation
of the protocol handling, not a verbatim copy. Endpoint paths, request field
names and response field names necessarily follow the reference client.
Further changes: no credentials/tokens/URLs with tokens in logs, normalised
output (kWh, m³, °C per reading day; unknown values are None instead of 0),
January year-marker fallback, explicit login vs. transport error types, and
no personal installation data (address, meter or customer number) returned.
Modifications Copyright (c) 2026 Daniel / DKAnord, also available under the
Apache License, Version 2.0 for this file.

Protocol (as handled by kpoppel's client + euser/user support from E|Forsyning SPA):
  1. GET  https://eforsyning.dk/umbraco/dff/dffapi/GetVaerkSettings?forsyningid=<id>
     -> {"AppServerUri": "https://<server>/<vaerk>/", ...}  (public, no login)
  2. GET  <AppServerUri>system/getsecuritytoken/project/app/<kind>/<user>
     -> {"Token": "<server token>"}
     where <kind> is:
       - "euser"    if username contains '@' (lowercased e-mail)
       - "consumer" if username starts with an optional +/- and digit (forbrugernummer)
       - "user"     otherwise (uppercased user ID)
  3. access = md5( md5(password) + Token )   (hex digests)
  4. GET  <AppServerUri>system/login/project/app/<kind>/<user>/installation/1/id/<access>
     -> {"Result": 1} on success
  5. GET  api/getebrugerinfo?id=<access>          -> {"id": .., "indflyttet": "dd-mm-yyyy"}
     POST api/FindInstallationer?id=<access>      -> {"Installationer": [...]}
     POST api/getaktuelaarsmaerke?id=<access>     -> {"aarsmaerke": 2026, ...}
     POST api/getforbrug?id=<access>&unr=<EjendomNr>&anr=..&inr=..  -> ForbrugsLinjer / IaltLinje
     (uses installation's EjendomNr from FindInstallationer for euser/user)
  6. Optional "Sammenlign forbrug" benchmark (normtal), as the SPA does it:
     GET  <EforsyningUri>sammenlign-forbrug  (Accept: application/json, public)
          -> {"vaerksdata": [{"Alias": "fofScript", "Value": "<FOF script>"}, ...]}
     POST api/getnormtal?id=<access>&unr=..&anr=..&inr=..  body = the raw script (text/plain)
          -> {"Normtal": "0,092", "Realiseret": "0,010", "Enhed": "MWh",
              "Forklar1Tekst": "BBR boligareal", "Forklar1Værdi": "148", ...}
"""

from __future__ import annotations

import asyncio
import hashlib
import html
from html.parser import HTMLParser
import json
import logging
import re
import secrets
import string
import time
import weakref
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlparse, urlunparse

import aiohttp

from ..util import validate_public_https_url
from .base import BackendAuthError, BackendError
from .http_resilience import (
    DEFAULT_TIMEOUT,
    async_safe_get_text,
    parse_retry_after,
)
from .parsing import energy_to_kwh_factor, parse_danish_number

_LOGGER = logging.getLogger(__name__)

EFORSYNING_BASE_URL = "https://eforsyning.dk/"
EFORSYNING_UMBRACO_BASE_URL = "https://umbraco.eforsyning.dk/"
_SETTINGS_PATH = "umbraco/dff/dffapi/GetVaerkSettings?forsyningid="
_VAERKSLISTE_PATH = "umbraco/dff/dffapi/GetVaerkerMedEforsyningerForTekniker"
_DELIVERY_CONTENT_PATH = "umbraco/delivery/api/v2/content"
_BENCHMARK_CONTENT_TYPE = "sammenlignForbrug"
_TIMEOUT = DEFAULT_TIMEOUT
_TRANSIENT_HTTP_STATUSES = (429, 500, 502, 503, 504)
_TRANSIENT_RETRY_DELAYS: tuple[float, ...] = (1.5, 3.0, 6.0)
_TRANSIENT_EXCEPTIONS = (
    aiohttp.ServerDisconnectedError,
    aiohttp.ClientConnectionError,
    aiohttp.ClientPayloadError,
    TimeoutError,
)
_VAERKER_CACHE_TTL = 6 * 3600.0  # 6 hours
# Keyed by (umbraco_base_url, id(session)) -> (weakref_to_session, monotonic_ts, payload_list)
_VAERKER_CACHE: dict[tuple[str, int], tuple[weakref.ref[Any], float, list[dict[str, Any]]]] = {}
# Last known valid AppServerUri per (supplier_id, id(session)) -> (weakref_to_session, uri, settings)
_APP_SERVER_CACHE: dict[tuple[str, int], tuple[weakref.ref[Any], str, dict[str, Any]]] = {}


def _get_cached_vaerker(
    umbraco_base: str, session: Any
) -> tuple[float, list[dict[str, Any]]] | None:
    entry = _VAERKER_CACHE.get((umbraco_base, id(session)))
    if entry is None:
        return None
    sess_ref, ts, data = entry
    if sess_ref() is not session:
        _VAERKER_CACHE.pop((umbraco_base, id(session)), None)
        return None
    return (ts, data)


def _set_cached_vaerker(
    umbraco_base: str, session: Any, ts: float, data: list[dict[str, Any]]
) -> None:
    try:
        ref = weakref.ref(session)
    except TypeError:
        return
    _VAERKER_CACHE[(umbraco_base, id(session))] = (ref, ts, data)


def _get_cached_app_server(
    supplier_id: str, session: Any
) -> tuple[str, dict[str, Any]] | None:
    key = (supplier_id.upper(), id(session))
    entry = _APP_SERVER_CACHE.get(key)
    if entry is None:
        return None
    sess_ref, uri, settings = entry
    if sess_ref() is not session:
        _APP_SERVER_CACHE.pop(key, None)
        return None
    return (uri, settings)


def _set_cached_app_server(
    supplier_id: str, session: Any, uri: str, settings: dict[str, Any]
) -> None:
    try:
        ref = weakref.ref(session)
    except TypeError:
        return
    _APP_SERVER_CACHE[(supplier_id.upper(), id(session))] = (ref, uri, dict(settings))


def clear_vaerker_cache() -> None:
    """Clear the process-level E|Forsyning vaerksliste & AppServerUri caches."""
    _VAERKER_CACHE.clear()
    _APP_SERVER_CACHE.clear()
_BUSY_BODY_MARKERS = (
    "concurrent connections",
    "try again later",
    "too many requests",
)
_ID_CHARS = string.digits + string.ascii_uppercase
# Values above this are treated as a missing decimal comma (seen in the wild).
_TEMP_SANITY_MAX = 150.0
# Umbraco page whose settings hold the server-side "FOF script" for getnormtal.
_BENCHMARK_PAGE = "sammenlign-forbrug"
_BENCHMARK_SCRIPT_MAX = 20000
_MONTH_KEYS = ("Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec")


_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
_UMBRACO_PREFIX_RE = re.compile(r"indstillinger\.umbraco\s*=\s*")
_FORSYNING_ID_RE = re.compile(
    r"forsyning[Ii]d[\"':=\s]+([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})"
)
_SELECT_PLANT_RE = re.compile(
    r"selectPlant\(\s*['\"]([^'\"]+)['\"]\s*\)[^>]*>\s*<h5>(.*?)</h5>",
    re.IGNORECASE | re.DOTALL,
)
_EXCLUDED_DIRECTORY_SLUGS = {"albertslund", "htf"}
_NON_FILE_EXT_RE = re.compile(r"\.(?:php|html?|aspx)$", re.IGNORECASE)
_CONSUMER_ID_RE = re.compile(r"^[+-]?\d")


_INVISIBLE_CHARS_TABLE = str.maketrans("", "", "\u200b\u200c\u200d\ufeff")


def _clean_text(value: str | None) -> str:
    return str(value or "").translate(_INVISIBLE_CHARS_TABLE).replace("\u00a0", " ").strip()


def normalize_eforsyning_login(username: str) -> tuple[str, str]:
    """Classify and normalize an E|Forsyning login identifier.

    Matches E|Forsyning's Angular SPA (fixCasing + getSecurityTokenUrl):
    - Contains '@': ('euser', lowercased)
    - Starts with digit (JS !isNaN(parseInt(x, 10))): ('consumer', uppercased;
      strips spaces/NBSP inside pure-digit consumer numbers copied from PDF bills)
    - Otherwise: ('user', uppercased)
    """
    raw = _clean_text(username)
    if not raw:
        return ("consumer", "")
    if "@" in raw:
        return ("euser", raw.replace(" ", "").lower())
    norm = raw.upper()
    if _CONSUMER_ID_RE.match(norm):
        compact = norm.replace(" ", "")
        if compact.lstrip("+-").isdigit():
            norm = compact
        return ("consumer", norm)
    return ("user", norm)


def installation_option_id(inst: dict[str, Any], include_ejendom: bool = False) -> str:
    """Stable installation selector value (composite only when InstallationNr collides)."""
    inr = str(inst.get("InstallationNr") if inst.get("InstallationNr") is not None else 1).strip()
    if not include_ejendom:
        return inr
    ej = str(inst.get("EjendomNr") if inst.get("EjendomNr") is not None else "").strip()
    anr = str(inst.get("AktivNr") if inst.get("AktivNr") is not None else 1).strip()
    return f"{ej}:{anr}:{inr}" if ej else inr


def is_uuid(value: str) -> bool:
    """Return True if value is a standard UUID string."""
    cleaned = _clean_text(value).strip("'\"{}()")
    return bool(_UUID_RE.match(cleaned))


def _canonical_url_key(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/").lower()
    return f"{host}{path}"


def normalize_eforsyning_url(value: str) -> str | None:
    """Normalize a slug or HTTPS portal URL; reject localhost, IPs, and non-HTTPS."""
    raw = _clean_text(value).strip("'\"<>")
    if not raw:
        return None
    slug_candidate = raw.strip("/")
    if "/" not in slug_candidate and "." not in slug_candidate and ":" not in slug_candidate:
        if _SLUG_RE.match(slug_candidate):
            return f"https://eforsyning.dk/{slug_candidate}/"
        return None
    lower = raw.lower()
    if "://" not in raw and not re.match(r"^[a-z][a-z0-9+.-]*:", lower):
        raw = f"https://{raw.lstrip('/')}"
    validated = validate_public_https_url(raw)
    if not validated:
        return None
    parsed = urlparse(validated)
    path = parsed.path or "/"
    if not path.endswith("/") and not _NON_FILE_EXT_RE.search(path):
        path = f"{path}/"
    return urlunparse(("https", parsed.netloc, path, "", "", ""))


def parse_umbraco_suppliers(html_text: str, page_url: str = "") -> list[dict[str, str]]:
    """Extract E|Forsyning supplier entries from a portal page's HTML."""
    text = str(html_text or "")
    suppliers: list[dict[str, str]] = []
    seen: set[str] = set()

    match = _UMBRACO_PREFIX_RE.search(text)
    if match:
        try:
            obj, _ = json.JSONDecoder().raw_decode(text, match.end())
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict):
            default_name = str(obj.get("firmaNavn") or "").strip()
            for entry in obj.get("eforsyninger") or []:
                if not isinstance(entry, dict):
                    continue
                fid = str(entry.get("forsyningId") or "").strip()
                if not is_uuid(fid):
                    continue
                fid_up = fid.upper()
                if fid_up in seen:
                    continue
                seen.add(fid_up)
                firma = entry.get("firmaInfo") if isinstance(entry.get("firmaInfo"), dict) else {}
                suppliers.append(
                    {
                        "supplier_id": fid_up,
                        "name": str(firma.get("firmaNavn") or default_name).strip(),
                        "portal_url": str(entry.get("siteUrl") or page_url or "").strip(),
                        "app_server_url": str(entry.get("appServerUrl") or "").strip(),
                    }
                )

    if len(suppliers) > 1 and page_url:
        target_key = _canonical_url_key(page_url)
        matched = [
            s for s in suppliers if s.get("portal_url") and _canonical_url_key(s["portal_url"]) == target_key
        ]
        if len(matched) == 1:
            return matched

    if not suppliers:
        for fid in _FORSYNING_ID_RE.findall(text):
            fid_up = fid.upper()
            if fid_up in seen:
                continue
            seen.add(fid_up)
            suppliers.append(
                {
                    "supplier_id": fid_up,
                    "name": "",
                    "portal_url": str(page_url or "").strip(),
                    "app_server_url": "",
                }
            )
    return suppliers


def parse_eforsyning_directory(html_text: str) -> list[dict[str, str]]:
    """Parse district-heating utilities from the eforsyning.dk directory page."""
    entries: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for raw_url, raw_name in _SELECT_PLANT_RE.findall(str(html_text or "")):
        norm_url = normalize_eforsyning_url(raw_url)
        if not norm_url or norm_url in seen_urls:
            continue
        parsed = urlparse(norm_url)
        slug = parsed.path.strip("/").lower()
        if (parsed.hostname or "").lower() in ("eforsyning.dk", "www.eforsyning.dk") and slug in _EXCLUDED_DIRECTORY_SLUGS:
            continue
        name = " ".join(html.unescape(raw_name).split()).strip()
        if not name:
            continue
        low = name.lower()
        if "vand" in low and not any(kw in low for kw in ("varme", "fjernvarme", "kraftvarme")):
            continue
        seen_urls.add(norm_url)
        entries.append({"name": name, "portal_url": norm_url})
    entries.sort(key=lambda item: item["name"].casefold())
    return entries


def _umbraco_base_url(base_url: str = EFORSYNING_BASE_URL) -> str:
    """Map default eforsyning.dk base URL to the Umbraco 18 API host."""
    raw = str(base_url or EFORSYNING_BASE_URL).strip()
    norm = raw if raw.endswith("/") else f"{raw}/"
    if norm.lower() in ("https://eforsyning.dk/", "https://www.eforsyning.dk/"):
        return EFORSYNING_UMBRACO_BASE_URL
    return norm


def _vaerk_portal_url(row: dict[str, Any]) -> str:
    """Resolve a safe HTTPS portal URL from a vaerksliste row."""
    site = normalize_eforsyning_url(str(row.get("siteUrl") or ""))
    if site:
        return site
    route = str(row.get("route") or "").strip().strip("/")
    if route and route.lower() != "localhost":
        return normalize_eforsyning_url(route) or ""
    return ""


def _normalize_vaerk_entry(row: dict[str, Any]) -> dict[str, str] | None:
    """Normalise one GetVaerkerMedEforsyningerForTekniker entry."""
    if not isinstance(row, dict):
        return None
    fid = str(row.get("forsyningId") or "").strip()
    if not is_uuid(fid):
        return None
    app_uri = validate_public_https_url(str(row.get("appServerUri") or "").strip())
    if not app_uri:
        return None
    name = str(row.get("eforsyningFirmanavn") or row.get("vaerkNavn") or "").strip()
    ef_key = str(row.get("eforsyningKey") or "").strip()
    route = str(row.get("route") or "").strip().strip("/")
    return {
        "supplier_id": fid.upper(),
        "app_server_url": app_uri if app_uri.endswith("/") else f"{app_uri}/",
        "portal_url": _vaerk_portal_url(row),
        "name": name,
        "city": "",
        "eforsyning_key": ef_key if is_uuid(ef_key) else "",
        "route": route,
    }


def parse_eforsyning_vaerker_directory(payload: Any) -> list[dict[str, str]]:
    """Filter district-heating utilities from GetVaerkerMedEforsyningerForTekniker."""
    if not isinstance(payload, list):
        return []
    entries: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for row in payload:
        entry = _normalize_vaerk_entry(row)
        if not entry or not entry["name"] or not entry["portal_url"]:
            continue
        low = entry["name"].lower()
        if "ugyldig licens" in low:
            continue
        if entry["route"].lower() in _EXCLUDED_DIRECTORY_SLUGS:
            continue
        parsed = urlparse(entry["portal_url"])
        slug = parsed.path.strip("/").lower()
        if (parsed.hostname or "").lower() in ("eforsyning.dk", "www.eforsyning.dk") and slug in _EXCLUDED_DIRECTORY_SLUGS:
            continue
        if any(kw in low for kw in ("vand", "rens", "spildevand")) and not any(
            kw in low for kw in ("varme", "fjernvarme", "kraftvarme")
        ):
            continue
        if entry["portal_url"] in seen_urls:
            continue
        seen_urls.add(entry["portal_url"])
        entries.append(
            {
                "name": entry["name"],
                "portal_url": entry["portal_url"],
                "supplier_id": entry["supplier_id"],
            }
        )
    entries.sort(key=lambda item: item["name"].casefold())
    return entries


def _find_vaerk_by_supplier_id(payload: Any, supplier_id: str) -> dict[str, str] | None:
    """Find the first matching supplier entry by UUID in vaerksliste payload."""
    if not isinstance(payload, list):
        return None
    target = str(supplier_id or "").strip().upper()
    if not target:
        return None
    for row in payload:
        entry = _normalize_vaerk_entry(row)
        if entry and entry["supplier_id"] == target:
            return entry
    return None


def _match_vaerker_by_url(payload: Any, url: str) -> list[dict[str, str]]:
    """Match vaerksliste entries by canonical portal URL or eforsyning.dk route slug."""
    if not isinstance(payload, list):
        return []
    target_key = _canonical_url_key(url)
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path_slug = parsed.path.strip("/").lower()
    target_slug = path_slug if host == "eforsyning.dk" and path_slug and "/" not in path_slug else ""

    matches: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in payload:
        entry = _normalize_vaerk_entry(row)
        if not entry or entry["supplier_id"] in seen:
            continue
        site_norm = normalize_eforsyning_url(str(row.get("siteUrl") or "")) if isinstance(row, dict) else None
        matched = False
        if site_norm and _canonical_url_key(site_norm) == target_key:
            matched = True
        elif entry["portal_url"] and _canonical_url_key(entry["portal_url"]) == target_key:
            matched = True
        elif target_slug and entry["route"].lower() == target_slug:
            matched = True
        if matched:
            seen.add(entry["supplier_id"])
            matches.append(entry)
    return matches


async def async_fetch_vaerker_list(
    session: aiohttp.ClientSession,
    base_url: str = EFORSYNING_BASE_URL,
    *,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Fetch the public Umbraco 18 utility list (with 6-hour per-session TTL cache)."""
    umbraco_base = _umbraco_base_url(base_url)
    now = time.monotonic()
    cached = _get_cached_vaerker(umbraco_base, session)
    if not force_refresh and cached is not None and (now - cached[0]) < _VAERKER_CACHE_TTL:
        return cached[1]

    headers = {
        "Accept": "application/json",
        "User-Agent": "HomeAssistant kmd_easy_energy (E|Forsyning backend)",
    }
    url = f"{umbraco_base}{_VAERKSLISTE_PATH}"
    try:
        async with session.get(url, headers=headers, timeout=_TIMEOUT) as resp:
            if resp.status >= 400:
                raise EforsyningError(f"E|Forsyning værksliste: HTTP {resp.status}")
            try:
                data = await resp.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError) as err:
                raise EforsyningError("E|Forsyning værksliste: ugyldigt svar") from err
    except (aiohttp.ClientError, TimeoutError) as err:
        if cached is not None:
            _LOGGER.debug("E|Forsyning værksliste fetch failed (%s); using stale cache", type(err).__name__)
            return cached[1]
        raise EforsyningError(f"E|Forsyning værksliste: {type(err).__name__}") from err
    except EforsyningError:
        if cached is not None:
            return cached[1]
        raise
    if not isinstance(data, list):
        raise EforsyningError("E|Forsyning værksliste: ugyldigt svar")
    _set_cached_vaerker(umbraco_base, session, now, data)
    return data


async def _async_lookup_legacy_vaerk_settings(
    session: aiohttp.ClientSession,
    fid: str,
    base_url: str = EFORSYNING_BASE_URL,
) -> dict[str, str]:
    """Legacy GetVaerkSettings fallback for older Umbraco portals."""
    headers = {
        "Accept": "application/json",
        "User-Agent": "HomeAssistant kmd_easy_energy (E|Forsyning backend)",
    }
    try:
        async with session.get(
            f"{base_url}{_SETTINGS_PATH}{fid}", headers=headers, timeout=_TIMEOUT
        ) as resp:
            if resp.status >= 400:
                raise EforsyningError(f"E|Forsyning GetVaerkSettings: HTTP {resp.status}")
            try:
                data = await resp.json(content_type=None)
            except (ValueError, aiohttp.ContentTypeError) as err:
                raise EforsyningError("E|Forsyning GetVaerkSettings: ugyldigt svar") from err
    except (aiohttp.ClientError, TimeoutError) as err:
        raise EforsyningError(f"E|Forsyning GetVaerkSettings: {type(err).__name__}") from err

    app_uri = validate_public_https_url(str((data or {}).get("AppServerUri") or "").strip())
    if not app_uri:
        raise EforsyningError("E|Forsyning: ukendt forsyningid (ingen AppServerUri)")
    firma = (data or {}).get("FirmaInfo")
    fi = firma if isinstance(firma, dict) else {}
    return {
        "supplier_id": fid.upper(),
        "app_server_url": app_uri if app_uri.endswith("/") else f"{app_uri}/",
        "portal_url": str((data or {}).get("EforsyningUri") or "").strip(),
        "name": str(fi.get("firmaNavn") or "").strip(),
        "city": str(fi.get("by") or "").strip(),
    }


async def async_lookup_vaerk_settings(
    session: aiohttp.ClientSession,
    supplier_id: str,
    base_url: str = EFORSYNING_BASE_URL,
) -> dict[str, str]:
    """Fetch public metadata for a supplier UUID (Umbraco 18 vaerksliste + legacy fallback)."""
    fid = str(supplier_id or "").strip()
    if not is_uuid(fid):
        raise EforsyningError("Ugyldigt forsyningid")
    try:
        vaerker = await async_fetch_vaerker_list(session, base_url=base_url)
    except EforsyningError as err:
        if "HTTP 404" in str(err):
            return await _async_lookup_legacy_vaerk_settings(session, fid, base_url=base_url)
        raise
    entry = _find_vaerk_by_supplier_id(vaerker, fid)
    if not entry:
        raise EforsyningError("E|Forsyning: ukendt forsyningid (ingen AppServerUri)")
    return {
        "supplier_id": entry["supplier_id"],
        "app_server_url": entry["app_server_url"],
        "portal_url": entry["portal_url"],
        "name": entry["name"],
        "city": entry["city"],
        "eforsyning_key": entry["eforsyning_key"],
    }


async def async_resolve_supplier_input(
    session: aiohttp.ClientSession,
    raw_input: str,
    base_url: str = EFORSYNING_BASE_URL,
) -> list[dict[str, str]]:
    """Resolve a UUID, slug, or portal URL into validated E|Forsyning supplier dicts."""
    text = str(raw_input or "").strip()
    if not text:
        raise EforsyningError("Tomt forsyningid/URL")
    if is_uuid(text):
        return [await async_lookup_vaerk_settings(session, text, base_url=base_url)]
    url = normalize_eforsyning_url(text)
    if not url:
        raise EforsyningError("Ugyldig E|Forsyning-URL eller forsyningid")

    try:
        vaerker = await async_fetch_vaerker_list(session, base_url=base_url)
    except EforsyningError:
        vaerker = []
    if vaerker:
        matched = _match_vaerker_by_url(vaerker, url)
        if matched:
            return [
                {
                    "supplier_id": m["supplier_id"],
                    "app_server_url": m["app_server_url"],
                    "portal_url": m["portal_url"] or url,
                    "name": m["name"],
                    "city": m["city"],
                    "eforsyning_key": m["eforsyning_key"],
                }
                for m in matched
            ]

    headers = {"User-Agent": "HomeAssistant kmd_easy_energy (E|Forsyning backend)"}
    try:
        status, page_html, final_url = await async_safe_get_text(
            session, url, headers=headers, timeout=_TIMEOUT
        )
        if status >= 400:
            raise EforsyningError(f"E|Forsyning portalopslag: HTTP {status}")
    except EforsyningError:
        raise
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise EforsyningError(f"E|Forsyning portalopslag: {type(err).__name__}") from err

    candidates = parse_umbraco_suppliers(page_html, page_url=final_url)
    if not candidates:
        raise EforsyningError("Fandt intet forsyningid på siden")
    if len(candidates) == 1:
        cand = candidates[0]
        settings = await async_lookup_vaerk_settings(
            session, cand["supplier_id"], base_url=base_url
        )
        return [
            {
                "supplier_id": settings["supplier_id"],
                "app_server_url": settings["app_server_url"],
                "portal_url": settings["portal_url"] or cand.get("portal_url") or url,
                "name": settings["name"] or cand.get("name") or "",
                "city": settings["city"],
            }
        ]
    return candidates


async def async_fetch_eforsyning_directory(
    session: aiohttp.ClientSession, base_url: str = EFORSYNING_BASE_URL
) -> list[dict[str, str]]:
    """Fetch and parse the public E|Forsyning utility directory."""
    try:
        vaerker = await async_fetch_vaerker_list(session, base_url=base_url)
    except EforsyningError as err:
        if "HTTP 404" not in str(err):
            raise
    else:
        directory = parse_eforsyning_vaerker_directory(vaerker)
        if directory:
            return directory
        raise EforsyningError("E|Forsyning værksliste var tom")

    headers = {"User-Agent": "HomeAssistant kmd_easy_energy (E|Forsyning backend)"}
    try:
        status, page_html, _ = await async_safe_get_text(
            session, base_url, headers=headers, timeout=_TIMEOUT
        )
        if status >= 400:
            raise EforsyningError(f"E|Forsyning værksliste: HTTP {status}")
    except EforsyningError:
        raise
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise EforsyningError(f"E|Forsyning værksliste: {type(err).__name__}") from err

    directory = parse_eforsyning_directory(page_html)
    if not directory:
        raise EforsyningError("E|Forsyning værksliste var tom")
    return directory


class EforsyningError(BackendError):
    """Transport / unexpected-response error from E|Forsyning."""


class EforsyningLoginError(EforsyningError, BackendAuthError):
    """E|Forsyning rejected the forbrugernummer / webpinkode (a real login failure)."""


def access_token_for(password: str, server_token: str) -> str:
    """md5(md5(webpinkode) + server token), both as lowercase hex."""
    hashed = hashlib.md5(password.encode("utf-8")).hexdigest()  # noqa: S324 - protocol
    return hashlib.md5((hashed + server_token).encode("utf-8")).hexdigest()  # noqa: S324


def parse_number(
    value: Any,
    filter_above: float | None = None,
    *,
    allow_negative: bool = True,
) -> float | None:
    """Parse a Danish or dot-decimal number ("1.234,56" -> 1234.56, "34.5" -> 34.5).

    Rejects booleans, NaN, +/-Inf, and values above ``filter_above``.
    """
    return parse_danish_number(
        value,
        allow_negative=allow_negative,
        max_value=filter_above,
    )


def _energy_factor(unit: str | None) -> float | None:
    factor = energy_to_kwh_factor(unit)
    if factor in (1.0, 1000.0, 1.0 / 0.0036):
        return factor
    return None


def _parse_dmy(value: Any) -> date | None:
    try:
        return datetime.strptime(str(value).strip(), "%d-%m-%Y").date()
    except (TypeError, ValueError):
        return None


def parse_readings(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalise a getforbrug (daily) response into one row per reading.

    Each ``ForbrugsLinjer.TForbrugsLinje`` line covers FraDato..TilDato. The
    consumption is attributed to the day before TilDato (for a normal daily
    line that is FraDato). Lines spanning several days are kept as one row
    with ``days`` > 1 so callers can decide how to spread them.
    """
    lines = ((result or {}).get("ForbrugsLinjer") or {}).get("TForbrugsLinje") or []
    if isinstance(lines, dict):
        lines = [lines]
    rows: list[dict[str, Any]] = []
    for line in lines:
        if not isinstance(line, dict):
            continue
        d_from = _parse_dmy(line.get("FraDatoStr"))
        d_to = _parse_dmy(line.get("TilDatoStr"))
        if d_from is None or d_to is None:
            continue
        span = max(1, (d_to - d_from).days)
        kwh: float | None = None
        m3: float | None = None
        kwh_end: float | None = None
        m3_end: float | None = None
        eng1_factor: float | None = None
        for reading in line.get("TForbrugsTaellevaerk") or []:
            if not isinstance(reading, dict):
                continue
            index = str(reading.get("IndexNavn") or "").upper()
            if index == "ENG1":
                factor = _energy_factor(reading.get("Enhed_Txt"))
                if factor is not None:
                    eng1_factor = factor
                used = parse_number(reading.get("Forbrug"), allow_negative=False)
                end = parse_number(reading.get("Slut"), allow_negative=False)
                if factor is not None and used is not None:
                    kwh = round(used * factor, 3)
                if factor is not None and end is not None:
                    kwh_end = round(end * factor, 3)
            elif index == "M3":
                m3 = parse_number(reading.get("Forbrug"), allow_negative=False)
                m3_end = parse_number(reading.get("Slut"), allow_negative=False)
        exp_eng_raw = parse_number(line.get("ForventetForbrugENG1"), allow_negative=False)
        expected_kwh = (
            round(exp_eng_raw * eng1_factor, 3)
            if eng1_factor is not None and exp_eng_raw is not None
            else None
        )
        exp_m3_raw = parse_number(line.get("ForventetForbrugM3"), allow_negative=False)
        expected_m3 = (
            round(exp_m3_raw, 4)
            if exp_m3_raw is not None
            else None
        )
        rows.append(
            {
                "date": (d_to - timedelta(days=1)).isoformat() if span == 1 else d_from.isoformat(),
                "date_from": d_from.isoformat(),
                "date_to": d_to.isoformat(),
                "days": span,
                "kwh": kwh,
                "m3": round(m3, 4) if m3 is not None else None,
                "kwh_meter": kwh_end,
                "m3_meter": m3_end,
                "expected_kwh": expected_kwh,
                "expected_m3": expected_m3,
                "temp_forward": parse_number(line.get("Tempfrem"), _TEMP_SANITY_MAX),
                "temp_return": parse_number(line.get("TempRetur"), _TEMP_SANITY_MAX),
                "temp_expected_return": parse_number(line.get("Forv_Retur"), _TEMP_SANITY_MAX),
                "cooling": parse_number(line.get("Afkoling"), _TEMP_SANITY_MAX),
            }
        )
    return rows


def parse_monthly_temperatures(result: dict[str, Any]) -> dict[str, Any]:
    """Extract server-computed monthly/annual temperatures from an afMaanedsvis response."""
    if not response_has_lines(result):
        return {}
    lines = ((result or {}).get("ForbrugsLinjer") or {}).get("TForbrugsLinje") or []
    if isinstance(lines, dict):
        lines = [lines]

    parsed_rows: list[tuple[int, int, dict[str, Any]]] = []
    ym_counts: dict[tuple[int, int], int] = {}
    for line in lines:
        if not isinstance(line, dict):
            continue
        d_from = _parse_dmy(line.get("FraDatoStr"))
        d_to = _parse_dmy(line.get("TilDatoStr"))
        if d_from is None or d_to is None:
            continue
        span = (d_to - d_from).days
        if not (1 <= span <= 35):
            continue
        if span >= 2:
            mid = d_from + timedelta(days=span // 2)
            ym = (mid.year, mid.month)
        elif d_from.day >= 28 and d_to.day == 1:
            ym = (d_to.year, d_to.month)
        else:
            ym = (d_from.year, d_from.month)
        ym_counts[ym] = ym_counts.get(ym, 0) + 1
        parsed_rows.append((ym[0], ym[1], line))

    if not parsed_rows or any(cnt > 1 for cnt in ym_counts.values()):
        return {}

    def _extract_temps(src: dict[str, Any]) -> dict[str, float]:
        out: dict[str, float] = {}
        for dst_key, src_key in (
            ("return", "TempRetur"),
            ("forward", "Tempfrem"),
            ("expected_return", "Forv_Retur"),
            ("cooling", "Afkoling"),
        ):
            val = parse_number(src.get(src_key), _TEMP_SANITY_MAX)
            if val is not None and val > 0:
                out[dst_key] = round(val, 2)
        return out

    monthly: dict[str, dict[str, dict[str, float]]] = {}
    for yr, mo, line in parsed_rows:
        temps = _extract_temps(line)
        if not temps:
            continue
        m_key = _MONTH_KEYS[mo - 1]
        y_bucket = monthly.setdefault(str(yr), {})
        for kind, val in temps.items():
            y_bucket.setdefault(kind, {})[m_key] = val

    annual: dict[str, dict[str, float]] = {}
    ialt = (result or {}).get("IaltLinje")
    if isinstance(ialt, dict):
        i_from = _parse_dmy(ialt.get("FraDatoStr"))
        i_to = _parse_dmy(ialt.get("TilDatoStr"))
        if (
            i_from is not None
            and i_to is not None
            and i_to.year >= i_from.year
            and i_from in (date(i_to.year, 1, 1), date(i_to.year - 1, 12, 31))
        ):
            a_temps = _extract_temps(ialt)
            if a_temps:
                annual[str(i_to.year)] = a_temps

    out: dict[str, Any] = {}
    if monthly:
        out["monthly"] = monthly
    if annual:
        out["annual"] = annual
    return out


def response_has_lines(result: Any) -> bool:
    """False for the documented "no data" shapes (error text or zero lines)."""
    if not isinstance(result, dict) or "response" in result:
        return False
    fl = result.get("ForbrugsLinjer") or {}
    if str(fl.get("AntLinjer", "")).strip() == "0":
        return False
    return bool(fl.get("TForbrugsLinje"))


_BILLING_PROGNOSIS_KW = ("prognose", "forventet forbrug", "restforbrug", "skønnet forbrug")
_BILLING_TOTAL_EX_VAT_KW = (
    "total før moms",
    "total ekskl",
    "total excl",
    "ialt før moms",
    "i alt ekskl",
)
_BILLING_TOTAL_INC_VAT_KW = (
    "total (incl.moms)",
    "total, inkl. moms",
    "total med moms",
    "total inkl. moms",
    "i alt inkl. moms",
    "samlet udgift inkl. moms",
    "samlet inkl. moms",
    "ialt inkl. moms",
    "ialt med moms",
    "i alt med moms",
)
_BILLING_CREDIT_KW = (
    "til udbetaling",
    "tilbagebetaling",
    "for meget opkrævet",
    "forventet tilbagebetaling",
    "beløb til udbetaling",
    "udbetales",
    "tilgodehavende",
)
_BILLING_DEBIT_KW = (
    "til indbetaling",
    "for lidt opkrævet",
    "efterbetaling",
    "beløb til opkrævning",
    "restbeløb",
    "opkræves",
    "skyldig",
)
_BILLING_RESULT_KW = (
    "årets forventede resultat",
    "forventet årsresultat",
    "forventet resultat",
)
_BILLING_ARREARS_KW = ("restance", "ikke betalt")


def parse_billing_summary(result: dict[str, Any] | None) -> dict[str, Any]:
    """Parse E|Forsyning api/getberegnregnskab (faktlini) into normalised numbers.

    Never stores raw text, meter numbers, or customer identifiers.
    """
    if not isinstance(result, dict) or "response" in result:
        return {}
    lines = result.get("faktlini")
    if not isinstance(lines, list) or not lines:
        return {}

    energy_ytd_kwh = 0.0
    energy_remaining_kwh = 0.0
    energy_ytd_ex_vat_dkk = 0.0
    energy_remaining_ex_vat_dkk = 0.0
    m3_ytd = 0.0
    m3_remaining = 0.0
    saw_energy_ytd = False
    saw_energy_rem = False
    saw_energy_ytd_dkk = False
    saw_energy_rem_dkk = False
    saw_m3_ytd = False
    saw_m3_rem = False

    motivation_ex_vat_dkk = 0.0
    saw_motivation = False
    fixed_ex_vat_dkk = 0.0
    saw_fixed = False
    vat_dkk = 0.0
    saw_vat = False

    paid_signed = 0.0
    saw_paid = False
    arrears_signed = 0.0
    saw_arrears = False
    upcoming_signed = 0.0
    saw_upcoming = False

    heat_subtotal_ex_vat_dkk: float | None = None
    total_ex_vat_dkk: float | None = None
    expected_total_dkk: float | None = None
    remaining_dkk: float | None = None
    neutral_result_val: float | None = None

    for record in lines:
        if not isinstance(record, dict):
            continue
        ltype = str(record.get("linieType") or "").strip()
        tekst_low = str(record.get("tekst") or "").strip().lower()
        ialt = parse_number(record.get("ialt"))

        if ltype == "3":
            if "afkøling" in tekst_low or "afkoling" in tekst_low:
                continue
            is_prog = any(kw in tekst_low for kw in _BILLING_PROGNOSIS_KW)
            enhed_raw = str(record.get("enhed") or "").strip()
            enhed_low = enhed_raw.lower()
            qty = parse_number(record.get("antalEnheder"))
            factor = _energy_factor(enhed_raw)
            if factor is not None:
                if qty is not None:
                    kwh_val = qty * factor
                    if is_prog:
                        energy_remaining_kwh += kwh_val
                        saw_energy_rem = True
                    else:
                        energy_ytd_kwh += kwh_val
                        saw_energy_ytd = True
                if ialt is not None:
                    if is_prog:
                        energy_remaining_ex_vat_dkk += ialt
                        saw_energy_rem_dkk = True
                    else:
                        energy_ytd_ex_vat_dkk += ialt
                        saw_energy_ytd_dkk = True
            elif enhed_low in ("m3", "m³"):
                if qty is not None:
                    if is_prog:
                        m3_remaining += qty
                        saw_m3_rem = True
                    else:
                        m3_ytd += qty
                        saw_m3_ytd = True
        elif ltype == "22":
            if ialt is not None:
                motivation_ex_vat_dkk += ialt
                saw_motivation = True
        elif ltype in ("1", "7"):
            if ialt is not None:
                fixed_ex_vat_dkk += ialt
                saw_fixed = True
        elif ltype == "10":
            if ialt is not None:
                vat_dkk += ialt
                saw_vat = True
        elif ltype == "18":
            if any(kw in tekst_low for kw in _BILLING_ARREARS_KW):
                if ialt is not None:
                    arrears_signed += ialt
                    saw_arrears = True
                continue
            if ialt is not None:
                paid_signed += ialt
                saw_paid = True
        elif ltype == "20":
            if ialt is not None:
                upcoming_signed += ialt
                saw_upcoming = True
        elif ltype == "12":
            if ialt is None:
                continue
            if "samlet varmeforbrug" in tekst_low:
                heat_subtotal_ex_vat_dkk = round(ialt, 2)
            elif any(kw in tekst_low for kw in _BILLING_TOTAL_EX_VAT_KW):
                total_ex_vat_dkk = round(ialt, 2)
            elif any(kw in tekst_low for kw in _BILLING_TOTAL_INC_VAT_KW):
                expected_total_dkk = round(ialt, 2)
            elif any(kw in tekst_low for kw in _BILLING_CREDIT_KW):
                remaining_dkk = round(-abs(ialt), 2)
            elif any(kw in tekst_low for kw in _BILLING_DEBIT_KW):
                remaining_dkk = round(abs(ialt), 2) if ialt >= 0 else round(ialt, 2)
            elif any(kw in tekst_low for kw in _BILLING_RESULT_KW):
                neutral_result_val = ialt

    aconto_upcoming_dkk: float | None = (
        round(-upcoming_signed, 2) if saw_upcoming else None
    )

    if expected_total_dkk is None and total_ex_vat_dkk is not None and saw_vat:
        expected_total_dkk = round(total_ex_vat_dkk + vat_dkk, 2)

    rem_from_neutral = False
    if neutral_result_val is not None:
        if remaining_dkk is not None and expected_total_dkk is None:
            expected_total_dkk = round(neutral_result_val, 2)
        elif (
            expected_total_dkk is not None
            or saw_paid
            or saw_arrears
            or saw_upcoming
            or neutral_result_val < 0
        ):
            if remaining_dkk is None:
                remaining_dkk = round(neutral_result_val, 2)
                rem_from_neutral = True
        elif expected_total_dkk is None:
            expected_total_dkk = round(neutral_result_val, 2)

    paid_eff = (paid_signed + arrears_signed) if (saw_arrears and saw_upcoming) else paid_signed
    if saw_arrears and expected_total_dkk is not None and remaining_dkk is not None:
        tot_without = round((-paid_signed) + (aconto_upcoming_dkk or 0.0), 2)
        tot_with = round((-(paid_signed + arrears_signed)) + (aconto_upcoming_dkk or 0.0), 2)
        comp_without = round(expected_total_dkk - tot_without, 2)
        comp_with = round(expected_total_dkk - tot_with, 2)
        diff_without = abs(remaining_dkk - comp_without)
        diff_with = abs(remaining_dkk - comp_with)
        if rem_from_neutral:
            diff_without = min(diff_without, abs((-remaining_dkk) - comp_without))
            diff_with = min(diff_with, abs((-remaining_dkk) - comp_with))
        if diff_with <= 5.0 < diff_without:
            paid_eff = paid_signed + arrears_signed
        elif diff_without <= 5.0 < diff_with:
            paid_eff = paid_signed

    aconto_paid_dkk: float | None = round(-paid_eff, 2) if (saw_paid or saw_arrears) else None
    aconto_total_dkk: float | None = (
        round((aconto_paid_dkk or 0.0) + (aconto_upcoming_dkk or 0.0), 2)
        if (aconto_paid_dkk is not None or aconto_upcoming_dkk is not None)
        else None
    )

    if remaining_dkk is None and expected_total_dkk is not None and aconto_total_dkk is not None:
        remaining_dkk = round(expected_total_dkk - aconto_total_dkk, 2)

    if expected_total_dkk is not None and aconto_total_dkk is not None and remaining_dkk is not None:
        computed_rem = round(expected_total_dkk - aconto_total_dkk, 2)
        if (
            rem_from_neutral
            and abs(remaining_dkk - computed_rem) > 5.0 >= abs((-remaining_dkk) - computed_rem)
        ):
            remaining_dkk = computed_rem
        else:
            contradictory_sign = (remaining_dkk < -50.0 and computed_rem > 50.0) or (
                remaining_dkk > 50.0 and computed_rem < -50.0 and rem_from_neutral
            )
            neutral_mismatch = rem_from_neutral and abs(remaining_dkk - computed_rem) > 5.0
            extreme_mismatch = abs(remaining_dkk - computed_rem) > max(
                500.0, 0.15 * abs(expected_total_dkk)
            )
            if contradictory_sign or neutral_mismatch or extreme_mismatch:
                _LOGGER.warning(
                    "E|Forsyning billing cross-check rejected contradictory balance "
                    "(remaining=%.2f vs expected_total=%.2f - aconto=%.2f)",
                    remaining_dkk,
                    expected_total_dkk,
                    aconto_total_dkk,
                )
                remaining_dkk = None

    if remaining_dkk is None and expected_total_dkk is None:
        return {}

    summary: dict[str, Any] = {}
    if remaining_dkk is not None:
        summary["remaining_dkk"] = remaining_dkk
    if expected_total_dkk is not None:
        summary["expected_total_dkk"] = expected_total_dkk
    if total_ex_vat_dkk is not None:
        summary["total_ex_vat_dkk"] = total_ex_vat_dkk
    if saw_vat:
        summary["vat_dkk"] = round(vat_dkk, 2)
    if heat_subtotal_ex_vat_dkk is not None:
        summary["heat_subtotal_ex_vat_dkk"] = heat_subtotal_ex_vat_dkk
    if saw_fixed:
        summary["fixed_ex_vat_dkk"] = round(fixed_ex_vat_dkk, 2)
    if saw_motivation:
        summary["motivation_ex_vat_dkk"] = round(motivation_ex_vat_dkk, 2)
    if aconto_paid_dkk is not None:
        summary["aconto_paid_dkk"] = aconto_paid_dkk
    if aconto_upcoming_dkk is not None:
        summary["aconto_upcoming_dkk"] = aconto_upcoming_dkk
    if aconto_total_dkk is not None:
        summary["aconto_total_dkk"] = aconto_total_dkk
    if saw_energy_ytd:
        summary["energy_ytd_kwh"] = round(energy_ytd_kwh, 2)
    if saw_energy_rem:
        summary["energy_remaining_kwh"] = round(energy_remaining_kwh, 2)
    if saw_energy_ytd or saw_energy_rem:
        summary["energy_forecast_kwh"] = round(energy_ytd_kwh + energy_remaining_kwh, 2)
    if saw_energy_ytd_dkk:
        summary["energy_ytd_ex_vat_dkk"] = round(energy_ytd_ex_vat_dkk, 2)
    if saw_energy_rem_dkk:
        summary["energy_remaining_ex_vat_dkk"] = round(energy_remaining_ex_vat_dkk, 2)
    if saw_m3_ytd:
        summary["m3_ytd"] = round(m3_ytd, 3)
    if saw_m3_rem:
        summary["m3_remaining"] = round(m3_remaining, 3)
    return summary


class _FofScriptHTMLParser(HTMLParser):
    """Strip Umbraco rich-text HTML wrappers while preserving line breaks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "br":
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in ("p", "div"):
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def text(self) -> str:
        return "".join(self._parts).strip()


def _clean_fof_script(raw: str) -> str:
    """Normalise an Umbraco 18 markup or plain-text FOF script."""
    text = str(raw or "")
    if "<" not in text and "&" not in text:
        return text.strip()
    parser = _FofScriptHTMLParser()
    parser.feed(text)
    parser.close()
    return parser.text()


def parse_side_data(payload: Any) -> dict[str, str]:
    """Flatten an Umbraco page JSON (legacy ``vaerksdata`` or Delivery API v2 ``items``)."""
    out: dict[str, str] = {}
    if not isinstance(payload, dict):
        return out
    items = payload.get("vaerksdata")
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("Alias"), str):
                value = item.get("Value")
                out[item["Alias"]] = "" if value is None else str(value)
        return out
    delivery_items = payload.get("items")
    if isinstance(delivery_items, list) and delivery_items:
        first = delivery_items[0]
        props = first.get("properties") if isinstance(first, dict) else None
        if isinstance(props, dict):
            for key, val in props.items():
                if isinstance(val, dict) and isinstance(val.get("markup"), str):
                    out[key] = val["markup"]
                elif val is None:
                    out[key] = ""
                elif isinstance(val, (str, int, float, bool)):
                    out[key] = str(val)
    return out


def _parse_decimal(value: Any) -> float | None:
    """Parse a FOF-formatted decimal ("0,092"; a plain "0.092" is also accepted)."""
    if isinstance(value, str) and "," not in value:
        try:
            return float(value.strip())
        except ValueError:
            return None
    return parse_number(value)


def parse_normtal(
    result: Any, year: int | None = None, moved_in: date | None = None
) -> dict[str, Any]:
    """Normalise an api/getnormtal answer into a per-m² benchmark.

    ``Normtal`` is the average consumption per m² for similar properties in
    the utility's area (last year, ``findNormtal;-1``); ``Realiseret`` is the
    household's own consumption per m² for the same year. ``Normtal`` 0 means
    the data basis is too small (the portal says so) -> ``insufficient_data``.
    ``Realiseret`` is dropped for a partial year (moved in after 1 January of
    the benchmark year) or when it is 0. Returns {} for unusable answers.
    """
    if not isinstance(result, dict) or "Normtal" not in result:
        return {}
    unit_raw = str(result.get("Enhed") or "").strip()
    unit_low = unit_raw.lower()
    factor = _energy_factor(unit_raw)
    if factor is not None:
        key, scale, digits = "kwh_per_m2", factor, 1
    elif unit_low in ("m3", "m³"):
        key, scale, digits = "m3_per_m2", 1.0, 4
    else:
        return {}
    normtal = _parse_decimal(result.get("Normtal"))
    if normtal is None or normtal < 0:
        return {}
    realiseret = _parse_decimal(result.get("Realiseret"))

    factors: list[dict[str, Any]] = []
    total: float | None = None
    for idx in range(1, 10):
        label = str(result.get(f"Forklar{idx}Tekst") or "").strip()
        val = _parse_decimal(result.get(f"Forklar{idx}Værdi"))
        enhed = str(result.get(f"Forklar{idx}Enhed") or "m2").strip().lower()
        if val is None or val <= 0 or enhed not in ("m2", "m²"):
            continue
        if label.lower() in ("i alt", "ialt"):
            total = val
        else:
            factors.append({"label": label[:60], "m2": round(val, 1)})
    # The script divides by the sum of the property factors ("I alt").
    area = total if total is not None else sum(f["m2"] for f in factors)

    out: dict[str, Any] = {
        "year": year,
        "unit": "kWh/m²" if key == "kwh_per_m2" else "m³/m²",
        "source_unit": unit_raw,
        f"normtal_{key}": round(normtal * scale, digits) if normtal > 0 else None,
        "insufficient_data": normtal == 0,
        "area_m2": round(area, 1) if area else None,
    }
    if factors:
        out["area_factors"] = factors
    partial = bool(moved_in and year and moved_in > date(year, 1, 1))
    if partial:
        out["realiseret_partial_year"] = True
    out[f"realiseret_{key}"] = (
        round(realiseret * scale, digits)
        if realiseret is not None and realiseret > 0 and not partial
        else None
    )
    return out


def _is_busy_response(body: str) -> bool:
    """Return True when an error body indicates transient server overload."""
    low = body.lower()
    return any(marker in low for marker in _BUSY_BODY_MARKERS)


async def _read_error_text(resp: Any) -> str:
    """Best-effort read of an HTTP error body without breaking minimal mocks."""
    text_fn = getattr(resp, "text", None)
    if not callable(text_fn):
        return ""
    try:
        return str(await text_fn() or "")
    except Exception:  # noqa: BLE001
        return ""


class EforsyningClient:
    """One-sync E|Forsyning client. Credentials live only in this object."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        supplier_id: str,
        installation_id: str | None = None,
        base_url: str = EFORSYNING_BASE_URL,
        retry_delays: tuple[float, ...] | None = None,
    ) -> None:
        self._session = session
        self._login_kind, self._login_id = normalize_eforsyning_login(username)
        self._username = self._login_id
        self._password = str(password)
        self._supplier_id = str(supplier_id).strip()
        self._configured_installation = str(installation_id).strip() if installation_id else None
        self._base_url = base_url
        self._retry_delays: tuple[float, ...] = (
            _TRANSIENT_RETRY_DELAYS if retry_delays is None else tuple(retry_delays)
        )
        self._api: str = ""
        self._access: str = ""
        self._session_id = self._rand_id()
        self.installation: dict[str, Any] | None = None
        self.installations: list[dict[str, Any]] = []
        self.moved_in: date | None = None
        self.year_marker: dict[str, Any] = {}
        self.vaerk_settings: dict[str, Any] = {}

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _rand_id() -> str:
        return "".join(secrets.choice(_ID_CHARS) for _ in range(8))

    def _headers(self) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "X-Session-ID": self._session_id,
            "X-Correlation-ID": self._rand_id(),
            "User-Agent": "HomeAssistant kmd_easy_energy (E|Forsyning backend)",
        }

    async def _request(
        self,
        method: str,
        url: str,
        body: dict[str, Any] | None = None,
        what: str = "",
        text_body: str | None = None,
    ) -> Any:
        max_attempts = len(self._retry_delays) + 1
        for attempt in range(max_attempts):
            kwargs: dict[str, Any] = {"headers": self._headers(), "timeout": _TIMEOUT}
            if text_body is not None:
                # Angular posts a string body as-is with Content-Type text/plain.
                kwargs["headers"]["Content-Type"] = "text/plain; charset=utf-8"
                kwargs["data"] = text_body.encode("utf-8")
            elif body is not None:
                # Same wire format as the reference client: JSON text, no Content-Type.
                kwargs["data"] = json.dumps(body).encode("utf-8")
                kwargs["skip_auto_headers"] = ("Content-Type",)
            try:
                async with self._session.request(method, url, **kwargs) as resp:
                    if resp.status in (401, 403):
                        raise EforsyningLoginError(
                            f"E|Forsyning afviste login (HTTP {resp.status})"
                        )
                    if resp.status in _TRANSIENT_HTTP_STATUSES:
                        err_text = await _read_error_text(resp)
                        is_busy = resp.status == 429 or _is_busy_response(err_text)
                        can_retry = attempt < len(self._retry_delays) and (
                            is_busy or resp.status in (502, 503, 504) or what != "getnormtal"
                        )
                        if can_retry:
                            _LOGGER.debug(
                                "E|Forsyning %s returned HTTP %s (attempt %d/%d)%s; retrying",
                                what or "API",
                                resp.status,
                                attempt + 1,
                                max_attempts,
                                " [busy]" if is_busy else "",
                            )
                            resp_hdrs = getattr(resp, "headers", None) or {}
                            ra_raw = (
                                resp_hdrs.get("Retry-After")
                                or resp_hdrs.get("retry-after")
                                if hasattr(resp_hdrs, "get")
                                else None
                            )
                            ra_delay = parse_retry_after(ra_raw, cap=15.0)
                            delay = self._retry_delays[attempt]
                            if ra_delay is not None and delay > 0:
                                await asyncio.sleep(ra_delay)
                            elif delay > 0:
                                await asyncio.sleep(delay + secrets.randbelow(500) / 1000.0)
                            continue
                        if is_busy:
                            raise EforsyningError(
                                f"E|Forsyning {what or 'API'}: serveren er midlertidigt "
                                f"overbelastet (HTTP {resp.status} – for mange samtidige forbindelser)"
                            )
                        raise EforsyningError(f"E|Forsyning {what or 'API'}: HTTP {resp.status}")
                    if resp.status >= 400:
                        raise EforsyningError(f"E|Forsyning {what or 'API'}: HTTP {resp.status}")
                    try:
                        return await resp.json(content_type=None)
                    except (ValueError, aiohttp.ContentTypeError) as err:
                        raise EforsyningError(
                            f"E|Forsyning {what or 'API'}: ugyldigt svar"
                        ) from err
            except _TRANSIENT_EXCEPTIONS as err:
                if attempt < len(self._retry_delays):
                    _LOGGER.debug(
                        "E|Forsyning %s transient %s (attempt %d/%d); retrying",
                        what or "API",
                        type(err).__name__,
                        attempt + 1,
                        max_attempts,
                    )
                    delay = self._retry_delays[attempt]
                    if delay > 0:
                        await asyncio.sleep(delay + secrets.randbelow(500) / 1000.0)
                    continue
                raise EforsyningError(
                    f"E|Forsyning {what or 'API'}: {type(err).__name__}"
                ) from err
            except aiohttp.ClientError as err:
                raise EforsyningError(
                    f"E|Forsyning {what or 'API'}: {type(err).__name__}"
                ) from err
        raise EforsyningError(f"E|Forsyning {what or 'API'}: HTTP 500")

    def _api_url(self, path: str) -> str:
        # The access token is part of the URL: never log the full URL.
        return f"{self._api}{path}{self._access}"

    def _ejendom_nr(self) -> str:
        if self._login_kind == "consumer":
            return self._login_id
        inst = self.installation or {}
        for key in ("EjendomNr", "Ejendomnr", "ForbrugerNr"):
            val = inst.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
        raise EforsyningError("E|Forsyning returnerede intet ejendomsnummer for installationen")

    def _consumer_query(self, aktiv_nr: int | None = None) -> str:
        inst = self.installation or {}
        ej = quote(self._ejendom_nr(), safe="")
        anr = inst.get("AktivNr", 1) if aktiv_nr is None else aktiv_nr
        return (
            f"&unr={ej}&anr={anr}"
            f"&inr={inst.get('InstallationNr', 1)}"
        )

    # -- login -----------------------------------------------------------
    async def async_get_app_server(self, *, force_refresh: bool = False) -> str:
        """Public lookup of the supplier API server (6h TTL cache + stale fallback)."""
        umbraco_base = _umbraco_base_url(self._base_url)
        now = time.monotonic()

        cached = _get_cached_vaerker(umbraco_base, self._session)
        vaerker: Any = None
        if not force_refresh and cached is not None and (now - cached[0]) < _VAERKER_CACHE_TTL:
            vaerker = cached[1]
            entry = _find_vaerk_by_supplier_id(vaerker, self._supplier_id)
            if entry:
                self.vaerk_settings = {
                    "AppServerUri": entry["app_server_url"],
                    "EforsyningUri": entry["portal_url"],
                    "ForsyningsNavn": entry["name"],
                    "EforsyningKey": entry["eforsyning_key"],
                    "Route": entry["route"],
                    "ForsyningId": entry["supplier_id"],
                }
                self._api = entry["app_server_url"]
                _set_cached_app_server(self._supplier_id, self._session, self._api, self.vaerk_settings)
                return self._api

        try:
            vaerker = await self._request(
                "GET",
                f"{umbraco_base}{_VAERKSLISTE_PATH}",
                what="GetVaerkerMedEforsyningerForTekniker",
            )
            if isinstance(vaerker, list):
                _set_cached_vaerker(umbraco_base, self._session, now, vaerker)
        except EforsyningError as err:
            if "HTTP 404" in str(err):
                data = await self._request(
                    "GET",
                    f"{self._base_url}{_SETTINGS_PATH}{self._supplier_id}",
                    what="GetVaerkSettings",
                )
                self.vaerk_settings = dict(data or {})
                uri = validate_public_https_url(str((data or {}).get("AppServerUri") or "").strip())
                if not uri:
                    raise EforsyningError("E|Forsyning: ukendt forsyningid (ingen AppServerUri)")
                self._api = uri if uri.endswith("/") else uri + "/"
                _set_cached_app_server(self._supplier_id, self._session, self._api, self.vaerk_settings)
                return self._api
            stale_app = _get_cached_app_server(self._supplier_id, self._session)
            if stale_app is not None:
                _LOGGER.debug(
                    "E|Forsyning vaerksliste failed (%s); falling back to cached AppServerUri",
                    err,
                )
                self._api, self.vaerk_settings = stale_app[0], dict(stale_app[1])
                return self._api
            if cached is not None:
                vaerker = cached[1]
            else:
                raise

        entry = _find_vaerk_by_supplier_id(vaerker, self._supplier_id)
        if not entry:
            raise EforsyningError("E|Forsyning: ukendt forsyningid (ingen AppServerUri)")
        self.vaerk_settings = {
            "AppServerUri": entry["app_server_url"],
            "EforsyningUri": entry["portal_url"],
            "ForsyningsNavn": entry["name"],
            "EforsyningKey": entry["eforsyning_key"],
            "Route": entry["route"],
            "ForsyningId": entry["supplier_id"],
        }
        self._api = entry["app_server_url"]
        _set_cached_app_server(self._supplier_id, self._session, self._api, self.vaerk_settings)
        return self._api

    async def async_login(self) -> None:
        if not self._login_id or not self._password:
            raise EforsyningLoginError("Forbrugernummer/e-mail og kode skal udfyldes")
        if not self._api:
            await self.async_get_app_server()
        encoded_user = quote(self._login_id, safe="@._+-")
        tok = await self._request(
            "GET",
            f"{self._api}system/getsecuritytoken/project/app/{self._login_kind}/{encoded_user}",
            what="getsecuritytoken",
        )
        server_token = str((tok or {}).get("Token") or "")
        if not server_token:
            raise EforsyningLoginError("E|Forsyning afviste forbrugernummer/e-mail")
        self._access = access_token_for(self._password, server_token)
        res = await self._request(
            "GET",
            f"{self._api}system/login/project/app/{self._login_kind}/{encoded_user}/installation/1/id/{self._access}",
            what="login",
        )
        if (res or {}).get("Result") != 1:
            self._access = ""
            raise EforsyningLoginError("E|Forsyning afviste forbrugernummer/e-mail eller kode")

    def discard_credentials(self) -> None:
        self._access = ""
        self._password = ""

    # -- data ------------------------------------------------------------
    async def async_get_installations(self) -> list[dict[str, Any]]:
        info = await self._request("GET", self._api_url("api/getebrugerinfo?id="), what="ebrugerinfo")
        self.moved_in = _parse_dmy((info or {}).get("indflyttet"))
        body = {
            "Soegetekst": "",
            "Skip": "0",
            "Take": "10000",
            "EBrugerId": (info or {}).get("id"),
            "Huskeliste": "null",
            "MedtagTilknyttede": "true",
        }
        res = await self._request(
            "POST", self._api_url("api/FindInstallationer?id="), body, what="FindInstallationer"
        )
        installs = [i for i in ((res or {}).get("Installationer") or []) if isinstance(i, dict)]
        if not installs:
            raise EforsyningError("E|Forsyning returnerede ingen installationer")
        self.installations = installs
        chosen = installs[0]
        if self._configured_installation:
            chosen = next(
                (
                    i
                    for i in installs
                    if installation_option_id(i, include_ejendom=True)
                    == self._configured_installation
                    or (
                        i.get("InstallationNr") is not None
                        and str(i.get("InstallationNr")) == self._configured_installation
                    )
                ),
                chosen,
            )
        self.installation = chosen
        return installs

    async def async_get_year_marker(self) -> dict[str, Any]:
        res = await self._request(
            "POST", self._api_url("api/getaktuelaarsmaerke?id="), {}, what="aarsmaerke"
        )
        self.year_marker = dict(res or {})
        return self.year_marker

    async def _async_get_forbrug(self, year: int, flt: str) -> dict[str, Any]:
        inst = self.installation or {}
        body = {
            "Ejendomnr": self._ejendom_nr(),
            "AktivNr": str(inst.get("AktivNr", 1)),
            "I_Nr": str(inst.get("InstallationNr", 1)),
            "AarsMaerke": year,
            "ForbrugsAfgraensning_FraDato": "0",
            "ForbrugsAfgraensning_TilDato": "0",
            "ForbrugsAfgraensning_FraAflaesning": "0",
            "ForbrugsAfgraensning_TilAflaesning": "2",
            "ForbrugsAfgraensning_MedtagMellemliggendeMellemaflas": "true",
            "Optioner": "foBestemtBeboer, foSkabDetaljer, foMedtagWebAflaes",
            "AHoejDetail": "false",
            "Aflaesningsfilter": flt,
            "AflaesningsFilterDag": "ULTIMO",
            "AflaesningsUdjaevning": "true",
            "SletFiltreredeAflaesninger": "true",
            "MedForventetForbrug": "true",
            "OmregnForbrugTilAktuelleEnhed": "true",
        }
        url = f"{self._api}api/getforbrug?id={self._access}{self._consumer_query()}"
        return await self._request("POST", url, body, what="getforbrug")

    async def async_get_daily(self, year: int) -> dict[str, Any]:
        """Daily readings (non-averaged temps) for one supplier billing year."""
        return await self._async_get_forbrug(year, "afDagsvis")

    async def async_get_monthly(self, year: int) -> dict[str, Any]:
        """Monthly readings (server-computed ENG2/TV2 temps) for one billing year."""
        return await self._async_get_forbrug(year, "afMaanedsvis")

    async def async_get_billing_summary(self) -> dict[str, Any]:
        """Calculated annual heating bill vs. aconto (Beregnet varmeregnskab)."""
        inst = self.installation or {}
        try:
            aktiv_nr = int(inst.get("AktivNr", 1))
        except (TypeError, ValueError):
            aktiv_nr = 1
        url = f"{self._api}api/getberegnregnskab?id={self._access}{self._consumer_query()}"
        res = await self._request(
            "POST",
            url,
            {"aktivnr": aktiv_nr, "beregnetVarmeRegnskab": "faktisk"},
            what="getberegnregnskab",
        )
        if (
            aktiv_nr != 0
            and isinstance(res, dict)
            and not (isinstance(res.get("faktlini"), list) and res.get("faktlini"))
        ):
            fallback_url = (
                f"{self._api}api/getberegnregnskab?id={self._access}"
                f"{self._consumer_query(aktiv_nr=0)}"
            )
            res = await self._request(
                "POST",
                fallback_url,
                {"aktivnr": 0, "beregnetVarmeRegnskab": "faktisk"},
                what="getberegnregnskab",
            )
        return res if isinstance(res, dict) else {}

    async def async_get_benchmark_script(self) -> str | None:
        """Public Umbraco settings of the "Sammenlign forbrug" page -> FOF script.

        None when the utility has no such page/script (not an error).
        """
        ef_key = str(self.vaerk_settings.get("EforsyningKey") or "").strip()
        if ef_key and is_uuid(ef_key):
            url = (
                f"{_umbraco_base_url(self._base_url)}{_DELIVERY_CONTENT_PATH}"
                f"?fetch=children%3A{quote(ef_key, safe='')}"
                f"&filter=contentType%3A{_BENCHMARK_CONTENT_TYPE}&take=2"
            )
            data = await self._request("GET", url, what=_BENCHMARK_PAGE)
            script = _clean_fof_script(parse_side_data(data).get("fofScript", ""))
            if not script or len(script) > _BENCHMARK_SCRIPT_MAX:
                return None
            return script

        site = normalize_eforsyning_url(str(self.vaerk_settings.get("EforsyningUri") or ""))
        if not site:
            return None
        data = await self._request(
            "GET", f"{site.rstrip('/')}/{_BENCHMARK_PAGE}", what=_BENCHMARK_PAGE
        )
        script = _clean_fof_script(parse_side_data(data).get("fofScript", ""))
        if not script or len(script) > _BENCHMARK_SCRIPT_MAX:
            return None
        return script

    async def async_get_benchmark(self, year: int | None = None) -> dict[str, Any]:
        """Normtal benchmark ({} = utility offers none).

        Transport errors and unusable answers raise EforsyningError so the
        caller can keep the previously cached benchmark.
        """
        script = await self.async_get_benchmark_script()
        if script is None:
            return {}
        url = f"{self._api}api/getnormtal?id={self._access}{self._consumer_query()}"
        res = await self._request("POST", url, what="getnormtal", text_body=script)
        parsed = parse_normtal(res, year=year, moved_in=self.moved_in)
        if not parsed:
            raise EforsyningError("E|Forsyning getnormtal: ukendt svar")
        return parsed

    async def async_fetch(self, today: date, years_back: int = 1) -> dict[str, Any]:
        """Login and fetch daily readings for the current (+ previous) billing year."""
        await self.async_login()
        await self.async_get_installations()
        self._ejendom_nr()
        marker = await self.async_get_year_marker()
        try:
            latest = int(marker.get("aarsmaerke"))
        except (TypeError, ValueError):
            latest = today.year
        years: list[int] = [latest - n for n in range(years_back, -1, -1)]
        # January: the year marker may not have moved yet; try the new year too.
        if today.year > latest and today.year not in years:
            years.append(today.year)
        if self.moved_in:
            years = [y for y in years if y >= self.moved_in.year - 1] or [latest]
        readings: list[dict[str, Any]] = []
        fetched: list[int] = []
        monthly_temps: dict[str, dict[str, Any]] = {"monthly": {}, "annual": {}}
        last_daily_err: EforsyningError | None = None
        for year in years:
            try:
                raw = await self.async_get_daily(year)
            except EforsyningLoginError:
                raise
            except EforsyningError as err:
                _LOGGER.debug("E|Forsyning year %s not available: %s", year, err)
                last_daily_err = err
                continue
            if not response_has_lines(raw):
                continue
            readings.extend(parse_readings(raw))
            fetched.append(year)
            try:
                raw_monthly = await self.async_get_monthly(year)
            except EforsyningLoginError:
                raise
            except EforsyningError as err:
                _LOGGER.debug("E|Forsyning monthly %s not available: %s", year, err)
                raw_monthly = None
            if raw_monthly is not None:
                mt = parse_monthly_temperatures(raw_monthly)
                for yr_s, kinds in (mt.get("monthly") or {}).items():
                    dst_yr = monthly_temps["monthly"].setdefault(yr_s, {})
                    for kind, m_map in kinds.items():
                        dst_yr.setdefault(kind, {}).update(m_map)
                for yr_s, a_map in (mt.get("annual") or {}).items():
                    monthly_temps["annual"].setdefault(yr_s, {}).update(a_map)
        if not fetched and last_daily_err is not None:
            raise last_daily_err
        billing_summary: dict[str, Any] = {}
        try:
            raw_billing = await self.async_get_billing_summary()
        except EforsyningLoginError:
            raise
        except EforsyningError as err:
            _LOGGER.debug("E|Forsyning billing summary not available: %s", err)
            raw_billing = None
        if raw_billing is not None:
            billing_summary = parse_billing_summary(raw_billing)
        # Optional benchmark: never allowed to break the sync. Key absent = not
        # checked (keep the cached value); {} = checked, utility offers none.
        benchmark: dict[str, Any] | None
        try:
            benchmark = await self.async_get_benchmark(year=latest - 1)
        except EforsyningError as err:
            _LOGGER.debug("E|Forsyning benchmark (normtal) not available: %s", err)
            benchmark = None
        except Exception as err:  # noqa: BLE001 - fail-soft; type only (URLs hold the token)
            _LOGGER.debug("E|Forsyning benchmark (normtal) failed: %s", type(err).__name__)
            benchmark = None
        inst = self.installation or {}
        out: dict[str, Any] = {
            "readings": readings,
            "years": fetched,
            "year_marker": {
                k: marker.get(k) for k in ("aarsmaerke", "aarsmaerke_start", "aarsmaerke_slut")
            },
            # Only non-identifying installation facts (no address, meter or customer no.).
            "installation": {
                "meter_type": inst.get("Målertype") or inst.get("Maalertype"),
                "installation_count": len(self.installations),
            },
        }
        compact_mt = {k: v for k, v in monthly_temps.items() if v}
        if compact_mt:
            out["monthly_temps"] = compact_mt
        if raw_billing is not None:
            out["billing_checked"] = True
        if billing_summary:
            out["billing_summary"] = billing_summary
        if benchmark is not None:
            out["benchmark"] = benchmark
        return out
