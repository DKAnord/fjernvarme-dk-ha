"""Helpers for KMD Easy Energy (privacy, cache, identifiers)."""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse, urlunparse

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORAGE_VERSION

_LOGGER = logging.getLogger(__name__)

SENSITIVE_CACHE_KEYS = (
    "mitid_otp_code",
    "mitid_qr_svg",
    "mitid_qr_frames",
    "mitid_username",
    "mitid_username_masked",
    "access_token",
    "otp_code",
    "otp",
    "qr_svg",
    "Authorization",
    "authorization",
    "bearer",
    "cookie",
    "cookies",
    "set-cookie",
    "session",
    "session_id",
    "sessionId",
    "wt3SessionId",
    "refresh_token",
    "id_token",
    "code",
    "code_verifier",
    "client_secret",
    "api_key",
    "secret",
    "password",
    "wattson_refresh_token",
    "wattson_redirect_url",
    "wattson_user_id",
    "wattson_device_id",
    "webtools_username",
    "webtools_password",
    "webtools_session_id",
    "webtools_item_id",
    "verdo_username",
    "verdo_password",
    "verdo_token",
    "verdo_cid",
    "verdo_contract",
    "forsyningonline_username",
    "forsyningonline_password",
    "forsyningonline_location_guid",
    "forsyningonline_relation_id",
    "locationGuid",
    "relationId",
    "customerLocationId",
    "userDescription",
    "userDescription2",
    "eforsyning_username",
    "eforsyning_password",
    "eforsyning_installation_id",
    "Address",
    "Adresse",
    "cpr",
    "email",
    "phone",
    "telefon",
    "mobil",
    "CustomerName",
    "ForbrugerNavn",
    "KundeNavn",
    "InstallationId",
    "MeasurementPointId",
    "gsrn",
)


def _norm_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


_SENSITIVE_CACHE_KEYS_NORM = frozenset(_norm_key(k) for k in SENSITIVE_CACHE_KEYS)

