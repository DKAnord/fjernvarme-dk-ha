"""Pure-Python client and MitID authenticator for Forsyning Online (365Portal).

Supports both username + password (JWT with automatic daily sync) and MitID
(via Nets eID Broker, same broker flow as Verdo Selvbetjening).  Because each
Forsyning Online utility dynamically renders its pages via ``/api/relay/page``,
the client runs a bounded 5-stage fallback discovery crawler that strictly
filters out drinking-water / wastewater series and emits a 100% PII-free
``probe_log`` (plus compact Markdown ``summary_text``) suitable for diagnostics
and issue #155 verification feedback.
"""

from __future__ import annotations

import base64
import binascii
import csv
import calendar
from collections import Counter
from datetime import date, datetime, timedelta
import gzip
import html as html_mod
import io
import json
import logging
import math
import re
import time
from typing import Any, Callable
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urljoin, urlparse
import zlib

from bs4 import BeautifulSoup

from ..mitid_browserclient.BrowserClient import BrowserClient
from ..util import redact_url, validate_public_https_url
from .base import BackendAuthError, BackendError
from .http_resilience import strip_cross_origin_request_headers
from .kmd_mitid_auth import (
    MAX_RESPONSE_BYTES,
    UrllibSession,
    _form_action_url,
    _form_payload,
    _is_auto_post_form,
    _is_timeout_error,
    _qr_to_svg,
    poll_mitid_once,
    translate_mitid_start_error,
)
from .parsing import CPH_TZ, energy_to_kwh_factor, parse_danish_number, parse_timestamp_cph

_LOGGER = logging.getLogger(__name__)

FORSYNINGONLINE_API_BASE = "https://api-forsyningonline.azurewebsites.net/api"
FORSYNINGONLINE_ORIGIN = "https://forsyningonline.dk"
FORSYNINGONLINE_DEFAULT_URL = "https://forsyningonline.dk/guldborgsund/login"
DEFAULT_FORSYNINGONLINE_TIMEOUT = 30

PAGE_ID_DEFAULT = "00000000-4ad4-431b-b678-d25c7124fe37"
PAGE_ID_MENU = "11111111-4ad4-431b-b678-d25c7124fe37"
PAGE_ID_SETTINGS = "22222222-4ad4-431b-b678-d25c7124fe37"

MAX_RELAY_REQUESTS = 30
MAX_PAGES_SEEN = 16
MAX_MENU_LABELS = 25
MAX_SKIPPED_LABELS = 15
MAX_SUMMARY_CHARS = 2400

ELEMENT_TYPE_NAMES: dict[int, str] = {
    0: "unknown",
    1: "container",
    2: "button",
    3: "input",
    4: "form",
    5: "text",
    6: "chart",
    7: "table",
    8: "section",
    9: "page",
    10: "menu",
    11: "list",
    12: "tabs",
    13: "timeline",
    14: "widgetNavigation",
    15: "confirm",
    16: "modal",
    17: "file",
    18: "wizard",
    19: "pagination",
    20: "signature",
    21: "numpad",
    22: "scanner",
    23: "logout",
    24: "settings",
    25: "footer",
    26: "refresh",
    27: "condition",
    28: "geolocation",
}

_FO_ALLOWED_HOSTS: tuple[str, ...] = (
    ".forsyningonline.dk",
    "forsyningonline.dk",
    "api-forsyningonline.azurewebsites.net",
    ".netseidbroker.dk",
    ".mitid.dk",
)

# Strict heat vs. water/non-heat keyword filters.
_WATER_OR_NON_HEAT_RE = re.compile(
    r"(?<!\w)(?:vand(?:forbrug|måler|aflæsning|værk|forsyning|afledning|regning)?|"
    r"drikkevand|brugsvand|koldt\s*vand|spildevand|regnvand|kloak|"
    r"affald|renovation|dagrenovation|genbrug|naturgas|bygas|elektricitet|"
    r"el-forbrug|elforbrug|faktura|fakturaer|regning|regninger|betaling|betalings|"
    r"betalingsservice|indbetaling|besked|beskeder|postkasse|profil|kontakt|"
    r"kontaktoplysning\w*|mine\s+oplysninger|oplysninger|stamdata|kundedata|tilmeld\w*|"
    r"log\s*ud|logout|indstilling|indstillinger|flyt|flytning|ejerskifte|samtykke|"
    r"gdpr|privatliv|meddelelse|abonnement|opkrævning)(?!\w)|\bel\s+(?:forbrug|måler|aftale)",
    re.IGNORECASE,
)
_WATER_ONLY_SERIES_RE = re.compile(
    r"(?<!\w)(?:vand(?:forbrug|måler|aflæsning|værk|forsyning)?|"
    r"drikkevand|spildevand|koldt\s*vand|kloak|regnvand)(?!\w)",
    re.IGNORECASE,
)
_HEAT_RE = re.compile(
    r"(?:fjernvarme|varmeværk|varme|kwh|mwh|gigajoule|\bgj\b|afkøl|fremløb|retur|"
    r"gennemstrøm|varmeforbrug|varmemåler)",
    re.IGNORECASE,
)
_GENERIC_CONSUMPTION_RE = re.compile(
    r"(?:forbrug|aflæsning|måler|overblik|graf|historik|data|statistik|oversigt)",
    re.IGNORECASE,
)
_PERIOD_ONLY_RE = re.compile(
    r"(?<!\w)(?:år|års|year|måned|måneder|month|døgn|dag|dage|day|uge|uger|week|time|timer|hour)(?!\w)",
    re.IGNORECASE,
)
_PERIOD_BTN_RE = re.compile(
    r"(?<!\w)(?:år|års|year|måned|måneder|month|døgn|dag|dage|day|uge|uger|week|"
    r"time|timer|hour|kwh|mwh|gj|m3|m³|afkøling|temperatur|forrige|næste)(?!\w)",
    re.IGNORECASE,
)

# Month lookups (Danish + English short/full names).
_MONTH_MAP: dict[str, int] = {
    "jan": 1, "januar": 1, "january": 1,
    "feb": 2, "februar": 2, "february": 2,
    "mar": 3, "marts": 3, "march": 3,
    "apr": 4, "april": 4,
    "maj": 5, "may": 5,
    "jun": 6, "juni": 6, "june": 6,
    "jul": 7, "juli": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "okt": 10, "oktober": 10, "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_MONTH_KEYS_SHORT = (
    "Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"
)
_HTML_SUP3_RE = re.compile(r"<\s*sup\s*>\s*3\s*</\s*sup\s*>", re.IGNORECASE)
_HTML_SUP2_RE = re.compile(r"<\s*sup\s*>\s*2\s*</\s*sup\s*>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{6,}\b")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-æøåÆØÅ]+@[A-Za-z0-9.\-æøåÆØÅ]+\.[A-Za-z]{2,}")
_CPR_RE = re.compile(r"(?<!\d)(?:0[1-9]|[12]\d|3[01])(?:0[1-9]|1[0-2])\d{2}[-–— ]?\d{4}(?!\d)")
_GSRN_RE = re.compile(r"(?<!\d)57\d{16}(?!\d)")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+45[.\- ]?|0045[.\- ]?)?(?:[2-9]\d[.\- ]\d{2}[.\- ]\d{2}[.\- ]\d{2}|[2-9]\d{3}[.\- ]\d{4}|[2-9]\d{7})(?!\d)"
)
_LONG_DIGITS_RE = re.compile(r"(?<!\d)\d{5,}(?!\d)")
_URL_RE = re.compile(r"https?://[^\s\"'<>)]+", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(20[12]\d)\b")
_WEEKDAY_PREFIX_RE = re.compile(
    r"^(?:mandag|tirsdag|onsdag|torsdag|fredag|lørdag|søndag|man|tir|ons|tor|fre|lør|søn)\.?\s+",
    re.IGNORECASE,
)
_RANGE_SEP_RE = re.compile(r"\s+(?:[-–—]|til)\s+", re.IGNORECASE)
_ISO_DT_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})(?::\d{2})?")
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_YM_RE = re.compile(r"^(\d{4})-(\d{2})$")
_DK_DT_RE = re.compile(
    r"^(\d{1,2})[./\-](\d{1,2})[./\-](\d{4})\s+(?:kl\.?\s*)?(\d{1,2}):(\d{2})"
    r"(?::\d{2})?(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{1,2}:\d{2}(?::\d{2})?)?$",
    re.IGNORECASE,
)
_DK_DATE_RE = re.compile(r"^(\d{1,2})[./\-](\d{1,2})[./\-](\d{2,4})$")
_DK_MM_YYYY_RE = re.compile(r"^(\d{1,2})[./\-](20[12]\d)$")
_DK_SHORT_DAY_RE = re.compile(r"^(\d{1,2})[./\-](\d{1,2})\.?$")
_DK_DAY_MONTH_RE = re.compile(
    r"^(\d{1,2})\.?\s+([A-Za-zæøåÆØÅ]{3,12})\.?(?:\s+(20[12]\d|\d{2}))?$"
)
_YEAR_MONTH_RE = re.compile(r"^(20[12]\d)\s*[-–—/\s]\s*([A-Za-zæøåÆØÅ]{3,12})\.?$")
_MONTH_YEAR_RE = re.compile(r"^([A-Za-zæøåÆØÅ]{3,12})\.?\s*[-–—/\s']?\s*['’]?(20[12]\d|\d{2})$")
_MONTH_ONLY_RE = re.compile(r"^([A-Za-zæøåÆØÅ]{3,12})\.?$")
_HOUR_ONLY_RE = re.compile(
    r"^(?:kl\.?\s*)?(\d{1,2})(?::(\d{2})(?::\d{2})?)?(?:\s*[-–—]\s*(?:kl\.?\s*)?\d{1,2}(?::\d{2}(?::\d{2})?)?)?$",
    re.IGNORECASE,
)
_YEAR_ONLY_RE = re.compile(r"^(?:år\s+)?(20[12]\d)\*?$", re.IGNORECASE)
_DAY_ONLY_RE = re.compile(r"^(?:d\.?\s*)?(\d{1,2})\.?$", re.IGNORECASE)
_META_REFRESH_RE = re.compile(
    r"""http-equiv\s*=\s*["']?refresh["']?[^>]+content\s*=\s*["']\d+\s*;\s*URL\s*=\s*['"]?([^'">\s]+)""",
    re.IGNORECASE,
)
_OIDC_POST_FIELDS = {"code", "state", "id_token", "session_state", "SAMLResponse"}
_UNIT_IN_TEXT_RE = re.compile(
    r"(?<!\w)(gwh|mwh|kwh|wh|gj|mj|m\s*3|m³|°\s*c|degc)(?!\w)",
    re.IGNORECASE,
)
_UNSET: Any = object()
_XSSI_PREFIX_RE = re.compile(r"^\)\]\}'\,?\r?\n")


class ForsyningOnlineError(BackendError):
    """Base error for Forsyning Online (365Portal) communication."""

    def __init__(self, message: str = "", *, is_timeout: bool = False) -> None:
        super().__init__(message)
        self.is_timeout = is_timeout


class ForsyningOnlineLoginError(ForsyningOnlineError, BackendAuthError):
    """Raised when Forsyning Online login or session refresh fails."""


def _validate_fo_url(url: str, *, extra_hosts: tuple[str, ...] = ()) -> str:
    allowed = tuple(h for h in (*_FO_ALLOWED_HOSTS, *extra_hosts) if h)
    validated = validate_public_https_url(url, allow_hosts=allowed)
    if not validated:
        raise ForsyningOnlineLoginError(
            f"Blokerede usikker Forsyning Online-adresse: {redact_url(url)[:120]}"
        )
    return validated


class _FORedirectHandler(urllib.request.HTTPRedirectHandler):
    """HTTPS-only redirect handler enforcing public destinations."""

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


class ForsyningOnlineSession(UrllibSession):
    """UrllibSession configured for Forsyning Online + Nets eID Broker."""

    def __init__(self, *, timeout: int = DEFAULT_FORSYNINGONLINE_TIMEOUT) -> None:
        super().__init__(
            redirect_handler=_FORedirectHandler(),
            default_timeout=timeout,
        )


def normalize_forsyningonline_url(raw: str | None) -> str:
    """Normalize a Forsyning Online portal URL (public HTTPS only)."""
    text = str(raw or "").strip()
    if not text:
        return FORSYNINGONLINE_DEFAULT_URL
    if "://" not in text:
        text = f"https://{text.lstrip('/')}"
    validated = validate_public_https_url(text)
    if not validated:
        raise ForsyningOnlineError(
            f"Ugyldig Forsyning Online-portaladresse (kun offentlig HTTPS understøttes): {redact_url(raw)}"
        )
    parsed = urlparse(validated)
    host = (parsed.hostname or "").lower()
    if host != "forsyningonline.dk" and not host.endswith(".forsyningonline.dk"):
        raise ForsyningOnlineError(
            "Portaladressen skal pege på forsyningonline.dk"
        )
    path = parsed.path or "/guldborgsund/login"
    return f"https://{parsed.netloc}{path}"


def extract_forsyningonline_prefix(
    portal_url: str | None,
    explicit_prefix: str | None = None,
) -> str:
    """Extract the utility route prefix (e.g. ``guldborgsund``) from URL or override."""
    if explicit_prefix and str(explicit_prefix).strip():
        return re.sub(r"[^a-z0-9\-_]", "", str(explicit_prefix).strip().lower())
    parsed = urlparse(str(portal_url or FORSYNINGONLINE_DEFAULT_URL))
    parts = [p for p in (parsed.path or "").split("/") if p]
    skip = {"login", "home", "callback", "assignuser", "forgot-password", "admin"}
    for part in parts:
        clean = part.strip().lower()
        if clean and clean not in skip:
            return re.sub(r"[^a-z0-9\-_]", "", clean)
    return "guldborgsund"


def _strip_html(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw)
    s = _HTML_SUP3_RE.sub("³", s)
    s = _HTML_SUP2_RE.sub("²", s)
    text = html_mod.unescape(_HTML_TAG_RE.sub(" ", s))
    return re.sub(r"\s+", " ", text).strip()


def _mask_p_safe(raw: str, *, max_len: int = 24) -> str:
    """Replace letters with 'A' and digits with 'N' so unknown text can never leak PII."""
    s = re.sub(r"[A-Za-zæøåÆØÅäöüßÄÖÜ]+", "A", raw)
    s = re.sub(r"\d", "N", s)
    return re.sub(r"\s+", " ", s).strip()[:max_len]


