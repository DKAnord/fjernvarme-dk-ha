"""Async client for KMD EnergyKey / Webtools 3 portals (e.g. Frederiksberg Forsyning)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import ssl
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import aiohttp

from ..util import validate_public_https_url
from .base import BackendAuthError, BackendError
from .http_resilience import (
    DEFAULT_TIMEOUT,
    RetryPolicy,
    compute_backoff,
    parse_retry_after,
)
from .parsing import GJ_TO_KWH

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)

CPH_TZ = ZoneInfo("Europe/Copenhagen")
_TIMEOUT = DEFAULT_TIMEOUT
_DEFAULT_WEBTOOLS_RETRY = RetryPolicy(max_attempts=3, base_delay=0.25, max_delay=4.0, jitter=0.1)
_TRANSIENT_EXC = (
    aiohttp.ServerDisconnectedError,
    aiohttp.ClientConnectionError,
    aiohttp.ClientPayloadError,
    TimeoutError,
)
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_LOGIN_ERROR_CODES = frozenset({901, 902, 903, 904})

# Official GoDaddy TLS Root CA - R1 cross-signed by Go Daddy Root Certificate Authority - G2.
# Public source: https://certs.godaddy.com/repository/gd_tls_root-r1-cross-g2.crt.pem
# SHA-256: 7B:CB:0F:2F:2D:10:31:A6:AF:8D:61:BA:A8:35:D2:83:5A:3B:8B:CC:26:D9:4A:3B:04:8B:16:55:FB:81:29:8C
# Webtools 3 portals like webtools.frb-forsyning.dk serve a chain terminating at
# GoDaddy TLS Root CA - R1 (issued Aug 2025) without bundling this cross-sign.
_GODADDY_R1_CROSS_G2_PEM = """-----BEGIN CERTIFICATE-----
MIIFhjCCBG6gAwIBAgIRAJDebH+ztQs8BhdyT8E0Aq0wDQYJKoZIhvcNAQELBQAw
gYMxCzAJBgNVBAYTAlVTMRAwDgYDVQQIEwdBcml6b25hMRMwEQYDVQQHEwpTY290
dHNkYWxlMRowGAYDVQQKExFHb0RhZGR5LmNvbSwgSW5jLjExMC8GA1UEAxMoR28g
RGFkZHkgUm9vdCBDZXJ0aWZpY2F0ZSBBdXRob3JpdHkgLSBHMjAeFw0yNTA5MjQx
MjAwMDBaFw0zNzEyMzEyMzU5NTlaMEYxCzAJBgNVBAYTAlVTMRQwEgYDVQQKEwtH
b0RhZGR5LmNvbTEhMB8GA1UEAxMYR29EYWRkeSBUTFMgUm9vdCBDQSAtIFIxMIIC
IjANBgkqhkiG9w0BAQEFAAOCAg8AMIICCgKCAgEAwutyndeeSeRO9j0jUjOxADwr
++nlMlGJiwJlYyK1fEYf7IPX50+4LmdXO7oEuVdZnx/sTtyzuUYFR7KB5vYKysRL
HW4W0HxHclHhQ4Aw0T8quVgXAcHJ0XUmFy20wQSSiMGq30h/4qzwajYF7isgCPj3
nIXMCsA9zwDHaTIaCp/1KXRLVJRvGS681Giaxve42D6txJaDjNRWLFCKMhmbYAgH
E1b2DNqCGzp2eiDquCrAFgqTtY2Fk58BOSr8YdT2CWeaKIwx4U8raSqj1g1aTXs3
MRiasGnoQsnAzCG66lcuJ+ag4AvZrG+Q7VyLrpYoHE8Hk4+DLlZ92FinuXYDPx30
wMpYJjA9OlGPB/jUCAYqGvAyMQn4f+0b7C7u9YfQGT4F+XaAG03IaO85sYkcyAm6
w8BINtZOEFrDg+sDqwpM09pAJi1UJiLqH8lcHf0/aKVOLF4L2GIQWY+TCmWCN/+3
/sK8XpegJEgWRTa9Rg3lZD26kthFMxkhWsc7Ec5zF6+9sPaNK4jPZnJ1ZZ3BLOhB
vyDn9uaF+tfAs+UIBmGHH4TmWMz84uWRrJKiLfmYYTgxU5+V33gnubXVR5jvq3jd
EgZbQcXt/CbnnoLe2F3vRFncpbBKI4ElAbMMzONj5HneQmdSWM9KVKoN6ZQTV+wb
t684+CtlJdzys/ZZMDECAwEAAaOCAS8wggErMA4GA1UdDwEB/wQEAwIBhjATBgNV
HSUEDDAKBggrBgEFBQcDATAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQWBBTsUhGV
cHMZyN7KSEOXSxw1JCJDUDAfBgNVHSMEGDAWgBQ6moUHEGcotu/2vQVBbiDBlNoP
3jBUBggrBgEFBQcBAQRIMEYwRAYIKwYBBQUHMAKGOGh0dHA6Ly9jZXJ0aWZpY2F0
ZXMuZ29kYWRkeS5jb20vcmVwb3NpdG9yeS9nZHJvb3QtZzIuY3J0MCYGA1UdIAQf
MB0wCAYGZ4EMAQIBMAgGBmeBDAECAjAHBgVngQwBATA1BgNVHR8ELjAsMCqgKKAm
hiRodHRwOi8vY3JsLmdvZGFkZHkuY29tL2dkcm9vdC1nMi5jcmwwDQYJKoZIhvcN
AQELBQADggEBAEhbCwX1uaC5L9mJ+D6X4P/VH6Q2+zfX+dXnEBNNoE/xqboBmdFg
4SPi0+cRl1DBGELmn7L3wXdzuTh+e4bHIgvbzoZL8UJjQbTfE5w/EUU9tn0vsPxh
MgN2uWpme0gEGNTwUoX9D36vh1cDardevHaSbNYXRPR40Hrv5dHgoP0FVeaCZ09u
q2mtRVg6PSIQE5ycT2gPrbFxfo+lF/zxCy6BXkf46toy8AVz30rAYkVBNSqGANO0
rAeYLisohAJC59e+sjjxyFL9i8iYuD1PjUUYTNtQPPeOQKAhAmEphJ0iWPt98lrI
NaewsVVCcxYIgvifrn/Ptta4PPW7Z35c+Yc=
-----END CERTIFICATE-----
"""

_SSL_CTX: ssl.SSLContext | None = None


class WebtoolsError(BackendError):
    """Any error communicating with a Webtools 3 portal."""


class WebtoolsLoginError(WebtoolsError, BackendAuthError):
    """Invalid Webtools username or password."""


def build_webtools_ssl_context() -> ssl.SSLContext:
    """Return a strict TLS context including the GoDaddy R1-cross-G2 intermediate."""
    global _SSL_CTX
    if _SSL_CTX is not None:
        return _SSL_CTX
    cafile = certifi.where() if certifi is not None else None
    ctx = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()
    ctx.load_verify_locations(cadata=_GODADDY_R1_CROSS_G2_PEM)
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    _SSL_CTX = ctx
    return ctx


async def async_get_webtools_ssl_context(hass: Any) -> ssl.SSLContext:
    """Build or return the cached Webtools SSLContext without blocking the event loop."""
    if _SSL_CTX is not None:
        return _SSL_CTX
    if hass is not None and hasattr(hass, "async_add_executor_job"):
        return await hass.async_add_executor_job(build_webtools_ssl_context)
    return build_webtools_ssl_context()


def normalize_webtools_url(portal_url: str | None) -> str:
    """Normalize a Webtools 3 portal URL to its public HTTPS origin (rejects HTTP/IP/LAN)."""
    raw = str(portal_url or "").strip()
    if not raw:
        raise WebtoolsError("Webtools portal-URL mangler")
    if "://" not in raw:
        raw = f"https://{raw.lstrip('/')}"
    validated = validate_public_https_url(raw)
    if not validated:
        raise WebtoolsError("Ugyldig Webtools portal-URL (kun offentlig HTTPS understøttes)")
    parsed = urlparse(validated)
    return f"https://{parsed.netloc}"


_PRESCALE_ENERGY_MAP: dict[str, float] = {
    "mega@energy_watt": 1000.0,
    "kilo@energy_watt": 1.0,
    "none@energy_watt": 0.001,
    "giga@energy_watt": 1_000_000.0,
    "giga@energy_joule": GJ_TO_KWH,
    "mega@energy_joule": 1.0 / 3.6,
    "kilo@energy_joule": 1.0 / 3600.0,
}


def prescale_energy_factor(
    prescale_unit_id: str | None,
    prescale: str | None = None,
    unit: str | None = None,
) -> float | None:
    """Conversion factor from a Webtools prescaleUnit to kWh."""
    uid = str(prescale_unit_id or "").strip().lower()
    if not uid and prescale and unit:
        uid = f"{str(prescale).strip().lower()}@{str(unit).strip().lower()}"
    return _PRESCALE_ENERGY_MAP.get(uid) if uid else None


def local_midnight_ms(d: date) -> int:
    """Epoch milliseconds for local midnight in Europe/Copenhagen."""
    dt = datetime(d.year, d.month, d.day, tzinfo=CPH_TZ)
    return int(round(dt.timestamp() * 1000))


def ms_to_local_dt(ms: int | float) -> datetime:
    """Convert epoch milliseconds to an aware Europe/Copenhagen datetime."""
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=CPH_TZ)


def _is_num(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
    )


def _first_num(*vals: Any) -> float | None:
    for val in vals:
        if _is_num(val):
            return float(val)
    return None


def _zoom_ids(view: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for z in view.get("zoomLevels") or []:
        if isinstance(z, dict):
            zid = str(z.get("id") or "").strip()
            if zid:
                out.append(zid)
        elif isinstance(z, str) and z.strip():
            out.append(z.strip())
    return out


def _view_tokens(view: dict[str, Any]) -> set[str]:
    tokens: set[str] = set()
    for s in view.get("series") or []:
        if not isinstance(s, dict):
            continue
        for field in ("key", "seriesId", "id", "seriesType", "name"):
            val = s.get(field)
            if isinstance(val, str):
                for part in val.replace("-", "$").split("$"):
                    cleaned = part.strip().lower()
                    if cleaned:
                        tokens.add(cleaned)
    vname = str(view.get("name") or "").strip().lower()
    if vname:
        tokens.add(vname)
    return tokens


def select_views(
    views: list[dict[str, Any]],
    item_detail: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Select energy, cooling, return_temp and visible volume views dynamically."""
    selected: dict[str, dict[str, Any]] = {}
    fallback_energy_unit: dict[str, str] | None = None
    for s in (item_detail or {}).get("series") or []:
        if not isinstance(s, dict):
            continue
        if str(s.get("seriesType") or "").lower() == "usageconsumption":
            for pu in s.get("prescaleUnits") or []:
                if isinstance(pu, dict) and pu.get("id"):
                    fallback_energy_unit = {
                        "id": str(pu["id"]),
                        "prescale": str(pu.get("prescale") or ""),
                        "unit": str(pu.get("unit") or ""),
                    }
                    break
            if fallback_energy_unit:
                break

    def _entry(view: dict[str, Any], default_unit: dict[str, str] | None = None) -> dict[str, Any]:
        unit_obj = view.get("unit") if isinstance(view.get("unit"), dict) else {}
        if not unit_obj and default_unit:
            unit_obj = default_unit
        unit_id = str(unit_obj.get("id") or "")
        prescale = str(unit_obj.get("prescale") or "")
        unit_name = str(unit_obj.get("unit") or "").lower()
        return {
            "view_id": str(view.get("id") or ""),
            "prescale_unit_id": unit_id,
            "prescale": prescale,
            "unit": unit_name,
            "factor": prescale_energy_factor(unit_id, prescale, unit_name),
            "zoom_levels": _zoom_ids(view),
            "visible": bool(view.get("visible", True)),
        }

    # Prefer visible energy views containing usageConsumption.
    energy_candidates: list[tuple[int, dict[str, Any]]] = []
    for view in views:
        if not isinstance(view, dict) or view.get("id") is None:
            continue
        unit_obj = view.get("unit") if isinstance(view.get("unit"), dict) else {}
        unit_name = str(unit_obj.get("unit") or "").lower()
        prescale_id = str(unit_obj.get("id") or "").lower()
        tokens = _view_tokens(view)
        zooms = _zoom_ids(view)
        is_energy = unit_name in ("energy_watt", "energy_joule") or "energy_watt" in prescale_id or "energy_joule" in prescale_id
        if is_energy:
            score = 0
            if view.get("visible", True):
                score += 4
            if "usageconsumption" in tokens:
                score += 2
            if "month_by_days" in zooms:
                score += 1
            energy_candidates.append((score, view))
        elif unit_name in ("celcius", "celsius") or "celcius" in prescale_id or "celsius" in prescale_id:
            if not view.get("visible", True):
                continue
            vname = str(view.get("name") or "").lower()
            is_cool = "cooling" in tokens or "afkøl" in vname or "afkol" in vname or "cool" in vname
            is_ret = any(k in tokens or k in vname for k in ("return", "retur"))
            if is_cool and "cooling" not in selected:
                selected["cooling"] = _entry(view)
            elif is_ret and not is_cool and "return_temp" not in selected:
                selected["return_temp"] = _entry(view)
            elif "cooling" not in selected and "return_temp" not in selected:
                # Ambiguous temperature view: resolved later against penaltyType.
                selected["temp_unknown"] = _entry(view)
        elif (unit_name == "cubic_meter" or "cubic_meter" in prescale_id) and view.get("visible", True):
            if "volume" not in selected:
                selected["volume"] = _entry(view)

    if energy_candidates:
        energy_candidates.sort(key=lambda pair: pair[0], reverse=True)
        selected["energy"] = _entry(energy_candidates[0][1], fallback_energy_unit)
    elif views and fallback_energy_unit:
        # Fallback if a single visible view omitted its nested unit object.
        first_visible = next((v for v in views if isinstance(v, dict) and v.get("visible", True) and v.get("id") is not None), None)
        if first_visible is not None:
            selected["energy"] = _entry(first_visible, fallback_energy_unit)

    return selected


