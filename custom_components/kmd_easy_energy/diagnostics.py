"""Diagnostics for KMD Easy Energy with strict redaction of secrets and PII."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import KMDEasyEnergyCoordinator
from .kmd_supply import diagnostics_supplies
from .mitid_runner import sanitize_error_message
from .util import redact_secret

REDACTED = "**REDACTED**"

# Keys redacted from repair issue placeholders/data (HA 2027.1+).
ISSUE_KEYS_TO_REDACT = {"utility_name"}

# Keys that must never appear in a diagnostics download (tokens, MitID user,
# meter/customer identifiers, addresses, cookies, emails and other personal data).
# Matching in _redact_data() is case- and separator-insensitive; exact variants
# are also retained for callers passing TO_REDACT directly to async_redact_data.
TO_REDACT = {
    "access_token",
    "accessToken",
    "token",
    "refresh_token",
    "authorization",
    "Authorization",
    "bearer",
    "Bearer",
    "cookie",
    "Cookie",
    "cookies",
    "Cookies",
    "set-cookie",
    "Set-Cookie",
    "password",
    "Password",
    "secret",
    "Secret",
    "client_secret",
    "api_key",
    "apikey",
    "otp",
    "jwt",
    "JWT",
    "session",
    "Session",
    "session_id",
    "user_id",
    "title",
    "unique_id",
    "location",
    "location_id",
    "owner_name",
    "serial",
    "device_serial",
    "url",
    "error",
    "body",
    "mitid_username",
    "mitid_username_masked",
    "mitid_otp_code",
    "mitid_qr_svg",
    "mitid_qr_frames",
    "customer_id",
    "customer_number",
    "CustomerId",
    "customerId",
    "CustomerNumber",
    "Customer-Id",
    "Customer-Number",
    "CustomerName",
    "customer_name",
    "ForbrugerNavn",
    "KundeNavn",
    "Navn",
    "navn",
    "Brugernavn",
    "brugernavn",
    "username",
    "Username",
    "user_name",
    "InstallationId",
    "installationId",
    "installation_id",
    "InstallationNr",
    "installation_nr",
    "MeasurementPointId",
    "measurement_point_id",
    "MeasurementPoint",
    "measurement_point",
    "kmd_supply",
    "key",
    "selected_supply_key",
    "MeterId",
    "meter_id",
    "MeterNumber",
    "meter_number",
    "MeterSerial",
    "meter_serial",
    "SerialNumber",
    "serialNumber",
    "serial_number",
    "MaalerNr",
    "maaler_nr",
    "GSRN",
    "gsrn",
    "meter_code",
    "MeterCode",
    "device_id",
    "DeviceId",
    "deviceId",
    "Address",
    "address",
    "Street",
    "street",
    "StreetName",
    "HouseNumber",
    "house_number",
    "PostalCode",
    "postalCode",
    "postal_code",
    "PostNr",
    "postnr",
    "Postnummer",
    "City",
    "By",
    "bynavn",
    "location_name",
    "LocationName",
    "email",
    "Email",
    "email_address",
    "EmailAddress",
    "emailAddress",
    "EmailAdresse",
    "emailAdresse",
    "phone",
    "Phone",
    "PhoneNumber",
    "Telefon",
    "telefon",
    "Mobil",
    "mobil",
    "cpr",
    "CPR",
    "Name",
    "FullName",
    "FirstName",
    "LastName",
    "latitude",
    "longitude",
    "utility_latitude",
    "utility_longitude",
    "notify_service",
    # E|Forsyning credentials / identifiers
    "eforsyning_username",
    "eforsyning_password",
    "eforsyning_installation_id",
    "ForbrugerNr",
    "MålerNr",
    "Adresse",
    "EjendomNr",
    # Watts On credentials / identifiers
    "wattson_refresh_token",
    "wattson_redirect_url",
    "wattson_user_id",
    "wattson_device_id",
    "wattson_endpoint",
    "id_token",
    "code",
    "code_verifier",
    # Webtools 3 credentials / identifiers
    "webtools_username",
    "webtools_password",
    "webtools_item_id",
    "webtools_session_id",
    "sessionId",
    "Session-Id",
    "userId",
    "dataSerieId",
    "wt3SessionId",
    # Verdo Selvbetjening credentials / identifiers
    "verdo_username",
    "verdo_password",
    "verdo_contract",
    "verdo_cid",
    "verdo_token",
    "contractnumber",
    "meter_ids_consumption",
    "meter_ids_production",
    "meter_infos",
    # Forsyning Online (365Portal) credentials / identifiers
    "forsyningonline_username",
    "forsyningonline_password",
    "forsyningonline_location_guid",
    "forsyningonline_relation_id",
    "locationGuid",
    "relationId",
    "customerLocationId",
    "userDescription",
    "userDescription2",
}


def _normalize_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


_TO_REDACT_NORMALIZED = frozenset(_normalize_key(k) for k in TO_REDACT)

_SAFE_UNIT_NAMES = frozenset(
    {
        "kwh",
        "mwh",
        "gj",
        "wh",
        "m3",
        "m³",
        "°c",
        "c",
        "k",
        "kw",
        "mw",
        "l",
        "l/h",
        "l/t",
        "m3/h",
        "m³/h",
        "kwh/m2",
        "kwh/m²",
        "dkk",
        "kr",
    }
)

# Bounded, non-overlapping label pattern (O(n) linear scaling; supports Danish/Latin Unicode).
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+\-æøåÆØÅäöüß])"
    r"[A-Za-z0-9._%+\-æøåÆØÅäöüß]{1,64}"
    r"@"
    r"(?:[A-Za-z0-9\-æøåÆØÅäöüß]{1,63}\.){1,10}"
    r"[A-Za-zæøåÆØÅäöüß]{2,24}"
    r"(?![A-Za-z0-9æøåÆØÅäöüß])"
)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_CORR_UUID_RE = re.compile(
    r"(?<![A-Za-z0-9_])((?:correlation_id|request_id|trace_id|id)=)"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"(?![0-9a-fA-F-])",
    re.IGNORECASE,
)
_PATH_UUID_RE = re.compile(
    r"(/)([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})(?=[/?#\s]|$)"
)
_CPR_RE = re.compile(
    r"(?<!\d)"
    r"(?:0[1-9]|[12]\d|3[01])(?:0[1-9]|1[0-2])\d{2}[-–— ]?\d{4}"
    r"(?!\d)"
    r"|"
    r"(?<!\d)"
    r"(?:0[1-9]|[12]\d|3[01]) (?:0[1-9]|1[0-2]) \d{2}[-–— ]?\d{4}"
    r"(?!\d)"
)
_GSRN_RE = re.compile(r"(?<!\d)57\d{16}(?!\d)")
_PHONE_RE = re.compile(
    r"(?<!\d)"
    r"(?:\+45[.\- ]?|0045[.\- ]?)"
    r"(?:[2-9]\d[.\- ]\d{2}[.\- ]\d{2}[.\- ]\d{2}"
    r"|[2-9]\d{3}[.\- ]\d{4}"
    r"|[2-9]\d[.\- ]\d{6}"
    r"|[2-9]\d{7})"
    r"(?!\d)"
    r"|"
    r"(?<!\d)"
    r"(?!((?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?!\d))"
    r"(?!((?:19|20)\d{2}-(?:19|20)\d{2})(?!\d))"
    r"(?:[2-9]\d[.\- ]\d{2}[.\- ]\d{2}[.\- ]\d{2}"
    r"|[2-9]\d{3}[.\- ]\d{4}"
    r"|[2-9]\d[.\- ]\d{6}"
    r"|[2-9]\d{7})"
    r"(?!\d)"
    r"|"
    r"(?<!\d)\+(?!45\b)\d{1,3}[.\- ]\d{2,4}(?:[.\- ]\d{2,4}){1,3}(?!\d)"
)
_URL_IN_TEXT_RE = re.compile(
    r"(?:(?<![A-Za-z0-9+.-])[a-zA-Z][a-zA-Z0-9+.-]{0,15}://|(?<=[\s(\"'=,:])//)[^\s\"'<>)]+"
)


def _series_len(value: Any) -> int:
    if isinstance(value, (list, dict)):
        return len(value)
    return 0


def _sanitize_text(
    text: str,
    *,
    max_len: int | None = None,
    preserve_corr_uuid: bool = False,
    uuid_replacement: str | None = "[REDACTED]",
) -> str:
    """Scrub secrets, emails, GSRNs, CPRs, phones, and UUIDs BEFORE any truncation."""
    if not text:
        return text
    saved_uuids: list[str] = []
    if preserve_corr_uuid:
        def _stash(m: re.Match[str]) -> str:
            idx = len(saved_uuids)
            saved_uuids.append(m.group(0))
            return f"\x00CORRUUID{idx}\x00"

        text = _CORR_UUID_RE.sub(_stash, text)

    cleaned = sanitize_error_message(text, max_len=max(len(text), 4096) + 1024)
    cleaned = _EMAIL_RE.sub("[REDACTED]", cleaned)
    cleaned = _GSRN_RE.sub("[REDACTED]", cleaned)
    if uuid_replacement is not None:
        cleaned = _UUID_RE.sub(uuid_replacement, cleaned)
    else:
        cleaned = _PATH_UUID_RE.sub(r"\1DEVICE_ID", cleaned)
    cleaned = _CPR_RE.sub("[REDACTED]", cleaned)
    cleaned = _PHONE_RE.sub("[REDACTED]", cleaned)

    if saved_uuids:
        for idx, orig in enumerate(saved_uuids):
            cleaned = cleaned.replace(f"\x00CORRUUID{idx}\x00", orig)

    if max_len is not None:
        return cleaned[:max_len]
    return cleaned


def _sanitize_sync_message(msg: Any) -> str | None:
    """Sanitize sync_message so tokens, emails, CPRs, phones, and GSRNs never leak."""
    if not msg:
        return None
    text = _sanitize_text(
        str(msg),
        max_len=220,
        preserve_corr_uuid=True,
        uuid_replacement=None,
    )
    return text or None


def _strip_url_query(url: Any) -> Any:
    """Strip query params, fragments, embedded userinfo, and path PII from URLs."""
    if not isinstance(url, str):
        return url
    is_proto_rel = url.startswith("//")
    if not is_proto_rel and "://" not in url:
        return _sanitize_text(url, preserve_corr_uuid=True, uuid_replacement=None)
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parts.port}" if parts.port else host
        clean_path = _sanitize_text(
            parts.path,
            preserve_corr_uuid=False,
            uuid_replacement="DEVICE_ID",
        )
        return urlunsplit((parts.scheme, netloc, clean_path, "", ""))
    except ValueError:
        return "[REDACTED]"


def _sanitize_wattson_endpoint(value: Any) -> Any:
    """Redact literal UUIDs, query secrets, and PII from Watts On endpoint/probe strings."""
    if isinstance(value, str):
        return _sanitize_text(value, max_len=220, uuid_replacement="DEVICE_ID")
    if isinstance(value, Mapping):
        return {
            (_sanitize_text(k, uuid_replacement="DEVICE_ID") if isinstance(k, str) else k): (
                _sanitize_wattson_endpoint(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_sanitize_wattson_endpoint(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_wattson_endpoint(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return sorted((_sanitize_wattson_endpoint(v) for v in value), key=str)
    return value


def _sanitize_unit_names(units: Any) -> list[str]:
    out: list[str] = []
    for u in units or []:
        if not isinstance(u, Mapping):
            continue
        raw_name = u.get("Name") or u.get("Description")
        if raw_name is None or raw_name == "":
            continue
        name = str(raw_name).strip()
        if name.lower() in _SAFE_UNIT_NAMES:
            out.append(name)
        else:
            out.append("[REDACTED]")
    return out


def _redact_data(obj: Any, *, _depth: int = 0, _max_depth: int = 32) -> Any:
    """Recursive case/separator-insensitive redactor handling dict keys, tuple, and set."""
    if _depth > _max_depth:
        return REDACTED
    if isinstance(obj, Mapping):
        out: dict[Any, Any] = {}
        for k, v in obj.items():
            red_k = (
                _sanitize_text(k, preserve_corr_uuid=True, uuid_replacement=None)
                if isinstance(k, str)
                else k
            )
            if _normalize_key(k) in _TO_REDACT_NORMALIZED:
                out[red_k] = REDACTED if v is not None else None
            else:
                out[red_k] = _redact_data(v, _depth=_depth + 1, _max_depth=_max_depth)
        return out
    if isinstance(obj, list):
        return [_redact_data(item, _depth=_depth + 1, _max_depth=_max_depth) for item in obj]
    if isinstance(obj, tuple):
        return tuple(_redact_data(item, _depth=_depth + 1, _max_depth=_max_depth) for item in obj)
    if isinstance(obj, (set, frozenset)):
        return sorted(
            (_redact_data(item, _depth=_depth + 1, _max_depth=_max_depth) for item in obj),
            key=str,
        )
    if isinstance(obj, str):
        sanitized = _URL_IN_TEXT_RE.sub(lambda m: str(_strip_url_query(m.group(0))), obj) if "://" in obj or obj.startswith("//") else obj
        return _sanitize_text(sanitized, preserve_corr_uuid=True, uuid_replacement=None)
    return obj


def _sanitize_entry_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    out = dict(mapping)
    if "portal_url" in out:
        out["portal_url"] = _strip_url_query(out["portal_url"])
    return out


_OUTDOOR_KEYS = (
    "source",
    "entity_id",
    "sensor_status",
    "configured_location",
    "open_meteo_location",
    "ha_sensor_days",
    "open_meteo_days",
    "sensor_since",
    "pending",
)


def _outdoor_summary(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    return {k: value.get(k) for k in _OUTDOOR_KEYS}


def _sanitize_fo_probe_log(value: Any) -> Any:
    """Defense-in-depth scrub of UUIDs and PII in Forsyning Online probe_log summary_text."""
    if not isinstance(value, Mapping):
        return value
    out = dict(value)
    if isinstance(out.get("summary_text"), str):
        lines = out["summary_text"].splitlines()
        out["summary_text"] = "\n".join(
            _sanitize_text(line, preserve_corr_uuid=False, uuid_replacement="[REDACTED]")
            for line in lines
        )
    return out


def _summarize_coordinator(data: dict[str, Any] | None) -> dict[str, Any]:
    """Compact, non-PII snapshot of coordinator state for support dumps."""
    data = data or {}
    daily = data.get("daily") or {}
    wattson_raw = data.get("wattson")
    wattson_diag: dict[str, Any] | None = None
    if isinstance(wattson_raw, dict) and wattson_raw:
        wattson_diag = {
            k: (
                _sanitize_wattson_endpoint(wattson_raw.get(k))
                if k in ("endpoint", "probe")
                else (
                    {dk: wattson_raw[k].get(dk) for dk in ("kind", "type", "unit")}
                    if k == "device" and isinstance(wattson_raw.get(k), Mapping)
                    else wattson_raw.get(k)
                )
            )
            for k in (
                "endpoint",
                "probe",
                "device",
                "keys_seen",
                "quality_seen",
                "energy_unit",
                "interval_hours",
                "skipped",
                "assumptions",
                "detected",
                "intervals_last_fetch",
                "stored_intervals",
                "utilisations_days",
                "utilisations_status",
                "utilisations_fetched_on",
                "requests_last_sync",
            )
        }
    return {
        "utility": data.get("utility"),
        "utility_id": data.get("utility_id"),
        "utility_status": data.get("utility_status"),
        "backend": data.get("backend", "kmd"),
        "data_granularity": data.get("data_granularity", "hourly"),
        "auto_sync": data.get("auto_sync"),
        "auto_sync_interval_hours": data.get("auto_sync_interval_hours"),
        "daily_kwh_days": _series_len(data.get("daily_kwh_history")),
        "eforsyning": {
            "years": (data.get("eforsyning") or {}).get("years"),
            "readings_last_fetch": (data.get("eforsyning") or {}).get("readings_last_fetch"),
            "has_billing_summary": bool((data.get("eforsyning") or {}).get("billing_summary")),
            "has_benchmark": bool(data.get("benchmark")),
        }
        if data.get("eforsyning")
        else None,
        "wattson": wattson_diag,
        "webtools": {
            k: (data.get("webtools") or {}).get(k)
            for k in (
                "energy_unit",
                "penalty_type",
                "views_found",
                "daily_rows_last_fetch",
                "hourly_points_stored",
                "requests_last_sync",
                "detected",
            )
        }
        if data.get("webtools")
        else None,
        "verdo": {
            k: (data.get("verdo") or {}).get(k)
            for k in (
                "energy_unit",
                "energy_source",
                "cooling_unit",
                "daily_rows_last_fetch",
                "hourly_points_stored",
                "requests_last_sync",
                "detected",
            )
        }
        if data.get("verdo")
        else None,
        "forsyningonline": {
            k: (
                _sanitize_fo_probe_log((data.get("forsyningonline") or {}).get(k))
                if k == "probe_log"
                else (data.get("forsyningonline") or {}).get(k)
            )
            for k in (
                "energy_unit",
                "energy_source",
                "daily_rows_last_fetch",
                "monthly_points_last_fetch",
                "annual_years_last_fetch",
                "hourly_points_stored",
                "requests_last_sync",
                "detected",
                "probe_only",
                "probe_log",
            )
        }
        if data.get("forsyningonline")
        else None,
        "location": data.get("location"),
        "last_sync": data.get("last_sync"),
        "sync_reminder": data.get("sync_reminder"),
        "initial_setup_complete": bool(data.get("initial_setup_complete", True)),
        "sync_state": data.get("sync_state"),
        "sync_message": _sanitize_sync_message(data.get("sync_message")),
        "has_mitid_username": bool(data.get("has_mitid_username")),
        "updated": data.get("updated"),
        "bonus_temp": data.get("bonus_temp"),
        "penalty_temp": data.get("penalty_temp"),
        "hdd_7d": data.get("hdd_7d"),
        "energy_mtd_kwh": daily.get("total"),
        "hourly_kwh_points": data.get("hourly_kwh_points") or _series_len(data.get("hourly_kwh")),
        "hourly_m3_points": _series_len(data.get("hourly_m3")),
        "hourly_temp_points": _series_len(data.get("hourly_temp")),
        "kmd_cooling": data.get("kmd_cooling"),
        "meter_count": _series_len(data.get("meters")),
        "kmd_supplies": diagnostics_supplies(data.get("kmd_supplies")),
        "has_selected_supply": bool(data.get("selected_supply_key")),
        "available_unit_names": _sanitize_unit_names(data.get("available_units")),
        "weather_archive_fetched_on": data.get("weather_archive_fetched_on"),
        "outdoor_temp": _outdoor_summary(data.get("outdoor_temp")),
        "statistics_imported_on": data.get("statistics_imported_on"),
        "statistics_imported": data.get("statistics_imported"),
        "cache_schema_version": data.get("cache_schema_version"),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    coordinator: KMDEasyEnergyCoordinator | None = getattr(entry, "runtime_data", None)
    if coordinator is None:
        coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    raw = {
        "entry": {
            "title": entry.title,
            "unique_id": entry.unique_id,
            "domain": entry.domain,
            "version": entry.version,
            "data": _sanitize_entry_mapping(dict(entry.data)),
            "options": _sanitize_entry_mapping(dict(entry.options)),
        },
        "coordinator": _summarize_coordinator(
            None if coordinator is None else (coordinator.data or {})
        ),
    }
    return _redact_data(raw)