def _sanitize_label(raw: Any, pii_literals: list[str], *, max_len: int = 80) -> str:
    """Strip HTML, session PII literals, UUIDs, emails, phones, CPRs, GSRNs, and long numbers."""
    text = _strip_html(raw)
    if not text:
        return ""
    for lit in pii_literals:
        if lit and len(lit) >= 3:
            text = re.sub(re.escape(lit), "<pii>", text, flags=re.IGNORECASE)
    text = _URL_RE.sub(lambda m: f"{urlparse(m.group(0)).hostname or ''}/...", text)
    text = _JWT_RE.sub("<jwt>", text)
    text = _EMAIL_RE.sub("<email>", text)
    text = _UUID_RE.sub("<guid>", text)
    text = _GSRN_RE.sub("<gsrn>", text)
    text = _CPR_RE.sub("<cpr>", text)
    text = _PHONE_RE.sub("<phone>", text)
    text = _LONG_DIGITS_RE.sub("<num>", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def _format_x_mask(sample: str) -> str:
    """Convert a chart/table x-axis label into a PII-proof structural mask."""
    s = _strip_html(sample)
    if not s:
        return ""
    s_no_wd = _WEEKDAY_PREFIX_RE.sub("", s).strip()
    parts = _RANGE_SEP_RE.split(s_no_wd)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        p0, p1 = parts[0].strip(), parts[1].strip()
        if ":" in p0 and ":" in p1 and _HOUR_ONLY_RE.match(s_no_wd):
            return "HH:mm-HH:mm"
        if _ISO_DATE_RE.match(p0) and _ISO_DATE_RE.match(p1):
            return "YYYY-MM-DD-YYYY-MM-DD"
        if _DK_DATE_RE.match(p0) and _DK_DATE_RE.match(p1):
            return "DD-MM-YYYY-DD-MM-YYYY"
    if _ISO_DT_RE.match(s_no_wd):
        return "YYYY-MM-DDTHH:mm"
    if _ISO_DATE_RE.match(s_no_wd):
        return "YYYY-MM-DD"
    if _ISO_YM_RE.match(s_no_wd):
        return "YYYY-MM"
    if _DK_DT_RE.match(s_no_wd):
        return "DD-MM-YYYY HH:mm"
    if _DK_DATE_RE.match(s_no_wd):
        return "DD-MM-YYYY"
    if _DK_MM_YYYY_RE.match(s_no_wd):
        return "MM-YYYY"
    if _DK_SHORT_DAY_RE.match(s_no_wd):
        return "DD-MM" if "-" in s_no_wd else "DD/MM"
    if _YEAR_ONLY_RE.match(s_no_wd):
        return "YYYY"
    m_dm = _DK_DAY_MONTH_RE.match(s_no_wd)
    if m_dm and m_dm.group(2).lower() in _MONTH_MAP:
        return "D. MMM YYYY" if m_dm.group(3) else "D. MMM"
    m_ym = _YEAR_MONTH_RE.match(s_no_wd)
    if m_ym and m_ym.group(2).lower() in _MONTH_MAP:
        return "YYYY MMM"
    m_my = _MONTH_YEAR_RE.match(s_no_wd)
    if m_my and m_my.group(1).lower() in _MONTH_MAP:
        return "MMM YYYY"
    if _MONTH_ONLY_RE.match(s_no_wd) and s_no_wd.rstrip(".").lower() in _MONTH_MAP:
        return "MMM"
    if ":" in s_no_wd and _HOUR_ONLY_RE.match(s_no_wd):
        return "HH:mm-HH:mm" if ("-" in s_no_wd or "–" in s_no_wd or "—" in s_no_wd) else "HH:mm"
    m_day = _DAY_ONLY_RE.match(s_no_wd)
    if m_day:
        return "D" if len(m_day.group(1)) == 1 else "DD"
    return _mask_p_safe(s, max_len=24)


def _mask_val_format(raw_text: str) -> str:
    """Return a 100% PII-free structural mask describing a table value cell."""
    s = _strip_html(raw_text)
    if not s:
        return "empty"
    has_unit = bool(_UNIT_IN_TEXT_RE.search(s))
    s_num = re.sub(r"\(\s*\)", "", _UNIT_IN_TEXT_RE.sub("", s)).strip()
    if parse_danish_number(s_num, allow_negative=True) is not None:
        return "num+unit" if has_unit else "num"
    return _mask_p_safe(s, max_len=20)


def _extract_cell_text(cell: Any, _depth: int = 0) -> str:
    """Extract visible text from a 365Portal table cell (supports nested content[] elements)."""
    if _depth > 6 or cell is None or isinstance(cell, bool):
        return ""
    if isinstance(cell, (int, float)):
        return str(cell)
    if isinstance(cell, str):
        return _strip_html(cell)
    if isinstance(cell, list):
        parts: list[str] = []
        for item in cell[:12]:
            txt = _extract_cell_text(item, _depth + 1)
            if txt and (not parts or parts[-1] != txt):
                parts.append(txt)
        return " ".join(parts).strip()
    if isinstance(cell, dict):
        parts = []
        val_txt = _strip_html(cell.get("value")) if cell.get("value") is not None else ""
        if val_txt:
            parts.append(val_txt)
        else:
            for fk in ("text", "label", "title", "value1", "value2"):
                raw_f = cell.get(fk)
                if raw_f is not None and not isinstance(raw_f, bool):
                    ftxt = _strip_html(raw_f)
                    if ftxt:
                        parts.append(ftxt)
                        if fk != "value1":
                            break
        content = cell.get("content")
        if isinstance(content, list):
            for child in content[:12]:
                ctxt = _extract_cell_text(child, _depth + 1)
                if ctxt and (not parts or parts[-1] != ctxt):
                    parts.append(ctxt)
        elif isinstance(content, dict):
            ctxt = _extract_cell_text(content, _depth + 1)
            if ctxt and (not parts or parts[-1] != ctxt):
                parts.append(ctxt)
        return " ".join(parts).strip()
    return ""


def _extract_table_cells(row: Any, headers: list[str]) -> list[Any]:
    """Normalize a 365Portal table row into an ordered list of cell objects."""
    if isinstance(row, list):
        return row
    if not isinstance(row, dict):
        return []
    for k in ("data", "cells", "columns", "values", "content"):
        cand = row.get(k)
        if isinstance(cand, list):
            return cand
    if headers and any(h in row for h in headers):
        return [row.get(h) for h in headers]
    return []


def _describe_row_shape(row: Any) -> str:
    """Return a 100% PII-free structural description of rows[0] (keys, length, elementType ints)."""
    _SAFE_ROW_KEYS = ("data", "cells", "columns", "values", "content", "rows")
    if isinstance(row, list):
        return f"list[{len(row)}]"
    if not isinstance(row, dict):
        return type(row).__name__
    for rk in _SAFE_ROW_KEYS:
        cells = row.get(rk)
        if isinstance(cells, list):
            if not cells:
                return f"{rk}[0]"
            c0 = cells[0]
            if isinstance(c0, dict):
                has_val = bool(c0.get("value") is not None and _strip_html(c0.get("value")))
                content = c0.get("content")
                if isinstance(content, list) and content:
                    ets = sorted(
                        {
                            str(ch.get("elementType"))
                            for ch in content[:6]
                            if isinstance(ch, dict)
                            and isinstance(ch.get("elementType"), int)
                            and not isinstance(ch.get("elementType"), bool)
                        }
                    )
                    et_tag = f"et={','.join(ets)}" if ets else "obj"
                    prefix = "val+" if has_val else ""
                    return f"{rk}[{len(cells)}]:{prefix}content[{et_tag}]"
                if has_val:
                    return f"{rk}[{len(cells)}]:val"
                ckeys = sorted(
                    k for k in c0.keys() if isinstance(k, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,18}", k)
                )[:4]
                return f"{rk}[{len(cells)}]:{{{','.join(ckeys)}}}" if ckeys else f"{rk}[{len(cells)}]:dict"
            return f"{rk}[{len(cells)}]:{type(c0).__name__}"
    safe_keys = sorted(
        k for k in row.keys() if isinstance(k, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,18}", k)
    )[:5]
    return f"keys={','.join(safe_keys)}" if safe_keys else "dict"


def _parse_form_date(raw: Any) -> tuple[date | None, str]:
    """Parse a 365Portal form date input value and return ``(date, fmt_tag)``."""
    if raw is None or isinstance(raw, bool):
        return (None, "dd-mm-yyyy")
    s = _strip_html(raw)
    if not s:
        return (None, "dd-mm-yyyy")
    m = _ISO_DT_RE.match(s)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return (d, "iso_dt")
        except ValueError:
            return (None, "iso_dt")
    m = _ISO_DATE_RE.match(s)
    if m:
        try:
            return (date(int(m.group(1)), int(m.group(2)), int(m.group(3))), "iso")
        except ValueError:
            return (None, "iso")
    m = _DK_DT_RE.match(s)
    if m:
        try:
            return (date(int(m.group(3)), int(m.group(2)), int(m.group(1))), "dk_dt")
        except ValueError:
            return (None, "dk_dt")
    m = _DK_DATE_RE.match(s)
    if m:
        dd, mm, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        yyyy = yy + 2000 if yy < 100 else yy
        try:
            sep = "." if "." in s else ("/" if "/" in s else "-")
            return (date(yyyy, mm, dd), f"dd{sep}mm{sep}yyyy")
        except ValueError:
            return (None, "dd-mm-yyyy")
    return (None, "dd-mm-yyyy")


def _format_form_date(d: date, fmt_tag: str, template_raw: str = "") -> str:
    """Format a ``date`` to match the server's form ``Dato`` input format."""
    if fmt_tag == "iso_dt":
        tail = template_raw[10:] if isinstance(template_raw, str) and len(template_raw) > 10 else "T00:00:00"
        return f"{d.isoformat()}{tail}"
    if fmt_tag == "iso":
        return d.isoformat()
    if fmt_tag == "dk_dt":
        m = re.search(r"\s+\d{1,2}:\d{2}(?::\d{2})?", str(template_raw or ""))
        tail = m.group(0) if m else " 00:00"
        return f"{d.day:02d}-{d.month:02d}-{d.year:04d}{tail}"
    if fmt_tag == "dd.mm.yyyy":
        return f"{d.day:02d}.{d.month:02d}.{d.year:04d}"
    if fmt_tag == "dd/mm/yyyy":
        return f"{d.day:02d}/{d.month:02d}/{d.year:04d}"
    return f"{d.day:02d}-{d.month:02d}-{d.year:04d}"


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
    timeout: int = DEFAULT_FORSYNINGONLINE_TIMEOUT,
    max_hops: int = 12,
    stop_if: Callable[[Any], bool] | None = None,
    allowed_hosts: tuple[str, ...] = (),
) -> Any:
    """Follow meta-refreshes and auto-submitting OIDC GET/POST forms."""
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
            refresh_url = _validate_fo_url(refresh_url, extra_hosts=hop_hosts)
            cur = session.get(refresh_url, headers={"Referer": cur_url}, timeout=timeout)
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
                action = _validate_fo_url(action, extra_hosts=hop_hosts)
                cur = session.get(
                    action, params=payload, headers={"Referer": cur_url}, timeout=timeout
                )
                cur.raise_for_status()
                followed = True
                break
            if method == "post" and _is_auto_post_form(form) and (
                _OIDC_POST_FIELDS.intersection(payload.keys())
            ):
                action = _validate_fo_url(action, extra_hosts=hop_hosts)
                cur = session.post(
                    action, data=payload, headers={"Referer": cur_url}, timeout=timeout
                )
                cur.raise_for_status()
                followed = True
                break
        if not followed:
            return cur
    return cur


def _extract_callback_code(url: str) -> str:
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    if host != "forsyningonline.dk" and not host.endswith(".forsyningonline.dk"):
        return ""
    qs = parse_qs(parsed.query)
    codes = qs.get("code") or []
    return str(codes[0]).strip() if codes and str(codes[0]).strip() else ""


def _resp_status(resp: Any) -> int:
    try:
        return int(getattr(resp, "status_code", 0) or 0)
    except (TypeError, ValueError):
        return 0


def _decode_resp_json(resp: Any) -> tuple[Any, dict[str, Any]]:
    """Decode JSON safely (BOM, gzip/deflate, XSSI prefix, double-encoded JSON) with shape metadata."""
    status = _resp_status(resp)
    hdrs_raw = getattr(resp, "headers", None)
    if hdrs_raw is not None and hasattr(hdrs_raw, "items"):
        hdrs = {str(k).lower(): str(v) for k, v in hdrs_raw.items()}
    else:
        hdrs = {}
    content_type = hdrs.get("content-type", "").lower()
    content_encoding = hdrs.get("content-encoding", "").lower()
    if "json" in content_type:
        ct = "json"
    elif "html" in content_type:
        ct = "html"
    elif "text/" in content_type:
        ct = "text"
    elif not content_type:
        ct = "empty"
    else:
        ct = "other"

    content = getattr(resp, "content", None)
    raw_text = getattr(resp, "text", "") or ""
    decompressed: str | None = None
    had_bom = False
    unwrapped_str = False
    body_len = len(content) if isinstance(content, (bytes, bytearray)) else len(str(raw_text))
    meta: dict[str, Any] = {
        "ct": ct,
        "body_len": body_len,
        "decompressed": None,
        "had_bom": False,
        "unwrapped_str": False,
        "json_type": "empty",
    }

    if isinstance(content, (bytes, bytearray)):
        raw_bytes = bytes(content)
        if "gzip" in content_encoding or raw_bytes[:2] == b"\x1f\x8b":
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(raw_bytes)) as gz:
                    inflated = gz.read(MAX_RESPONSE_BYTES + 1)
            except (OSError, EOFError, zlib.error):
                meta["json_type"] = "invalid_json"
                return (None, meta)
            if len(inflated) > MAX_RESPONSE_BYTES:
                meta["json_type"] = "too_large"
                return (None, meta)
            text = inflated.decode("utf-8-sig", errors="replace")
            decompressed = "gzip"
            if inflated[:3] == b"\xef\xbb\xbf":
                had_bom = True
        elif "deflate" in content_encoding:
            try:
                decomp = zlib.decompressobj()
                inflated = decomp.decompress(raw_bytes, MAX_RESPONSE_BYTES + 1)
                if len(inflated) <= MAX_RESPONSE_BYTES:
                    inflated += decomp.flush()
            except zlib.error:
                try:
                    decomp = zlib.decompressobj(-zlib.MAX_WBITS)
                    inflated = decomp.decompress(raw_bytes, MAX_RESPONSE_BYTES + 1)
                    if len(inflated) <= MAX_RESPONSE_BYTES:
                        inflated += decomp.flush()
                except zlib.error:
                    meta["json_type"] = "invalid_json"
                    return (None, meta)
            if len(inflated) > MAX_RESPONSE_BYTES or decomp.unconsumed_tail:
                meta["json_type"] = "too_large"
                return (None, meta)
            text = inflated.decode("utf-8-sig", errors="replace")
            decompressed = "deflate"
            if inflated[:3] == b"\xef\xbb\xbf":
                had_bom = True
        elif raw_bytes[:3] == b"\xef\xbb\xbf":
            text = raw_bytes.decode("utf-8-sig", errors="replace")
            had_bom = True
        else:
            text = raw_text if raw_text else raw_bytes.decode("utf-8", errors="replace")
    else:
        text = str(raw_text)

    if text.startswith("\ufeff"):
        had_bom = True
        text = text.lstrip("\ufeff")
    text = _XSSI_PREFIX_RE.sub("", text, count=1)

    meta["decompressed"] = decompressed
    meta["had_bom"] = had_bom

    if not text.strip():
        if status != 204 and content is None:
            try:
                data = resp.json()
            except Exception:  # noqa: BLE001
                return (None, meta)
        else:
            return (None, meta)
    else:
        try:
            data = json.loads(text)
        except ValueError:
            meta["json_type"] = "invalid_json"
            return (None, meta)

    if isinstance(data, str) and data.strip()[:1] in ("{", "["):
        try:
            inner = json.loads(data)
        except ValueError:
            inner = None
        if isinstance(inner, (dict, list)):
            data = inner
            unwrapped_str = True

    meta["unwrapped_str"] = unwrapped_str
    if data is None:
        meta["json_type"] = "null"
    elif isinstance(data, dict):
        meta["json_type"] = "dict"
    elif isinstance(data, list):
        meta["json_type"] = "list"
    elif isinstance(data, str):
        meta["json_type"] = "str"
    else:
        meta["json_type"] = "scalar"
    return (data, meta)