def _pick_series_entry(
    series_list: list[Any],
    *,
    preferred_token: str | None = None,
    exclude_tokens: tuple[str, ...] = (),
) -> dict[str, Any] | None:
    dicts = [s for s in (series_list or []) if isinstance(s, dict)]
    if not dicts:
        return None
    if preferred_token:
        pref = preferred_token.lower()
        for s in dicts:
            key_str = " ".join(str(s.get(f) or "") for f in ("key", "name")).lower()
            sd = s.get("serieData") if isinstance(s.get("serieData"), dict) else {}
            sid_str = str(sd.get("seriesId") or "").lower()
            combined = f"{key_str} {sid_str}"
            if pref in combined and not any(ex in combined for ex in exclude_tokens):
                return s
    return dicts[0]


def _month_sequence(today: date, first_sync: bool) -> list[tuple[int, int]]:
    """Return [(year, month), ...] ordered newest-first."""
    if not first_sync:
        cur = (today.year, today.month)
        prev = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
        return [cur, prev]
    out: list[tuple[int, int]] = []
    yr, mo = today.year, today.month
    while (yr, mo) >= (today.year - 1, 1):
        out.append((yr, mo))
        if mo == 1:
            yr, mo = yr - 1, 12
        else:
            mo -= 1
    return out


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return start, end


