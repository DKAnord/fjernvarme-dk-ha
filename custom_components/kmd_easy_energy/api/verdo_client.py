"""Pure-Python client and MitID/password authenticators for Verdo Selvbetjening."""

from __future__ import annotations

import asyncio
import base64
import binascii
from datetime import date, datetime, timedelta, timezone
import html as html_mod
import json
import logging
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import aiohttp
from bs4 import BeautifulSoup
from yarl import URL

from ..mitid_browserclient.BrowserClient import BrowserClient
from ..util import redact_url, validate_public_https_url
from .base import BackendAuthError, BackendError
from .http_resilience import (
    DEFAULT_TIMEOUT,
    RetryPolicy,
    compute_backoff,
    parse_retry_after,
    strip_cross_origin_request_headers,
)
from .kmd_mitid_auth import (
    MSG_MITID_PARALLEL_SESSION,
    MSG_MITID_USER_NOT_FOUND,
    UrllibSession,
    _form_action_url,
    _form_payload,
    _is_auto_post_form,
    _is_timeout_error,
    _qr_to_svg,
    poll_mitid_once,
    translate_mitid_start_error,
)
from .parsing import GJ_TO_KWH, energy_to_kwh_factor

_LOGGER = logging.getLogger(__name__)

CPH_TZ = ZoneInfo("Europe/Copenhagen")

DEFAULT_VERDO_URL = "https://selvbetjening.verdo.dk/"
DEFAULT_VERDO_TIMEOUT = 45
VERDO_OIDC_MITID_ID = 1
VERDO_OIDC_PASSWORD_ID = 2

VERDO_CONSUMPTION_OWNER_ID = "561"
VERDO_COOLING_OWNER_ID = "568"
VERDO_LAYOUT_ID = "2"

VERDO_HOURLY_FIRST_SYNC_DAYS = 14
VERDO_HOURLY_INCREMENTAL_DAYS = 7
VERDO_HOURLY_RETENTION_DAYS = 90
VERDO_DAILY_RETENTION_MONTHS = 12
VERDO_CONTRACT_POLL_INTERVAL = 5.0
VERDO_CONTRACT_POLL_TIMEOUT = 75.0
VERDO_CONTRACT_POLL_MAX_ATTEMPTS = 16

# Specific heat capacity of water (~4.186 kJ/(kg·K) / 3600 ≈ 0.001163 kWh/(kg·K) -> 1.163 kWh/(m³·K)).
WATER_HEAT_CAPACITY_KWH_PER_M3_K = 1.163
VERDO_COOLING_MIN_TARGET_C = 25.0

_META_REFRESH_RE = re.compile(
    r"""http-equiv\s*=\s*["']?refresh["']?[^>]+content\s*=\s*["']\d+\s*;\s*URL\s*=\s*['"]?([^'">\s]+)""",
    re.IGNORECASE,
)
_DOAUTHENTICATE_RE = re.compile(
    r"""location\.href\s*=\s*['"]([^'"]*doauthenticate=1[^'"]*)['"]""",
    re.IGNORECASE,
)
_ENERGY_FACTORS: dict[str, float] = {
    "kwh": 1.0,
    "mwh": 1000.0,
    "gj": GJ_TO_KWH,
}
_OIDC_POST_FIELDS = {"code", "state", "id_token", "session_state", "SAMLResponse"}
_LOGIN_ERROR_RE = re.compile(
    r"validation-summary-errors|field-validation-error|invalid|forkert|ukendt|fejl",
    re.IGNORECASE,
)
_VERDO_AUTH_ALLOWED_HOSTS: tuple[str, ...] = (
    ".verdo.dk",
    ".verdo.com",
    ".foxids.com",
    ".netseidbroker.dk",
    ".mitid.dk",
)
_DEFAULT_VERDO_ASYNC_RETRY = RetryPolicy(
    max_attempts=3,
    base_delay=0.25,
    max_delay=4.0,
    jitter=0.1,
    timeout=DEFAULT_TIMEOUT,
)
_ASYNC_TRANSIENT_EXC = (
    aiohttp.ServerDisconnectedError,
    aiohttp.ClientConnectionError,
    aiohttp.ClientPayloadError,
    TimeoutError,
)


class VerdoError(BackendError):
    """Base error for Verdo Selvbetjening communication."""

    def __init__(self, message: str = "", *, is_timeout: bool = False) -> None:
        super().__init__(message)
        self.is_timeout = is_timeout


class VerdoLoginError(VerdoError, BackendAuthError):
    """Raised when Verdo login fails (bad credentials, MitID error, or missing session)."""


def _validate_verdo_auth_url(url: str, *, extra_hosts: tuple[str, ...] = ()) -> str:
    """Validate that a Verdo/FoxIDs/Nets/MitID auth redirect or form target is public HTTPS."""
    allowed = tuple(h for h in (*_VERDO_AUTH_ALLOWED_HOSTS, *extra_hosts) if h)
    validated = validate_public_https_url(url, allow_hosts=allowed)
    if not validated:
        raise VerdoLoginError(
            f"Blokerede usikker Verdo login-adresse: {redact_url(url)[:120]}"
        )
    return validated


class _VerdoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Redirect handler that strips :443/ and enforces public HTTPS redirect targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        clean_url = newurl.replace(":443/", "/")
        if not validate_public_https_url(clean_url):
            raise urllib.error.URLError(
                f"Blocked unsafe redirect target: {redact_url(clean_url)[:120]}"
            )
        new_req = super().redirect_request(req, fp, code, msg, headers, clean_url)
        return strip_cross_origin_request_headers(
            getattr(req, "full_url", ""), clean_url, new_req
        )


class VerdoSession(UrllibSession):
    """UrllibSession configured for Verdo + FoxIDs + Nets eID Broker redirects."""

    def __init__(self, *, timeout: int = DEFAULT_VERDO_TIMEOUT) -> None:
        super().__init__(
            redirect_handler=_VerdoRedirectHandler(),
            default_timeout=timeout,
        )


def _sanitize_endpoint_label(url: str) -> str:
    """Return ``host/path`` without query params or tokens for timeout error messages."""
    parsed = urlparse(str(url or ""))
    label = f"{parsed.hostname or ''}{parsed.path or ''}".strip()
    return label or "ukendt endepunkt"


def _get_with_timeout_retry(
    session: UrllibSession,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = DEFAULT_VERDO_TIMEOUT,
    retries: int = 1,
    retry_delay: float = 0.35,
    step: str = "",
) -> Any:
    """Perform an idempotent GET request with one retry on read/connect timeouts."""
    kw: dict[str, Any] = {"timeout": timeout}
    if params is not None:
        kw["params"] = params
    if headers is not None:
        kw["headers"] = headers

    total_attempts = max(0, retries) + 1
    for attempt in range(total_attempts):
        try:
            return session.get(url, **kw)
        except Exception as err:
            if not _is_timeout_error(err):
                raise
            if attempt < retries:
                _LOGGER.debug(
                    "Verdo GET timeout (%s, forsøg %d/%d) — prøver igen",
                    step or _sanitize_endpoint_label(url),
                    attempt + 1,
                    total_attempts,
                )
                if retry_delay > 0:
                    time.sleep(retry_delay)
                continue
            label = step or _sanitize_endpoint_label(url)
            raise VerdoError(
                f"Verdo timeout ({label}) — portalen svarede ikke inden for {timeout} s",
                is_timeout=True,
            ) from None


def normalize_verdo_url(raw: str | None) -> str:
    """Normalize a Verdo portal URL to ``https://<host>/`` (rejects HTTP/IP/LAN)."""
    text = str(raw or "").strip()
    if not text:
        return DEFAULT_VERDO_URL
    if "://" not in text:
        text = f"https://{text.lstrip('/')}"
    validated = validate_public_https_url(text)
    if not validated:
        raise VerdoError(f"Ugyldig Verdo-portaladresse (kun offentlig HTTPS understøttes): {redact_url(raw)}")
    parsed = urlparse(validated)
    return f"https://{parsed.netloc}/"


def _meta_refresh_target(html_text: str, base_url: str) -> str | None:
    m = _META_REFRESH_RE.search(html_text or "")
    if not m:
        return None
    target = html_mod.unescape(m.group(1)).strip()
    return urljoin(base_url, target) if target else None


def _follow_redirects_and_forms(
    session: UrllibSession,
    resp: Any,
    *,
    timeout: int = DEFAULT_VERDO_TIMEOUT,
    max_hops: int = 12,
    stop_if: Callable[[Any], bool] | None = None,
    allowed_hosts: tuple[str, ...] = (),
) -> Any:
    """Follow Tangora/FoxIDs meta-refreshes and auto-submitting OIDC GET/POST forms."""
    cur = resp
    for _ in range(max_hops):
        if stop_if is not None and stop_if(cur):
            return cur
        body = getattr(cur, "text", "") or ""
        cur_url = getattr(cur, "url", "") or ""
        cur_host = (urlparse(cur_url).hostname or "").lower()
        hop_hosts = tuple(h for h in (*allowed_hosts, cur_host) if h)

        refresh_url = _meta_refresh_target(body, cur_url)
        if refresh_url:
            refresh_url = _validate_verdo_auth_url(refresh_url, extra_hosts=hop_hosts)
            try:
                cur = session.get(refresh_url, headers={"Referer": cur_url}, timeout=timeout)
            except Exception as err:
                if _is_timeout_error(err):
                    raise VerdoError(
                        f"Verdo timeout ved viderestilling ({_sanitize_endpoint_label(refresh_url)}) "
                        f"— serveren svarede ikke inden for {timeout} s"
                    ) from None
                raise
            cur.raise_for_status()
            continue

        soup = BeautifulSoup(body, "html.parser")
        followed = False
        for form in soup.find_all("form"):
            method = (form.get("method") or "get").strip().lower()
            action = _form_action_url(form, cur_url)
            payload = _form_payload(form)
            if method == "get" and payload and (
                "netseidbroker.dk" in action.lower() or _is_auto_post_form(form)
            ):
                action = _validate_verdo_auth_url(action, extra_hosts=hop_hosts)
                try:
                    cur = session.get(
                        action,
                        params=payload,
                        headers={"Referer": cur_url},
                        timeout=timeout,
                    )
                except Exception as err:
                    if _is_timeout_error(err):
                        raise VerdoError(
                            f"Verdo timeout ved viderestilling ({_sanitize_endpoint_label(action)}) "
                            f"— serveren svarede ikke inden for {timeout} s"
                        ) from None
                    raise
                cur.raise_for_status()
                followed = True
                break
            if method == "post" and _is_auto_post_form(form) and (
                _OIDC_POST_FIELDS.intersection(payload.keys())
            ):
                action = _validate_verdo_auth_url(action, extra_hosts=hop_hosts)
                try:
                    cur = session.post(
                        action,
                        data=payload,
                        headers={"Referer": cur_url},
                        timeout=timeout,
                    )
                except Exception as err:
                    if _is_timeout_error(err):
                        raise VerdoError(
                            f"Verdo timeout ved viderestilling ({_sanitize_endpoint_label(action)}) "
                            f"— serveren svarede ikke inden for {timeout} s"
                        ) from None
                    raise
                cur.raise_for_status()
                followed = True
                break
        if not followed:
            return cur
    return cur