_QS_SECRET_NAMES = (
    r"code|access_token|id_token|refresh_token|token|client_secret|cid|contract|"
    r"(?:j|wt3)?session_?id|samlresponse|samlrequest|relaystate|code_verifier|"
    r"api_?key|otp|password|passwd|pass|pw|secret|email|cpr|auth|key|sig|signature|"
    r"x-amz-signature|x-amz-security-token|x-amz-credential"
)
_REDACT_QS = re.compile(
    rf"([?&#](?:{_QS_SECRET_NAMES})=)[^&#\s\"'<>]+",
    re.IGNORECASE,
)
_REDACT_MATRIX_PARAM = re.compile(
    rf"(;(?:{_QS_SECRET_NAMES})=)[^?&#;\s\"'<>]+",
    re.IGNORECASE,
)
_REDACT_FORM_HEAD = re.compile(
    rf"^((?:{_QS_SECRET_NAMES})=)[^&#;\s\"'<>]+",
    re.IGNORECASE,
)
_REDACT_QS_BARE = re.compile(
    rf"(?:^|[?&#])(?:{_QS_SECRET_NAMES})=",
    re.IGNORECASE,
)
_REDACT_QS_VALUE = re.compile(
    r"([?&#][^=&#\s\"'<>]+)=([^&#\s\"'<>]*%[^&#\s\"'<>]*)",
    re.IGNORECASE,
)
_REDACT_VERDO_TOKEN = re.compile(r"(token\$eq:)[^&\s$\"'#<>]+", re.IGNORECASE)
_REDACT_VERDO_TOKEN_ENC = re.compile(
    r"(token(?:%24|%2524)eq(?:%3a|%253a))([^&\s\"'#<>]+)",
    re.IGNORECASE,
)
_VERDO_ENC_DELIM = re.compile(r"%(?:25)?24", re.IGNORECASE)
_REDACT_SCHEME_USERINFO = re.compile(r"(?<![A-Za-z0-9+.-])([a-zA-Z][a-zA-Z0-9+.-]{0,15}://)[^/\s?#@]+@")
_REDACT_PROTO_REL_USERINFO = re.compile(r"(^|[\s(\"'=,:])//[^/\s?#@]+@")
_REDACT_BEARER = re.compile(r"(Bearer\s+)\S+", re.IGNORECASE)
_REDACT_BASIC = re.compile(r"(Authorization:\s*Basic\s+)\S+|\b(Basic\s+)[A-Za-z0-9+/=]{6,}", re.IGNORECASE)
_REDACT_AUTH_TOKEN_SCHEME = re.compile(
    r"(Authorization:\s*Token\s+)\S+|\b(Token\s+)[A-Za-z0-9_.\-]{12,}",
    re.IGNORECASE,
)
_REDACT_COOKIE_HEADERS = re.compile(
    r"((?:Set-)?Cookie|X-API-Key)(\s*:\s*)[^\r\n]+",
    re.IGNORECASE,
)
_REDACT_AUTH_HEADER = re.compile(
    r"(Authorization[ \t]*:)(?!\s*(?:(?:Bearer|Basic|Token)\s+)?\[REDACTED\])[^\r\n]+",
    re.IGNORECASE,
)
# JWE (5 dot-separated parts, incl. empty encrypted key), classic JWT (3 parts), unsigned alg:none JWT.
_REDACT_JWT_OR_JWE = re.compile(
    r"(?<![A-Za-z0-9_-])"
    r"eyJ[A-Za-z0-9_-]{8,}"
    r"(?:\.[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r"|\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*)"
    r"(?![A-Za-z0-9_-])"
)
_REDACT_PROVIDER_TOKENS = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}"
    r"|glpat-[A-Za-z0-9_\-]{12,}"
    r"|hf_[A-Za-z0-9]{16,}"
    r"|npm_[A-Za-z0-9]{16,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|sk[-_](?:test|live|proj|svcacct|ant-api\d+)[-_A-Za-z0-9]{8,}"
    r"|sk-or-v\d+-[A-Za-z0-9_-]{16,}"
    r"|xox[baprs]-[0-9A-Za-z-]{20,}"
    r"|whsec_[A-Za-z0-9]{10,}"
    r")(?![A-Za-z0-9_-])"
)
_REDACT_XML_SECRET = re.compile(
    r"<((?:[A-Za-z0-9_.-]+:)?(?:Password|Passwd|Access[_-]?Token|Refresh[_-]?Token|"
    r"Id[_-]?Token|Auth[_-]?Token|Token|Client[_-]?Secret|Api[_-]?Key|Secret|"
    r"(?:wt3|j)?Session[_-]?Id|Otp(?:[_-]?Code)?|Cpr))>[^<]+</\1>",
    re.IGNORECASE,
)
_REDACT_KV_SECRET = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"((?:[A-Za-z0-9_-]{0,32}[_-])?(?:API[_-]?KEY|CLIENT[_-]?SECRET|ACCESS[_-]?TOKEN|REFRESH[_-]?TOKEN|"
    r"ID[_-]?TOKEN|AUTH[_-]?TOKEN|TOKEN|JWT|SECRET|PASSWORD|PASSWD|PASS|PWD|ADGANGSKODE|KODEORD|"
    r"(?:WT3|J)?SESSION[_-]?ID|SET-COOKIE|COOKIE|SAML(?:RESPONSE|REQUEST)|CODE[_-]?VERIFIER|"
    r"OTP(?:[_-]?CODE)?|PRIVATE[_-]?KEY)"
    r"[\"']?\s*[:=]\s*)"
    r"(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;\"'&<>]+)",
    re.IGNORECASE,
)
_PEM_BEGIN_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----",
    re.IGNORECASE,
)
_PEM_END_RE = re.compile(
    r"-----END [A-Z0-9 ]*(?:PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----",
    re.IGNORECASE,
)
_NUMERIC_OR_HEX_LABEL_RE = re.compile(r"^(?:0[xX][0-9a-fA-F]+|\d+)$")
_SAFE_UTILITY_ID_RE = re.compile(r"[a-z0-9_-]+")
_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost", ".localdomain", ".home.arpa")


def _is_ip_literal(host: str) -> bool:
    """True for canonical IPv4/IPv6 and non-canonical octal/hex/short IPv4 forms."""
    candidate = host.strip("[]")
    try:
        ipaddress.ip_address(candidate)
        return True
    except ValueError:
        pass
    try:
        socket.inet_aton(candidate)
        return True
    except OSError:
        pass
    labels = candidate.split(".")
    if labels and all(_NUMERIC_OR_HEX_LABEL_RE.fullmatch(lbl) for lbl in labels):
        return True
    return False