class WebtoolsClient:
    """Async client for KMD EnergyKey / Webtools 3 portals."""

    def __init__(
        self,
        portal_url: str,
        username: str,
        password: str,
        *,
        item_id: str | None = None,
        item_category: str = "EnergyKeyMeter",
        session: aiohttp.ClientSession | None = None,
        ssl_context: ssl.SSLContext | None = None,
        retry_policy: RetryPolicy = _DEFAULT_WEBTOOLS_RETRY,
    ) -> None:
        self._base_url = normalize_webtools_url(portal_url)
        self._username = str(username or "").strip()
        self._password = str(password or "")
        self._item_id = str(item_id or "").strip() or None
        self._item_category = str(item_category or "EnergyKeyMeter").strip() or "EnergyKeyMeter"
        self._injected_session = session
        self._ssl_context = ssl_context
        self._retry_policy = retry_policy
        self._owned_session: aiohttp.ClientSession | None = None
        self._session_id = ""
        self._language_id = "da-dk"
        self.requests = 0

    def discard_credentials(self) -> None:
        """Drop in-memory credentials and session identifier."""
        self._username = ""
        self._password = ""
        self._session_id = ""

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._injected_session is not None:
            return self._injected_session
        if self._owned_session is None or self._owned_session.closed:
            ssl_ctx = self._ssl_context if self._ssl_context is not None else build_webtools_ssl_context()
            connector = aiohttp.TCPConnector(ssl=ssl_ctx)
            self._owned_session = aiohttp.ClientSession(
                connector=connector,
                cookie_jar=aiohttp.CookieJar(),
            )
        return self._owned_session

    async def async_close(self) -> None:
        """Close the owned ephemeral HTTP session (never closes an injected one)."""
        if self._owned_session is not None and not self._owned_session.closed:
            await self._owned_session.close()
        self._owned_session = None

    def _api_headers(self) -> dict[str, str]:
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Language-Id": self._language_id or "da-dk",
            "Customer-Database-Number": "0",
            "Context-Id": "Site",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }
        if self._session_id:
            headers["Session-Id"] = self._session_id
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        allow_error_json: bool = False,
        auth_headers: bool = True,
    ) -> tuple[int, Any]:
        session = await self._get_session()
        base_host = (urlparse(self._base_url).hostname or "").lower()
        policy = self._retry_policy
        max_attempts = max(1, int(policy.max_attempts))
        headers = self._api_headers() if auth_headers else {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }
        status = 500
        parsed: Any = None
        for attempt in range(max_attempts):
            cur_url = f"{self._base_url}{path}"
            cur_method = method
            cur_params = params
            cur_data = data
            self.requests += 1
            try:
                for hop in range(6):
                    req_kwargs: dict[str, Any] = {
                        "params": cur_params,
                        "data": cur_data,
                        "headers": headers,
                        "timeout": policy.timeout,
                        "allow_redirects": False,
                    }
                    try:
                        cm = session.request(cur_method, cur_url, **req_kwargs)
                    except TypeError:
                        req_kwargs.pop("allow_redirects", None)
                        cm = session.request(cur_method, cur_url, **req_kwargs)
                    async with cm as resp:
                        status = resp.status
                        resp_hdrs = getattr(resp, "headers", None) or {}
                        if status in _REDIRECT_STATUSES:
                            loc = (
                                resp_hdrs.get("Location") or resp_hdrs.get("location")
                                if hasattr(resp_hdrs, "get")
                                else None
                            )
                            if not loc or hop >= 5:
                                raise WebtoolsError(f"Webtools redirect error (HTTP {status})")
                            next_url = urljoin(cur_url, str(loc))
                            validated = validate_public_https_url(
                                next_url, allow_hosts=(base_host,) if base_host else None
                            )
                            if not validated:
                                raise WebtoolsError("Blokerede usikker Webtools-viderestilling")
                            cur_url = validated
                            cur_params = None
                            if status == 303 or (
                                status in (301, 302) and cur_method.upper() == "POST"
                            ):
                                cur_method = "GET"
                                cur_data = None
                            continue
                        if status in policy.retry_statuses and attempt + 1 < max_attempts:
                            ra_raw = (
                                resp_hdrs.get("Retry-After") or resp_hdrs.get("retry-after")
                                if hasattr(resp_hdrs, "get")
                                else None
                            )
                            ra = parse_retry_after(ra_raw, cap=policy.retry_after_cap)
                            delay = compute_backoff(attempt, policy, retry_after=ra)
                            if delay > 0:
                                await asyncio.sleep(delay)
                            break  # retry outer attempt loop
                        raw_text = await resp.text()
                        parsed = None
                        if raw_text:
                            try:
                                parsed = json.loads(raw_text)
                            except ValueError:
                                parsed = None
                        break  # completed response
                else:
                    raise WebtoolsError("For mange viderestillinger fra Webtools")
            except WebtoolsError:
                raise
            except _TRANSIENT_EXC as err:
                if attempt + 1 < max_attempts:
                    delay = compute_backoff(attempt, policy)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                raise WebtoolsError(f"Kan ikke forbinde til Webtools: {type(err).__name__}") from err
            except aiohttp.ClientError as err:
                raise WebtoolsError(f"Kan ikke forbinde til Webtools: {type(err).__name__}") from err

            if status in policy.retry_statuses and attempt + 1 < max_attempts:
                continue
            break

        if status in (401, 403):
            raise WebtoolsLoginError("Webtools afviste login eller session udløb")
        if isinstance(parsed, dict) and parsed.get("errorCode") is not None:
            try:
                code = int(parsed["errorCode"])
            except (TypeError, ValueError):
                code = -1
            if code in _LOGIN_ERROR_CODES:
                raise WebtoolsLoginError("Forkert brugernavn eller adgangskode hos Webtools")
            if not allow_error_json:
                raise WebtoolsError(f"Webtools-fejl (errorCode {code})")
        if status >= 400 and not allow_error_json:
            raise WebtoolsError(f"Webtools HTTP {status}")
        return status, parsed

    async def async_login(self) -> dict[str, Any]:
        """Authenticate against POST /wts/login using form-urlencoded credentials."""
        if not self._username or not self._password:
            raise WebtoolsLoginError("Brugernavn og adgangskode skal udfyldes")
        _status, body = await self._request(
            "POST",
            "/wts/login",
            data={
                "username": self._username,
                "password": self._password,
                "rememberLogin": "false",
            },
            auth_headers=False,
        )
        if not isinstance(body, dict):
            raise WebtoolsError("Uventet svar ved Webtools-login")
        sid = str(body.get("sessionId") or "").strip()
        if body.get("alias") is False and not sid:
            raise WebtoolsLoginError("Forkert brugernavn eller adgangskode hos Webtools")
        self._session_id = sid
        lang = str(body.get("languageId") or "").strip()
        if lang:
            self._language_id = lang[:5]
        # Mirror webtools.state.login cookie handling when sessionId is returned in body.
        session = await self._get_session()
        jar = getattr(session, "cookie_jar", None)
        if sid and jar is not None and hasattr(jar, "update_cookies"):
            try:
                from yarl import URL

                jar.update_cookies({"wt3SessionId": sid}, URL(self._base_url))
            except Exception:  # noqa: BLE001
                pass
        return {
            "has_session": bool(sid),
            "language_id": self._language_id,
        }

    async def async_logout(self) -> None:
        """Close server session quietly without failing sync on logout errors."""
        try:
            await self._request("GET", "/wts/logout", allow_error_json=True)
        except Exception:  # noqa: BLE001
            pass

    async def async_get_meters(self) -> list[dict[str, Any]]:
        """Return sanitized district heating meters from GET /wts/itemGroups."""
        _status, groups = await self._request("GET", "/wts/itemGroups")
        if not isinstance(groups, list):
            return []
        all_heat: list[dict[str, Any]] = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            for item in group.get("items") or []:
                if not isinstance(item, dict):
                    continue
                if str(item.get("itemType") or "").strip().lower() != "district_heating":
                    continue
                item_id = str(item.get("id") or "").strip()
                if not item_id:
                    continue
                all_heat.append(
                    {
                        "id": item_id,
                        "category": str(item.get("itemCategory") or "EnergyKeyMeter").strip() or "EnergyKeyMeter",
                        "active": bool(item.get("active", False)),
                        "item_type": "district_heating",
                    }
                )
        active = [m for m in all_heat if m["active"]]
        return active or all_heat

    async def async_get_item(self, item_id: str, item_category: str) -> dict[str, Any]:
        _status, data = await self._request(
            "GET",
            "/wts/item/",
            params={"id": item_id, "itemCategory": item_category},
        )
        return data if isinstance(data, dict) else {}

    async def async_get_overview_district_heating(
        self, item_id: str, item_category: str
    ) -> dict[str, Any]:
        try:
            status, data = await self._request(
                "GET",
                "/wts/overviewDistrictHeating/",
                params={"id": item_id, "itemCategory": item_category},
                allow_error_json=True,
            )
            if status < 400 and isinstance(data, dict):
                return data
        except WebtoolsLoginError:
            raise
        except WebtoolsError:
            return {}
        return {}

    async def async_list_consumption_views(
        self, item_id: str, item_category: str
    ) -> list[dict[str, Any]]:
        _status, data = await self._request(
            "GET",
            "/wts/consumptionView/list/",
            params={"itemId": item_id, "itemCategory": item_category},
        )
        if isinstance(data, list):
            return [v for v in data if isinstance(v, dict)]
        if isinstance(data, dict) and isinstance(data.get("views"), list):
            return [v for v in data["views"] if isinstance(v, dict)]
        return []

    async def async_consumption_view_data(
        self,
        view_id: str,
        item_id: str,
        item_category: str,
        zoom_level: str,
        prescale_unit_id: str,
        start_ms: int,
        end_ms: int,
    ) -> dict[str, Any]:
        _status, data = await self._request(
            "POST",
            "/wts/consumptionView/data",
            data={
                "viewId": str(view_id),
                "itemId": str(item_id),
                "itemCategory": str(item_category),
                "zoomLevel": str(zoom_level),
                "prescaleUnitId": str(prescale_unit_id),
                "start": str(int(start_ms)),
                "end": str(int(end_ms)),
            },
        )
        return data if isinstance(data, dict) else {}

    async def async_fetch(
        self,
        today: date,
        *,
        first_sync: bool = True,
        cached_hourly_days: set[str] | None = None,
    ) -> dict[str, Any]:
        """Log in, discover meter/views, fetch daily + recent hourly + overview data, and log out."""
        await self.async_login()
        try:
            meters = await self.async_get_meters()
            if not meters:
                raise WebtoolsError("Ingen fjernvarmemåler fundet i Webtools-kontoen")
            chosen = (
                next((m for m in meters if m["id"] == self._item_id), None)
                if self._item_id
                else None
            ) or meters[0]
            item_id = chosen["id"]
            item_category = chosen["category"]

            item_detail = await self.async_get_item(item_id, item_category)
            ov_raw = await self.async_get_overview_district_heating(item_id, item_category)
            views_raw = await self.async_list_consumption_views(item_id, item_category)
            views = select_views(views_raw, item_detail)

            penalty_type = str(ov_raw.get("penaltyType") or "").strip()
            if "temp_unknown" in views:
                unknown_view = views.pop("temp_unknown")
                if penalty_type.lower() == "returntemperature":
                    views.setdefault("return_temp", unknown_view)
                else:
                    views.setdefault("cooling", unknown_view)

            energy_view = views.get("energy")
            if not energy_view or not energy_view.get("view_id"):
                raise WebtoolsError("Fandt ingen energivisning for fjernvarmemåleren i Webtools")
            energy_factor = energy_view.get("factor") or 1.0
            energy_unit_id = str(energy_view.get("prescale_unit_id") or "")
            if energy_factor == 1000.0:
                energy_unit_name = "MWh"
            elif abs(energy_factor - (1.0 / 0.0036)) < 1.0:
                energy_unit_name = "GJ"
            else:
                energy_unit_name = "kWh"

            # Overview & YTD forecast
            ov_summary: dict[str, Any] = {}
            if ov_raw:
                ov_unit = ov_raw.get("consumptionPrescaleUnit") or {}
                ov_factor = (
                    prescale_energy_factor(
                        ov_unit.get("id"), ov_unit.get("prescale"), ov_unit.get("unit")
                    )
                    or energy_factor
                )
                act = _first_num(ov_raw.get("consumptionActual"))
                exp = _first_num(ov_raw.get("consumptionExpected"))
                t_val = _first_num(ov_raw.get("temperatureValue"))
                t_low = _first_num(ov_raw.get("temperatureLowLimit"))
                t_high = _first_num(ov_raw.get("temperatureHighLimit"))
                period_txt = ""
                if _is_num(ov_raw.get("start")) and _is_num(ov_raw.get("end")):
                    s_dt = ms_to_local_dt(ov_raw["start"]).astimezone(CPH_TZ).date()
                    e_dt = ms_to_local_dt(ov_raw["end"]).astimezone(CPH_TZ).date()
                    period_txt = f"{s_dt:%d.%m.%Y} - {e_dt:%d.%m.%Y}"
                ov_summary = {
                    "penalty_type": penalty_type or None,
                    "temperature_value": round(t_val, 2) if (t_val is not None and 0 < t_val < 150) else None,
                    "temperature_low_limit": round(t_low, 1) if t_low is not None else None,
                    "temperature_high_limit": round(t_high, 1) if t_high is not None else None,
                    "consumption_actual_kwh": round(act * ov_factor, 2) if act is not None else None,
                    "consumption_expected_kwh": round(exp * ov_factor, 2) if exp is not None else None,
                    "period": period_txt,
                }

            # 1. Daily energy (month_by_days)
            daily_by_date: dict[str, dict[str, Any]] = {}
            today_iso = today.isoformat()
            consecutive_empty = 0
            for yr, mo in _month_sequence(today, first_sync):
                s_date, e_date = _month_bounds(yr, mo)
                resp = await self.async_consumption_view_data(
                    energy_view["view_id"],
                    item_id,
                    item_category,
                    "month_by_days",
                    energy_unit_id,
                    local_midnight_ms(s_date),
                    local_midnight_ms(e_date),
                )
                series = _pick_series_entry(
                    resp.get("series") or [],
                    preferred_token="usageconsumption",
                    exclude_tokens=("corrected", "budget"),
                )
                dps = ((series or {}).get("serieData") or {}).get("datapoints") or []
                month_hits = 0
                for dp in dps:
                    if not isinstance(dp, dict):
                        continue
                    if dp.get("complete") is not True or dp.get("null") is True:
                        continue
                    val = dp.get("value")
                    start_ms = dp.get("start")
                    if not _is_num(val) or not _is_num(start_ms):
                        continue
                    day_iso = ms_to_local_dt(start_ms).astimezone(CPH_TZ).date().isoformat()
                    if day_iso >= today_iso:
                        continue
                    kwh = round(float(val) * energy_factor, 4)
                    if kwh < 0:
                        continue
                    daily_by_date.setdefault(day_iso, {"date": day_iso, "days": 1})["kwh"] = kwh
                    month_hits += 1
                if first_sync:
                    if month_hits == 0:
                        consecutive_empty += 1
                        if consecutive_empty >= 2 and daily_by_date:
                            break
                    else:
                        consecutive_empty = 0

            # 2. Daily cooling or return temperature
            daily_cooling: dict[str, float] = {}
            temp_months = _month_sequence(today, first_sync=False)
            if first_sync:
                temp_months = [(today.year, m) for m in range(today.month, 0, -1)] + (
                    [(today.year - 1, 12)] if today.month == 1 else []
                )
            for kind in ("cooling", "return_temp"):
                t_view = views.get(kind)
                if not t_view or not t_view.get("view_id"):
                    continue
                t_empty = 0
                for yr, mo in temp_months:
                    s_date, e_date = _month_bounds(yr, mo)
                    try:
                        resp = await self.async_consumption_view_data(
                            t_view["view_id"],
                            item_id,
                            item_category,
                            "month_by_days",
                            str(t_view.get("prescale_unit_id") or "none@celcius"),
                            local_midnight_ms(s_date),
                            local_midnight_ms(e_date),
                        )
                    except WebtoolsLoginError:
                        raise
                    except WebtoolsError:
                        continue
                    series = _pick_series_entry(resp.get("series") or [])
                    dps = ((series or {}).get("serieData") or {}).get("datapoints") or []
                    hits = 0
                    for dp in dps:
                        if not isinstance(dp, dict):
                            continue
                        if dp.get("complete") is not True or dp.get("null") is True:
                            continue
                        val = dp.get("value")
                        start_ms = dp.get("start")
                        if not _is_num(val) or not _is_num(start_ms):
                            continue
                        deg = float(val)
                        if not (0 < deg < 150):
                            continue
                        day_iso = ms_to_local_dt(start_ms).astimezone(CPH_TZ).date().isoformat()
                        if day_iso >= today_iso:
                            continue
                        if kind == "cooling":
                            daily_cooling[day_iso] = round(deg, 2)
                        else:
                            daily_by_date.setdefault(day_iso, {"date": day_iso, "days": 1})[
                                "temp_return"
                            ] = round(deg, 2)
                        hits += 1
                    if first_sync:
                        if hits == 0:
                            t_empty += 1
                            has_any = (
                                bool(daily_cooling)
                                if kind == "cooling"
                                else any(
                                    r.get("temp_return") is not None
                                    for r in daily_by_date.values()
                                )
                            )
                            if t_empty >= 2 and has_any:
                                break
                        else:
                            t_empty = 0

            # 3. Optional visible volume view
            v_view = views.get("volume")
            if v_view and v_view.get("view_id"):
                v_empty = 0
                v_has_any = False
                for yr, mo in temp_months:
                    s_date, e_date = _month_bounds(yr, mo)
                    try:
                        resp = await self.async_consumption_view_data(
                            v_view["view_id"],
                            item_id,
                            item_category,
                            "month_by_days",
                            str(v_view.get("prescale_unit_id") or "none@cubic_meter"),
                            local_midnight_ms(s_date),
                            local_midnight_ms(e_date),
                        )
                    except WebtoolsLoginError:
                        raise
                    except WebtoolsError:
                        continue
                    series = _pick_series_entry(resp.get("series") or [])
                    dps = ((series or {}).get("serieData") or {}).get("datapoints") or []
                    v_hits = 0
                    for dp in dps:
                        if not isinstance(dp, dict):
                            continue
                        if dp.get("complete") is not True or dp.get("null") is True:
                            continue
                        val = dp.get("value")
                        start_ms = dp.get("start")
                        if not _is_num(val) or not _is_num(start_ms) or float(val) < 0:
                            continue
                        day_iso = ms_to_local_dt(start_ms).astimezone(CPH_TZ).date().isoformat()
                        if day_iso >= today_iso:
                            continue
                        daily_by_date.setdefault(day_iso, {"date": day_iso, "days": 1})["m3"] = round(
                            float(val), 4
                        )
                        v_hits += 1
                    if v_hits > 0:
                        v_has_any = True
                        v_empty = 0
                    elif first_sync:
                        v_empty += 1
                        if v_empty >= 2 and v_has_any:
                            break

            # 4. Recent hourly energy profile (day_by_hours, up to 14 uncached days)
            hourly_intervals: list[dict[str, Any]] = []
            energy_zooms = set(energy_view.get("zoom_levels") or [])
            if not energy_zooms or "day_by_hours" in energy_zooms:
                cached_days = set(cached_hourly_days or ())
                candidate_days = sorted(
                    (
                        d
                        for d, row in daily_by_date.items()
                        if row.get("kwh") is not None and d < today_iso and d not in cached_days
                    ),
                    reverse=True,
                )[:14]
                for day_iso in sorted(candidate_days):
                    d_obj = date.fromisoformat(day_iso)
                    try:
                        resp = await self.async_consumption_view_data(
                            energy_view["view_id"],
                            item_id,
                            item_category,
                            "day_by_hours",
                            energy_unit_id,
                            local_midnight_ms(d_obj),
                            local_midnight_ms(d_obj + timedelta(days=1)),
                        )
                    except WebtoolsLoginError:
                        raise
                    except WebtoolsError:
                        continue
                    series = _pick_series_entry(
                        resp.get("series") or [],
                        preferred_token="usageconsumption",
                        exclude_tokens=("corrected", "budget"),
                    )
                    dps = ((series or {}).get("serieData") or {}).get("datapoints") or []
                    for dp in dps:
                        if not isinstance(dp, dict):
                            continue
                        if dp.get("complete") is not True or dp.get("null") is True:
                            continue
                        val = dp.get("value")
                        start_ms = dp.get("start")
                        if not _is_num(val) or not _is_num(start_ms) or float(val) < 0:
                            continue
                        dt = ms_to_local_dt(start_ms)
                        hourly_intervals.append(
                            {
                                "start": dt.isoformat(),
                                "kwh": round(float(val) * energy_factor, 4),
                            }
                        )

            daily_rows = [daily_by_date[k] for k in sorted(daily_by_date)]
            return {
                "meter": chosen,
                "overview": ov_summary,
                "daily_rows": daily_rows,
                "daily_cooling": daily_cooling,
                "hourly_intervals": hourly_intervals,
                "energy_unit": energy_unit_name,
                "penalty_type": penalty_type or None,
                "views_found": sorted(views),
                "requests": self.requests,
            }
        finally:
            await self.async_logout()