def _resp_json(resp: Any) -> Any:
    data, _ = _decode_resp_json(resp)
    return data


def _normalize_locations(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        guid = str(item.get("locationGuid") or item.get("customerLocationId") or "").strip()
        if not guid:
            continue
        raw_rel = item.get("relationId")
        out.append(
            {
                "locationGuid": guid,
                "relationId": "" if raw_rel is None else str(raw_rel).strip(),
                "rawRelationId": raw_rel,
                "utilityName": _strip_html(item.get("utilityName") or ""),
                "description": _strip_html(item.get("description") or ""),
                "status": item.get("status"),
            }
        )
    return out


class ForsyningOnlineMitIDAuthenticator:
    """Pure-Python MitID + Nets eID Broker authenticator for Forsyning Online."""

    def __init__(
        self,
        portal_url: str = FORSYNINGONLINE_DEFAULT_URL,
        *,
        api_base: str = FORSYNINGONLINE_API_BASE,
        prefix: str | None = None,
        location_guid: str | None = None,
        timeout: int = DEFAULT_FORSYNINGONLINE_TIMEOUT,
    ) -> None:
        self.portal_url = normalize_forsyningonline_url(portal_url)
        self.api_base = api_base.rstrip("/")
        self.prefix = extract_forsyningonline_prefix(self.portal_url, prefix)
        self.location_guid = str(location_guid or "").strip() or None
        self.timeout = timeout
        self.session = ForsyningOnlineSession(timeout=timeout)
        self.mitid_client: BrowserClient | None = None
        self._signin_url: str = ""
        self._signin_referer: str = ""
        self._signin_payload: dict[str, str] = {}
        self._qr_cache: dict[str, Any] = {}

    def start_session(self, portal_url: str, mitid_username: str) -> None:
        """Start Nets eID Broker -> MitID APP session for Forsyning Online."""
        if portal_url:
            self.portal_url = normalize_forsyningonline_url(portal_url)
            self.prefix = extract_forsyningonline_prefix(self.portal_url, None)
        try:
            r_broker = self.session.post(
                f"{self.api_base}/idp/broker/get",
                json={
                    "redirecttype": 0,
                    "origin": FORSYNINGONLINE_ORIGIN,
                    "prefix": self.prefix,
                    "service": "mitid",
                },
                headers={"Origin": FORSYNINGONLINE_ORIGIN, "Accept": "application/json"},
                timeout=self.timeout,
            )
            r_broker.raise_for_status()
        except Exception as err:
            if _is_timeout_error(err):
                raise ForsyningOnlineError(
                    f"Forsyning Online timeout ved MitID-opstart — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            raise ForsyningOnlineLoginError("Kunne ikke hente MitID-broker fra Forsyning Online") from None

        broker_data = _resp_json(r_broker)
        broker_url = str((broker_data or {}).get("url") or "").strip() if isinstance(broker_data, dict) else ""
        if not broker_url:
            raise ForsyningOnlineLoginError("Forsyning Online returnerede intet MitID-loginlink")
        broker_url = _validate_fo_url(broker_url)

        try:
            r1 = self.session.get(broker_url, timeout=self.timeout)
            r1.raise_for_status()
            r_mitid = _follow_redirects_and_forms(
                self.session,
                r1,
                timeout=self.timeout,
                stop_if=lambda r: "clientInfoAux" in (getattr(r, "text", "") or ""),
            )
        except Exception as err:
            if _is_timeout_error(err):
                raise ForsyningOnlineError(
                    f"MitID timeout ved viderestilling — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            raise

        soup = BeautifulSoup(getattr(r_mitid, "text", "") or "", "html.parser")
        aux_el = soup.find("input", {"id": "clientInfoAux"}) or soup.find(
            "input", {"name": "ClientInfo.Aux"}
        )
        if not aux_el or not aux_el.get("value"):
            raise ForsyningOnlineLoginError(
                "Kunne ikke starte MitID-login hos Forsyning Online (ClientInfo.Aux mangler)"
            )

        try:
            aux = json.loads(base64.b64decode(str(aux_el["value"])).decode("utf-8"))
            client_hash = binascii.hexlify(
                base64.b64decode(aux["coreClient"]["checksum"])
            ).decode("ascii")
            auth_session_id = str(aux["parameters"]["authenticationSessionId"])
        except Exception:  # noqa: BLE001
            raise ForsyningOnlineLoginError(
                "Kunne ikke læse MitID-sessionsdata fra Forsyning Online"
            ) from None

        login_form = soup.find("form", {"id": "loginForm"}) or soup.find(
            "form", action=re.compile(r"signin", re.I)
        )
        if not login_form:
            raise ForsyningOnlineLoginError("MitID-loginformular mangler på Nets-broker")
        self._signin_url = _validate_fo_url(_form_action_url(login_form, r_mitid.url))
        self._signin_referer = r_mitid.url
        self._signin_payload = _form_payload(login_form)
        self._qr_cache = {}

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
                raise ForsyningOnlineError(
                    f"MitID timeout ved opstart af MitID-session — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            translated = translate_mitid_start_error(err)
            if translated is not err:
                raise translated from None
            raise

    def poll_once(self) -> dict[str, Any]:
        """Poll MitID APP status once (blocking, run in executor)."""
        return poll_mitid_once(
            self.mitid_client,
            qr_cache=self._qr_cache,
            log_prefix="ForsyningOnline MitID",
            qr_renderer=_qr_to_svg,
        )

    def finalize_and_get_session(self) -> tuple[ForsyningOnlineSession, str, dict[str, Any]]:
        """Complete MitID SRP, exchange callback code for portal JWT, and set location."""
        if not self.mitid_client:
            raise RuntimeError("MitID session not started")
        try:
            self.mitid_client.complete_app_authentication()
            auth_code = self.mitid_client.finalize_authentication_and_get_authorization_code()
        except Exception as err:
            if _is_timeout_error(err):
                raise ForsyningOnlineError(
                    f"MitID timeout ved afslutning af MitID-godkendelse — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            raise

        signin_url = _validate_fo_url(self._signin_url)
        payload = dict(self._signin_payload)
        payload["AuthCode"] = auth_code
        parsed_signin = urlparse(signin_url)
        r_signin = self.session.post(
            signin_url,
            data=payload,
            headers={
                "Referer": self._signin_referer,
                "Origin": f"{parsed_signin.scheme}://{parsed_signin.netloc}",
            },
            timeout=self.timeout,
        )
        r_signin.raise_for_status()
        r_final = _follow_redirects_and_forms(
            self.session,
            r_signin,
            timeout=self.timeout,
            stop_if=lambda r: bool(_extract_callback_code(getattr(r, "url", "") or "")),
        )
        cb_code = _extract_callback_code(getattr(r_final, "url", "") or "")
        if not cb_code:
            raise ForsyningOnlineLoginError(
                "MitID lykkedes, men Forsyning Online returnerede ingen callback-kode"
            )

        r_user = self.session.post(
            f"{self.api_base}/idp/user/get",
            json={"origin": FORSYNINGONLINE_ORIGIN, "prefix": self.prefix, "code": cb_code},
            headers={"Origin": FORSYNINGONLINE_ORIGIN, "Accept": "application/json"},
            timeout=self.timeout,
        )
        r_user.raise_for_status()
        idp_user = _resp_json(r_user)
        if not idp_user:
            raise ForsyningOnlineLoginError("Forsyning Online kunne ikke identificere MitID-bruger")

        r_contracts = self.session.post(
            f"{self.api_base}/idp/contract/all",
            json=idp_user,
            headers={"Origin": FORSYNINGONLINE_ORIGIN, "Accept": "application/json"},
            timeout=self.timeout,
        )
        r_contracts.raise_for_status()
        locations = _normalize_locations(_resp_json(r_contracts))
        if not locations:
            raise ForsyningOnlineLoginError(
                "Ingen kundeforhold knyttet til dette MitID-login hos Forsyning Online"
            )

        chosen = _pick_location(locations, self.location_guid, self.prefix)
        r_tok = self.session.get(
            f"{self.api_base}/idp/location/token/get",
            params={"customerLocationId": chosen["locationGuid"]},
            headers={"Origin": FORSYNINGONLINE_ORIGIN, "Accept": "application/json"},
            timeout=self.timeout,
        )
        r_tok.raise_for_status()
        tok_data = _resp_json(r_tok)
        token = str((tok_data or {}).get("token") or "").strip() if isinstance(tok_data, dict) else ""
        if not token:
            raise ForsyningOnlineLoginError(
                "Forsyning Online returnerede intet adgangstoken efter MitID-login"
            )

        loc_guid = str((tok_data or {}).get("location") or chosen.get("locationGuid") or "").strip()
        tok_rel = tok_data.get("relation") if isinstance(tok_data, dict) else None
        rel_payload = tok_rel if tok_rel is not None else chosen.get("rawRelationId")
        rel_id = "" if rel_payload is None else str(rel_payload).strip()
        auth_hdrs = {
            "Authorization": f"Bearer {token}",
            "Origin": FORSYNINGONLINE_ORIGIN,
            "Referer": f"{FORSYNINGONLINE_ORIGIN}/",
            "Accept": "application/json, text/plain, */*",
        }
        try:
            self.session.get(
                f"{self.api_base}/user/current",
                headers=auth_hdrs,
                timeout=self.timeout,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Forsyning Online MitID user/current warning: %s", err)
        if loc_guid:
            try:
                self.session.post(
                    f"{self.api_base}/relay/Location/set",
                    json={"locationGuid": loc_guid, "relationId": rel_payload},
                    headers=auth_hdrs,
                    timeout=self.timeout,
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Forsyning Online MitID Location/set warning: %s", err)

        meta = {
            "locationGuid": loc_guid,
            "relationId": rel_id,
            "locations_count": len(locations),
            "auth_method": "mitid",
            "pii_literals": _pii_literals_from_locations(locations),
        }
        return (self.session, token, meta)


def _pick_location(
    locations: list[dict[str, Any]],
    preferred_guid: str | None,
    prefix: str,
) -> dict[str, Any]:
    if not locations:
        return {}
    if preferred_guid:
        for loc in locations:
            if loc.get("locationGuid") == preferred_guid:
                return loc
    if prefix:
        for loc in locations:
            uname = str(loc.get("utilityName") or "").lower()
            if prefix in uname:
                return loc
    return locations[0]


def _pii_literals_from_locations(locations: list[dict[str, Any]]) -> list[str]:
    lits: list[str] = []
    for loc in locations:
        for key in ("description", "locationGuid", "relationId"):
            val = str(loc.get(key) or "").strip()
            if val and len(val) >= 3:
                lits.append(val)
    return lits


def _canonical_request_key(req: dict[str, Any]) -> str:
    page_id = str(req.get("pageId") or "").strip().lower()
    option = req.get("option")
    try:
        opt_s = json.dumps(option, sort_keys=True, ensure_ascii=False) if option is not None else ""
    except (TypeError, ValueError):
        opt_s = str(option)
    return f"{page_id}|{opt_s}"


def _classify_label(label: str) -> str:
    """Classify a menu/tab/widget label into heat | generic | skip | other."""
    clean = _strip_html(label)
    if not clean:
        return "other"
    has_heat = bool(_HEAT_RE.search(clean))
    has_water_non_heat = bool(_WATER_OR_NON_HEAT_RE.search(clean))
    if has_water_non_heat and not has_heat:
        return "skip"
    if has_heat:
        return "heat"
    if _GENERIC_CONSUMPTION_RE.search(clean):
        return "generic"
    return "other"


def _detect_unit_from_text(text: str) -> str | None:
    if not text:
        return None
    m = _UNIT_IN_TEXT_RE.search(text)
    if not m:
        return None
    u = re.sub(r"\s+", "", m.group(1).lower())
    if u in ("m3", "m³"):
        return "m3"
    if u in ("°c", "degc"):
        return "°C"
    if u == "kwh":
        return "kWh"
    if u == "mwh":
        return "MWh"
    if u == "gwh":
        return "GWh"
    if u == "wh":
        return "Wh"
    if u == "gj":
        return "GJ"
    if u == "mj":
        return "MJ"
    return None


def _detect_metric(
    context_text: str,
    series_label: str,
    *,
    has_energy_on_page: bool,
) -> tuple[str | None, str | None]:
    """Infer ``(metric, unit)`` from chart/axis/series context with strict water guard."""
    combined = f"{context_text} {series_label}".strip()
    low_series = series_label.lower()
    low_comb = combined.lower()

    # Never ingest drinking water / wastewater series.
    if _WATER_ONLY_SERIES_RE.search(low_series) and not _HEAT_RE.search(low_series):
        return (None, None)
    if _WATER_ONLY_SERIES_RE.search(low_comb) and not _HEAT_RE.search(low_comb):
        return (None, None)

    unit = _detect_unit_from_text(series_label) or _detect_unit_from_text(context_text)
    if unit in ("kWh", "MWh", "GWh", "Wh", "GJ", "MJ"):
        return ("energy", unit)
    if unit == "°C":
        if "afkøl" in low_comb or "delta" in low_comb or "Δt" in low_comb or "dt" in low_series:
            return ("cooling", "°C")
        if "fremløb" in low_comb or "forward" in low_comb or "supply" in low_comb:
            return ("forward_temp", "°C")
        return ("return_temp", "°C")
    if unit == "m3":
        # Water m3 guard: require heating context OR co-located energy series,
        # and reject water-only contexts.
        if (
            _HEAT_RE.search(low_comb) or has_energy_on_page
        ) and not _WATER_ONLY_SERIES_RE.search(low_series):
            return ("volume", "m3")
        return (None, None)
    if "afkøl" in low_comb:
        return ("cooling", "°C")
    if "retur" in low_comb and "temp" in low_comb:
        return ("return_temp", "°C")
    if "fremløb" in low_comb and "temp" in low_comb:
        return ("forward_temp", "°C")
    return (None, None)


def _parse_single_date(text: str) -> date | None:
    m = _ISO_DATE_RE.match(text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = _DK_DATE_RE.match(text)
    if m:
        dd, mm, yy = int(m.group(1)), int(m.group(2)), int(m.group(3))
        yyyy = yy + 2000 if yy < 100 else yy
        try:
            return date(yyyy, mm, dd)
        except ValueError:
            return None
    return None


def _parse_temporal_label(
    raw_label: str,
    *,
    year_hint: int | None,
    month_hint: int | None,
    day_hint: date | None,
    granularity_hint: str | None = None,
) -> tuple[str, str] | None:
    """Parse a Danish/ISO label into ``(granularity, canonical_key)``.

    Canonical keys:
    - ``("annual", "2026")``
    - ``("monthly", "2026-11")``
    - ``("daily", "2026-11-17")``
    - ``("hourly", "2026-11-17T14:00:00+01:00")``
    """
    label = _strip_html(raw_label)
    if not label:
        return None
    label = _WEEKDAY_PREFIX_RE.sub("", label).strip()
    if not label:
        return None

    # Date ranges (e.g. "01-01-2026 - 31-12-2026", "01-12-2026 - 31-12-2026")
    parts = _RANGE_SEP_RE.split(label)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        d0 = _parse_single_date(parts[0].strip())
        d1 = _parse_single_date(parts[1].strip())
        if d0 and d1 and d0 <= d1:
            if d0 == d1:
                return ("daily", d0.isoformat())
            last_day_m0 = calendar.monthrange(d0.year, d0.month)[1]
            if d0.year == d1.year and d0.month == 1 and d0.day == 1 and d1.month == 12 and d1.day == 31:
                return ("annual", str(d0.year))
            if d0.year == d1.year and d0.month == d1.month and d0.day == 1 and d1.day >= last_day_m0 - 1:
                return ("monthly", f"{d0.year}-{d0.month:02d}")
            return ("daily", d0.isoformat())

    m = _ISO_DT_RE.match(label)
    if m:
        dt = parse_timestamp_cph(label)
        if dt:
            return ("hourly", dt.isoformat())

    m = _DK_DT_RE.match(label)
    if m:
        dd, mm, yyyy, hh, mi = (int(x) for x in m.groups())
        try:
            dt = datetime(yyyy, mm, dd, hh, mi, tzinfo=CPH_TZ)
            return ("hourly", dt.isoformat())
        except ValueError:
            return None

    d_single = _parse_single_date(label)
    if d_single is not None:
        return ("daily", d_single.isoformat())

    m = _YEAR_ONLY_RE.match(label)
    if m:
        return ("annual", m.group(1))

    m = _ISO_YM_RE.match(label)
    if m:
        mm = int(m.group(2))
        if 1 <= mm <= 12:
            return ("monthly", f"{m.group(1)}-{mm:02d}")
        return None

    m = _DK_MM_YYYY_RE.match(label)
    if m:
        mm = int(m.group(1))
        if 1 <= mm <= 12:
            return ("monthly", f"{m.group(2)}-{mm:02d}")
        return None

    m = _YEAR_MONTH_RE.match(label)
    if m:
        mo = _MONTH_MAP.get(m.group(2).lower())
        if mo:
            return ("monthly", f"{m.group(1)}-{mo:02d}")

    m = _MONTH_YEAR_RE.match(label)
    if m:
        mo = _MONTH_MAP.get(m.group(1).lower())
        yy = int(m.group(2))
        yyyy = yy + 2000 if yy < 100 else yy
        if mo:
            return ("monthly", f"{yyyy}-{mo:02d}")

    m = _DK_DAY_MONTH_RE.match(label)
    if m:
        dd = int(m.group(1))
        mo = _MONTH_MAP.get(m.group(2).lower())
        yy_raw = m.group(3)
        yyyy = (int(yy_raw) + 2000 if int(yy_raw) < 100 else int(yy_raw)) if yy_raw else year_hint
        if mo and yyyy:
            try:
                return ("daily", date(yyyy, mo, dd).isoformat())
            except ValueError:
                return None

    m = _MONTH_ONLY_RE.match(label)
    if m:
        mo = _MONTH_MAP.get(m.group(1).lower())
        if mo and year_hint:
            return ("monthly", f"{year_hint}-{mo:02d}")

    m = _DK_SHORT_DAY_RE.match(label)
    if m and year_hint:
        dd, mm = int(m.group(1)), int(m.group(2))
        try:
            d = date(year_hint, mm, dd)
            return ("daily", d.isoformat())
        except ValueError:
            return None

    if ":" in label or granularity_hint == "hourly":
        m = _HOUR_ONLY_RE.match(label)
        if m and day_hint:
            hh = int(m.group(1))
            if 0 <= hh <= 23:
                dt = datetime(day_hint.year, day_hint.month, day_hint.day, hh, 0, tzinfo=CPH_TZ)
                return ("hourly", dt.isoformat())
            return None

    m = _DAY_ONLY_RE.match(label)
    if m and year_hint and month_hint and granularity_hint != "hourly":
        dd = int(m.group(1))
        try:
            d = date(year_hint, month_hint, dd)
            return ("daily", d.isoformat())
        except ValueError:
            return None

    return None


def _extract_context_hints(text: str, today: date) -> tuple[int | None, int | None, date | None, str | None]:
    clean = _strip_html(text)
    low = clean.lower()

    day_hint: date | None = None
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", clean)
    if m_iso:
        try:
            day_hint = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass
    if day_hint is None:
        m_dk = re.search(r"(\d{1,2})[./\-](\d{1,2})[./\-](20[12]\d)", clean)
        if m_dk:
            try:
                day_hint = date(int(m_dk.group(3)), int(m_dk.group(2)), int(m_dk.group(1)))
            except ValueError:
                pass

    year_hint: int | None = day_hint.year if day_hint else None
    if year_hint is None:
        m_yr = _YEAR_RE.search(clean)
        year_hint = int(m_yr.group(1)) if m_yr else today.year

    month_hint: int | None = day_hint.month if day_hint else None
    if month_hint is None:
        for tok in re.findall(r"[A-Za-zæøåÆØÅ]{3,12}", low):
            if tok in _MONTH_MAP:
                month_hint = _MONTH_MAP[tok]
                break

    gran_hint: str | None = None
    if re.search(r"\b(time|timer|hour|hourly)\b", low):
        gran_hint = "hourly"
    elif re.search(r"\b(døgn|dag|dage|day|daily)\b", low):
        gran_hint = "daily"
    elif re.search(r"\b(måned|måneder|month|monthly)\b", low):
        gran_hint = "monthly"
    elif re.search(r"\b(år|års|year|yearly|annual)\b", low):
        gran_hint = "annual"

    return (year_hint, month_hint, day_hint, gran_hint)


def _unpack_control(
    item: tuple[Any, ...],
) -> tuple[int, str, dict[str, Any], str, date | None]:
    if len(item) >= 5:
        return (int(item[0]), str(item[1]), item[2], str(item[3] or ""), item[4])
    return (int(item[0]), str(item[1]), item[2], "", None)


def _merge_hints(
    ctx: str,
    today: date,
    *,
    form_date: date | None = None,
    form_period: str = "",
    header_gran: str | None = None,
) -> tuple[int | None, int | None, date | None, str | None]:
    year_hint, month_hint, day_hint, gran_hint = _extract_context_hints(
        f"{ctx} {form_period}".strip(), today
    )
    if form_date is not None:
        day_hint = form_date
        year_hint = form_date.year
        month_hint = form_date.month
    if header_gran is not None:
        gran_hint = header_gran
    elif form_period:
        low_p = form_period.lower()
        if re.search(r"\b(time|timer|hour|hourly)\b", low_p):
            gran_hint = "hourly"
        elif re.search(r"\b(døgn|dag|dage|day|daily)\b", low_p):
            gran_hint = "daily"
        elif re.search(r"\b(måned|måneder|month|monthly)\b", low_p):
            gran_hint = "monthly"
        elif re.search(r"\b(år|års|year|yearly|annual)\b", low_p):
            gran_hint = "annual"
    return (year_hint, month_hint, day_hint, gran_hint)


class ForsyningOnlineClient:
    """Pure-Python client for Forsyning Online (365Portal) with 5-stage fallback discovery."""

    def __init__(
        self,
        portal_url: str,
        username: str = "",
        password: str = "",
        *,
        api_base: str = FORSYNINGONLINE_API_BASE,
        prefix: str | None = None,
        location_guid: str | None = None,
        relation_id: str | None = None,
        session: ForsyningOnlineSession | None = None,
        user_token: str | None = None,
        auth_method: str = "password",
        timeout: int = DEFAULT_FORSYNINGONLINE_TIMEOUT,
        max_relay_requests: int = MAX_RELAY_REQUESTS,
        retry_delay: float = 0.5,
    ) -> None:
        self.portal_url = normalize_forsyningonline_url(portal_url)
        self.api_base = api_base.rstrip("/")
        self.prefix = extract_forsyningonline_prefix(self.portal_url, prefix)
        self.username = str(username or "")
        self.password = str(password or "")
        self.location_guid = str(location_guid or "").strip() or None
        self.relation_id = str(relation_id or "").strip() or None
        self._raw_relation_id: Any = _UNSET
        self.session = session or ForsyningOnlineSession(timeout=timeout)
        self.token = str(user_token or "").strip()
        self.auth_method = "mitid" if auth_method == "mitid" else "password"
        self.timeout = timeout
        self.max_relay_requests = max(1, int(max_relay_requests))
        self.retry_delay = max(0.0, float(retry_delay))
        self._user_current_status: int | str | None = None
        self._tenant_current_status: int | str | None = None
        self._loc_set_status: int | str | None = None
        self._loc_set_rel_type: str | None = None
        self.locations: list[dict[str, Any]] = []
        self._pii_literals: list[str] = []
        if self.username:
            self._pii_literals.append(self.username)
        if self.location_guid:
            self._pii_literals.append(self.location_guid)
        if self.relation_id:
            self._pii_literals.append(self.relation_id)

    def discard_credentials(self) -> None:
        """Clear in-memory password, token, and session cookies."""
        self.password = ""
        self.token = ""
        cj = getattr(self.session, "cj", None)
        if cj is not None and callable(getattr(cj, "clear", None)):
            try:
                cj.clear()
            except Exception:  # noqa: BLE001
                pass

    def _auth_headers(self) -> dict[str, str]:
        hdrs = {
            "Origin": FORSYNINGONLINE_ORIGIN,
            "Referer": f"{FORSYNINGONLINE_ORIGIN}/",
            "Accept": "application/json, text/plain, */*",
        }
        if self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        return hdrs

    def _fetch_user_current(self) -> None:
        """Best-effort ``GET /api/user/current`` matching browser startup sequence."""
        if not self.token:
            return
        try:
            r = self.session.get(
                f"{self.api_base}/user/current",
                headers=self._auth_headers(),
                timeout=self.timeout,
            )
            if _resp_status(r) == 401 and self._refresh_token():
                r = self.session.get(
                    f"{self.api_base}/user/current",
                    headers=self._auth_headers(),
                    timeout=self.timeout,
                )
            status = _resp_status(r)
            self._user_current_status = status
            if 200 <= status < 300:
                user_obj = _resp_json(r)
                if isinstance(user_obj, dict):
                    for key in ("email", "userName", "username", "name", "fullName"):
                        val = _strip_html(user_obj.get(key))
                        if val and len(val) >= 3:
                            self._pii_literals.append(val)
        except Exception as err:  # noqa: BLE001
            self._user_current_status = "err"
            _LOGGER.debug("Forsyning Online user/current warning: %s", err)

    def _fetch_tenant_current(self) -> None:
        """Best-effort ``GET /api/tenant/current`` matching browser home initialization."""
        if not self.token:
            return
        try:
            r = self.session.get(
                f"{self.api_base}/tenant/current",
                headers=self._auth_headers(),
                timeout=self.timeout,
            )
            if _resp_status(r) == 401 and self._refresh_token():
                r = self.session.get(
                    f"{self.api_base}/tenant/current",
                    headers=self._auth_headers(),
                    timeout=self.timeout,
                )
            self._tenant_current_status = _resp_status(r)
        except Exception as err:  # noqa: BLE001
            self._tenant_current_status = "err"
            _LOGGER.debug("Forsyning Online tenant/current warning: %s", err)

    def _refresh_token(self) -> bool:
        try:
            r = self.session.post(
                f"{self.api_base}/auth/token/refresh",
                json={},
                headers=self._auth_headers(),
                timeout=self.timeout,
            )
            if _resp_status(r) >= 400:
                return False
            data = _resp_json(r)
            tok = str((data or {}).get("token") or "").strip() if isinstance(data, dict) else ""
            if tok:
                self.token = tok
                return True
        except Exception:  # noqa: BLE001
            return False
        return False

    def login_password(self) -> list[dict[str, Any]]:
        """Authenticate with username + password and list available locations."""
        if not self.username or not self.password:
            raise ForsyningOnlineLoginError("Brugernavn eller adgangskode mangler")
        try:
            r = self.session.post(
                f"{self.api_base}/auth/token",
                json={"username": self.username, "password": self.password},
                headers={
                    "Origin": FORSYNINGONLINE_ORIGIN,
                    "Referer": f"{FORSYNINGONLINE_ORIGIN}/",
                    "Accept": "application/json, text/plain, */*",
                },
                timeout=self.timeout,
            )
        except Exception as err:
            if _is_timeout_error(err):
                raise ForsyningOnlineError(
                    f"Forsyning Online timeout ved login — serveren svarede ikke inden for {self.timeout} s",
                    is_timeout=True,
                ) from None
            raise ForsyningOnlineError("Kunne ikke forbinde til Forsyning Online") from None

        status = _resp_status(r)
        if status in (401, 403):
            raise ForsyningOnlineLoginError(
                "Forsyning Online afviste brugernavn eller adgangskode"
            )
        if status >= 400:
            raise ForsyningOnlineError(f"Forsyning Online login-fejl (HTTP {status})")
        data = _resp_json(r)
        tok = str((data or {}).get("token") or "").strip() if isinstance(data, dict) else ""
        if not tok:
            raise ForsyningOnlineLoginError(
                "Forsyning Online afviste brugernavn eller adgangskode"
            )
        self.token = tok
        self._fetch_user_current()
        self.locations = self.list_locations()
        chosen = _pick_location(self.locations, self.location_guid, self.prefix)
        if chosen:
            self.location_guid = chosen["locationGuid"]
            self.relation_id = chosen.get("relationId") or self.relation_id
            self._raw_relation_id = chosen.get("rawRelationId", _UNSET)
            self._set_location(
                chosen["locationGuid"],
                chosen.get("relationId") or "",
                raw_relation_id=self._raw_relation_id,
            )
        self._fetch_tenant_current()
        return list(self.locations)

    def list_locations(self) -> list[dict[str, Any]]:
        """Fetch ``GET /api/Location/all`` for the active JWT session."""
        if not self.token:
            return []
        try:
            r = self.session.get(
                f"{self.api_base}/Location/all",
                headers=self._auth_headers(),
                timeout=self.timeout,
            )
            if _resp_status(r) == 401 and self._refresh_token():
                r = self.session.get(
                    f"{self.api_base}/Location/all",
                    headers=self._auth_headers(),
                    timeout=self.timeout,
                )
            if _resp_status(r) >= 400:
                return []
            locs = _normalize_locations(_resp_json(r))
            self._pii_literals.extend(_pii_literals_from_locations(locs))
            return locs
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Forsyning Online Location/all skipped: %s", err)
            return []

    def _set_location(
        self,
        location_guid: str,
        relation_id: str,
        *,
        raw_relation_id: Any = _UNSET,
    ) -> int | None:
        if not location_guid:
            return None
        if raw_relation_id is not _UNSET:
            rel_payload: Any = raw_relation_id
        else:
            rel_payload = relation_id if relation_id != "" else None
        try:
            r = self.session.post(
                f"{self.api_base}/relay/Location/set",
                json={"locationGuid": location_guid, "relationId": rel_payload},
                headers=self._auth_headers(),
                timeout=self.timeout,
            )
            if _resp_status(r) == 401 and self._refresh_token():
                r = self.session.post(
                    f"{self.api_base}/relay/Location/set",
                    json={"locationGuid": location_guid, "relationId": rel_payload},
                    headers=self._auth_headers(),
                    timeout=self.timeout,
                )
            status = _resp_status(r)
            self._loc_set_status = status
            self._loc_set_rel_type = type(rel_payload).__name__
            if status == 400:
                alt_payload: Any = _UNSET
                if rel_payload == "":
                    alt_payload = None
                elif rel_payload is None:
                    alt_payload = ""
                elif isinstance(rel_payload, str) and rel_payload.isdigit():
                    alt_payload = int(rel_payload)
                elif isinstance(rel_payload, int) and not isinstance(rel_payload, bool):
                    alt_payload = str(rel_payload)
                if alt_payload is not _UNSET:
                    r_alt = self.session.post(
                        f"{self.api_base}/relay/Location/set",
                        json={"locationGuid": location_guid, "relationId": alt_payload},
                        headers=self._auth_headers(),
                        timeout=self.timeout,
                    )
                    status = _resp_status(r_alt)
                    self._loc_set_status = status
                    self._loc_set_rel_type = type(alt_payload).__name__
            return status
        except Exception as err:  # noqa: BLE001
            self._loc_set_status = "err"
            _LOGGER.debug("Forsyning Online Location/set warning: %s", type(err).__name__)
            return None

    def _relay_page(
        self,
        page_request: dict[str, Any],
        *,
        state: dict[str, Any],
        page_tag: str = "",
    ) -> dict[str, Any] | None:
        key = _canonical_request_key(page_request)
        if not page_request.get("pageId"):
            return None
        if key in state["visited"]:
            return None
        if state["requests_used"] >= self.max_relay_requests:
            state["budget_hit"] = True
            return None
        state["visited"].add(key)
        state["requests_used"] += 1
        try:
            r = self.session.post(
                f"{self.api_base}/relay/page",
                json=page_request,
                headers=self._auth_headers(),
                timeout=self.timeout,
            )
            if _resp_status(r) == 401:
                if self._refresh_token():
                    r = self.session.post(
                        f"{self.api_base}/relay/page",
                        json=page_request,
                        headers=self._auth_headers(),
                        timeout=self.timeout,
                    )
                else:
                    raise ForsyningOnlineLoginError("Forsyning Online-session udløb")
            status = _resp_status(r)
            state["last_relay_status"] = status
            if status in (401, 403):
                raise ForsyningOnlineLoginError("Forsyning Online-session afvist")
            if status >= 400:
                state["errors"].append(f"http_{status}")
                if page_tag:
                    state["core_pages"][page_tag] = f"http_{status}"
                return None
            data, meta = _decode_resp_json(r)
            if isinstance(data, dict) and data:
                if page_tag:
                    et = data.get("elementType")
                    if isinstance(et, int) and not isinstance(et, bool):
                        core_tag = f"{status}:et={et}"
                    else:
                        core_tag = f"{status}:dict({len(data)})"
                    if meta["had_bom"]:
                        core_tag += "+bom"
                    if meta["decompressed"] == "gzip":
                        core_tag += "+gzip"
                    elif meta["decompressed"] == "deflate":
                        core_tag += "+deflate"
                    if meta["unwrapped_str"]:
                        core_tag += "+unwrap"
                    state["core_pages"][page_tag] = core_tag
                return data
            jtype = meta["json_type"]
            if status == 204:
                err_tag, core_tag = "http_204_empty", "204:empty"
            elif jtype == "empty":
                err_tag, core_tag = f"http_{status}_empty", f"{status}:empty"
            elif jtype == "null":
                err_tag, core_tag = f"http_{status}_null", f"{status}:null"
            elif isinstance(data, dict):
                err_tag, core_tag = f"http_{status}_empty_dict", f"{status}:empty_dict"
            elif jtype == "invalid_json":
                err_tag = f"http_{status}_invalid_json_{meta['ct']}"
                core_tag = f"{status}:bad_json({meta['ct']},len={meta['body_len']})"
            else:
                err_tag = f"http_{status}_non_dict_{jtype}"
                core_tag = f"{status}:{jtype}"
            state["errors"].append(err_tag)
            if page_tag:
                state["core_pages"][page_tag] = core_tag
            return None
        except ForsyningOnlineLoginError:
            raise
        except Exception as err:  # noqa: BLE001
            err_code = "timeout" if _is_timeout_error(err) else "request_failed"
            state["errors"].append(err_code)
            if page_tag:
                state["core_pages"][page_tag] = err_code
            return None

    def fetch(
        self,
        today: date,
        *,
        first_sync: bool = False,
        cached_hourly_days: set[str] | None = None,
        extra_pii_literals: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run the 5-stage fallback discovery crawl and return normalized heat data + probe_log."""
        if extra_pii_literals:
            self._pii_literals.extend(str(x) for x in extra_pii_literals if x)
        if not self.token:
            self.login_password()
        elif not self.locations:
            self.locations = self.list_locations()
            if self.locations and not self.location_guid:
                chosen = _pick_location(self.locations, None, self.prefix)
                if chosen:
                    self.location_guid = chosen["locationGuid"]
                    self.relation_id = chosen.get("relationId") or self.relation_id
                    if self._loc_set_status is None:
                        self._raw_relation_id = chosen.get("rawRelationId", _UNSET)
                        self._set_location(
                            self.location_guid,
                            self.relation_id or "",
                            raw_relation_id=self._raw_relation_id,
                        )

        crawl: dict[str, Any] = {
            "visited": set(),
            "requests_used": 0,
            "budget_hit": False,
            "errors": [],
            "core_pages": {},
            "last_relay_status": None,
            "attempts": [],
            "menu_labels": [],
            "skipped_labels": [],
            "pages_seen": [],
            "pending_drilldowns": [],
            "pending_controls": [],
            "pending_files": [],
            "daily_kwh": {},
            "daily_m3": {},
            "daily_cooling": {},
            "daily_temp_return": {},
            "daily_temp_forward": {},
            "monthly_kwh": {},
            "annual_kwh": {},
            "hourly_kwh": {},
            "monthly_cooling": {},
            "annual_cooling": {},
            "energy_units_seen": set(),
            "energy_sources_seen": set(),
            "energy_exact_keys": set(),
            "cached_hourly_days": set(cached_hourly_days or ()),
            "first_sync": first_sync,
        }

        # Fetch core pages in browser order (menu -> default -> settings) before walking trees.
        menu_page = self._relay_page({"pageId": PAGE_ID_MENU}, state=crawl, page_tag="menu")
        if (
            menu_page is None
            and crawl["last_relay_status"] in (200, 204)
            and self.location_guid
            and crawl["requests_used"] < self.max_relay_requests
        ):
            self._set_location(
                self.location_guid,
                self.relation_id or "",
                raw_relation_id=self._raw_relation_id,
            )
            if self.retry_delay > 0:
                time.sleep(self.retry_delay)
            crawl["visited"].discard(_canonical_request_key({"pageId": PAGE_ID_MENU}))
            menu_page = self._relay_page({"pageId": PAGE_ID_MENU}, state=crawl, page_tag="menu")

        home_page = self._relay_page({"pageId": PAGE_ID_DEFAULT}, state=crawl, page_tag="default")
        settings_page = self._relay_page({"pageId": PAGE_ID_SETTINGS}, state=crawl, page_tag="settings")
        # Collect user name/address into PII scrub list before processing menu/home labels.
        if settings_page:
            for k in ("userDescription", "userDescription2"):
                val = _strip_html(settings_page.get(k))
                if val and len(val) >= 3:
                    self._pii_literals.append(val)

        # ---- Stage 1: Menu discovery (11111111-...) ----
        menu_candidates: list[tuple[int, str, list[dict[str, Any]]]] = []
        if menu_page:
            self._collect_menu_candidates(menu_page, menu_candidates, crawl)
            menu_candidates.sort(key=lambda item: (-item[0], item[1]))
            fetched_menu_hits = 0
            for score, label, reqs in menu_candidates[:6]:
                for req in reqs[:2]:
                    pg = self._relay_page(req, state=crawl)
                    if pg:
                        fetched_menu_hits += 1
                        self._process_element_tree(pg, label, today, crawl, stage="1_menu")
            outcome = "data_found" if self._has_any_data(crawl) else ("pages_fetched" if fetched_menu_hits else "no_heat_links")
            crawl["attempts"].append(
                {
                    "attempt_stage": "1_menu",
                    "outcome": outcome,
                    "detail": f"candidates={len(menu_candidates)}, fetched={fetched_menu_hits}, skipped={len(crawl['skipped_labels'])}",
                }
            )
        else:
            crawl["attempts"].append(
                {"attempt_stage": "1_menu", "outcome": "empty_or_failed", "detail": "menu page unavailable"}
            )

        # ---- Stage 2: Home page & widgetNavigation (00000000-...) ----
        home_widgets_followed = 0
        if home_page:
            before_home = len(crawl["pending_controls"])
            self._process_element_tree(home_page, "Forside", today, crawl, stage="2_home_widgets")
            widget_reqs = list(crawl["pending_controls"][before_home:])
            del crawl["pending_controls"][before_home:]
            need_more = (not self._has_any_data(crawl)) or (not crawl["daily_kwh"]) or (not crawl["hourly_kwh"])
            if need_more:
                widget_reqs.sort(key=lambda x: -x[0])
                for item in widget_reqs[:6]:
                    _, label, req, p_hint, d_hint = _unpack_control(item)
                    pg = self._relay_page(req, state=crawl)
                    if pg:
                        home_widgets_followed += 1
                        self._process_element_tree(
                            pg,
                            label,
                            today,
                            crawl,
                            stage="2_home_widgets",
                            parent_hint=p_hint,
                            parent_date_hint=d_hint,
                        )
            outcome = "data_found" if self._has_any_data(crawl) else ("widgets_followed" if home_widgets_followed else "checked")
            crawl["attempts"].append(
                {
                    "attempt_stage": "2_home_widgets",
                    "outcome": outcome,
                    "detail": f"followed={home_widgets_followed}",
                }
            )
        else:
            crawl["attempts"].append(
                {"attempt_stage": "2_home_widgets", "outcome": "empty_or_failed", "detail": "default page unavailable"}
            )

        # ---- Stage 3: Tabs, period buttons & forms ----
        stage3_reqs = list(crawl["pending_controls"])
        crawl["pending_controls"].clear()
        stage3_hits = 0
        stage3_reqs.sort(key=lambda x: -x[0])
        for item in stage3_reqs[:14]:
            _, label, req, p_hint, d_hint = _unpack_control(item)
            pg = self._relay_page(req, state=crawl)
            if pg:
                stage3_hits += 1
                self._process_element_tree(
                    pg,
                    label,
                    today,
                    crawl,
                    stage="3_tabs_buttons_forms",
                    parent_hint=p_hint,
                    parent_date_hint=d_hint,
                )
        crawl["attempts"].append(
            {
                "attempt_stage": "3_tabs_buttons_forms",
                "outcome": "data_found" if self._has_any_data(crawl) else ("invoked" if stage3_hits else "none_found"),
                "detail": f"invoked={stage3_hits}, queued={len(stage3_reqs)}",
            }
        )

        # ---- Stage 4: ngx-charts bar click drill-down (År -> Måned -> Døgn -> Time) ----
        drill_hits = 0
        for depth in range(3):
            batch = list(crawl["pending_drilldowns"])
            crawl["pending_drilldowns"].clear()
            if not batch:
                break
            batch = self._select_drilldowns(batch, today, crawl)
            for label, req, hint in batch[:8]:
                pg = self._relay_page(req, state=crawl)
                if pg:
                    drill_hits += 1
                    self._process_element_tree(
                        pg,
                        label,
                        today,
                        crawl,
                        stage="4_chart_drilldown",
                        parent_hint=hint,
                    )
        crawl["attempts"].append(
            {
                "attempt_stage": "4_chart_drilldown",
                "outcome": "drilled" if drill_hits else "none_available",
                "detail": f"drilled={drill_hits}",
            }
        )

        # ---- Stage 5: Table + base64 CSV file export fallback ----
        file_hits = 0
        for label, req in crawl["pending_files"][:3]:
            pg = self._relay_page(req, state=crawl)
            if pg:
                file_hits += 1
                self._process_element_tree(pg, label, today, crawl, stage="5_table_and_file_fallback")
        crawl["attempts"].append(
            {
                "attempt_stage": "5_table_and_file_fallback",
                "outcome": "checked" if (file_hits or crawl["pages_seen"]) else "none_found",
                "detail": f"files_fetched={file_hits}",
            }
        )

        return self._build_result(today, crawl)

    def _has_any_data(self, crawl: dict[str, Any]) -> bool:
        return bool(
            crawl["daily_kwh"]
            or crawl["monthly_kwh"]
            or crawl["annual_kwh"]
            or crawl["hourly_kwh"]
        )

    def _collect_menu_candidates(
        self,
        menu_page: dict[str, Any],
        out: list[tuple[int, str, list[dict[str, Any]]]],
        crawl: dict[str, Any],
    ) -> None:
        sections = menu_page.get("menuSections")
        if isinstance(sections, list):
            for sec in sections:
                if not isinstance(sec, dict):
                    continue
                sec_title = _strip_html(sec.get("title") or "")
                links = sec.get("links") or []
                if not isinstance(links, list):
                    continue
                for link in links:
                    if not isinstance(link, dict):
                        continue
                    ltitle = _strip_html(link.get("title") or link.get("value") or "")
                    combined = f"{sec_title} {ltitle}".strip()
                    safe = _sanitize_label(combined, self._pii_literals)
                    cls = _classify_label(combined)
                    reqs = [r for r in (link.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
                    if cls == "skip":
                        if safe and safe not in crawl["skipped_labels"] and len(crawl["skipped_labels"]) < MAX_SKIPPED_LABELS:
                            crawl["skipped_labels"].append(safe)
                        continue
                    if safe and safe not in crawl["menu_labels"] and len(crawl["menu_labels"]) < MAX_MENU_LABELS:
                        crawl["menu_labels"].append(safe)
                    if reqs:
                        if cls == "heat":
                            out.append((100, ltitle or sec_title or "Varme", reqs))
                        elif cls == "generic":
                            out.append((60, ltitle or sec_title or "Forbrug", reqs))
        else:
            # Fallback if a tenant nests links inside content[] instead of menuSections[].
            self._walk_menu_fallback(menu_page, out, crawl)

    def _walk_menu_fallback(
        self,
        node: Any,
        out: list[tuple[int, str, list[dict[str, Any]]]],
        crawl: dict[str, Any],
    ) -> None:
        if isinstance(node, dict):
            lbl = _strip_html(node.get("title") or node.get("value") or "")
            reqs = [r for r in (node.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
            if reqs and lbl:
                cls = _classify_label(lbl)
                safe = _sanitize_label(lbl, self._pii_literals)
                if cls == "skip":
                    if safe and safe not in crawl["skipped_labels"] and len(crawl["skipped_labels"]) < MAX_SKIPPED_LABELS:
                        crawl["skipped_labels"].append(safe)
                    return
                if safe and safe not in crawl["menu_labels"] and len(crawl["menu_labels"]) < MAX_MENU_LABELS:
                    crawl["menu_labels"].append(safe)
                if cls == "heat":
                    out.append((95, lbl, reqs))
                elif cls == "generic":
                    out.append((55, lbl, reqs))
            for k in ("content", "sections", "links", "tabList"):
                if k in node:
                    self._walk_menu_fallback(node[k], out, crawl)
        elif isinstance(node, list):
            for item in node:
                self._walk_menu_fallback(item, out, crawl)

    def _process_element_tree(
        self,
        root: dict[str, Any],
        page_label: str,
        today: date,
        crawl: dict[str, Any],
        *,
        stage: str,
        parent_hint: str = "",
        parent_date_hint: date | None = None,
    ) -> None:
        el_type = root.get("elementType")
        if el_type == 17:  # Me.file
            self._parse_file_element(root, page_label, today, crawl, parent_hint=parent_hint)
            return

        # Pre-scan page context (titles, chart labels, table headers, form Dato/Periode)
        # so unlabelled chartType=3 bars and bare day/hour rows inherit authoritative context.
        page_ctx = self._scan_page_context(root, page_label, parent_hint)
        full_ctx = " ".join(b for b in page_ctx["snippets"] if b)
        is_water_page = bool(
            _WATER_ONLY_SERIES_RE.search(f"{page_label} {parent_hint}")
            and not _HEAT_RE.search(f"{page_label} {parent_hint}")
        )
        page_energy_unit: str | None = None
        if not is_water_page:
            for m_unit in _UNIT_IN_TEXT_RE.finditer(full_ctx):
                cand_u = _detect_unit_from_text(m_unit.group(0))
                if cand_u in ("kWh", "MWh", "GWh", "Wh", "GJ", "MJ"):
                    page_energy_unit = cand_u
                    break
        has_energy_on_page = page_energy_unit is not None

        # Skip pages that are explicitly water-only.
        if _classify_label(f"{page_label} {parent_hint}".strip()) == "skip" and not has_energy_on_page:
            return

        # Response page's own Dato value is authoritative; fall back to requested hint only if blank.
        form_date: date | None = page_ctx["form_date"] or parent_date_hint
        form_date_mask: str = page_ctx["form_date_mask"]
        form_period: str = page_ctx["form_period"]
        has_chart_or_table: bool = page_ctx["has_chart_or_table"]

        elem_counts: Counter[str] = Counter()
        tabs_labels: list[str] = []
        button_labels: list[str] = []
        form_fields: list[str] = []
        charts_meta: list[dict[str, Any]] = []
        tables_meta: list[dict[str, Any]] = []

        def _walk(node: Any, ctx: str, depth: int = 0) -> None:
            if depth > 14 or node is None:
                return
            if isinstance(node, list):
                for item in node:
                    _walk(item, ctx, depth + 1)
                return
            if not isinstance(node, dict):
                return

            et = node.get("elementType")
            if isinstance(et, int):
                elem_counts[ELEMENT_TYPE_NAMES.get(et, f"type_{et}")] += 1

            local_title = _strip_html(
                node.get("title") or node.get("value") or node.get("label") or node.get("value1") or ""
            )
            sub_ctx = f"{ctx} {local_title}".strip() if local_title else ctx

            if et == 12:  # tabs
                for tab in node.get("tabList") or []:
                    if not isinstance(tab, dict):
                        continue
                    ttitle = _strip_html(tab.get("title") or "")
                    safe_t = _sanitize_label(ttitle, self._pii_literals)
                    cls_t = _classify_label(ttitle)
                    if safe_t and safe_t not in tabs_labels and len(tabs_labels) < 12:
                        tabs_labels.append(safe_t)
                    if cls_t == "skip":
                        continue
                    for r in tab.get("pageRequests") or []:
                        if isinstance(r, dict) and r.get("pageId"):
                            score = 90 if cls_t == "heat" else (70 if _PERIOD_BTN_RE.search(ttitle) else 50)
                            crawl["pending_controls"].append((score, ttitle or page_label, r, sub_ctx, form_date))
                    _walk(tab.get("content"), f"{ctx} {ttitle}".strip(), depth + 1)
                return

            if et == 6:  # chart (ngx-charts)
                meta = self._parse_chart_element(
                    node,
                    sub_ctx,
                    today,
                    crawl,
                    has_energy_on_page=has_energy_on_page,
                    page_energy_unit=page_energy_unit,
                    form_date=form_date,
                    form_period=form_period,
                )
                if meta and len(charts_meta) < 8:
                    charts_meta.append(meta)
                return

            if et == 7:  # table
                meta = self._parse_table_element(
                    node,
                    sub_ctx,
                    today,
                    crawl,
                    has_energy_on_page=has_energy_on_page,
                    form_date=form_date,
                    form_period=form_period,
                )
                if meta and len(tables_meta) < 6:
                    tables_meta.append(meta)
                # Follow heat/consumption row links if present.
                for row in node.get("rows") or []:
                    if not isinstance(row, dict):
                        continue
                    row_cells = _extract_table_cells(row, [])
                    row_txt = " ".join(_extract_cell_text(c) for c in row_cells)
                    row_reqs = [r for r in (row.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
                    if row_reqs and _classify_label(row_txt) in ("heat", "generic"):
                        crawl["pending_controls"].append((50, row_txt[:40] or page_label, row_reqs[0], sub_ctx, form_date))
                return

            if et == 14:  # widgetNavigation
                wtxt = f"{_strip_html(node.get('value1'))} {_strip_html(node.get('value2'))}".strip()
                cls_w = _classify_label(wtxt)
                if cls_w in ("heat", "generic"):
                    for r in node.get("pageRequests") or []:
                        if isinstance(r, dict) and r.get("pageId"):
                            score = 100 if cls_w == "heat" else 70
                            crawl["pending_controls"].append((score, wtxt[:40] or "Widget", r, wtxt[:40], None))
                return

            if et == 4:  # form
                self._inspect_form_element(
                    node,
                    sub_ctx,
                    form_fields,
                    crawl,
                    today=today,
                    has_chart_or_table=has_chart_or_table,
                    parent_label=page_label or parent_hint,
                )
                return

            if et in (2, 5):  # button / clickable text
                btxt = _strip_html(node.get("value") or "")
                reqs = [r for r in (node.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
                if reqs and btxt:
                    safe_b = _sanitize_label(btxt, self._pii_literals)
                    if et == 2 and safe_b and safe_b not in button_labels and len(button_labels) < 12:
                        button_labels.append(safe_b)
                    low_b = btxt.lower()
                    if any(w in low_b for w in ("eksport", "csv", "excel", "download")):
                        for r in reqs[:1]:
                            crawl["pending_files"].append((btxt[:40], r))
                    elif _classify_label(btxt) != "skip":
                        if _PERIOD_BTN_RE.search(btxt):
                            crawl["pending_controls"].append((85, f"{page_label}:{btxt}", reqs[0], sub_ctx, form_date))
                        elif _classify_label(btxt) in ("heat", "generic"):
                            crawl["pending_controls"].append((75, btxt[:40], reqs[0], sub_ctx, form_date))

            for child_key in ("sections", "content", "infoContent", "tipContent", "steps"):
                if child_key in node:
                    _walk(node[child_key], sub_ctx, depth + 1)

        _walk(root, f"{page_label} {parent_hint}".strip(), 0)

        if len(crawl["pages_seen"]) < MAX_PAGES_SEEN:
            pg_entry: dict[str, Any] = {
                "page_label": _sanitize_label(page_label or root.get("title") or stage, self._pii_literals) or stage,
                "element_counts": dict(elem_counts),
                "tabs_labels": tabs_labels,
                "button_labels": button_labels,
                "form_fields": form_fields,
                "charts": charts_meta,
                "tables": tables_meta,
            }
            if form_date_mask:
                pg_entry["form_date_mask"] = form_date_mask
            if form_period:
                pg_entry["form_period"] = _sanitize_label(form_period, self._pii_literals, max_len=24)
            crawl["pages_seen"].append(pg_entry)

    def _scan_page_context(
        self,
        root: dict[str, Any],
        page_label: str,
        parent_hint: str,
    ) -> dict[str, Any]:
        snippets: list[str] = [page_label, parent_hint, _strip_html(root.get("title"))]
        ctx_state: dict[str, Any] = {
            "snippets": snippets,
            "form_date": None,
            "form_date_mask": "",
            "form_period": "",
            "has_chart_or_table": False,
        }

        def _scan(node: Any, depth: int) -> None:
            if depth > 14 or node is None:
                return
            if isinstance(node, list):
                for item in node[:20]:
                    _scan(item, depth + 1)
                return
            if not isinstance(node, dict):
                return
            et = node.get("elementType")
            for k in ("title", "yAxisLabel", "xAxisLabel", "legendTitle", "value1"):
                val = _strip_html(node.get(k))
                if val and len(snippets) < 80:
                    snippets.append(val[:60])
            if et == 6:
                ctx_state["has_chart_or_table"] = True
                data = node.get("data") or []
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    nm = _strip_html(data[0].get("name"))
                    if nm and len(snippets) < 80:
                        snippets.append(nm[:40])
            elif et == 7:
                ctx_state["has_chart_or_table"] = True
                for h in node.get("headers") or []:
                    htxt = _extract_cell_text(h)
                    if htxt and len(snippets) < 80:
                        snippets.append(htxt[:60])
                return
            elif et == 3:
                flabel = _strip_html(node.get("label") or node.get("placeholder") or node.get("name") or "")
                ftype = str(node.get("type") or "").strip().lower()
                raw_val = node.get("value")
                if flabel and len(snippets) < 80:
                    snippets.append(flabel[:40])
                if ctx_state["form_date"] is None and raw_val is not None and (
                    ftype == "date" or "dato" in flabel.lower() or "date" in flabel.lower()
                ):
                    parsed_d, _ = _parse_form_date(raw_val)
                    if parsed_d is not None:
                        ctx_state["form_date"] = parsed_d
                        ctx_state["form_date_mask"] = _format_x_mask(str(raw_val))
                opts = node.get("options") or node.get("items") or []
                if isinstance(opts, list) and raw_val is not None:
                    for opt in opts:
                        if not isinstance(opt, dict):
                            continue
                        oval = opt.get("value") if "value" in opt else opt.get("id")
                        if oval is None:
                            continue
                        if oval == raw_val or str(oval) == str(raw_val):
                            olabel = _strip_html(opt.get("label") or opt.get("text") or opt.get("name") or "")
                            if olabel and len(snippets) < 80:
                                snippets.append(olabel[:40])
                            if not ctx_state["form_period"] and _PERIOD_ONLY_RE.search(olabel):
                                ctx_state["form_period"] = olabel
                            break
                return
            for k in ("sections", "content", "tabList", "infoContent", "tipContent", "steps"):
                if k in node:
                    _scan(node[k], depth + 1)

        _scan(root, 0)
        return ctx_state

    def _inspect_form_element(
        self,
        node: dict[str, Any],
        ctx: str,
        form_fields: list[str],
        crawl: dict[str, Any],
        *,
        today: date,
        has_chart_or_table: bool = True,
        parent_label: str = "",
    ) -> None:
        inputs: list[dict[str, Any]] = []
        buttons: list[dict[str, Any]] = []

        def _collect_form_children(children: Any, depth: int = 0) -> None:
            if depth > 4 or not isinstance(children, list):
                return
            for child in children:
                if not isinstance(child, dict):
                    continue
                cet = child.get("elementType")
                if cet == 3:
                    inputs.append(child)
                elif cet == 2:
                    buttons.append(child)
                elif "content" in child:
                    _collect_form_children(child.get("content"), depth + 1)

        _collect_form_children(node.get("content"))

        base_form: dict[str, Any] = {}
        period_field: str | None = None
        period_options: list[tuple[str, Any]] = []
        unit_field: str | None = None
        unit_options: list[tuple[str, Any]] = []
        date_field: str | None = None
        date_raw_val: Any = None
        date_parsed: date | None = None
        date_fmt_tag: str = "dd-mm-yyyy"
        is_calculator = False

        for inp in inputs:
            fname = str(inp.get("name") or inp.get("id") or "").strip()
            flabel = _strip_html(inp.get("label") or inp.get("placeholder") or fname)
            flabel_low = flabel.lower()
            ftype = str(inp.get("type") or "").strip().lower()
            safe_f = _sanitize_label(flabel or fname, self._pii_literals)
            if safe_f and safe_f not in form_fields and len(form_fields) < 10:
                form_fields.append(safe_f)
            if "boligstørrelse" in flabel_low or "sammenlign" in ctx.lower():
                is_calculator = True
            if not fname:
                continue
            val = inp.get("value")
            if val is not None:
                base_form[fname] = val
            opts = inp.get("options") or inp.get("items") or []
            is_date_input = ftype == "date" or (
                not (isinstance(opts, list) and opts)
                and ("dato" in flabel_low or "date" in flabel_low)
            )
            if is_date_input and date_field is None:
                date_field = fname
                date_raw_val = val
                date_parsed, date_fmt_tag = _parse_form_date(val)
            if not isinstance(opts, list) or not opts:
                continue
            # Prefer non-water heat meter option when multiple meters exist.
            heat_opt = None
            parsed_opts: list[tuple[str, Any]] = []
            for opt in opts:
                if not isinstance(opt, dict):
                    continue
                olabel = _strip_html(opt.get("label") or opt.get("text") or opt.get("name") or "")
                oval = opt.get("value") if "value" in opt else opt.get("id")
                if oval is None:
                    continue
                parsed_opts.append((olabel, oval))
                if heat_opt is None and _classify_label(olabel) == "heat":
                    heat_opt = oval
            if heat_opt is not None and fname not in base_form:
                base_form[fname] = heat_opt
            if any(_PERIOD_ONLY_RE.search(ol) for ol, _ in parsed_opts):
                period_field = fname
                period_options = parsed_opts
            elif any(_PERIOD_BTN_RE.search(ol) for ol, _ in parsed_opts):
                unit_field = fname
                unit_options = parsed_opts

        reqs = [r for r in (node.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
        if not reqs:
            for btn in buttons:
                creqs = [r for r in (btn.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
                if creqs:
                    reqs = creqs
                    break
        if not reqs:
            return
        template = reqs[0]
        p_hint = _strip_html(parent_label or ctx)[:40]

        if period_field and period_options:
            period_by_gran: dict[str, tuple[str, Any]] = {}
            for olabel, oval in period_options[:6]:
                if _classify_label(olabel) == "skip":
                    continue
                opt_copy = dict(template.get("option") or {})
                form_copy = dict(base_form)
                form_copy[period_field] = oval
                opt_copy["form"] = form_copy
                req_copy = {**template, "option": opt_copy}
                low_ol = olabel.lower()
                if re.search(r"\b(år|års|year)\b", low_ol):
                    score, gkey = 92, "annual"
                elif re.search(r"\b(måned|måneder|month)\b", low_ol):
                    score, gkey = 93, "monthly"
                elif re.search(r"\b(døgn|dag|dage|day)\b", low_ol):
                    score, gkey = 94, "daily"
                elif re.search(r"\b(time|timer|hour)\b", low_ol):
                    score, gkey = 95, "hourly"
                else:
                    score, gkey = 88, ""
                if gkey and gkey not in period_by_gran:
                    period_by_gran[gkey] = (olabel, oval)
                crawl["pending_controls"].append((score, f"form:{olabel[:24]}", req_copy, p_hint, date_parsed))

            # Queue bounded date-stepped historical queries on heating forms with a Dato input.
            if (
                date_field
                and has_chart_or_table
                and _classify_label(f"{parent_label} {ctx}") != "skip"
            ):
                tpl_raw = str(date_raw_val or "")
                hist_calls: list[tuple[int, str, str, date]] = []
                if "monthly" in period_by_gran:
                    prev_yr_d = date(today.year - 1, 12, 15)
                    hist_calls.append((76, "monthly", period_by_gran["monthly"][0], prev_yr_d))
                if "daily" in period_by_gran:
                    prev_mo_end = today.replace(day=1) - timedelta(days=1)
                    hist_calls.append((78, "daily", period_by_gran["daily"][0], prev_mo_end))
                    if crawl["first_sync"]:
                        two_mo_end = prev_mo_end.replace(day=1) - timedelta(days=1)
                        hist_calls.append((75, "daily", period_by_gran["daily"][0], two_mo_end))
                if "hourly" in period_by_gran:
                    max_days = 5 if crawl["first_sync"] else 3
                    for offset in range(1, max_days + 1):
                        hd = today - timedelta(days=offset)
                        if hd.isoformat() in crawl["cached_hourly_days"]:
                            continue
                        hist_calls.append((80, "hourly", period_by_gran["hourly"][0], hd))
                for score, gkey, olabel, target_d in hist_calls:
                    if date_parsed is not None and target_d == date_parsed:
                        continue
                    opt_copy = dict(template.get("option") or {})
                    form_copy = dict(base_form)
                    form_copy[period_field] = period_by_gran[gkey][1]
                    form_copy[date_field] = _format_form_date(target_d, date_fmt_tag, tpl_raw)
                    opt_copy["form"] = form_copy
                    req_copy = {**template, "option": opt_copy}
                    crawl["pending_controls"].append(
                        (score, f"form:{olabel[:16]}:{target_d.isoformat()}", req_copy, p_hint, target_d)
                    )
        elif unit_field and unit_options:
            if not has_chart_or_table and is_calculator:
                return
            for olabel, oval in unit_options[:4]:
                if _classify_label(olabel) == "skip":
                    continue
                opt_copy = dict(template.get("option") or {})
                form_copy = dict(base_form)
                form_copy[unit_field] = oval
                opt_copy["form"] = form_copy
                crawl["pending_controls"].append((40, f"form:{olabel[:24]}", {**template, "option": opt_copy}, p_hint, date_parsed))
        elif base_form:
            if not has_chart_or_table and is_calculator:
                return
            opt_copy = dict(template.get("option") or {})
            opt_copy["form"] = dict(base_form)
            crawl["pending_controls"].append((65, f"form:{_strip_html(ctx)[:24]}", {**template, "option": opt_copy}, p_hint, date_parsed))

    def _parse_chart_element(
        self,
        node: dict[str, Any],
        ctx: str,
        today: date,
        crawl: dict[str, Any],
        *,
        has_energy_on_page: bool,
        page_energy_unit: str | None = None,
        form_date: date | None = None,
        form_period: str = "",
    ) -> dict[str, Any]:
        x_axis = _strip_html(node.get("xAxisLabel") or "")
        y_axis = _strip_html(node.get("yAxisLabel") or "")
        legend = _strip_html(node.get("legendTitle") or "")
        chart_type = node.get("chartType")
        chart_ctx = f"{ctx} {x_axis} {y_axis} {legend}".strip()
        year_hint, month_hint, day_hint, gran_hint = _merge_hints(
            chart_ctx,
            today,
            form_date=form_date,
            form_period=form_period,
        )

        raw_data = node.get("data")
        if not isinstance(raw_data, list):
            return {
                "chart_type": chart_type,
                "x_axis": _sanitize_label(x_axis, self._pii_literals),
                "y_axis": _sanitize_label(y_axis, self._pii_literals),
                "legend": _sanitize_label(legend, self._pii_literals),
                "series_labels": [],
                "point_count": 0,
                "pts_parsed": 0,
                "x_format": "",
                "has_drilldown": False,
                "metric": None,
                "unit": None,
                "metric_source": "",
                "granularity": gran_hint,
            }

        # Normalize into list of (series_name, points_list).
        is_multi = bool(raw_data and isinstance(raw_data[0], dict) and isinstance(raw_data[0].get("series"), list))
        series_groups: list[tuple[str, list[dict[str, Any]]]] = []
        if is_multi:
            for grp in raw_data:
                if not isinstance(grp, dict):
                    continue
                sname = _strip_html(grp.get("name") or "")
                pts = [p for p in (grp.get("series") or []) if isinstance(p, dict)]
                series_groups.append((sname, pts))
        else:
            pts = [p for p in raw_data if isinstance(p, dict)]
            series_groups.append((legend or y_axis or "", pts))

        total_points = 0
        pts_parsed = 0
        has_drilldown = False
        first_x_sample = ""
        detected_metric: str | None = None
        detected_unit: str | None = None
        metric_source = ""
        detected_gran: str | None = gran_hint
        series_labels: list[str] = []

        # Safe month_hint fallback for bare daily numbers when form Dato was empty.
        eff_year_hint = year_hint
        eff_month_hint = month_hint
        if gran_hint == "daily" and eff_month_hint is None and series_groups:
            sample_names = [
                _strip_html(pt.get("name") or "")
                for _, pts in series_groups
                for pt in pts
                if _strip_html(pt.get("name") or "")
            ]
            max_days_cur = calendar.monthrange(today.year, today.month)[1]
            if sample_names and all(
                (m := _DAY_ONLY_RE.match(nm)) is not None and 1 <= int(m.group(1)) <= max_days_cur
                for nm in sample_names
            ):
                eff_year_hint = eff_year_hint or today.year
                eff_month_hint = today.month

        for sname, pts in series_groups:
            if sname:
                safe_s = _sanitize_label(sname, self._pii_literals)
                if safe_s and safe_s not in series_labels and len(series_labels) < 8:
                    series_labels.append(safe_s)
            m_src = ""
            metric, unit = _detect_metric(
                chart_ctx, sname, has_energy_on_page=has_energy_on_page
            )
            if metric is not None:
                m_src = "explicit"
            if metric is None and pts and isinstance(pts[0].get("extra"), dict):
                extra_unit = str(pts[0]["extra"].get("unit") or "")
                if extra_unit:
                    metric, unit = _detect_metric(
                        f"{chart_ctx} {extra_unit}", sname, has_energy_on_page=has_energy_on_page
                    )
                    if metric is not None:
                        m_src = "extra"
            if (
                metric is None
                and has_energy_on_page
                and page_energy_unit
                and not _WATER_ONLY_SERIES_RE.search(f"{chart_ctx} {sname}")
                and not re.search(r"(?:afkøl|temperatur|fremløb|retur|m\s*3|m³|°\s*c)", sname, re.IGNORECASE)
            ):
                metric, unit = ("energy", page_energy_unit)
                m_src = "inferred_page"
            if metric and detected_metric is None:
                detected_metric, detected_unit, metric_source = metric, unit, m_src

            store_src = "chart_inferred" if m_src == "inferred_page" else "chart"
            for pt in pts:
                total_points += 1
                raw_name = _strip_html(pt.get("name") or "")
                if not first_x_sample and raw_name:
                    first_x_sample = raw_name
                pt_reqs = [r for r in (pt.get("pageRequests") or []) if isinstance(r, dict) and r.get("pageId")]
                parsed_t = _parse_temporal_label(
                    raw_name,
                    year_hint=eff_year_hint,
                    month_hint=eff_month_hint,
                    day_hint=day_hint,
                    granularity_hint=gran_hint,
                )
                if pt_reqs:
                    has_drilldown = True
                    crawl["pending_drilldowns"].append(
                        (
                            raw_name or sname or "drill",
                            pt_reqs[0],
                            f"{chart_ctx} {raw_name}".strip(),
                            parsed_t[0] if parsed_t else "",
                            parsed_t[1] if parsed_t else raw_name,
                        )
                    )
                if metric is None or parsed_t is None:
                    continue
                val = parse_danish_number(pt.get("value"), allow_negative=False)
                if val is None:
                    continue
                gran, key = parsed_t
                detected_gran = gran
                self._store_point(crawl, metric, unit, gran, key, val, source=store_src)
                pts_parsed += 1

        return {
            "chart_type": chart_type,
            "x_axis": _sanitize_label(x_axis, self._pii_literals),
            "y_axis": _sanitize_label(y_axis, self._pii_literals),
            "legend": _sanitize_label(legend, self._pii_literals),
            "series_labels": series_labels,
            "point_count": total_points,
            "pts_parsed": pts_parsed,
            "x_format": _format_x_mask(first_x_sample),
            "has_drilldown": has_drilldown,
            "metric": detected_metric,
            "unit": detected_unit,
            "metric_source": metric_source,
            "granularity": detected_gran,
        }

    def _select_drilldowns(
        self,
        batch: list[tuple[str, dict[str, Any], str, str, str]],
        today: date,
        crawl: dict[str, Any],
    ) -> list[tuple[str, dict[str, Any], str]]:
        """Prioritize recent year/month/uncached-day drill-downs within request budget."""
        annual_items = [b for b in batch if b[3] == "annual"]
        monthly_items = [b for b in batch if b[3] == "monthly"]
        daily_items = [b for b in batch if b[3] == "daily"]
        other_items = [b for b in batch if b[3] not in ("annual", "monthly", "daily")]

        selected: list[tuple[str, dict[str, Any], str]] = []
        # Current year + previous year
        annual_items.sort(key=lambda x: x[4], reverse=True)
        for lbl, req, hint, _, _ in annual_items[:2]:
            selected.append((lbl, req, hint))

        # Latest 2 months
        monthly_items.sort(key=lambda x: x[4], reverse=True)
        for lbl, req, hint, _, _ in monthly_items[:2]:
            selected.append((lbl, req, hint))

        # Latest 3-5 uncached days
        uncached_days = [
            b for b in daily_items if b[4] not in crawl["cached_hourly_days"] and b[4] < today.isoformat()
        ]
        uncached_days.sort(key=lambda x: x[4], reverse=True)
        max_days = 5 if crawl["first_sync"] else 3
        for lbl, req, hint, _, _ in uncached_days[:max_days]:
            selected.append((lbl, req, hint))

        if not selected:
            for lbl, req, hint, _, _ in other_items[:3]:
                selected.append((lbl, req, hint))
        return selected

    def _parse_table_element(
        self,
        node: dict[str, Any],
        ctx: str,
        today: date,
        crawl: dict[str, Any],
        *,
        has_energy_on_page: bool,
        form_date: date | None = None,
        form_period: str = "",
    ) -> dict[str, Any]:
        raw_headers = node.get("headers") or []
        headers = [_extract_cell_text(h) for h in raw_headers]
        rows = node.get("rows") or []
        safe_headers = [_sanitize_label(h, self._pii_literals) for h in headers[:10] if h]
        row_count = len(rows) if isinstance(rows, list) else 0
        row_shape = _describe_row_shape(rows[0]) if row_count > 0 else ""
        meta: dict[str, Any] = {
            "headers": safe_headers,
            "row_count": row_count,
            "rows_parsed": 0,
            "row_shape": row_shape,
            "date_format": "",
            "val_format": "",
            "skip_reason": "",
        }
        if not headers:
            meta["skip_reason"] = "no_headers"
            return meta
        if not isinstance(rows, list) or not rows:
            meta["skip_reason"] = "no_rows"
            return meta

        date_col: int | None = None
        header_gran: str | None = None
        value_cols: list[tuple[int, str, str | None]] = []
        for idx, hdr in enumerate(headers):
            low = hdr.lower()
            hdr_unit = _detect_unit_from_text(hdr)
            if (
                date_col is None
                and hdr_unit is None
                and any(
                    k in low
                    for k in ("dato", "periode", "tid", "måned", "år", "dag", "time", "date", "period", "month", "year", "day", "hour")
                )
            ):
                date_col = idx
                if any(k in low for k in ("time", "hour")):
                    header_gran = "hourly"
                elif any(k in low for k in ("måned", "month")):
                    header_gran = "monthly"
                elif any(k in low for k in ("år", "year")):
                    header_gran = "annual"
                elif any(k in low for k in ("dato", "dag", "date", "day")):
                    header_gran = "daily"
                continue
            metric, unit = _detect_metric(ctx, hdr, has_energy_on_page=has_energy_on_page)
            if metric:
                value_cols.append((idx, metric, unit))

        if date_col is None:
            meta["skip_reason"] = "no_date_col"
            return meta
        if not value_cols:
            meta["skip_reason"] = "no_value_cols"
            return meta

        year_hint, month_hint, day_hint, gran_hint = _merge_hints(
            ctx,
            today,
            form_date=form_date,
            form_period=form_period,
            header_gran=header_gran,
        )

        # Safe fallback for daily bare day numbers when Dato input was empty/absent.
        parsed_rows_cells = [_extract_table_cells(row, headers) for row in rows]
        if gran_hint == "daily" and month_hint is None:
            sample_days = [
                _extract_cell_text(cells[date_col])
                for cells in parsed_rows_cells
                if date_col < len(cells) and _extract_cell_text(cells[date_col])
            ]
            max_days_cur = calendar.monthrange(today.year, today.month)[1]
            if sample_days and all(
                (m := _DAY_ONLY_RE.match(nm)) is not None and 1 <= int(m.group(1)) <= max_days_cur
                for nm in sample_days
            ):
                year_hint = year_hint or today.year
                month_hint = today.month

        rows_parsed = 0
        date_matches = 0
        first_dtxt = ""
        first_vtxt = ""
        for cells in parsed_rows_cells:
            if date_col >= len(cells):
                continue
            dtxt = _extract_cell_text(cells[date_col])
            if not first_dtxt and dtxt:
                first_dtxt = dtxt
            parsed_t = _parse_temporal_label(
                dtxt,
                year_hint=year_hint,
                month_hint=month_hint,
                day_hint=day_hint,
                granularity_hint=gran_hint,
            )
            if not parsed_t:
                continue
            date_matches += 1
            gran, key = parsed_t
            row_hit = False
            for col_idx, metric, unit in value_cols:
                if col_idx >= len(cells):
                    continue
                vtxt = _extract_cell_text(cells[col_idx])
                if not first_vtxt and vtxt:
                    first_vtxt = vtxt
                # Strip units and empty parens before parsing Danish/dot numbers.
                vtxt_num = re.sub(r"\(\s*\)", "", _UNIT_IN_TEXT_RE.sub("", vtxt)).strip()
                val = parse_danish_number(vtxt_num, allow_negative=False)
                if val is not None:
                    self._store_point(crawl, metric, unit, gran, key, val, source="table")
                    row_hit = True
            if row_hit:
                rows_parsed += 1

        meta["rows_parsed"] = rows_parsed
        meta["date_format"] = _format_x_mask(first_dtxt) if first_dtxt else ""
        meta["val_format"] = _mask_val_format(first_vtxt) if first_vtxt else ("empty" if row_count else "")
        if rows_parsed == 0:
            meta["skip_reason"] = "no_date_match" if date_matches == 0 else "no_num_match"
        return meta

    def _parse_file_element(
        self,
        node: dict[str, Any],
        page_label: str,
        today: date,
        crawl: dict[str, Any],
        *,
        parent_hint: str = "",
    ) -> None:
        mime = str(node.get("mimeType") or "").lower()
        name = str(node.get("name") or "").lower()
        raw_b64 = node.get("data")
        if not raw_b64 or not isinstance(raw_b64, str):
            return
        if not any(t in mime for t in ("csv", "text/plain", "tab-separated")) and not name.endswith(".csv"):
            return
        try:
            content = base64.b64decode(raw_b64).decode("utf-8-sig", errors="replace")
        except Exception:  # noqa: BLE001
            return
        sample = content[:2048]
        delim = ";" if sample.count(";") >= sample.count(",") else ","
        reader = csv.reader(io.StringIO(content), delimiter=delim)
        rows = list(reader)
        if len(rows) < 2:
            return
        fake_table = {
            "headers": [{"value": h} for h in rows[0]],
            "rows": [{"data": [{"value": c} for c in r]} for r in rows[1:400]],
        }
        ctx = f"{page_label} {parent_hint} {name}".strip()
        self._parse_table_element(
            fake_table,
            ctx,
            today,
            crawl,
            has_energy_on_page=bool(_HEAT_RE.search(ctx)),
        )

    def _store_point(
        self,
        crawl: dict[str, Any],
        metric: str,
        unit: str | None,
        gran: str,
        key: str,
        val: float,
        *,
        source: str,
    ) -> None:
        if not math.isfinite(val) or val < 0:
            return
        if metric == "energy":
            # Never let an unlabelled inferred chart overwrite an explicit table/chart value.
            exact_key = (gran, key)
            if source == "chart_inferred":
                if exact_key in crawl["energy_exact_keys"]:
                    return
            else:
                crawl["energy_exact_keys"].add(exact_key)
            factor = energy_to_kwh_factor(unit or "kWh")
            if factor is None:
                return
            kwh = round(val * factor, 3)
            if unit:
                crawl["energy_units_seen"].add(unit)
            crawl["energy_sources_seen"].add(f"{source}_{gran}")
            if gran == "hourly":
                crawl["hourly_kwh"][key] = kwh
            elif gran == "daily":
                crawl["daily_kwh"][key] = kwh
            elif gran == "monthly":
                crawl["monthly_kwh"][key] = kwh
            elif gran == "annual":
                crawl["annual_kwh"][key] = kwh
        elif metric == "volume":
            m3 = round(val, 4)
            if gran == "daily":
                crawl["daily_m3"][key] = m3
        elif metric == "cooling":
            if 0 < val < 150:
                deg = round(val, 2)
                if gran == "daily":
                    crawl["daily_cooling"][key] = deg
                elif gran == "monthly":
                    crawl["monthly_cooling"][key] = deg
                elif gran == "annual":
                    crawl["annual_cooling"][key] = deg
        elif metric == "return_temp":
            if 0 < val < 150 and gran == "daily":
                crawl["daily_temp_return"][key] = round(val, 2)
        elif metric == "forward_temp":
            if 0 < val < 180 and gran == "daily":
                crawl["daily_temp_forward"][key] = round(val, 2)

    def _build_result(self, today: date, crawl: dict[str, Any]) -> dict[str, Any]:
        # Strip strictly future days/hours and zero-valued current-day placeholder rows.
        today_s = today.isoformat()
        for dmap in (
            crawl["daily_kwh"],
            crawl["daily_m3"],
            crawl["daily_cooling"],
            crawl["daily_temp_return"],
            crawl["daily_temp_forward"],
        ):
            for k in list(dmap):
                if k > today_s or (k == today_s and dmap[k] == 0):
                    del dmap[k]
        for ts_iso in list(crawl["hourly_kwh"]):
            if ts_iso[:10] > today_s:
                del crawl["hourly_kwh"][ts_iso]

        # Roll hourly points into daily kWh where a full past day (>= 10h) isn't already supplied.
        hourly_by_day: dict[str, list[float]] = {}
        for ts_iso, kwh in crawl["hourly_kwh"].items():
            hourly_by_day.setdefault(ts_iso[:10], []).append(kwh)
        for day_s, vals in hourly_by_day.items():
            if day_s < today_s and day_s not in crawl["daily_kwh"] and len(vals) >= 10 and sum(vals) > 0:
                crawl["daily_kwh"][day_s] = round(sum(vals), 3)

        all_days = sorted(
            set(crawl["daily_kwh"])
            | set(crawl["daily_m3"])
            | set(crawl["daily_temp_return"])
            | set(crawl["daily_temp_forward"])
        )
        daily_rows: list[dict[str, Any]] = []
        for d_iso in all_days:
            row: dict[str, Any] = {"date": d_iso}
            if d_iso in crawl["daily_kwh"]:
                row["kwh"] = crawl["daily_kwh"][d_iso]
            if d_iso in crawl["daily_m3"]:
                row["m3"] = crawl["daily_m3"][d_iso]
            if d_iso in crawl["daily_temp_return"]:
                row["temp_return"] = crawl["daily_temp_return"][d_iso]
            if d_iso in crawl["daily_temp_forward"]:
                row["temp_forward"] = crawl["daily_temp_forward"][d_iso]
            daily_rows.append(row)

        monthly_energy: dict[str, dict[int, float]] = {}
        for ym, kwh in crawl["monthly_kwh"].items():
            try:
                yr_s, mo_s = ym.split("-")
                monthly_energy.setdefault(yr_s, {})[int(mo_s)] = kwh
            except ValueError:
                continue

        monthly_cooling: dict[str, dict[int, float]] = {}
        for ym, deg in crawl["monthly_cooling"].items():
            try:
                yr_s, mo_s = ym.split("-")
                monthly_cooling.setdefault(yr_s, {})[int(mo_s)] = deg
            except ValueError:
                continue

        annual_energy = dict(crawl["annual_kwh"])
        annual_cooling = dict(crawl["annual_cooling"])
        hourly_intervals = [
            {"start": ts_iso, "kwh": kwh}
            for ts_iso, kwh in sorted(crawl["hourly_kwh"].items())
        ]

        has_data = bool(daily_rows or monthly_energy or annual_energy or hourly_intervals)
        probe_only = not has_data

        counts = {
            "annual_years": len(annual_energy),
            "monthly_months": sum(len(v) for v in monthly_energy.values()),
            "daily_rows": len(daily_rows),
            "hourly_points": len(hourly_intervals),
            "m3_days": len(crawl["daily_m3"]),
            "cooling_days": len(crawl["daily_cooling"]),
            "temp_days": len(set(crawl["daily_temp_return"]) | set(crawl["daily_temp_forward"])),
        }
        probe_log = self._build_probe_log(crawl, counts, probe_only=probe_only)
        return {
            "daily_rows": daily_rows,
            "monthly_energy": monthly_energy,
            "annual_energy": annual_energy,
            "hourly_intervals": hourly_intervals,
            "daily_cooling": dict(crawl["daily_cooling"]),
            "monthly_cooling": monthly_cooling,
            "annual_cooling": annual_cooling,
            "energy_unit": (
                sorted(crawl["energy_units_seen"])[0]
                if crawl["energy_units_seen"]
                else None
            ),
            "energy_source": (
                ",".join(sorted(crawl["energy_sources_seen"]))
                if crawl["energy_sources_seen"]
                else None
            ),
            "requests": crawl["requests_used"],
            "location_meta": {
                "locationGuid": self.location_guid or "",
                "relationId": self.relation_id or "",
            },
            "probe_only": probe_only,
            "probe_log": probe_log,
        }

    def _build_probe_log(
        self,
        crawl: dict[str, Any],
        counts: dict[str, int],
        *,
        probe_only: bool,
    ) -> dict[str, Any]:
        # Re-sanitize stored labels against the final PII literal set.
        menu_labels = [_sanitize_label(lbl, self._pii_literals) for lbl in crawl["menu_labels"]]
        skipped_labels = [_sanitize_label(lbl, self._pii_literals) for lbl in crawl["skipped_labels"]]
        pages_seen: list[dict[str, Any]] = []
        for pg in crawl["pages_seen"]:
            pages_seen.append(
                {
                    **pg,
                    "page_label": _sanitize_label(pg.get("page_label"), self._pii_literals),
                    "tabs_labels": [_sanitize_label(x, self._pii_literals) for x in pg.get("tabs_labels") or []],
                    "button_labels": [_sanitize_label(x, self._pii_literals) for x in pg.get("button_labels") or []],
                    "form_fields": [_sanitize_label(x, self._pii_literals) for x in pg.get("form_fields") or []],
                    "charts": [
                        {
                            **ch,
                            "x_axis": _sanitize_label(ch.get("x_axis"), self._pii_literals),
                            "y_axis": _sanitize_label(ch.get("y_axis"), self._pii_literals),
                            "legend": _sanitize_label(ch.get("legend"), self._pii_literals),
                            "series_labels": [
                                _sanitize_label(s, self._pii_literals)
                                for s in ch.get("series_labels") or []
                            ],
                        }
                        for ch in pg.get("charts") or []
                    ],
                    "tables": [
                        {
                            **tb,
                            "headers": [
                                _sanitize_label(h, self._pii_literals)
                                for h in tb.get("headers") or []
                            ],
                        }
                        for tb in pg.get("tables") or []
                    ],
                }
            )

        bootstrap_diag: dict[str, Any] = {
            "user_current_status": self._user_current_status,
            "tenant_current_status": self._tenant_current_status,
            "loc_set_status": self._loc_set_status,
            "loc_set_rel_type": self._loc_set_rel_type,
            "core_pages": dict(crawl["core_pages"]),
        }

        # Intentionally avoids every key name present in diagnostics.TO_REDACT.
        summary_lines = [
            f"Forsyning Online probe (#155) | prefix={self.prefix} | auth={self.auth_method}",
            f"mode={'probe_only' if probe_only else 'data_extracted'} | locs={len(self.locations)} | reqs={crawl['requests_used']}/{self.max_relay_requests}{' (budget_hit)' if crawl['budget_hit'] else ''}",
            f"counts: ann={counts['annual_years']} mon={counts['monthly_months']} day={counts['daily_rows']} hr={counts['hourly_points']} m3={counts['m3_days']} cool={counts['cooling_days']} temp={counts['temp_days']}",
        ]
        diag_bits: list[str] = []
        if self._user_current_status is not None:
            diag_bits.append(f"user={self._user_current_status}")
        if self._tenant_current_status is not None:
            diag_bits.append(f"tenant={self._tenant_current_status}")
        if self._loc_set_status is not None:
            rel_sfx = f"({self._loc_set_rel_type})" if self._loc_set_rel_type else ""
            diag_bits.append(f"loc_set={self._loc_set_status}{rel_sfx}")
        page_bits = [f"{k}={v}" for k, v in crawl["core_pages"].items()]
        if diag_bits or page_bits:
            left = " ".join(diag_bits)
            right = " ".join(page_bits)
            sep = " | " if (left and right) else ""
            summary_lines.append(f"diag: {left}{sep}{right}")
        if crawl["attempts"]:
            summary_lines.append("attempts:")
            for att in crawl["attempts"]:
                summary_lines.append(
                    f"  - {att['attempt_stage']}: {att['outcome']} ({att['detail']})"
                )
        if menu_labels:
            summary_lines.append("menu: " + ", ".join(menu_labels[:12]))
        if skipped_labels:
            summary_lines.append("skipped: " + ", ".join(skipped_labels[:8]))
        for pg in pages_seen[:12]:
            ec = ",".join(f"{k}={v}" for k, v in sorted(pg["element_counts"].items())[:8])
            extra_pg = ""
            if pg.get("form_date_mask"):
                extra_pg += f" d={pg['form_date_mask']}"
            if pg.get("form_period"):
                extra_pg += f" p={pg['form_period']}"
            summary_lines.append(f"page '{pg['page_label']}': [{ec}]{extra_pg}")
            if pg["tabs_labels"]:
                summary_lines.append("  tabs: " + ", ".join(pg["tabs_labels"][:8]))
            if pg["button_labels"]:
                summary_lines.append("  btns: " + ", ".join(pg["button_labels"][:8]))
            if pg["form_fields"]:
                summary_lines.append("  forms: " + ", ".join(pg["form_fields"][:6]))
            for ch in pg["charts"][:4]:
                ms_sfx = f"/{ch['metric_source']}" if ch.get("metric_source") else ""
                summary_lines.append(
                    f"  chart(t={ch['chart_type']}, x='{ch['x_axis']}', y='{ch['y_axis']}', "
                    f"leg='{ch['legend']}', pts={ch['point_count']}, parsed={ch.get('pts_parsed', 0)}, "
                    f"fmt='{ch['x_format']}', drill={ch['has_drilldown']}, metric={ch['metric']}{ms_sfx}, "
                    f"unit={ch['unit']}, gran={ch['granularity']})"
                )
            for tb in pg["tables"][:3]:
                tb_bits = [f"rows={tb['row_count']}", f"parsed={tb.get('rows_parsed', 0)}", f"hdrs={tb['headers'][:6]}"]
                if tb.get("row_shape"):
                    tb_bits.append(f"shape={tb['row_shape']}")
                if tb.get("date_format"):
                    tb_bits.append(f"dfmt='{tb['date_format']}'")
                if tb.get("val_format"):
                    tb_bits.append(f"vfmt='{tb['val_format']}'")
                if tb.get("skip_reason"):
                    tb_bits.append(f"skip={tb['skip_reason']}")
                summary_lines.append("  table(" + ", ".join(tb_bits) + ")")
        if crawl["errors"]:
            summary_lines.append("errs: " + ",".join(sorted(set(crawl["errors"]))[:6]))

        # Final line-by-line scrub guarantees zero PII leakage while preserving indentation.
        scrubbed_lines = [
            ("  " if line.startswith("  ") else "") + _sanitize_label(line, self._pii_literals, max_len=240)
            for line in summary_lines
        ]
        summary_text = "\n".join(scrubbed_lines)
        if len(summary_text) > MAX_SUMMARY_CHARS:
            summary_text = summary_text[: MAX_SUMMARY_CHARS - 12] + "\n...(afkortet)"

        return {
            "version": 1,
            "auth_method": self.auth_method,
            "portal_prefix": self.prefix,
            "locations_count": len(self.locations),
            "probe_only": probe_only,
            "requests_used": crawl["requests_used"],
            "attempts": crawl["attempts"],
            "bootstrap_diag": bootstrap_diag,
            "menu_labels": menu_labels,
            "skipped_labels": skipped_labels,
            "pages_seen": pages_seen,
            "counts": counts,
            "summary_text": summary_text,
        }


def validate_forsyningonline_password(
    portal_url: str,
    username: str,
    password: str,
    *,
    prefix: str | None = None,
) -> list[dict[str, Any]]:
    """Log in once with username+password and return normalized locations (always discards creds)."""
    client = ForsyningOnlineClient(
        portal_url,
        username,
        password,
        prefix=prefix,
    )
    try:
        return client.login_password()
    finally:
        client.discard_credentials()