def validate_public_https_url(
    url: str | None,
    *,
    allow_hosts: Iterable[str] | None = None,
) -> str | None:
    """Validate that ``url`` is a public HTTPS URL on port 443.

    Rejects non-HTTPS schemes (``http://``, ``file://``, ``ftp://``, ``data:``),
    embedded credentials, non-443 ports, IP literals (IPv4/IPv6 including
    octal/hex/short/integer IPv4, loopback, RFC1918, link-local/metadata),
    control characters, single-label hostnames, and
    ``.local``/``.internal``/``.localhost`` hosts.

    When ``allow_hosts`` is supplied, the hostname must match one of the entries
    (exact match, or suffix match if the entry starts with ``"."``).
    Returns the normalized URL (with explicit ``:443`` stripped) or ``None``.
    """
    raw = str(url or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return None
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https":
        return None
    if parsed.username or parsed.password or "@" in parsed.netloc:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port not in (None, 443):
        return None
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or "." not in host:
        return None
    if host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return None
    if _is_ip_literal(host):
        return None
    if allow_hosts is not None:
        matched = False
        for entry in allow_hosts:
            allowed = str(entry or "").strip().lower().rstrip(".")
            if not allowed:
                continue
            if allowed.startswith("."):
                if host == allowed[1:] or host.endswith(allowed):
                    matched = True
                    break
            elif host == allowed:
                matched = True
                break
        if not matched:
            return None
    return urlunparse(("https", host, parsed.path, parsed.params, parsed.query, parsed.fragment))


def _redact_pem_blocks(text: str) -> str:
    """Linear-time removal of PEM/PGP private key blocks (avoids ReDoS on unclosed blocks)."""
    if "-----" not in text:
        return text
    out: list[str] = []
    pos = 0
    while True:
        begin = _PEM_BEGIN_RE.search(text, pos)
        if not begin:
            out.append(text[pos:])
            break
        out.append(text[pos : begin.start()])
        out.append("[REDACTED]")
        end = _PEM_END_RE.search(text, begin.end())
        if not end:
            break
        pos = end.end()
    return "".join(out)


def _redact_verdo_enc_match(match: re.Match[str]) -> str:
    prefix, tail = match.group(1), match.group(2)
    delim = _VERDO_ENC_DELIM.search(tail)
    if delim:
        return f"{prefix}[REDACTED]{tail[delim.start():]}"
    return f"{prefix}[REDACTED]"


def _redact_encoded_qs_match(match: re.Match[str]) -> str:
    prefix, val = match.group(1), match.group(2)
    decoded = val
    for _ in range(2):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
        if (
            _REDACT_QS_BARE.search(decoded)
            or _REDACT_VERDO_TOKEN.search(decoded)
            or _REDACT_SCHEME_USERINFO.search(decoded)
        ):
            return f"{prefix}=[REDACTED]"
    return match.group(0)


def redact_url(url: str | None) -> str:
    """Redact userinfo, OIDC/SAML/API tokens, encoded query secrets, and Verdo filters in URLs."""
    if not url:
        return ""
    text = str(url)
    text = _REDACT_SCHEME_USERINFO.sub(r"\1", text)
    text = _REDACT_PROTO_REL_USERINFO.sub(r"\1//", text)
    text = _REDACT_QS.sub(r"\1[REDACTED]", text)
    text = _REDACT_MATRIX_PARAM.sub(r"\1[REDACTED]", text)
    if "%" in text:
        text = _REDACT_VERDO_TOKEN_ENC.sub(_redact_verdo_enc_match, text)
        text = _REDACT_QS_VALUE.sub(_redact_encoded_qs_match, text)
    text = _REDACT_VERDO_TOKEN.sub(r"\1[REDACTED]", text)
    return text


def _redact_kv_match(match: re.Match[str]) -> str:
    prefix, val = match.group(1), match.group(2)
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return f"{prefix}{val[0]}[REDACTED]{val[0]}"
    return f"{prefix}[REDACTED]"


def redact_secret(value: str | None) -> str:
    """Redact bearer/basic/token auth, cookies, JWTs/JWEs, PEMs, API keys, KV secrets, and URLs."""
    if not value:
        return ""
    text = _redact_pem_blocks(str(value))
    text = _REDACT_COOKIE_HEADERS.sub(r"\1\2[REDACTED]", text)
    text = _REDACT_BEARER.sub(r"\1[REDACTED]", text)
    text = _REDACT_BASIC.sub(lambda m: f"{m.group(1) or m.group(2)}[REDACTED]", text)
    text = _REDACT_AUTH_TOKEN_SCHEME.sub(lambda m: f"{m.group(1) or m.group(2)}[REDACTED]", text)
    text = _REDACT_AUTH_HEADER.sub(r"\1 [REDACTED]", text)
    text = _REDACT_JWT_OR_JWE.sub("[REDACTED]", text)
    text = _REDACT_PROVIDER_TOKENS.sub("[REDACTED]", text)
    text = redact_url(text)
    text = _REDACT_FORM_HEAD.sub(r"\1[REDACTED]", text)
    text = _REDACT_XML_SECRET.sub(r"<\1>[REDACTED]</\1>", text)
    text = _REDACT_KV_SECRET.sub(_redact_kv_match, text)
    return text


def _sanitize_cache_value(value: Any, *, _depth: int = 0, _max_depth: int = 32) -> Any:
    if _depth > _max_depth:
        return None
    if isinstance(value, Mapping):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            if _norm_key(k) in _SENSITIVE_CACHE_KEYS_NORM:
                continue
            out[k] = _sanitize_cache_value(v, _depth=_depth + 1, _max_depth=_max_depth)
        return out
    if isinstance(value, list):
        return [_sanitize_cache_value(v, _depth=_depth + 1, _max_depth=_max_depth) for v in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_cache_value(v, _depth=_depth + 1, _max_depth=_max_depth) for v in value)
    if isinstance(value, set):
        return [_sanitize_cache_value(v, _depth=_depth + 1, _max_depth=_max_depth) for v in value]
    return value


def sanitize_cache(state: dict[str, Any]) -> dict[str, Any]:
    """Return a deeply sanitized copy of coordinator state safe to persist privately."""
    clean = _sanitize_cache_value(state)
    if not isinstance(clean, dict):
        return {}
    if clean.get("sync_state") not in (None, "idle"):
        clean["sync_state"] = "idle"
        clean["sync_message"] = ""
    elif clean.get("sync_message"):
        clean["sync_message"] = redact_secret(str(clean["sync_message"]))[:220]
    return clean


def strip_url_userinfo_host(portal_url: str | None) -> str:
    """Return normalized ``hostname`` (plus non-default port if present) with userinfo stripped."""
    parsed = urlparse((portal_url or "").strip())
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port and not (
        (parsed.scheme.lower() == "https" and port == 443)
        or (parsed.scheme.lower() == "http" and port == 80)
    ):
        return f"{host}:{port}"
    return host


def unique_id_for(utility_id: str | None, portal_url: str | None = None) -> str:
    """Stable config-entry unique_id: one entry per utility (or custom portal host)."""
    uid = (utility_id or "").strip().lower()
    if uid and uid != "custom":
        return uid
    host = strip_url_userinfo_host(portal_url)
    return f"custom:{host}" if host else "custom"


def store_for(hass: HomeAssistant, entry_id: str, owner: Any = None) -> Store:
    """Private .storage store for one config entry."""
    key = f"{DOMAIN}.{entry_id}"
    if owner is not None:
        try:
            return Store(hass, STORAGE_VERSION, key, owner=owner)
        except TypeError:
            pass
    return Store(hass, STORAGE_VERSION, key)


def legacy_www_cache_paths(hass: HomeAssistant, utility_id: str | None) -> list[Path]:
    """Historical (public) cache locations that must be migrated or deleted."""
    paths: list[Path] = []
    uid = (utility_id or "").strip().lower()
    if uid and _SAFE_UTILITY_ID_RE.fullmatch(uid):
        paths.append(Path(hass.config.path(f"www/varme/kmd_easy_energy_cache_{uid}.json")))
    paths.append(Path(hass.config.path("www/varme/kmd_easy_energy_cache.json")))
    # Unique-ify while keeping order
    seen: set[Path] = set()
    out: list[Path] = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            out.append(path)
    return out


def read_legacy_www_cache(paths: list[Path]) -> dict[str, Any]:
    """Read the first readable legacy JSON cache (run in executor)."""
    for path in paths:
        try:
            if path.exists() and path.is_file() and path.stat().st_size > 0:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data:
                    _LOGGER.info("Migrating legacy cache from %s", path)
                    return data
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not read legacy cache %s: %s", path, err)
    return {}


def delete_legacy_www_cache(paths: list[Path]) -> None:
    """Delete migrated public cache files only (run in executor)."""
    for path in paths:
        try:
            if path.exists() and path.is_file():
                path.unlink()
                _LOGGER.info("Removed public cache file %s", path)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Could not remove legacy cache %s: %s", path, err)


def cache_has_sensor_data(state: dict[str, Any] | None) -> bool:
    """True if cached state can populate sensors without a live API call."""
    if not state:
        return False
    if state.get("annual") or state.get("daily") or state.get("monthly"):
        return True
    if state.get("balance") or state.get("billing"):
        return True
    if state.get("hourly_kwh") or state.get("hourly_m3") or state.get("hdd_7d") is not None:
        return True
    return False