def _extract_verdo_token(html_text: str) -> str:
    """Extract the Verdo user GUID token from Tangora ``<meta name='me'>``."""
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    tag = soup.find("meta", attrs={"name": re.compile("^me$", re.I)})
    if not tag:
        return ""
    return str(tag.get("content") or tag.get("value") or "").strip()


def _extract_verdo_groups(html_text: str) -> str:
    if not html_text:
        return ""
    soup = BeautifulSoup(html_text, "html.parser")
    tag = soup.find("meta", attrs={"name": re.compile("^groups$", re.I)})
    if not tag:
        return ""
    return str(tag.get("value") or tag.get("content") or "").strip()


def _hydrate_session_and_token(
    session: UrllibSession,
    portal_url: str,
    landing_resp: Any,
    *,
    timeout: int = DEFAULT_VERDO_TIMEOUT,
    retry_delay: float = 0.35,
) -> str:
    """Confirm Verdo portal session and extract the authenticated user token GUID."""
    portal_host = (urlparse(portal_url).hostname or "").lower()
    cur = landing_resp
    cur_url = getattr(cur, "url", "") or ""
    cur_html = getattr(cur, "text", "") or ""
    cur_host = (urlparse(cur_url).hostname or "").lower()
    cur_path = urlparse(cur_url).path.lower()

    if cur_host != portal_host or "/fejl" in cur_path:
        raise VerdoLoginError("Verdo-login blev ikke fuldført til selvbetjeningsportalen")

    token = _extract_verdo_token(cur_html)
    groups = _extract_verdo_groups(cur_html)

    if not token and "/login" in cur_path:
        raise VerdoLoginError("Verdo-login mislykkedes — sessionen blev sendt tilbage til login")

    if not token and "doauthenticate=1" in cur_html.lower():
        # Tangora finishes the OIDC login in JavaScript on /default.aspx:
        # $ts.ready(function() { location.href='/login?doauthenticate=1'; })
        m_auth = _DOAUTHENTICATE_RE.search(cur_html)
        auth_url = f"{portal_url}login?doauthenticate=1"
        if m_auth:
            candidate = urljoin(portal_url, html_mod.unescape(m_auth.group(1)).strip())
            if (urlparse(candidate).hostname or "").lower() == portal_host:
                auth_url = candidate
        r_auth = _get_with_timeout_retry(
            session,
            auth_url,
            headers={"Referer": cur_url or portal_url},
            timeout=timeout,
            retries=1,
            retry_delay=retry_delay,
            step="login/doauthenticate",
        )
        r_auth.raise_for_status()
        r_auth = _follow_redirects_and_forms(
            session,
            r_auth,
            timeout=timeout,
            stop_if=lambda r: bool(_extract_verdo_token(getattr(r, "text", "") or "")),
        )
        auth_host = (urlparse(getattr(r_auth, "url", "") or "").hostname or "").lower()
        auth_path = urlparse(getattr(r_auth, "url", "") or "").path.lower()
        if auth_host != portal_host or "/fejl" in auth_path:
            raise VerdoLoginError("Verdo-login blev ikke fuldført til selvbetjeningsportalen")
        auth_html = getattr(r_auth, "text", "") or ""
        token = _extract_verdo_token(auth_html)
        groups = _extract_verdo_groups(auth_html)
        if not token and "/login" in auth_path:
            raise VerdoLoginError("Verdo-login mislykkedes — sessionen blev sendt tilbage til login")

    if not groups:
        # Tangora Resource #63 polls /api/usergroups briefly right after OIDC callback.
        for _ in range(6):
            try:
                r_grp = session.get(f"{portal_url}api/usergroups", timeout=timeout)
                if r_grp.status_code == 200:
                    gdata = r_grp.json()
                    if isinstance(gdata, dict) and gdata.get("groups"):
                        break
            except Exception:  # noqa: BLE001
                pass
            if retry_delay > 0:
                time.sleep(retry_delay)

    if not token:
        r_page = _get_with_timeout_retry(
            session,
            f"{portal_url}mit-forbrug",
            timeout=timeout,
            retries=1,
            retry_delay=retry_delay,
            step="/mit-forbrug",
        )
        r_page.raise_for_status()
        r_page = _follow_redirects_and_forms(session, r_page, timeout=timeout)
        page_path = urlparse(getattr(r_page, "url", "") or "").path.lower()
        if "/login" in page_path and not _extract_verdo_token(getattr(r_page, "text", "") or ""):
            raise VerdoLoginError("Verdo-sessionen udløb før forbrugsdata kunne hentes")
        token = _extract_verdo_token(getattr(r_page, "text", "") or "")

    if not token:
        raise VerdoLoginError("Kunne ikke finde Verdo-brugertoken efter login")
    return token


