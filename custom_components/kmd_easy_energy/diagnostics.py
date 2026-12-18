"""Diagnostics for KMD Easy Energy with strict redaction of secrets and PII."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .coordinator import KMDEasyEnergyCoordinator
from .kmd_supply import diagnostics_supplies
from .mitid_runner import sanitize_error_message

# Keys that must never appear in a diagnostics download (tokens, MitID user,
# meter/customer identifiers, addresses, cookies, emails and other personal data).
TO_REDACT = {
    "access_token",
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
    "jwt",
    "JWT",
    "session",
    "Session",
    "mitid_username",
    "mitid_username_masked",
    "mitid_otp_code",
    "mitid_qr_svg",
    "mitid_qr_frames",
    "customer_id",
    "customer_number",
    "CustomerId",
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
}

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_CPR_RE = re.compile(r"\b\d{6}-?\d{4}\b")
_GSRN_RE = re.compile(r"\b57\d{16}\b")


def _series_len(value: Any) -> int:
    if isinstance(value, (list, dict)):
        return len(value)
    return 0


def _sanitize_sync_message(msg: Any) -> str | None:
    """Sanitize sync_message so tokens, emails, UUIDs, CPRs, and GSRNs never leak."""
    if not msg:
        return None
    text = sanitize_error_message(str(msg), max_len=220)
    text = _EMAIL_RE.sub("[REDACTED]", text)
    text = _UUID_RE.sub("[REDACTED]", text)
    text = _GSRN_RE.sub("[REDACTED]", text)
    text = _CPR_RE.sub("[REDACTED]", text)
    return text or None


def _strip_url_query(url: Any) -> Any:
    """Strip query params, fragments, and embedded userinfo from URLs."""
    if not isinstance(url, str) or "://" not in url:
        return url
    try:
        parts = urlsplit(url)
        netloc = parts.hostname or ""
        if parts.port:
            netloc = f"{netloc}:{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        return "[REDACTED]"


def _sanitize_wattson_endpoint(value: Any) -> Any:
    """Redact literal UUIDs or query strings from Watts On endpoint/probe strings."""
    if isinstance(value, str):
        cleaned = _UUID_RE.sub("DEVICE_ID", value)
        return sanitize_error_message(cleaned, max_len=220)
    if isinstance(value, dict):
        return {k: _sanitize_wattson_endpoint(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_wattson_endpoint(v) for v in value]
    return value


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
                else wattson_raw.get(k)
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
        "available_unit_names": [
            u.get("Name") or u.get("Description")
            for u in (data.get("available_units") or [])
            if isinstance(u, dict)
        ],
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
    return async_redact_data(raw, TO_REDACT)