def parse_heat_contracts(payload: Any) -> list[dict[str, Any]]:
    """Extract normalized district-heating (``Varme``) contracts from ``dr-usercontracts``."""
    if not isinstance(payload, dict):
        return []
    result = payload.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        return []

    # Filter for district-heating ("varme") contracts FIRST so an active electricity
    # contract never hides an inactive heat contract.
    heat_rows: list[tuple[dict[str, Any], list[str], list[int]]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("id") is None:
            continue
        if not str(row.get("contractnumber") or "").strip():
            continue
        raw_types = [t.strip() for t in str(row.get("types") or "").split(",") if t.strip()]
        varme_indices = [idx for idx, t in enumerate(raw_types) if "varme" in t.lower()]
        if varme_indices:
            heat_rows.append((row, raw_types, varme_indices))

    active_heat = [
        item for item in heat_rows if str(item[0].get("active")) in ("1", "True", "true")
    ]
    source_rows = active_heat or heat_rows

    out: list[dict[str, Any]] = []
    for row, raw_types, varme_indices in source_rows:
        raw_id = row.get("id")
        contract = str(row.get("contractnumber") or "").strip()

        meter_items: list[dict[str, Any]] = []
        raw_infos = row.get("meter_infos")
        if isinstance(raw_infos, str) and raw_infos.strip():
            try:
                parsed_infos = json.loads(raw_infos)
                if isinstance(parsed_infos, dict) and isinstance(parsed_infos.get("items"), list):
                    meter_items = [x for x in parsed_infos["items"] if isinstance(x, dict)]
            except ValueError:
                meter_items = []
        elif isinstance(raw_infos, dict) and isinstance(raw_infos.get("items"), list):
            meter_items = [x for x in raw_infos["items"] if isinstance(x, dict)]

        heat_info = next(
            (
                it
                for it in meter_items
                if str(it.get("delivery_category") or "").lower() == "heat"
                and (
                    not it.get("contract_number")
                    or str(it.get("contract_number")).strip() == contract
                )
            ),
            None,
        ) or next(
            (
                it
                for it in meter_items
                if str(it.get("delivery_category") or "").lower() == "heat"
            ),
            None,
        )

        meter_id = str(
            (heat_info or {}).get("meter_ids") or row.get("meter_ids_consumption") or ""
        ).strip()
        meter_type = str(
            (heat_info or {}).get("meter_type") or row.get("meter_type") or "målernummer"
        ).strip()
        address = re.sub(r"\s+", " ", str(row.get("address") or "").replace(";", ",")).strip()
        is_active = str(row.get("active")) in ("1", "True", "true")

        for idx in varme_indices:
            cid = f"{raw_id}_{idx}" if len(raw_types) > 1 else str(raw_id)
            out.append(
                {
                    "cid": cid,
                    "contract": contract,
                    "raw_id": str(raw_id),
                    "active": is_active,
                    "address": address,
                    "meter_id": meter_id,
                    "meter_type": meter_type,
                }
            )

    out.sort(key=lambda c: (not c["active"], c["contract"], c["cid"]))
    return out


def parse_chart_response(payload: Any) -> tuple[list[tuple[str, float]], str | None, list[dict[str, Any]]]:
    """Parse ``listchartdata.ashx`` JSON into ``([(ident, value), ...], unit, messages)``."""
    if not isinstance(payload, dict):
        return ([], None, [])

    dynamic = payload.get("dynamic")
    unit: str | None = None
    messages: list[dict[str, Any]] = []
    if isinstance(dynamic, list) and dynamic and isinstance(dynamic[0], dict):
        raw_unit = dynamic[0].get("unit")
        unit = str(raw_unit).strip() if raw_unit else None
        extra = dynamic[0].get("extra")
        if isinstance(extra, dict) and isinstance(extra.get("messages"), list):
            messages = [m for m in extra["messages"] if isinstance(m, dict)]

    points: list[tuple[str, float]] = []
    items = payload.get("items")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            ident = str(item.get("ident") or "").strip()
            vals = item.get("values")
            if not ident or not isinstance(vals, list) or not vals or not isinstance(vals[0], dict):
                continue
            raw_val = vals[0].get("value")
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                continue
            fval = float(raw_val)
            if not math.isfinite(fval) or fval < 0:
                continue
            points.append((ident, fval))

    has_nodata = any(str(m.get("ident") or "").lower() == "nodata" for m in messages)
    if has_nodata and all(abs(v) < 1e-9 for _, v in points):
        return ([], unit, messages)
    return (points, unit, messages)


def _energy_unit_factor(unit: str | None) -> float | None:
    if not unit:
        return None
    factor = energy_to_kwh_factor(unit)
    if factor in (1.0, 1000.0, GJ_TO_KWH):
        return factor
    return None


def _cph_midnight_utc_iso(day: date) -> str:
    dt = datetime(day.year, day.month, day.day, tzinfo=CPH_TZ)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    next_first = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return (first, next_first)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    total = year * 12 + (month - 1) + delta
    return (total // 12, (total % 12) + 1)


def _ident_to_cph_datetime(ident: str) -> datetime | None:
    raw = str(ident or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=CPH_TZ)
    return dt.astimezone(CPH_TZ)


def _nodata_code(messages: list[dict[str, Any]]) -> int | None:
    for msg in messages:
        if str(msg.get("ident") or "").lower() != "nodata":
            continue
        raw = str(msg.get("message") or "")
        if "{" in raw:
            try:
                parsed = json.loads(raw)
                code = (parsed.get("detail") or {}).get("code")
                if isinstance(code, int):
                    return code
            except ValueError:
                continue
    return None


def _has_nodata_message(messages: list[dict[str, Any]]) -> bool:
    return any(str(m.get("ident") or "").lower() == "nodata" for m in messages)


def _is_unselected_zero_chart(
    points: list[tuple[str, float]],
    messages: list[dict[str, Any]],
    *,
    min_points: int = 2,
) -> bool:
    return (
        len(points) >= min_points
        and not _has_nodata_message(messages)
        and all(abs(v) < 1e-9 for _, v in points)
    )


def _yearly_looks_unselected(
    e_pts: list[tuple[str, float]],
    e_msgs: list[dict[str, Any]],
    v_pts: list[tuple[str, float]],
    v_msgs: list[dict[str, Any]],
) -> bool:
    if any(v > 0 for _, v in e_pts) or any(v > 0 for _, v in v_pts):
        return False
    return _is_unselected_zero_chart(e_pts, e_msgs) or _is_unselected_zero_chart(v_pts, v_msgs)


class VerdoMitIDAuthenticator:
    """Pure-Python MitID + Nets eID Broker + FoxIDs OIDC authenticator for Verdo."""

    def __init__(self, portal_url: str = DEFAULT_VERDO_URL, timeout: int = DEFAULT_VERDO_TIMEOUT) -> None:
        self.portal_url = normalize_verdo_url(portal_url)
        self.timeout = timeout
        self.session = VerdoSession(timeout=timeout)
        self.mitid_client: BrowserClient | None = None
        self._signin_url: str = ""
        self._signin_referer: str = ""
        self._signin_payload: dict[str, str] = {}

    def start_session(self, portal_url: str, mitid_username: str) -> None:
        """Start OIDC -> FoxIDs -> Nets eID Broker -> MitID APP session."""
        self.portal_url = normalize_verdo_url(portal_url or self.portal_url)
        r1 = _get_with_timeout_retry(
            self.session,
            f"{self.portal_url}login?login=1&oidcid={VERDO_OIDC_MITID_ID}",
            timeout=self.timeout,
            retries=1,
            step="MitID-opstart (/login)",
        )
        r1.raise_for_status()
        r_mitid = _follow_redirects_and_forms(
            self.session,
            r1,
            timeout=self.timeout,
            stop_if=lambda r: "clientInfoAux" in (getattr(r, "text", "") or ""),
        )
        soup = BeautifulSoup(getattr(r_mitid, "text", "") or "", "html.parser")
        aux_el = soup.find("input", {"id": "clientInfoAux"}) or soup.find(
            "input", {"name": "ClientInfo.Aux"}
        )
        if not aux_el or not aux_el.get("value"):
            raise VerdoLoginError(
                "Kunne ikke starte MitID-login hos Verdo (ClientInfo.Aux mangler)"
            )

        try:
            aux = json.loads(base64.b64decode(str(aux_el["value"])).decode("utf-8"))
            client_hash = binascii.hexlify(
                base64.b64decode(aux["coreClient"]["checksum"])
            ).decode("ascii")
            auth_session_id = str(aux["parameters"]["authenticationSessionId"])
        except Exception:  # noqa: BLE001
            raise VerdoLoginError("Kunne ikke læse MitID-sessionsdata fra Verdo") from None

        login_form = soup.find("form", {"id": "loginForm"}) or soup.find(
            "form", action=re.compile(r"signin", re.I)
        )
        if not login_form:
            raise VerdoLoginError("MitID-loginformular mangler på Verdo Nets-broker")
        self._signin_url = _validate_verdo_auth_url(
            _form_action_url(login_form, r_mitid.url),
            extra_hosts=((urlparse(self.portal_url).hostname or "").lower(),),
        )
        self._signin_referer = r_mitid.url
        self._signin_payload = _form_payload(login_form)
        self._qr_cache: dict[str, Any] = {}

        try:
            self.mitid_client = BrowserClient(client_hash, auth_session_id, self.session)
            authenticators = self.mitid_client.identify_as_user_and_get_available_authenticators(
                mitid_username.strip()
            )
            if "APP" not in authenticators:
                raise RuntimeError(
                    f"MitID APP authenticator not available for user ({authenticators})"
                )
            self.mitid_client.start_app_authentication()
        except Exception as err:
            if _is_timeout_error(err):
                raise VerdoError(
                    f"MitID timeout ved opstart af MitID-session — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            translated = translate_mitid_start_error(err)
            if translated is not err:
                raise translated from None
            raise

    def poll_once(self) -> dict[str, Any]:
        """Poll MitID APP status once (blocking, run in executor)."""
        if not hasattr(self, "_qr_cache"):
            self._qr_cache = {}
        return poll_mitid_once(
            self.mitid_client,
            qr_cache=self._qr_cache,
            log_prefix="Verdo MitID",
            qr_renderer=_qr_to_svg,
        )

    def finalize_and_get_session(self) -> tuple[VerdoSession, str]:
        """Complete MitID SRP, submit OIDC callbacks, and return authenticated session + token."""
        if not self.mitid_client:
            raise RuntimeError("MitID session not started")
        try:
            self.mitid_client.complete_app_authentication()
            auth_code = self.mitid_client.finalize_authentication_and_get_authorization_code()
        except Exception as err:
            if _is_timeout_error(err):
                raise VerdoError(
                    f"MitID timeout ved afslutning af MitID-godkendelse — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            raise

        signin_url = _validate_verdo_auth_url(
            self._signin_url,
            extra_hosts=((urlparse(self.portal_url).hostname or "").lower(),),
        )
        payload = dict(self._signin_payload)
        payload["AuthCode"] = auth_code
        parsed_signin = urlparse(signin_url)
        try:
            r_signin = self.session.post(
                signin_url,
                data=payload,
                headers={
                    "Referer": self._signin_referer,
                    "Origin": f"{parsed_signin.scheme}://{parsed_signin.netloc}",
                },
                timeout=self.timeout,
            )
        except Exception as err:
            if _is_timeout_error(err):
                raise VerdoError(
                    f"Verdo timeout ved MitID-callback ({_sanitize_endpoint_label(self._signin_url)}) "
                    f"— serveren svarede ikke inden for {self.timeout} s"
                ) from None
            raise
        r_signin.raise_for_status()
        r_final = _follow_redirects_and_forms(
            self.session,
            r_signin,
            timeout=self.timeout,
            stop_if=lambda r: bool(_extract_verdo_token(getattr(r, "text", "") or "")),
        )
        token = _hydrate_session_and_token(
            self.session,
            self.portal_url,
            r_final,
            timeout=self.timeout,
        )
        return (self.session, token)


class VerdoClient:
    """Synchronous Verdo Selvbetjening REST/chart client (run in executor)."""

    def __init__(
        self,
        portal_url: str = DEFAULT_VERDO_URL,
        username: str = "",
        password: str = "",
        *,
        contract: str | None = None,
        cid: str | None = None,
        session: UrllibSession | None = None,
        user_token: str | None = None,
        timeout: int = DEFAULT_VERDO_TIMEOUT,
        retry_delay: float = 0.35,
        contract_poll_interval: float | None = None,
        contract_poll_timeout: float = VERDO_CONTRACT_POLL_TIMEOUT,
        contract_poll_max_attempts: int = VERDO_CONTRACT_POLL_MAX_ATTEMPTS,
    ) -> None:
        self.portal_url = normalize_verdo_url(portal_url)
        self.username = username.strip()
        self.password = password
        self.contract = str(contract).strip() if contract else None
        self.cid = str(cid).strip() if cid else None
        self.session: UrllibSession = session or VerdoSession(timeout=timeout)
        self.user_token: str = str(user_token or "").strip()
        self.timeout = timeout
        self.retry_delay = retry_delay
        if contract_poll_interval is None:
            self.contract_poll_interval = 0.0 if retry_delay <= 0 else VERDO_CONTRACT_POLL_INTERVAL
        else:
            self.contract_poll_interval = max(0.0, float(contract_poll_interval))
        self.contract_poll_timeout = max(0.0, float(contract_poll_timeout))
        self.contract_poll_max_attempts = max(1, int(contract_poll_max_attempts))
        self.requests = 0

    def discard_credentials(self) -> None:
        """Clear credentials, tokens, and session cookies after sync."""
        self.username = ""
        self.password = ""
        self.user_token = ""
        cj = getattr(self.session, "cj", None)
        if cj is not None and hasattr(cj, "clear"):
            try:
                cj.clear()
            except Exception:  # noqa: BLE001
                pass

    def login_password(self) -> str:
        """Log in with Verdo email + password via FoxIDs 2-step form (``oidcid=2``)."""
        if not self.username or not self.password:
            raise VerdoLoginError("Manglende Verdo e-mail eller adgangskode")

        r1 = _get_with_timeout_retry(
            self.session,
            f"{self.portal_url}login?login=1&oidcid={VERDO_OIDC_PASSWORD_ID}",
            timeout=self.timeout,
            retries=1,
            retry_delay=self.retry_delay,
            step="login-opstart (/login)",
        )
        r1.raise_for_status()
        r_email_page = _follow_redirects_and_forms(self.session, r1, timeout=self.timeout)

        soup1 = BeautifulSoup(getattr(r_email_page, "text", "") or "", "html.parser")
        email_form = soup1.find("form")
        if not email_form:
            raise VerdoLoginError("Verdo loginformular (e-mail) blev ikke fundet")
        email_inp = (
            email_form.find("input", {"type": "email"})
            or email_form.find("input", attrs={"name": re.compile(r"email|user", re.I)})
            or email_form.find("input", {"type": "text"})
        )
        if not email_inp or not email_inp.get("name"):
            raise VerdoLoginError("Kunne ikke finde e-mail-felt på Verdo-login")

        email_payload = _form_payload(email_form)
        email_payload[str(email_inp["name"])] = self.username
        email_action = _validate_verdo_auth_url(
            _form_action_url(email_form, r_email_page.url),
            extra_hosts=((urlparse(self.portal_url).hostname or "").lower(),),
        )
        try:
            r_email_post = self.session.post(
                email_action,
                data=email_payload,
                headers={"Referer": r_email_page.url},
                timeout=self.timeout,
            )
        except Exception as err:
            if _is_timeout_error(err):
                raise VerdoError(
                    f"Verdo timeout ved login ({_sanitize_endpoint_label(email_action)}) "
                    f"— serveren svarede ikke inden for {self.timeout} s"
                ) from None
            raise
        r_email_post.raise_for_status()
        r_pw_page = _follow_redirects_and_forms(self.session, r_email_post, timeout=self.timeout)

        soup2 = BeautifulSoup(getattr(r_pw_page, "text", "") or "", "html.parser")
        pw_inp = soup2.find("input", {"type": "password"})
        if not pw_inp:
            raise VerdoLoginError("Forkert e-mail eller adgangskode hos Verdo Selvbetjening")
        pw_form = pw_inp.find_parent("form") or soup2.find("form")
        if not pw_form:
            raise VerdoLoginError("Verdo adgangskodeformular blev ikke fundet")

        pw_payload = _form_payload(pw_form)
        pw_field = str(pw_inp.get("name") or "Password")
        pw_payload[pw_field] = self.password
        pw_action = _validate_verdo_auth_url(
            _form_action_url(pw_form, r_pw_page.url),
            extra_hosts=((urlparse(self.portal_url).hostname or "").lower(),),
        )
        try:
            r_pw_post = self.session.post(
                pw_action,
                data=pw_payload,
                headers={"Referer": r_pw_page.url},
                timeout=self.timeout,
            )
        except Exception as err:
            if _is_timeout_error(err):
                raise VerdoError(
                    f"Verdo timeout ved login ({_sanitize_endpoint_label(pw_action)}) "
                    f"— serveren svarede ikke inden for {self.timeout} s"
                ) from None
            raise
        r_pw_post.raise_for_status()
        r_final = _follow_redirects_and_forms(
            self.session,
            r_pw_post,
            timeout=self.timeout,
            stop_if=lambda r: bool(_extract_verdo_token(getattr(r, "text", "") or "")),
        )

        final_html = getattr(r_final, "text", "") or ""
        final_soup = BeautifulSoup(final_html, "html.parser")
        if final_soup.find("input", {"type": "password"}) or (
            urlparse(getattr(r_final, "url", "") or "").hostname != urlparse(self.portal_url).hostname
            and _LOGIN_ERROR_RE.search(final_html)
        ):
            raise VerdoLoginError("Forkert e-mail eller adgangskode hos Verdo Selvbetjening")

        self.user_token = _hydrate_session_and_token(
            self.session,
            self.portal_url,
            r_final,
            timeout=self.timeout,
            retry_delay=self.retry_delay,
        )
        return self.user_token

    def _contracts_url(self, *, active_only: bool = False) -> str:
        """Build the Tangora ``dr-usercontracts`` query URL with literal ``$eq:``."""
        quoted = urllib.parse.quote(self.user_token, safe="-_")
        flt = f"token$eq:{quoted}"
        if active_only:
            flt = f"{flt}$and:active$eq:1"
        return f"{self.portal_url}services/api/rest/v1/dr-usercontracts?pagesize=200&filter={flt}"

    def _warm_mit_forbrug_if_needed(self) -> None:
        """Load ``/mit-forbrug`` once when contracts are empty to ensure session/token hydration."""
        try:
            r_page = self.session.get(f"{self.portal_url}mit-forbrug", timeout=self.timeout)
            self.requests += 1
            r_page.raise_for_status()
            r_page = _follow_redirects_and_forms(session=self.session, resp=r_page, timeout=self.timeout)
        except (urllib.error.URLError, OSError, TimeoutError, ValueError, RuntimeError):
            return
        page_path = urlparse(getattr(r_page, "url", "") or "").path.lower()
        page_html = getattr(r_page, "text", "") or ""
        refreshed_me = _extract_verdo_token(page_html)
        if "/login" in page_path and not refreshed_me:
            raise VerdoLoginError("Verdo-session udløbet ved opslag af kontrakter")
        if refreshed_me:
            self.user_token = refreshed_me

    def _fetch_contracts_payload(self, *, active_only: bool = False) -> Any:
        """Fetch one ``dr-usercontracts`` JSON payload."""
        url = self._contracts_url(active_only=active_only)
        resp = _get_with_timeout_retry(
            self.session,
            url,
            timeout=self.timeout,
            retries=1,
            retry_delay=self.retry_delay,
            step="kontraktopslag (dr-usercontracts)",
        )
        self.requests += 1
        if resp.status_code in (401, 403):
            raise VerdoLoginError("Verdo-session afvist ved opslag af kontrakter")
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            if "/login" in (getattr(resp, "url", "") or "").lower():
                raise VerdoLoginError("Verdo-session udløbet ved opslag af kontrakter") from None
            raise

    def list_heat_contracts(self) -> list[dict[str, Any]]:
        """List district-heating contracts, polling when Tangora populates rows asynchronously."""
        if not self.user_token:
            raise VerdoLoginError("Verdo-brugertoken mangler")

        started = time.monotonic()
        attempts = 0
        last_payload: Any = None
        last_count: Any = None
        last_was_active_only = False
        last_timeout_err: VerdoError | None = None
        got_valid_payload = False

        for attempt in range(self.contract_poll_max_attempts):
            active_only = attempt > 0
            try:
                payload = self._fetch_contracts_payload(active_only=active_only)
            except VerdoError as err:
                if getattr(err, "is_timeout", False) or (
                    err.__cause__ is not None and _is_timeout_error(err.__cause__)
                ):
                    last_timeout_err = err
                    attempts += 1
                    elapsed = time.monotonic() - started
                    if attempt + 1 >= self.contract_poll_max_attempts or (
                        self.contract_poll_timeout > 0 and elapsed >= self.contract_poll_timeout
                    ):
                        break
                    if self.contract_poll_interval > 0:
                        step_delay = (
                            min(2.0, self.contract_poll_interval)
                            if attempt == 0
                            else (
                                min(3.0, self.contract_poll_interval)
                                if attempt == 1
                                else self.contract_poll_interval
                            )
                        )
                        if self.contract_poll_timeout > 0:
                            step_delay = min(
                                step_delay, max(0.0, self.contract_poll_timeout - elapsed)
                            )
                        if step_delay > 0:
                            time.sleep(step_delay)
                    continue
                raise
            got_valid_payload = True
            attempts += 1
            last_payload = payload
            last_was_active_only = active_only
            contracts = parse_heat_contracts(payload)
            if contracts:
                if attempt > 0:
                    _LOGGER.debug(
                        "Verdo dr-usercontracts returned %d heat contract(s) after %d attempt(s) in %.1fs",
                        len(contracts),
                        attempts,
                        time.monotonic() - started,
                    )
                return contracts

            last_count = (payload.get("result") or {}).get("count") if isinstance(payload, dict) else None
            if last_count != 0:
                break

            if attempt == 0:
                self._warm_mit_forbrug_if_needed()

            elapsed = time.monotonic() - started
            if attempt + 1 >= self.contract_poll_max_attempts or (
                self.contract_poll_timeout > 0 and elapsed >= self.contract_poll_timeout
            ):
                break

            if self.contract_poll_interval > 0:
                if attempt == 0:
                    step_delay = min(2.0, self.contract_poll_interval)
                elif attempt == 1:
                    step_delay = min(3.0, self.contract_poll_interval)
                else:
                    step_delay = self.contract_poll_interval
                if self.contract_poll_timeout > 0:
                    step_delay = min(step_delay, max(0.0, self.contract_poll_timeout - elapsed))
                if step_delay > 0:
                    time.sleep(step_delay)

        if last_was_active_only and last_count == 0:
            payload = self._fetch_contracts_payload(active_only=False)
            got_valid_payload = True
            attempts += 1
            last_payload = payload
            last_count = (payload.get("result") or {}).get("count") if isinstance(payload, dict) else None

        contracts = parse_heat_contracts(last_payload)
        if not contracts and not got_valid_payload and last_timeout_err is not None:
            raise last_timeout_err
        _LOGGER.debug(
            "Verdo dr-usercontracts returned %d heat contract(s) after %d attempt(s) in %.1fs (last_count=%s)",
            len(contracts),
            attempts,
            time.monotonic() - started,
            last_count,
        )
        return contracts

    def _select_portal_contract(
        self,
        *,
        cid: str,
        contract: str,
        active: bool = True,
    ) -> None:
        """Load ``/mit-forbrug`` with contract query params to bind it in the portal session."""
        params = {
            "cid": cid,
            "category": "heat",
            "measure": "energy",
            "contract": contract,
            "unit": "kWh",
            "active": "1" if active else "0",
        }
        resp = _get_with_timeout_retry(
            self.session,
            f"{self.portal_url}mit-forbrug",
            params=params,
            timeout=self.timeout,
            retries=1,
            retry_delay=self.retry_delay,
            step="kontraktvalg (/mit-forbrug)",
        )
        self.requests += 1
        if resp.status_code in (401, 403):
            raise VerdoLoginError("Verdo-session afvist ved valg af varmekontrakt")
        resp.raise_for_status()
        resp = _follow_redirects_and_forms(
            self.session,
            resp,
            timeout=self.timeout,
            stop_if=lambda r: bool(_extract_verdo_token(getattr(r, "text", "") or "")),
        )
        page_path = urlparse(getattr(resp, "url", "") or "").path.lower()
        page_html = getattr(resp, "text", "") or ""
        refreshed_me = _extract_verdo_token(page_html)
        if "/login" in page_path and not refreshed_me:
            raise VerdoLoginError("Verdo-session udløbet ved valg af varmekontrakt")
        if refreshed_me:
            self.user_token = refreshed_me

    def _fetch_chart(
        self,
        *,
        owner_id: str,
        cid: str,
        contract: str,
        measure: str,
        unit: str,
        resolution: str,
        start_iso: str,
        end_iso: str,
        active: str = "1",
    ) -> tuple[list[tuple[str, float]], str | None, list[dict[str, Any]]]:
        params = {
            "ownerid": owner_id,
            "layoutid": VERDO_LAYOUT_ID,
            "cid": cid,
            "category": "heat",
            "measure": measure,
            "contract": contract,
            "unit": unit,
            "active": active,
            "pagenumber": "1",
            "recordid": "0",
            "groupvalue": "",
            "inclusivefrom": start_iso,
            "exclusiveto": end_iso,
            "resolution": resolution,
            "culture": "da-DK",
        }
        resp = _get_with_timeout_retry(
            self.session,
            f"{self.portal_url}listchartdata.ashx",
            params=params,
            timeout=self.timeout,
            retries=1,
            retry_delay=self.retry_delay,
            step=f"forbrugsdata ({resolution}/{measure})",
        )
        self.requests += 1
        if resp.status_code in (401, 403):
            raise VerdoLoginError("Verdo-session udløbet under hentning af forbrugsdata")
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError:
            # Tangora redirects an expired API call to /login HTML.
            if "/login" in (getattr(resp, "url", "") or "").lower():
                raise VerdoLoginError("Verdo-session udløbet — log ind igen")
            return ([], None, [])
        return parse_chart_response(payload)

    def _select_contract(self, contracts: list[dict[str, Any]]) -> dict[str, Any]:
        if not contracts:
            raise VerdoError("Ingen fjernvarmekontrakt fundet på Verdo-kontoen")
        if self.cid:
            match = next((c for c in contracts if c["cid"] == self.cid), None)
            if match:
                return match
        if self.contract:
            match = next((c for c in contracts if c["contract"] == self.contract), None)
            if match:
                return match
        return contracts[0]

    def fetch(
        self,
        today: date,
        *,
        first_sync: bool = False,
        include_prev_year_monthly: bool = False,
        cached_hourly_days: set[str] | None = None,
    ) -> dict[str, Any]:
        """Fetch yearly, monthly, daily, cooling, and recent hourly Verdo heat data."""
        if not self.user_token:
            self.login_password()
        chosen = self._select_contract(self.list_heat_contracts())
        cid = chosen["cid"]
        contract = chosen["contract"]
        is_active = bool(chosen.get("active", True))
        active_flag = "1" if is_active else "0"
        self._select_portal_contract(cid=cid, contract=contract, active=is_active)
        today_s = today.isoformat()

        # 1. Yearly totals (for historical multi-year overview)
        yr_from = _cph_midnight_utc_iso(date(today.year - 2, 1, 1))
        yr_to = _cph_midnight_utc_iso(date(today.year + 1, 1, 1))
        yr_e_pts, yr_e_unit, yr_e_msgs = self._fetch_chart(
            owner_id=VERDO_CONSUMPTION_OWNER_ID,
            cid=cid,
            contract=contract,
            measure="energy",
            unit="kWh",
            resolution="year",
            start_iso=yr_from,
            end_iso=yr_to,
            active=active_flag,
        )
        yr_v_pts, _, yr_v_msgs = self._fetch_chart(
            owner_id=VERDO_CONSUMPTION_OWNER_ID,
            cid=cid,
            contract=contract,
            measure="volume",
            unit="m3",
            resolution="year",
            start_iso=yr_from,
            end_iso=yr_to,
            active=active_flag,
        )
        if _yearly_looks_unselected(yr_e_pts, yr_e_msgs, yr_v_pts, yr_v_msgs):
            _LOGGER.debug(
                "Verdo yearly energy/volume charts returned all zeros without nodata; "
                "re-selecting portal contract and retrying"
            )
            self._select_portal_contract(cid=cid, contract=contract, active=is_active)
            yr_e_pts, yr_e_unit, yr_e_msgs = self._fetch_chart(
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="energy",
                unit="kWh",
                resolution="year",
                start_iso=yr_from,
                end_iso=yr_to,
                active=active_flag,
            )
            yr_v_pts, _, yr_v_msgs = self._fetch_chart(
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="volume",
                unit="m3",
                resolution="year",
                start_iso=yr_from,
                end_iso=yr_to,
                active=active_flag,
            )
            if _yearly_looks_unselected(yr_e_pts, yr_e_msgs, yr_v_pts, yr_v_msgs):
                raise VerdoError(
                    "Verdo returnerede kun 0-værdier for energi og volumen uden 'nodata' "
                    "(varmekontrakten blev ikke valgt i portalsessionen)"
                )

        yr_c_pts, yr_c_unit, _ = self._fetch_chart(
            owner_id=VERDO_COOLING_OWNER_ID,
            cid=cid,
            contract=contract,
            measure="cooling_degree",
            unit="kWh",
            resolution="year",
            start_iso=yr_from,
            end_iso=yr_to,
            active=active_flag,
        )

        # 2. Monthly totals for current year (+ previous year on first sync / backfill / Jan-Feb)
        mo_years = [today.year]
        if first_sync or include_prev_year_monthly or today.month <= 2:
            mo_years.append(today.year - 1)
        mo_e_raw: list[tuple[str, float, str | None]] = []
        mo_v_raw: dict[tuple[int, int], float] = {}
        mo_c_raw: dict[tuple[int, int], float] = {}
        mo_zero_e_pts = 0
        mo_zero_v_pts = 0
        for yr in mo_years:
            m_from = _cph_midnight_utc_iso(date(yr, 1, 1))
            m_to = _cph_midnight_utc_iso(date(yr + 1, 1, 1))
            pts_e, u_e, msg_e = self._fetch_chart(
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="energy",
                unit="kWh",
                resolution="month",
                start_iso=m_from,
                end_iso=m_to,
                active=active_flag,
            )
            if _is_unselected_zero_chart(pts_e, msg_e, min_points=1):
                mo_zero_e_pts += len(pts_e)
            for ident, val in pts_e:
                mo_e_raw.append((ident, val, u_e))
            pts_v, _, msg_v = self._fetch_chart(
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="volume",
                unit="m3",
                resolution="month",
                start_iso=m_from,
                end_iso=m_to,
                active=active_flag,
            )
            if _is_unselected_zero_chart(pts_v, msg_v, min_points=1):
                mo_zero_v_pts += len(pts_v)
            for ident, val in pts_v:
                dt = _ident_to_cph_datetime(ident)
                if dt and val > 0:
                    mo_v_raw[(dt.year, dt.month)] = val
            pts_c, c_u, _ = self._fetch_chart(
                owner_id=VERDO_COOLING_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="cooling_degree",
                unit="kWh",
                resolution="month",
                start_iso=m_from,
                end_iso=m_to,
                active=active_flag,
            )
            yr_c_unit = yr_c_unit or c_u
            for ident, val in pts_c:
                dt = _ident_to_cph_datetime(ident)
                if dt and 0 < val < 150:
                    mo_c_raw[(dt.year, dt.month)] = round(val, 2)

        # 3. Daily points (`resolution="week"` returns daily bars for the requested month!)
        max_months = VERDO_DAILY_RETENTION_MONTHS if first_sync else (3 if today.day <= 5 else 2)
        daily_e_raw: dict[str, tuple[float, str | None]] = {}
        daily_m3: dict[str, float] = {}
        daily_cooling: dict[str, float] = {}
        daily_zero_e_pts = 0
        daily_zero_v_pts = 0
        detected_energy_unit: str | None = yr_e_unit if (yr_e_pts and _energy_unit_factor(yr_e_unit)) else None

        # Iterate months oldest-to-newest so newer months overwrite any boundary overlap.
        for offset in range(max_months - 1, -1, -1):
            m_yr, m_mo = _shift_month(today.year, today.month, -offset)
            d_from, d_to = _month_bounds(m_yr, m_mo)
            s_from = _cph_midnight_utc_iso(d_from)
            s_to = _cph_midnight_utc_iso(d_to)

            pts_de, u_de, msg_de = self._fetch_chart(
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="energy",
                unit="kWh",
                resolution="week",
                start_iso=s_from,
                end_iso=s_to,
                active=active_flag,
            )
            if _is_unselected_zero_chart(pts_de, msg_de, min_points=1):
                daily_zero_e_pts += len(pts_de)
            if pts_de and _energy_unit_factor(u_de):
                detected_energy_unit = u_de
            for ident, val in pts_de:
                dt = _ident_to_cph_datetime(ident)
                if dt and dt.date().isoformat() < today_s:
                    daily_e_raw[dt.date().isoformat()] = (val, u_de)

            pts_dv, _, msg_dv = self._fetch_chart(
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="volume",
                unit="m3",
                resolution="week",
                start_iso=s_from,
                end_iso=s_to,
                active=active_flag,
            )
            if _is_unselected_zero_chart(pts_dv, msg_dv, min_points=1):
                daily_zero_v_pts += len(pts_dv)
            for ident, val in pts_dv:
                dt = _ident_to_cph_datetime(ident)
                if dt and dt.date().isoformat() < today_s:
                    daily_m3[dt.date().isoformat()] = round(val, 4)

            pts_dc, c_u, _ = self._fetch_chart(
                owner_id=VERDO_COOLING_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="cooling_degree",
                unit="kWh",
                resolution="week",
                start_iso=s_from,
                end_iso=s_to,
                active=active_flag,
            )
            yr_c_unit = yr_c_unit or c_u
            for ident, val in pts_dc:
                dt = _ident_to_cph_datetime(ident)
                if dt and dt.date().isoformat() < today_s and 0 < val < 150:
                    daily_cooling[dt.date().isoformat()] = round(val, 2)

        # Convert direct energy if present; otherwise safely derive from m³ × ΔT × 1.163.
        energy_factor = _energy_unit_factor(detected_energy_unit) or 1.0
        has_direct_daily_energy = any(
            v > 0 and _energy_unit_factor(u) is not None for v, u in daily_e_raw.values()
        )
        has_direct_monthly_energy = any(
            v > 0 and _energy_unit_factor(u) is not None for _, v, u in mo_e_raw
        )

        if (
            not has_direct_daily_energy
            and not has_direct_monthly_energy
            and not any(v > 0 for v in daily_m3.values())
            and not mo_v_raw
            and (max(mo_zero_e_pts, mo_zero_v_pts) >= 6 or max(daily_zero_e_pts, daily_zero_v_pts) >= 14)
        ):
            raise VerdoError(
                "Verdo returnerede kun 0-værdier for energi og volumen uden 'nodata' "
                "(varmekontrakten blev ikke valgt i portalsessionen)"
            )

        daily_kwh: dict[str, float] = {}
        monthly_energy: dict[int, dict[int, float]] = {}
        annual_energy: dict[str, int] = {}
        yr_c_map = {
            dt.year: val
            for ident, val in yr_c_pts
            if (dt := _ident_to_cph_datetime(ident)) and val > 0
        }

        if has_direct_daily_energy or has_direct_monthly_energy:
            energy_source = "direct"
            for ident, val, u in mo_e_raw:
                dt = _ident_to_cph_datetime(ident)
                fac = _energy_unit_factor(u) or energy_factor
                if dt and val > 0:
                    monthly_energy.setdefault(dt.year, {})[dt.month] = round(val * fac, 2)
            for (yr, mo), m3_val in mo_v_raw.items():
                if mo not in monthly_energy.get(yr, {}) and m3_val > 0:
                    cool_val = mo_c_raw.get((yr, mo))
                    if cool_val and cool_val > 0:
                        monthly_energy.setdefault(yr, {})[mo] = round(
                            m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 2
                        )
            yr_fac = _energy_unit_factor(yr_e_unit) or energy_factor
            for ident, val in yr_e_pts:
                dt = _ident_to_cph_datetime(ident)
                if dt and val > 0:
                    annual_energy[str(dt.year)] = round(val * yr_fac)
            for ident, m3_val in yr_v_pts:
                dt = _ident_to_cph_datetime(ident)
                if dt and str(dt.year) not in annual_energy and m3_val > 0:
                    cool_val = yr_c_map.get(dt.year)
                    if cool_val and cool_val > 0:
                        annual_energy[str(dt.year)] = round(
                            m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K
                        )
            for day_s, (val, u) in daily_e_raw.items():
                fac = _energy_unit_factor(u) or energy_factor
                daily_kwh[day_s] = round(val * fac, 3)
            for day_s, m3_val in daily_m3.items():
                if daily_kwh.get(day_s, 0.0) <= 0 and m3_val > 0:
                    cool_val = daily_cooling.get(day_s)
                    if cool_val and cool_val > 0:
                        daily_kwh[day_s] = round(
                            m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 3
                        )
        else:
            energy_source = "derived_from_m3_and_cooling"
            detected_energy_unit = detected_energy_unit or "kWh"
            for day_s, m3_val in daily_m3.items():
                cool_val = daily_cooling.get(day_s)
                if m3_val > 0 and cool_val and cool_val > 0:
                    daily_kwh[day_s] = round(
                        m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 3
                    )
                elif m3_val == 0:
                    daily_kwh[day_s] = 0.0
            for (yr, mo), m3_val in mo_v_raw.items():
                cool_val = mo_c_raw.get((yr, mo))
                if m3_val > 0 and cool_val and cool_val > 0:
                    monthly_energy.setdefault(yr, {})[mo] = round(
                        m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 2
                    )
            for ident, m3_val in yr_v_pts:
                dt = _ident_to_cph_datetime(ident)
                cool_val = yr_c_map.get(dt.year) if dt else None
                if dt and m3_val > 0 and cool_val and cool_val > 0:
                    annual_energy[str(dt.year)] = round(
                        m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K
                    )

        # Drop placeholder all-zero daily months when the portal has positive monthly totals.
        pos_kwh_months = {
            (yr, mo)
            for yr, mmap in monthly_energy.items()
            for mo, val in mmap.items()
            if val > 0
        }
        pos_m3_months = {ym for ym, val in mo_v_raw.items() if val > 0}
        for series, pos_months in ((daily_kwh, pos_kwh_months), (daily_m3, pos_m3_months)):
            by_month: dict[tuple[int, int], list[str]] = {}
            for day_s in list(series):
                try:
                    ym = (int(day_s[:4]), int(day_s[5:7]))
                except (ValueError, IndexError):
                    continue
                by_month.setdefault(ym, []).append(day_s)
            for ym, mdays in by_month.items():
                if ym in pos_months and all(series[d] <= 0 for d in mdays):
                    for d in mdays:
                        series.pop(d, None)

        # Trim trailing zero-only unsettled lag days after the last active reading day.
        all_days = sorted(set(daily_kwh) | set(daily_m3) | set(daily_cooling))
        nonzero_days = [
            d
            for d in all_days
            if daily_kwh.get(d, 0.0) > 0 or daily_m3.get(d, 0.0) > 0 or daily_cooling.get(d, 0.0) > 0
        ]
        last_active_day = max(nonzero_days) if nonzero_days else None
        if last_active_day is not None:
            all_days = [d for d in all_days if d <= last_active_day]
            daily_cooling = {d: v for d, v in daily_cooling.items() if d <= last_active_day}
        else:
            all_days = []
            daily_cooling = {}

        daily_rows: list[dict[str, Any]] = []
        for day_s in all_days:
            row: dict[str, Any] = {"date": day_s}
            if day_s in daily_kwh:
                row["kwh"] = daily_kwh[day_s]
            if day_s in daily_m3:
                row["m3"] = daily_m3[day_s]
            if "kwh" in row or "m3" in row:
                daily_rows.append(row)

        # 4. Hourly consumption for newest complete days (within 90-day retention)
        hr_limit = VERDO_HOURLY_FIRST_SYNC_DAYS if first_sync else VERDO_HOURLY_INCREMENTAL_DAYS
        hr_floor = (today - timedelta(days=VERDO_HOURLY_RETENTION_DAYS)).isoformat()
        cached = cached_hourly_days or set()
        candidate_days = [
            d
            for d in reversed(nonzero_days)
            if d >= hr_floor and d not in cached
        ][:hr_limit]

        hourly_intervals: list[dict[str, Any]] = []
        for day_s in sorted(candidate_days):
            d_obj = date.fromisoformat(day_s)
            h_from = _cph_midnight_utc_iso(d_obj)
            h_to = _cph_midnight_utc_iso(d_obj + timedelta(days=1))
            try:
                if energy_source == "direct":
                    pts_h, u_h, _ = self._fetch_chart(
                        owner_id=VERDO_CONSUMPTION_OWNER_ID,
                        cid=cid,
                        contract=contract,
                        measure="energy",
                        unit="kWh",
                        resolution="hour",
                        start_iso=h_from,
                        end_iso=h_to,
                        active=active_flag,
                    )
                    h_fac = _energy_unit_factor(u_h) or energy_factor
                    for ident, val in pts_h:
                        dt = _ident_to_cph_datetime(ident)
                        if dt:
                            hourly_intervals.append(
                                {"start": dt.isoformat(), "kwh": round(val * h_fac, 4)}
                            )
                else:
                    cool_day = daily_cooling.get(day_s)
                    if not cool_day or cool_day <= 0:
                        continue
                    pts_h, _, _ = self._fetch_chart(
                        owner_id=VERDO_CONSUMPTION_OWNER_ID,
                        cid=cid,
                        contract=contract,
                        measure="volume",
                        unit="m3",
                        resolution="hour",
                        start_iso=h_from,
                        end_iso=h_to,
                        active=active_flag,
                    )
                    for ident, m3_val in pts_h:
                        dt = _ident_to_cph_datetime(ident)
                        if dt:
                            hourly_intervals.append(
                                {
                                    "start": dt.isoformat(),
                                    "kwh": round(
                                        m3_val * cool_day * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 4
                                    ),
                                }
                            )
            except VerdoError as err:
                if getattr(err, "is_timeout", False) or (
                    err.__cause__ is not None and _is_timeout_error(err.__cause__)
                ):
                    _LOGGER.warning(
                        "Verdo hourly chart timed out on %s; keeping %d hourly intervals and daily/monthly/yearly data",
                        day_s,
                        len(hourly_intervals),
                    )
                    break
                raise

        monthly_cooling: dict[int, dict[int, float]] = {}
        for (yr, mo), val in mo_c_raw.items():
            monthly_cooling.setdefault(yr, {})[mo] = val
        annual_cooling: dict[str, float] = {}
        for ident, val in yr_c_pts:
            dt = _ident_to_cph_datetime(ident)
            if dt and 0 < val < 150:
                annual_cooling[str(dt.year)] = round(val, 2)

        return {
            "contract_meta": {"cid": cid, "contract": contract},
            "daily_rows": daily_rows,
            "daily_cooling": daily_cooling,
            "monthly_energy": monthly_energy,
            "annual_energy": annual_energy,
            "monthly_cooling": monthly_cooling,
            "annual_cooling": annual_cooling,
            "hourly_intervals": hourly_intervals,
            "energy_unit": detected_energy_unit or "kWh",
            "energy_source": energy_source,
            "cooling_unit": yr_c_unit or "°C",
            "requests": self.requests,
        }

    # ------------------------------------------------------------------
    # Async keep-alive data fetch (post-auth cookies -> ephemeral aiohttp)
    # ------------------------------------------------------------------
    def _transfer_cookies_to_jar(self, jar: aiohttp.CookieJar) -> None:
        """Copy cookies from post-auth ``UrllibSession.cj`` into an ``aiohttp.CookieJar``."""
        cj = getattr(self.session, "cj", None)
        if cj is None:
            return
        by_url: dict[str, dict[str, str]] = {}
        for cookie in cj:
            name = getattr(cookie, "name", None)
            value = getattr(cookie, "value", None)
            if not name or value is None:
                continue
            domain = str(getattr(cookie, "domain", "") or "").lstrip(".")
            target_url = f"https://{domain}/" if domain else self.portal_url
            by_url.setdefault(target_url, {})[str(name)] = str(value)
        for target_url, cookies in by_url.items():
            try:
                jar.update_cookies(cookies, URL(target_url))
            except Exception:  # noqa: BLE001
                pass

    async def _async_get(
        self,
        aio_session: aiohttp.ClientSession,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
        step: str = "",
    ) -> tuple[int, str, str]:
        """Async GET with bounded retries on 429/502/503/504/transient network errors."""
        if not validate_public_https_url(url):
            raise VerdoError(f"Blokerede usikker Verdo-adresse: {redact_url(url)[:120]}")
        max_attempts = max(1, int(retry_policy.max_attempts))
        headers = {
            "User-Agent": UrllibSession._DEFAULT_HEADERS[0][1],
            "Accept-Language": "da,en-US;q=0.9,en;q=0.8",
        }
        for attempt in range(max_attempts):
            self.requests += 1
            try:
                async with aio_session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=retry_policy.timeout,
                ) as resp:
                    status = int(resp.status)
                    if status in retry_policy.retry_statuses and attempt + 1 < max_attempts:
                        hdrs = getattr(resp, "headers", None) or {}
                        ra_raw = (
                            hdrs.get("Retry-After") or hdrs.get("retry-after")
                            if hasattr(hdrs, "get")
                            else None
                        )
                        ra = parse_retry_after(ra_raw, cap=retry_policy.retry_after_cap)
                        delay = compute_backoff(attempt, retry_policy, retry_after=ra)
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue
                    text = await resp.text()
                    final_url = str(getattr(resp, "url", "") or url)
                    return status, text, final_url
            except _ASYNC_TRANSIENT_EXC as err:
                if attempt + 1 < max_attempts:
                    delay = compute_backoff(attempt, retry_policy)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                label = step or _sanitize_endpoint_label(url)
                raise VerdoError(
                    f"Verdo timeout ({label}) — portalen svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            except aiohttp.ClientError as err:
                label = step or _sanitize_endpoint_label(url)
                raise VerdoError(f"Verdo netværksfejl ({label}): {type(err).__name__}") from None
        raise VerdoError(f"Verdo HTTP-fejl ({step or _sanitize_endpoint_label(url)})")

    async def _async_fetch_contracts_payload(
        self,
        aio_session: aiohttp.ClientSession,
        *,
        active_only: bool = False,
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
    ) -> Any:
        url = self._contracts_url(active_only=active_only)
        status, text, final_url = await self._async_get(
            aio_session,
            url,
            retry_policy=retry_policy,
            step="kontraktopslag (dr-usercontracts)",
        )
        if status in (401, 403):
            raise VerdoLoginError("Verdo-session afvist ved opslag af kontrakter")
        if status >= 400:
            raise VerdoError(f"HTTP {status} for {redact_url(final_url)[:120]}")
        try:
            return json.loads(text)
        except ValueError:
            if "/login" in final_url.lower():
                raise VerdoLoginError("Verdo-session udløbet ved opslag af kontrakter") from None
            raise

    async def _async_warm_mit_forbrug(
        self,
        aio_session: aiohttp.ClientSession,
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
    ) -> None:
        try:
            status, text, final_url = await self._async_get(
                aio_session,
                f"{self.portal_url}mit-forbrug",
                retry_policy=retry_policy,
                step="/mit-forbrug",
            )
            if status >= 400:
                return
        except VerdoError:
            return
        refreshed_me = _extract_verdo_token(text)
        if "/login" in urlparse(final_url).path.lower() and not refreshed_me:
            raise VerdoLoginError("Verdo-session udløbet ved opslag af kontrakter")
        if refreshed_me:
            self.user_token = refreshed_me

    async def _async_list_heat_contracts(
        self,
        aio_session: aiohttp.ClientSession,
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
    ) -> list[dict[str, Any]]:
        if not self.user_token:
            raise VerdoLoginError("Verdo-brugertoken mangler")
        started = time.monotonic()
        last_payload: Any = None
        last_count: Any = None
        last_was_active_only = False
        last_timeout_err: VerdoError | None = None
        got_valid_payload = False

        for attempt in range(self.contract_poll_max_attempts):
            active_only = attempt > 0
            try:
                payload = await self._async_fetch_contracts_payload(
                    aio_session, active_only=active_only, retry_policy=retry_policy
                )
            except VerdoError as err:
                if getattr(err, "is_timeout", False) or (
                    err.__cause__ is not None and _is_timeout_error(err.__cause__)
                ):
                    last_timeout_err = err
                    elapsed = time.monotonic() - started
                    if attempt + 1 >= self.contract_poll_max_attempts or (
                        self.contract_poll_timeout > 0 and elapsed >= self.contract_poll_timeout
                    ):
                        break
                    if self.contract_poll_interval > 0:
                        step_delay = (
                            min(2.0, self.contract_poll_interval)
                            if attempt == 0
                            else (
                                min(3.0, self.contract_poll_interval)
                                if attempt == 1
                                else self.contract_poll_interval
                            )
                        )
                        if self.contract_poll_timeout > 0:
                            step_delay = min(
                                step_delay, max(0.0, self.contract_poll_timeout - elapsed)
                            )
                        if step_delay > 0:
                            await asyncio.sleep(step_delay)
                    continue
                raise
            got_valid_payload = True
            last_payload = payload
            last_was_active_only = active_only
            contracts = parse_heat_contracts(payload)
            if contracts:
                return contracts
            last_count = (payload.get("result") or {}).get("count") if isinstance(payload, dict) else None
            if last_count != 0:
                break
            if attempt == 0:
                await self._async_warm_mit_forbrug(aio_session, retry_policy=retry_policy)
            elapsed = time.monotonic() - started
            if attempt + 1 >= self.contract_poll_max_attempts or (
                self.contract_poll_timeout > 0 and elapsed >= self.contract_poll_timeout
            ):
                break
            if self.contract_poll_interval > 0:
                step_delay = (
                    min(2.0, self.contract_poll_interval)
                    if attempt == 0
                    else (
                        min(3.0, self.contract_poll_interval)
                        if attempt == 1
                        else self.contract_poll_interval
                    )
                )
                if self.contract_poll_timeout > 0:
                    step_delay = min(step_delay, max(0.0, self.contract_poll_timeout - elapsed))
                if step_delay > 0:
                    await asyncio.sleep(step_delay)

        if last_was_active_only and last_count == 0:
            payload = await self._async_fetch_contracts_payload(
                aio_session, active_only=False, retry_policy=retry_policy
            )
            got_valid_payload = True
            last_payload = payload
        contracts = parse_heat_contracts(last_payload)
        if not contracts and not got_valid_payload and last_timeout_err is not None:
            raise last_timeout_err
        return contracts

    async def _async_select_portal_contract(
        self,
        aio_session: aiohttp.ClientSession,
        *,
        cid: str,
        contract: str,
        active: bool = True,
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
    ) -> None:
        params = {
            "cid": cid,
            "category": "heat",
            "measure": "energy",
            "contract": contract,
            "unit": "kWh",
            "active": "1" if active else "0",
        }
        status, text, final_url = await self._async_get(
            aio_session,
            f"{self.portal_url}mit-forbrug",
            params=params,
            retry_policy=retry_policy,
            step="kontraktvalg (/mit-forbrug)",
        )
        if status in (401, 403):
            raise VerdoLoginError("Verdo-session afvist ved valg af varmekontrakt")
        if status >= 400:
            raise VerdoError(f"HTTP {status} for {redact_url(final_url)[:120]}")
        refreshed_me = _extract_verdo_token(text)
        if "/login" in urlparse(final_url).path.lower() and not refreshed_me:
            raise VerdoLoginError("Verdo-session udløbet ved valg af varmekontrakt")
        if refreshed_me:
            self.user_token = refreshed_me

    async def _async_fetch_chart(
        self,
        aio_session: aiohttp.ClientSession,
        *,
        owner_id: str,
        cid: str,
        contract: str,
        measure: str,
        unit: str,
        resolution: str,
        start_iso: str,
        end_iso: str,
        active: str = "1",
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
    ) -> tuple[list[tuple[str, float]], str | None, list[dict[str, Any]]]:
        params = {
            "ownerid": owner_id,
            "layoutid": VERDO_LAYOUT_ID,
            "cid": cid,
            "category": "heat",
            "measure": measure,
            "contract": contract,
            "unit": unit,
            "active": active,
            "pagenumber": "1",
            "recordid": "0",
            "groupvalue": "",
            "inclusivefrom": start_iso,
            "exclusiveto": end_iso,
            "resolution": resolution,
            "culture": "da-DK",
        }
        status, text, final_url = await self._async_get(
            aio_session,
            f"{self.portal_url}listchartdata.ashx",
            params=params,
            retry_policy=retry_policy,
            step=f"forbrugsdata ({resolution}/{measure})",
        )
        if status in (401, 403):
            raise VerdoLoginError("Verdo-session udløbet under hentning af forbrugsdata")
        if status >= 400:
            raise VerdoError(f"HTTP {status} for {redact_url(final_url)[:120]}")
        try:
            payload = json.loads(text)
        except ValueError:
            if "/login" in final_url.lower():
                raise VerdoLoginError("Verdo-session udløbet — log ind igen")
            return ([], None, [])
        return parse_chart_response(payload)

    async def async_fetch(
        self,
        hass_session_or_none: aiohttp.ClientSession | date | None = None,
        today: date | None = None,
        *,
        first_sync: bool = False,
        include_prev_year_monthly: bool = False,
        cached_hourly_days: set[str] | None = None,
        retry_policy: RetryPolicy = _DEFAULT_VERDO_ASYNC_RETRY,
    ) -> dict[str, Any]:
        """Async keep-alive fetch using an ephemeral aiohttp session with post-auth cookies.

        Accepts either ``async_fetch(session_or_none, today, ...)`` or
        ``async_fetch(today, ...)`` for ``BackendAdapter`` ergonomics.
        """
        if isinstance(hass_session_or_none, date) and today is None:
            target_today = hass_session_or_none
            provided_session: aiohttp.ClientSession | None = None
        else:
            target_today = today if today is not None else datetime.now(CPH_TZ).date()
            provided_session = hass_session_or_none  # type: ignore[assignment]

        if not self.user_token:
            await asyncio.to_thread(self.login_password)

        owned_session: aiohttp.ClientSession | None = None
        if provided_session is not None:
            aio_session = provided_session
        else:
            jar = aiohttp.CookieJar()
            self._transfer_cookies_to_jar(jar)
            owned_session = aiohttp.ClientSession(cookie_jar=jar)
            aio_session = owned_session

        try:
            contracts = await self._async_list_heat_contracts(
                aio_session, retry_policy=retry_policy
            )
            chosen = self._select_contract(contracts)
            cid = chosen["cid"]
            contract = chosen["contract"]
            is_active = bool(chosen.get("active", True))
            active_flag = "1" if is_active else "0"
            await self._async_select_portal_contract(
                aio_session,
                cid=cid,
                contract=contract,
                active=is_active,
                retry_policy=retry_policy,
            )
            today_s = target_today.isoformat()

            # 1. Yearly totals
            yr_from = _cph_midnight_utc_iso(date(target_today.year - 2, 1, 1))
            yr_to = _cph_midnight_utc_iso(date(target_today.year + 1, 1, 1))
            yr_e_pts, yr_e_unit, yr_e_msgs = await self._async_fetch_chart(
                aio_session,
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="energy",
                unit="kWh",
                resolution="year",
                start_iso=yr_from,
                end_iso=yr_to,
                active=active_flag,
                retry_policy=retry_policy,
            )
            yr_v_pts, _, yr_v_msgs = await self._async_fetch_chart(
                aio_session,
                owner_id=VERDO_CONSUMPTION_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="volume",
                unit="m3",
                resolution="year",
                start_iso=yr_from,
                end_iso=yr_to,
                active=active_flag,
                retry_policy=retry_policy,
            )
            if _yearly_looks_unselected(yr_e_pts, yr_e_msgs, yr_v_pts, yr_v_msgs):
                await self._async_select_portal_contract(
                    aio_session,
                    cid=cid,
                    contract=contract,
                    active=is_active,
                    retry_policy=retry_policy,
                )
                yr_e_pts, yr_e_unit, yr_e_msgs = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_CONSUMPTION_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="energy",
                    unit="kWh",
                    resolution="year",
                    start_iso=yr_from,
                    end_iso=yr_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                yr_v_pts, _, yr_v_msgs = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_CONSUMPTION_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="volume",
                    unit="m3",
                    resolution="year",
                    start_iso=yr_from,
                    end_iso=yr_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                if _yearly_looks_unselected(yr_e_pts, yr_e_msgs, yr_v_pts, yr_v_msgs):
                    raise VerdoError(
                        "Verdo returnerede kun 0-værdier for energi og volumen uden 'nodata' "
                        "(varmekontrakten blev ikke valgt i portalsessionen)"
                    )

            yr_c_pts, yr_c_unit, _ = await self._async_fetch_chart(
                aio_session,
                owner_id=VERDO_COOLING_OWNER_ID,
                cid=cid,
                contract=contract,
                measure="cooling_degree",
                unit="kWh",
                resolution="year",
                start_iso=yr_from,
                end_iso=yr_to,
                active=active_flag,
                retry_policy=retry_policy,
            )

            # 2. Monthly totals
            mo_years = [target_today.year]
            if first_sync or include_prev_year_monthly or target_today.month <= 2:
                mo_years.append(target_today.year - 1)
            mo_e_raw: list[tuple[str, float, str | None]] = []
            mo_v_raw: dict[tuple[int, int], float] = {}
            mo_c_raw: dict[tuple[int, int], float] = {}
            mo_zero_e_pts = 0
            mo_zero_v_pts = 0
            for yr in mo_years:
                m_from = _cph_midnight_utc_iso(date(yr, 1, 1))
                m_to = _cph_midnight_utc_iso(date(yr + 1, 1, 1))
                pts_e, u_e, msg_e = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_CONSUMPTION_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="energy",
                    unit="kWh",
                    resolution="month",
                    start_iso=m_from,
                    end_iso=m_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                if _is_unselected_zero_chart(pts_e, msg_e, min_points=1):
                    mo_zero_e_pts += len(pts_e)
                for ident, val in pts_e:
                    mo_e_raw.append((ident, val, u_e))
                pts_v, _, msg_v = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_CONSUMPTION_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="volume",
                    unit="m3",
                    resolution="month",
                    start_iso=m_from,
                    end_iso=m_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                if _is_unselected_zero_chart(pts_v, msg_v, min_points=1):
                    mo_zero_v_pts += len(pts_v)
                for ident, val in pts_v:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and val > 0:
                        mo_v_raw[(dt.year, dt.month)] = val
                pts_c, c_u, _ = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_COOLING_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="cooling_degree",
                    unit="kWh",
                    resolution="month",
                    start_iso=m_from,
                    end_iso=m_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                yr_c_unit = yr_c_unit or c_u
                for ident, val in pts_c:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and 0 < val < 150:
                        mo_c_raw[(dt.year, dt.month)] = round(val, 2)

            # 3. Daily points (oldest-to-newest so newer months win boundary overlap)
            max_months = (
                VERDO_DAILY_RETENTION_MONTHS
                if first_sync
                else (3 if target_today.day <= 5 else 2)
            )
            daily_e_raw: dict[str, tuple[float, str | None]] = {}
            daily_m3: dict[str, float] = {}
            daily_cooling: dict[str, float] = {}
            daily_zero_e_pts = 0
            daily_zero_v_pts = 0
            detected_energy_unit: str | None = (
                yr_e_unit if (yr_e_pts and _energy_unit_factor(yr_e_unit)) else None
            )

            for offset in range(max_months - 1, -1, -1):
                m_yr, m_mo = _shift_month(target_today.year, target_today.month, -offset)
                d_from, d_to = _month_bounds(m_yr, m_mo)
                s_from = _cph_midnight_utc_iso(d_from)
                s_to = _cph_midnight_utc_iso(d_to)

                pts_de, u_de, msg_de = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_CONSUMPTION_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="energy",
                    unit="kWh",
                    resolution="week",
                    start_iso=s_from,
                    end_iso=s_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                if _is_unselected_zero_chart(pts_de, msg_de, min_points=1):
                    daily_zero_e_pts += len(pts_de)
                if pts_de and _energy_unit_factor(u_de):
                    detected_energy_unit = u_de
                for ident, val in pts_de:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and dt.date().isoformat() < today_s:
                        daily_e_raw[dt.date().isoformat()] = (val, u_de)

                pts_dv, _, msg_dv = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_CONSUMPTION_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="volume",
                    unit="m3",
                    resolution="week",
                    start_iso=s_from,
                    end_iso=s_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                if _is_unselected_zero_chart(pts_dv, msg_dv, min_points=1):
                    daily_zero_v_pts += len(pts_dv)
                for ident, val in pts_dv:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and dt.date().isoformat() < today_s:
                        daily_m3[dt.date().isoformat()] = round(val, 4)

                pts_dc, c_u, _ = await self._async_fetch_chart(
                    aio_session,
                    owner_id=VERDO_COOLING_OWNER_ID,
                    cid=cid,
                    contract=contract,
                    measure="cooling_degree",
                    unit="kWh",
                    resolution="week",
                    start_iso=s_from,
                    end_iso=s_to,
                    active=active_flag,
                    retry_policy=retry_policy,
                )
                yr_c_unit = yr_c_unit or c_u
                for ident, val in pts_dc:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and dt.date().isoformat() < today_s and 0 < val < 150:
                        daily_cooling[dt.date().isoformat()] = round(val, 2)

            energy_factor = _energy_unit_factor(detected_energy_unit) or 1.0
            has_direct_daily_energy = any(
                v > 0 and _energy_unit_factor(u) is not None for v, u in daily_e_raw.values()
            )
            has_direct_monthly_energy = any(
                v > 0 and _energy_unit_factor(u) is not None for _, v, u in mo_e_raw
            )
            if (
                not has_direct_daily_energy
                and not has_direct_monthly_energy
                and not any(v > 0 for v in daily_m3.values())
                and not mo_v_raw
                and (
                    max(mo_zero_e_pts, mo_zero_v_pts) >= 6
                    or max(daily_zero_e_pts, daily_zero_v_pts) >= 14
                )
            ):
                raise VerdoError(
                    "Verdo returnerede kun 0-værdier for energi og volumen uden 'nodata' "
                    "(varmekontrakten blev ikke valgt i portalsessionen)"
                )

            daily_kwh: dict[str, float] = {}
            monthly_energy: dict[int, dict[int, float]] = {}
            annual_energy: dict[str, int] = {}
            yr_c_map = {
                dt.year: val
                for ident, val in yr_c_pts
                if (dt := _ident_to_cph_datetime(ident)) and val > 0
            }

            if has_direct_daily_energy or has_direct_monthly_energy:
                energy_source = "direct"
                for ident, val, u in mo_e_raw:
                    dt = _ident_to_cph_datetime(ident)
                    fac = _energy_unit_factor(u) or energy_factor
                    if dt and val > 0:
                        monthly_energy.setdefault(dt.year, {})[dt.month] = round(val * fac, 2)
                for (yr, mo), m3_val in mo_v_raw.items():
                    if mo not in monthly_energy.get(yr, {}) and m3_val > 0:
                        cool_val = mo_c_raw.get((yr, mo))
                        if cool_val and cool_val > 0:
                            monthly_energy.setdefault(yr, {})[mo] = round(
                                m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 2
                            )
                yr_fac = _energy_unit_factor(yr_e_unit) or energy_factor
                for ident, val in yr_e_pts:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and val > 0:
                        annual_energy[str(dt.year)] = round(val * yr_fac)
                for ident, m3_val in yr_v_pts:
                    dt = _ident_to_cph_datetime(ident)
                    if dt and str(dt.year) not in annual_energy and m3_val > 0:
                        cool_val = yr_c_map.get(dt.year)
                        if cool_val and cool_val > 0:
                            annual_energy[str(dt.year)] = round(
                                m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K
                            )
                for day_s, (val, u) in daily_e_raw.items():
                    fac = _energy_unit_factor(u) or energy_factor
                    daily_kwh[day_s] = round(val * fac, 3)
                for day_s, m3_val in daily_m3.items():
                    if daily_kwh.get(day_s, 0.0) <= 0 and m3_val > 0:
                        cool_val = daily_cooling.get(day_s)
                        if cool_val and cool_val > 0:
                            daily_kwh[day_s] = round(
                                m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 3
                            )
            else:
                energy_source = "derived_from_m3_and_cooling"
                detected_energy_unit = detected_energy_unit or "kWh"
                for day_s, m3_val in daily_m3.items():
                    cool_val = daily_cooling.get(day_s)
                    if m3_val > 0 and cool_val and cool_val > 0:
                        daily_kwh[day_s] = round(
                            m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 3
                        )
                    elif m3_val == 0:
                        daily_kwh[day_s] = 0.0
                for (yr, mo), m3_val in mo_v_raw.items():
                    cool_val = mo_c_raw.get((yr, mo))
                    if m3_val > 0 and cool_val and cool_val > 0:
                        monthly_energy.setdefault(yr, {})[mo] = round(
                            m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 2
                        )
                for ident, m3_val in yr_v_pts:
                    dt = _ident_to_cph_datetime(ident)
                    cool_val = yr_c_map.get(dt.year) if dt else None
                    if dt and m3_val > 0 and cool_val and cool_val > 0:
                        annual_energy[str(dt.year)] = round(
                            m3_val * cool_val * WATER_HEAT_CAPACITY_KWH_PER_M3_K
                        )

            pos_kwh_months = {
                (yr, mo)
                for yr, mmap in monthly_energy.items()
                for mo, val in mmap.items()
                if val > 0
            }
            pos_m3_months = {ym for ym, val in mo_v_raw.items() if val > 0}
            for series, pos_months in ((daily_kwh, pos_kwh_months), (daily_m3, pos_m3_months)):
                by_month: dict[tuple[int, int], list[str]] = {}
                for day_s in list(series):
                    try:
                        ym = (int(day_s[:4]), int(day_s[5:7]))
                    except (ValueError, IndexError):
                        continue
                    by_month.setdefault(ym, []).append(day_s)
                for ym, mdays in by_month.items():
                    if ym in pos_months and all(series[d] <= 0 for d in mdays):
                        for d in mdays:
                            series.pop(d, None)

            all_days = sorted(set(daily_kwh) | set(daily_m3) | set(daily_cooling))
            nonzero_days = [
                d
                for d in all_days
                if daily_kwh.get(d, 0.0) > 0
                or daily_m3.get(d, 0.0) > 0
                or daily_cooling.get(d, 0.0) > 0
            ]
            last_active_day = max(nonzero_days) if nonzero_days else None
            if last_active_day is not None:
                all_days = [d for d in all_days if d <= last_active_day]
                daily_cooling = {d: v for d, v in daily_cooling.items() if d <= last_active_day}
            else:
                all_days = []
                daily_cooling = {}

            daily_rows: list[dict[str, Any]] = []
            for day_s in all_days:
                row: dict[str, Any] = {"date": day_s}
                if day_s in daily_kwh:
                    row["kwh"] = daily_kwh[day_s]
                if day_s in daily_m3:
                    row["m3"] = daily_m3[day_s]
                if "kwh" in row or "m3" in row:
                    daily_rows.append(row)

            # 4. Hourly consumption
            hr_limit = VERDO_HOURLY_FIRST_SYNC_DAYS if first_sync else VERDO_HOURLY_INCREMENTAL_DAYS
            hr_floor = (target_today - timedelta(days=VERDO_HOURLY_RETENTION_DAYS)).isoformat()
            cached = cached_hourly_days or set()
            candidate_days = [
                d for d in reversed(nonzero_days) if d >= hr_floor and d not in cached
            ][:hr_limit]

            hourly_intervals: list[dict[str, Any]] = []
            for day_s in sorted(candidate_days):
                d_obj = date.fromisoformat(day_s)
                h_from = _cph_midnight_utc_iso(d_obj)
                h_to = _cph_midnight_utc_iso(d_obj + timedelta(days=1))
                try:
                    if energy_source == "direct":
                        pts_h, u_h, _ = await self._async_fetch_chart(
                            aio_session,
                            owner_id=VERDO_CONSUMPTION_OWNER_ID,
                            cid=cid,
                            contract=contract,
                            measure="energy",
                            unit="kWh",
                            resolution="hour",
                            start_iso=h_from,
                            end_iso=h_to,
                            active=active_flag,
                            retry_policy=retry_policy,
                        )
                        h_fac = _energy_unit_factor(u_h) or energy_factor
                        for ident, val in pts_h:
                            dt = _ident_to_cph_datetime(ident)
                            if dt:
                                hourly_intervals.append(
                                    {"start": dt.isoformat(), "kwh": round(val * h_fac, 4)}
                                )
                    else:
                        cool_day = daily_cooling.get(day_s)
                        if not cool_day or cool_day <= 0:
                            continue
                        pts_h, _, _ = await self._async_fetch_chart(
                            aio_session,
                            owner_id=VERDO_CONSUMPTION_OWNER_ID,
                            cid=cid,
                            contract=contract,
                            measure="volume",
                            unit="m3",
                            resolution="hour",
                            start_iso=h_from,
                            end_iso=h_to,
                            active=active_flag,
                            retry_policy=retry_policy,
                        )
                        for ident, m3_val in pts_h:
                            dt = _ident_to_cph_datetime(ident)
                            if dt:
                                hourly_intervals.append(
                                    {
                                        "start": dt.isoformat(),
                                        "kwh": round(
                                            m3_val * cool_day * WATER_HEAT_CAPACITY_KWH_PER_M3_K, 4
                                        ),
                                    }
                                )
                except VerdoError as err:
                    if getattr(err, "is_timeout", False) or (
                    err.__cause__ is not None and _is_timeout_error(err.__cause__)
                ):
                        _LOGGER.warning(
                            "Verdo async hourly chart timed out on %s; keeping %d intervals",
                            day_s,
                            len(hourly_intervals),
                        )
                        break
                    raise

            monthly_cooling: dict[int, dict[int, float]] = {}
            for (yr, mo), val in mo_c_raw.items():
                monthly_cooling.setdefault(yr, {})[mo] = val
            annual_cooling: dict[str, float] = {}
            for ident, val in yr_c_pts:
                dt = _ident_to_cph_datetime(ident)
                if dt and 0 < val < 150:
                    annual_cooling[str(dt.year)] = round(val, 2)

            return {
                "contract_meta": {"cid": cid, "contract": contract},
                "daily_rows": daily_rows,
                "daily_cooling": daily_cooling,
                "monthly_energy": monthly_energy,
                "annual_energy": annual_energy,
                "monthly_cooling": monthly_cooling,
                "annual_cooling": annual_cooling,
                "hourly_intervals": hourly_intervals,
                "energy_unit": detected_energy_unit or "kWh",
                "energy_source": energy_source,
                "cooling_unit": yr_c_unit or "°C",
                "requests": self.requests,
            }
        finally:
            if owned_session is not None and not owned_session.closed:
                await owned_session.close()
