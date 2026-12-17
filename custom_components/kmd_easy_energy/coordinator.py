"""Coordinator with full dashboard dataset, incremental cache, multi-unit support & Open-Meteo HDD."""

from __future__ import annotations

import asyncio
import calendar
import datetime as dt_mod
import hashlib
import json
import logging
import math
import re
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .api.eforsyning_client import EforsyningClient, EforsyningLoginError
from .api.kmd_client import KMDClient
from .api.wattson_client import (
    WattsOnAuthError,
    WattsOnClient,
    WattsOnError,
    WattsOnNotFound,
    WattsOnRateLimited,
    parse_heat_items,
    parse_heat_utilisations,
)
from .api.webtools_client import (
    WebtoolsClient,
    WebtoolsError,
    WebtoolsLoginError,
    async_get_webtools_ssl_context,
)
from .api.verdo_client import (
    VERDO_COOLING_MIN_TARGET_C,
    VerdoClient,
    VerdoError,
    VerdoLoginError,
    VerdoMitIDAuthenticator,
)
from .api.kmd_mitid_auth import KMDMitIDAuthenticator
from .const import (
    AUTO_SYNC_BACKENDS,
    AUTO_SYNC_INTERVAL_HOURS,
    BACKEND_EFORSYNING,
    BACKEND_KMD,
    BACKEND_VERDO,
    BACKEND_WATTSON,
    BACKEND_WEBTOOLS,
    BACKENDS,
    CONF_ACONTO_DKK_PER_YEAR,
    CONF_AUTO_SYNC,
    CONF_AUTO_SYNC_HOUR,
    CONF_AUTO_SYNC_INTERVAL_HOURS,
    CONF_BACKEND,
    CONF_BONUS_TEMP,
    CONF_FORWARD_TEMP,
    CONF_EF_INSTALLATION_ID,
    CONF_EF_PASSWORD,
    CONF_EF_SUPPLIER_ID,
    CONF_EF_USERNAME,
    CONF_CUSTOMER_ID,
    CONF_CUSTOMER_NUMBER,
    CONF_KMD_SUPPLY,
    CONF_MEASUREMENT_POINT_ID,
    CONF_OUTDOOR_TEMP_ENTITY,
    CONF_LOCATION_NAME,
    CONF_MITID_USERNAME,
    CONF_NOTIFY_SERVICE,
    CONF_PENALTY_TEMP,
    CONF_PORTAL_URL,
    CONF_PRICE_DKK_PER_KWH,
    CONF_SYNC_REMINDER,
    CONF_UTILITY,
    CONF_UTILITY_ID,
    CONF_UTILITY_STATUS,
    CONF_VERDO_AUTH_METHOD,
    CONF_VERDO_CID,
    CONF_VERDO_CONTRACT,
    CONF_VERDO_PASSWORD,
    CONF_VERDO_USERNAME,
    CONF_WATTS_DEVICE_ID,
    CONF_WATTS_ENDPOINT,
    CONF_WATTS_ENERGY_UNIT,
    CONF_WATTS_REFRESH_EXPIRES_AT,
    CONF_WATTS_REFRESH_TOKEN,
    CONF_WATTS_USER_ID,
    CONF_WT_ITEM_CATEGORY,
    CONF_WT_ITEM_ID,
    CONF_WT_PASSWORD,
    CONF_WT_USERNAME,
    DEFAULT_AUTO_SYNC,
    DEFAULT_AUTO_SYNC_HOUR,
    DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND,
    DEFAULT_AUTO_SYNC_INTERVAL_HOURS,
    DEFAULT_SYNC_REMINDER,
    DEFAULT_SYNC_REMINDER_BY_BACKEND,
    DEFAULT_WT_ITEM_CATEGORY,
    DOMAIN,
    EVENT_MITID_CHALLENGE,
    FIRST_SYNC_BACKFILL_MONTHS,
    SIGNAL_MITID_CHALLENGE,
    SYNC_BACKFILL_MONTHS,
    UPDATE_INTERVAL,
    VERDO_AUTH_MITID,
    VERDO_AUTH_PASSWORD,
    VERDO_DEFAULT_PORTAL_URL,
)
from .capabilities import (
    CAP_AUTO_SYNC,
    CAP_BENCHMARK,
    CAP_COOLING,
    CAP_EXPECTED_ENERGY,
    CAP_EXPECTED_RETURN,
    CAP_EXPECTED_VOLUME,
    CAP_FORWARD_TEMP,
    CAP_MITID,
    CAP_SETTLEMENT,
    _has_cooling,
    effective_capabilities,
    entity_capabilities,
    has_benchmark,
    has_expected_energy,
    has_expected_return,
    has_expected_volume,
    has_forward_temp,
)
from .eforsyning_mapping import apply_eforsyning_data
from .verdo_mapping import apply_verdo_data
from .wattson_mapping import apply_wattson_data
from .webtools_mapping import apply_webtools_data
from .outdoor_temp import (
    SENSOR_ERROR,
    Location,
    async_sensor_daily_means,
    combine_parts,
    merge_daily,
    part_summary,
    resolve_location,
    source_by_month,
    source_signature,
    usable_sensor_days,
)
from .kmd_supply import (
    MSG_MULTIPLE_HEAT,
    MSG_NO_HEAT,
    KMDSupplySelectionError,
    classify_kmd_meter,
    format_no_heat_message,
    meter_point_id,
    select_heat_meter,
    supply_key,
)
from .insights import (
    DK_TZ,
    analyze_temp_consumption_correlation,
    compact_hourly_point,
    copenhagen_today,
    daily_hdd_from_temps,
    daily_kwh_from_history,
    detect_abnormal_consumption,
    estimate_variable_costs,
    forecast_annual,
    hour_start_local,
    kwh_per_hdd,
    last_local_day,
    merge_hourly_points,
    motivation_dkk_per_kwh,
    motivation_status,
    parse_iso_dt,
)
from .statistics import async_get_statistics_base_sums, import_hourly_statistics
from .sync_reminder import compute_sync_reminder, parse_last_sync
from .tariff import (
    cached_utilities,
    expected_return_from_forward_temp,
    load_utilities,
    match_utility_for_entry,
    resolve_tariff,
)
from .util import (
    cache_has_sensor_data,
    delete_legacy_www_cache,
    legacy_www_cache_paths,
    read_legacy_www_cache,
    sanitize_cache,
    store_for,
)


_LOGGER = logging.getLogger(__name__)

HDD_BASE = 17.0  # °C – common Danish district heating base
WEATHER_ARCHIVE_START = dt_mod.date(2022, 1, 1)


def _open_meteo_daily(payload: dict[str, Any]) -> dict[str, float]:
    daily = (payload or {}).get("daily") or {}
    out: dict[str, float] = {}
    for d, t in zip(daily.get("time") or [], daily.get("temperature_2m_mean") or []):
        if t is not None:
            out[str(d)] = round(float(t), 1)
    return out

M_KEYS = ["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"]
M_FULL = [
    "Januar", "Februar", "Marts", "April", "Maj", "Juni",
    "Juli", "August", "September", "Oktober", "November", "December",
]


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _approx_monthly_hdd(monthly_avg_t: dict[str, float]) -> dict[str, float]:
    """HDD17 from monthly mean temperature when the daily archive is not in cache."""
    out: dict[str, float] = {}
    for ym, temp in monthly_avg_t.items():
        try:
            year, month = int(ym[:4]), int(ym[5:7])
            days = calendar.monthrange(year, month)[1]
        except (TypeError, ValueError):
            continue
        out[ym] = round(max(0.0, HDD_BASE - float(temp)) * days, 1)
    return out


def _insights_from_monthly(
    state: dict[str, Any],
    monthly_avg_t: dict[str, float],
    mon_hdd: dict[str, float],
) -> dict[str, Any]:
    """R², baseload and kWh/HDD from the current monthly series and stored temps."""
    pairs: list[tuple[float, float]] = []
    summer_vals: list[float] = []
    yr_totals: dict[str, dict[str, Any]] = {}
    cur_ym = copenhagen_today().strftime("%Y-%m")
    for y, mmap in (state.get("monthly") or {}).items():
        if not isinstance(mmap, dict):
            continue
        yr_totals[y] = {"kwh": 0.0, "hdd": 0.0, "months": 0}
        for idx, mk in enumerate(M_KEYS, 1):
            val = mmap.get(mk)
            if not isinstance(val, (int, float)) or isinstance(val, bool) or float(val) <= 0:
                continue
            ym = f"{y}-{idx:02d}"
            if ym in monthly_avg_t and ym != cur_ym:
                kwh = float(val)
                pairs.append((monthly_avg_t[ym], kwh))
                if idx in (7, 8):
                    summer_vals.append(kwh)
                yr_totals[y]["kwh"] += kwh
                yr_totals[y]["hdd"] += mon_hdd.get(ym, 0.0)
                yr_totals[y]["months"] += 1

    r2: float | None = None
    if len(pairs) > 5:
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        denom = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
        if denom > 0:
            r = sum((x - mx) * (y - my) for x, y in pairs) / denom
            r2 = round(r * r * 100, 1)

    # No invented default: a guessed 124 kWh/month would fabricate kWh/HDD
    # when summer months are missing or zero.
    baseload = round(sum(summer_vals) / len(summer_vals), 1) if summer_vals else None
    kwh_per_hdd: dict[str, float] = {}
    for y, st in sorted(yr_totals.items()):
        if st["hdd"] <= 0 or st["months"] < 6:
            continue
        if baseload is None:
            continue
        space = st["kwh"] - baseload * st["months"]
        # Skip years where "space heating" is not positive (missing data or
        # a baseload that already exceeds the year's consumption).
        if space <= 0:
            continue
        kwh_per_hdd[y] = round(space / st["hdd"], 2)

    return {
        "temp_r2_pct": r2,
        "temp_r2_reliable": bool(r2 is not None and r2 >= 25),
        "baseload_kwh_mo": baseload,
        "kwh_per_hdd": kwh_per_hdd,
    }


def refresh_insights(state: dict[str, Any]) -> None:
    """Rebuild insights from the current monthly series and cached weather.

    The weather archive is fetched at most once a day, but monthly kWh can
    change later the same day (e.g. after switching from El to Varme). Always
    recompute rather than keep yesterday's R² / baseload / kWh/HDD.
    """
    weather = state.get("weather") or {}
    monthly_avg_t = {
        str(k): float(v)
        for k, v in (weather.get("monthly_temp") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    if not monthly_avg_t:
        return
    mon_hdd = {
        str(k): float(v)
        for k, v in (weather.get("monthly_hdd") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    if not mon_hdd:
        mon_hdd = _approx_monthly_hdd(monthly_avg_t)
    state["insights"] = _insights_from_monthly(state, monthly_avg_t, mon_hdd)


def _compute_weather_and_insights(
    state: dict[str, Any], daily_temp: dict[str, float]
) -> dict[str, Any]:
    """Compute monthly/daily temp, R², baseload, and kWh/HDD17 from archive temps."""
    if not daily_temp:
        weather = state.get("weather") or {}
        refresh_insights(state)
        return {"weather": weather, "insights": state.get("insights") or {}}

    mon_t: dict[str, list[float]] = {}
    mon_hdd: dict[str, float] = {}
    for d, t in daily_temp.items():
        ym = d[:7]
        mon_t.setdefault(ym, []).append(t)
        mon_hdd[ym] = mon_hdd.get(ym, 0.0) + max(0.0, HDD_BASE - t)

    monthly_avg_t = {ym: round(sum(vs) / len(vs), 1) for ym, vs in sorted(mon_t.items())}
    cur_yr = str(copenhagen_today().year)
    prev_yr = str(copenhagen_today().year - 1)
    year_prefixes = (prev_yr + "-", cur_yr + "-")
    compact_m_temp = {
        ym: v for ym, v in monthly_avg_t.items() if ym.startswith(year_prefixes)
    }
    compact_m_hdd = {
        ym: round(v, 1) for ym, v in mon_hdd.items() if ym.startswith(year_prefixes)
    }
    recent_d_temp = dict(sorted(daily_temp.items())[-120:])
    weather = {
        "monthly_temp": compact_m_temp,
        "monthly_hdd": compact_m_hdd,
        "daily_temp": recent_d_temp,
    }
    insights = _insights_from_monthly(state, monthly_avg_t, mon_hdd)
    return {"weather": weather, "insights": insights}


# Private cache keys that belong to one meter / kundeforhold. Weather is kept
# (it is outdoor temperature, not consumption).
_CONSUMPTION_CACHE_KEYS = (
    "monthly",
    "monthly_m3",
    "annual",
    "daily",
    "daily_m3",
    "daily_kwh_history",
    "daily_history_fetched_on",
    "hourly",
    "hourly_kwh",
    "hourly_m3",
    "hourly_temp",
    "hourly_kwh_points",
    "hourly_backfill_fetched_on",
    "insights",
    "cost_estimate",
    "forecast",
    "overview",
    "settlement_period",
    "billing",
    "balance",
    "settlement",
    "return_temp",
    "daily_return_temp",
    "daily_forward_temp",
    "daily_expected_return_temp",
    "daily_m3_history",
    "daily_expected_kwh_history",
    "daily_expected_m3_history",
    "expected_return_temp",
    "expected_return_auto",
    "forward_temp",
    "forward_temp_source",
    "latest_reading",
    "statistics_imported_on",
    "statistics_imported",
    "cost_statistics_sig",
    "daily_hdd",
    "kmd_energy_factor",
    "kmd_energy_unit",
    "kmd_unscaled_migrated",
    "kmd_cooling",
    "cooling",
    "daily_cooling",
    "wattson",
    "wattson_hours",
    "wattson_utilisations",
    "webtools",
    "webtools_hours",
)


def clear_consumption_cache(state: dict[str, Any]) -> None:
    """Drop cached consumption so the next fetch is for the selected meter only."""
    for key in _CONSUMPTION_CACHE_KEYS:
        state.pop(key, None)


def _scale_num(val: float | int, factor: float) -> int | float:
    scaled = float(val) * factor
    return int(scaled) if scaled.is_integer() else round(scaled, 2)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _rebuild_hourly_mtd_from_points(
    hourly_kwh: list[dict[str, Any]],
    daily: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Rebuild the 24-hour MTD profile from scaled hourly points (excluding partial days)."""
    if not hourly_kwh:
        return None
    by_month: dict[tuple[int, int], dict[str, dict[int, list[float]]]] = {}
    for pt in hourly_kwh:
        if not isinstance(pt, dict) or not _is_num(pt.get("Value")):
            continue
        parsed = parse_iso_dt(str(pt.get("DateFrom") or ""))
        if not parsed:
            continue
        loc = hour_start_local(parsed)
        ym = (loc.year, loc.month)
        by_month.setdefault(ym, {}).setdefault(loc.date().isoformat(), {}).setdefault(
            loc.hour, []
        ).append(float(pt["Value"]))
    if not by_month:
        return None

    target_ym: tuple[int, int] | None = None
    partial_day_iso: str | None = None
    if isinstance(daily, dict) and daily.get("latest_date"):
        latest_s = str(daily["latest_date"])[:10]
        if daily.get("latest_complete") is False:
            partial_day_iso = latest_s
        try:
            latest_d = dt_mod.date.fromisoformat(latest_s)
            cand = (latest_d.year, latest_d.month)
            if cand in by_month:
                target_ym = cand
        except ValueError:
            pass
    if target_ym is None:
        target_ym = max(by_month)

    buckets: list[list[float]] = [[] for _ in range(24)]
    n_days = 0
    for day_iso, day_hrs in by_month[target_ym].items():
        if partial_day_iso and day_iso == partial_day_iso:
            continue
        if len(day_hrs) < 23:
            continue
        hr_avgs = {hr_idx: sum(vs) / len(vs) for hr_idx, vs in day_hrs.items()}
        if sum(1 for v in hr_avgs.values() if v > 0) < 12:
            continue
        n_days += 1
        for hr_idx, val in hr_avgs.items():
            if 0 <= hr_idx < 24:
                buckets[hr_idx].append(val)

    if n_days >= 1 and all(buckets):
        target_yr, target_mo = target_ym
        return {
            "period": f"{M_KEYS[target_mo - 1].lower()}-{target_yr} MTD ({n_days} dage)",
            "days_averaged": n_days,
            "kwh": [round(sum(b) / len(b), 2) for b in buckets],
        }
    return None


def _migrate_unscaled_kmd_cache(state: dict[str, Any]) -> bool:
    """Scale legacy unscaled MWh/GJ KMD cache values into kWh once."""
    if (
        state.get("backend", BACKEND_KMD) != BACKEND_KMD
        or state.get("kmd_energy_factor") is not None
        or state.get("kmd_unscaled_migrated")
    ):
        return False
    available_units = state.get("available_units") or []
    if not available_units or not cache_has_sensor_data(state):
        return False
    unit = KMDClient.find_energy_unit(available_units)
    factor = KMDClient.energy_factor(unit)
    if not isinstance(factor, (int, float)) or isinstance(factor, bool) or factor == 1.0:
        return False

    monthly = state.get("monthly")
    if isinstance(monthly, dict):
        for mmap in monthly.values():
            if not isinstance(mmap, dict):
                continue
            for mk, val in list(mmap.items()):
                if _is_num(val):
                    mmap[mk] = _scale_num(val, factor)

    annual = state.get("annual")
    if isinstance(annual, dict):
        for yr_s, val in list(annual.items()):
            mmap = monthly.get(yr_s) if isinstance(monthly, dict) else None
            if isinstance(mmap, dict) and mmap:
                annual[yr_s] = round(sum(v for v in mmap.values() if _is_num(v)))
            elif _is_num(val):
                annual[yr_s] = round(float(val) * factor)

    daily = state.get("daily")
    if isinstance(daily, dict):
        days = daily.get("days")
        numeric_days: list[tuple[int, int | float]] = []
        if isinstance(days, dict):
            for d_key, val in list(days.items()):
                if _is_num(val):
                    scaled_v = _scale_num(val, factor)
                    days[d_key] = scaled_v
                    try:
                        numeric_days.append((int(d_key), scaled_v))
                    except (TypeError, ValueError):
                        pass
        if numeric_days:
            numeric_days.sort(key=lambda pair: pair[0])
            vals = [v for _, v in numeric_days]
            stat_vals = (
                vals[:-1]
                if (daily.get("latest_complete") is False and len(vals) > 1)
                else vals
            )
            daily["total"] = round(sum(vals), 2)
            daily["gennemsnit"] = round(sum(stat_vals) / len(stat_vals), 1)
            daily["minimum"] = min(stat_vals)
            daily["maksimum"] = max(stat_vals)
        else:
            if _is_num(daily.get("total")):
                daily["total"] = round(float(daily["total"]) * factor, 2)
            if _is_num(daily.get("gennemsnit")):
                daily["gennemsnit"] = round(float(daily["gennemsnit"]) * factor, 1)
            for key in ("minimum", "maksimum"):
                if _is_num(daily.get(key)):
                    daily[key] = _scale_num(daily[key], factor)

    history = state.get("daily_kwh_history")
    if isinstance(history, dict):
        for d_iso, val in list(history.items()):
            if _is_num(val):
                history[d_iso] = _scale_num(val, factor)

    hourly_kwh = state.get("hourly_kwh")
    if isinstance(hourly_kwh, list):
        for pt in hourly_kwh:
            if isinstance(pt, dict) and _is_num(pt.get("Value")):
                pt["Value"] = round(float(pt["Value"]) * factor, 4)

    hourly = state.get("hourly")
    rebuilt_hourly = _rebuild_hourly_mtd_from_points(
        hourly_kwh if isinstance(hourly_kwh, list) else [],
        daily if isinstance(daily, dict) else None,
    )
    if rebuilt_hourly is not None:
        state.setdefault("hourly", {}).update(rebuilt_hourly)
    elif isinstance(hourly, dict) and isinstance(hourly.get("kwh"), list):
        hourly["kwh"] = [
            round(float(v) * factor, 2) if _is_num(v) else v for v in hourly["kwh"]
        ]

    forecast = state.get("forecast")
    ov = state.get("overview") if isinstance(state.get("overview"), dict) else {}
    raw_act = ov["Actual"].get("Value") if isinstance(ov.get("Actual"), dict) else None
    raw_exp = ov["Expected"].get("Value") if isinstance(ov.get("Expected"), dict) else None
    if isinstance(forecast, dict):
        for key, raw_v in (("expected_kwh", raw_act), ("budget_kwh", raw_exp)):
            if _is_num(raw_v):
                forecast[key] = round(float(raw_v) * factor)
            elif _is_num(forecast.get(key)):
                forecast[key] = round(float(forecast[key]) * factor)
        if _is_num(forecast.get("expected_kwh")):
            forecast["kmd_actual_kwh"] = forecast["expected_kwh"]
            forecast["source"] = "kmd"

    state["kmd_unscaled_migrated"] = factor
    state["kmd_energy_unit"] = str((unit or {}).get("Name") or "")
    refresh_insights(state)
    return True


def consumption_history_stale(state: dict[str, Any], tolerance: float = 0.25) -> bool:
    """True when daily/hourly history does not add up to the current monthly series.

    Typical after a kundeforhold switch: ZoomLevel=1 monthly bars were
    overwritten with Varme, but daily_kwh_history / hourly_kwh still hold El.
    """
    history = state.get("daily_kwh_history") or {}
    monthly = state.get("monthly") or {}
    if not isinstance(history, dict) or not isinstance(monthly, dict):
        return False
    for year, mmap in monthly.items():
        if not isinstance(mmap, dict):
            continue
        for idx, mk in enumerate(M_KEYS, 1):
            expected = mmap.get(mk)
            if not isinstance(expected, (int, float)) or isinstance(expected, bool) or expected <= 0:
                continue
            prefix = f"{year}-{idx:02d}-"
            days = [
                float(v)
                for k, v in history.items()
                if str(k).startswith(prefix) and isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            if len(days) < 20:
                continue
            got = sum(days)
            if abs(got - float(expected)) / float(expected) > tolerance:
                return True
    return False



def date_offset_months(day: dt_mod.date, months: int) -> dt_mod.date:
    """Shift a date by a whole number of months, keeping day=1 for the result."""
    year = day.year
    month = day.month + months
    while month <= 0:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return dt_mod.date(year, month, 1)


_COOLING_MONTH_NAMES: dict[str, str] = {
    "jan": "Jan",
    "januar": "Jan",
    "january": "Jan",
    "feb": "Feb",
    "februar": "Feb",
    "february": "Feb",
    "mar": "Mar",
    "marts": "Mar",
    "march": "Mar",
    "apr": "Apr",
    "april": "Apr",
    "maj": "Maj",
    "may": "Maj",
    "jun": "Jun",
    "juni": "Jun",
    "june": "Jun",
    "jul": "Jul",
    "juli": "Jul",
    "july": "Jul",
    "aug": "Aug",
    "august": "Aug",
    "sep": "Sep",
    "sept": "Sep",
    "september": "Sep",
    "okt": "Okt",
    "oktober": "Okt",
    "oct": "Okt",
    "october": "Okt",
    "nov": "Nov",
    "november": "Nov",
    "dec": "Dec",
    "december": "Dec",
}


def _cooling_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _parse_cooling_month_key(row: dict[str, Any]) -> str | None:
    """Resolve M_KEYS ('Jan'..'Dec') from a KMD CoolingData row."""
    for key in ("DateFrom", "Date"):
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        parsed = parse_iso_dt(raw)
        if parsed is not None:
            return M_KEYS[parsed.astimezone(DK_TZ).month - 1]
        m = re.match(r"^\d{4}-(\d{1,2})\b", raw)
        if m:
            mo = int(m.group(1))
            if 1 <= mo <= 12:
                return M_KEYS[mo - 1]

    period = str(row.get("Period") or "").strip().lower()
    if not period:
        return None
    if period.isdigit():
        mo = int(period)
        return M_KEYS[mo - 1] if 1 <= mo <= 12 else None
    m_ym = re.match(r"^\d{4}[-/](\d{1,2})\b", period)
    if m_ym:
        mo = int(m_ym.group(1))
        if 1 <= mo <= 12:
            return M_KEYS[mo - 1]
    m_my = re.match(r"^(\d{1,2})[-/]\d{4}$", period)
    if m_my:
        mo = int(m_my.group(1))
        if 1 <= mo <= 12:
            return M_KEYS[mo - 1]
    for tok in re.findall(r"[a-zæøå]+", period):
        if tok in _COOLING_MONTH_NAMES:
            return _COOLING_MONTH_NAMES[tok]
        if len(tok) >= 3 and tok[:3] in _COOLING_MONTH_NAMES:
            return _COOLING_MONTH_NAMES[tok[:3]]
    return None


def _parse_cooling_day_iso(row: dict[str, Any], yr: int, mo: int) -> str | None:
    """Resolve YYYY-MM-DD in Copenhagen local time from a daily KMD CoolingData row."""
    for key in ("DateFrom", "Date"):
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        parsed = parse_iso_dt(raw)
        if parsed is not None:
            return parsed.astimezone(DK_TZ).date().isoformat()
        m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})\b", raw)
        if m_iso:
            try:
                return dt_mod.date(
                    int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
                ).isoformat()
            except ValueError:
                pass

    period = str(row.get("Period") or "").strip()
    if not period:
        return None
    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})\b", period)
    if m_iso:
        try:
            return dt_mod.date(
                int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            ).isoformat()
        except ValueError:
            return None
    m_dmy = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", period)
    if m_dmy:
        try:
            return dt_mod.date(
                int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1))
            ).isoformat()
        except ValueError:
            return None
    m_dm = re.match(r"^(\d{1,2})[./](\d{1,2})\.?$", period)
    if m_dm:
        try:
            return dt_mod.date(yr, int(m_dm.group(2)), int(m_dm.group(1))).isoformat()
        except ValueError:
            return None
    m_day = re.match(r"^(\d{1,2})\.?$", period)
    if m_day:
        try:
            return dt_mod.date(yr, mo, int(m_day.group(1))).isoformat()
        except ValueError:
            return None
    return None


def _weighted_cooling_avg(
    month_vals: dict[str, float],
    flow_w: dict[str, float],
    energy_w: dict[str, float],
) -> float | None:
    if not month_vals:
        return None
    for weights in (flow_w, energy_w):
        if all(weights.get(mk, 0.0) > 0.0 for mk in month_vals):
            total_w = sum(weights[mk] for mk in month_vals)
            return round(sum(val * weights[mk] for mk, val in month_vals.items()) / total_w, 1)
    for weights in (flow_w, energy_w):
        paired = [(val, weights[mk]) for mk, val in month_vals.items() if weights.get(mk, 0.0) > 0.0]
        if paired:
            total_w = sum(w for _, w in paired)
            return round(sum(v * w for v, w in paired) / total_w, 1)
    return round(sum(month_vals.values()) / len(month_vals), 1)


def _apply_kmd_cooling_monthly(
    state: dict[str, Any], yr: int, mo: int, payload: dict[str, Any] | None
) -> dict[str, int]:
    """Extract monthly DegreesOut (return °C), DegreesIn (supply °C) & Flow (m³)."""
    rows = (payload or {}).get("CoolingData") or []
    if not isinstance(rows, list):
        return {"monthly_rt": 0, "monthly_fwd": 0, "monthly_flow": 0}

    rt_monthly: dict[str, float] = {}
    fwd_monthly: dict[str, float] = {}
    cool_monthly: dict[str, float] = {}
    flow_monthly: dict[str, float] = {}
    energy_monthly: dict[str, float] = {}

    for row in rows:
        if not isinstance(row, dict):
            continue
        mk = _parse_cooling_month_key(row)
        if not mk:
            continue
        deg_out = _cooling_float(row.get("DegreesOut"))
        valid_out = deg_out is not None and 5.0 <= deg_out <= 95.0
        if valid_out:
            rt_monthly[mk] = round(deg_out, 1)
        deg_in = _cooling_float(row.get("DegreesIn"))
        valid_in = (
            deg_in is not None
            and 20.0 <= deg_in <= 130.0
            and (not valid_out or deg_in > deg_out)
        )
        if valid_in:
            fwd_monthly[mk] = round(deg_in, 1)
        if valid_out and valid_in and deg_in > deg_out:
            cool_monthly[mk] = round(deg_in - deg_out, 1)
        flow = _cooling_float(row.get("Flow"))
        if flow is not None and flow > 0.0:
            flow_monthly[mk] = round(flow, 2)
        energy = _cooling_float(row.get("Energy"))
        if energy is not None and energy > 0.0:
            energy_monthly[mk] = energy

    yr_s = str(yr)
    rt_dict = dict(state.get("return_temp") or {})
    if rt_monthly:
        rt_dict[f"monthly_{yr_s}"] = rt_monthly
        ann_rt = _weighted_cooling_avg(rt_monthly, flow_monthly, energy_monthly)
        if ann_rt is not None:
            ann_map = dict(rt_dict.get("annual") or {})
            ann_map[yr_s] = ann_rt
            rt_dict["annual"] = ann_map
    if fwd_monthly:
        rt_dict[f"forward_monthly_{yr_s}"] = fwd_monthly
        ann_fwd = _weighted_cooling_avg(fwd_monthly, flow_monthly, energy_monthly)
        if ann_fwd is not None:
            fwd_map = dict(rt_dict.get("forward_annual") or {})
            fwd_map[yr_s] = ann_fwd
            rt_dict["forward_annual"] = fwd_map
    if rt_monthly or fwd_monthly:
        state["return_temp"] = rt_dict

    if cool_monthly:
        cool_dict = dict(state.get("cooling") or {})
        cool_dict[f"monthly_{yr_s}"] = cool_monthly
        ann_cool = _weighted_cooling_avg(cool_monthly, flow_monthly, energy_monthly)
        if ann_cool is not None:
            c_ann_map = dict(cool_dict.get("annual") or {})
            c_ann_map[yr_s] = ann_cool
            cool_dict["annual"] = c_ann_map
        state["cooling"] = cool_dict

    if flow_monthly:
        mon_m3 = dict(state.get("monthly_m3") or {})
        mon_m3[yr_s] = dict(flow_monthly)
        state["monthly_m3"] = mon_m3

    cur_mk = M_KEYS[mo - 1]
    if (
        cur_mk in flow_monthly
        and not state.get("hourly_m3")
        and (
            not state.get("daily_m3_history")
            or (state.get("daily_m3") or {}).get("source") == "kmd_cooling"
        )
    ):
        state["daily_m3"] = {
            "month": f"{M_FULL[mo - 1]} {yr}",
            "total": round(flow_monthly[cur_mk], 2),
            "source": "kmd_cooling",
        }

    return {
        "monthly_rt": len(rt_monthly),
        "monthly_fwd": len(fwd_monthly),
        "monthly_flow": len(flow_monthly),
    }


def _apply_kmd_cooling_daily(
    state: dict[str, Any],
    yr: int,
    mo: int,
    payload: dict[str, Any] | None,
    *,
    populate_m3: bool,
) -> int:
    """Extract daily DegreesOut, DegreesIn and optional Flow (m³) for the current month."""
    rows = (payload or {}).get("CoolingData") or []
    if not isinstance(rows, list):
        return 0

    daily_rt = dict(state.get("daily_return_temp") or {})
    daily_fwd = dict(state.get("daily_forward_temp") or {})
    daily_cool = dict(state.get("daily_cooling") or {})
    daily_m3 = dict(state.get("daily_m3_history") or {})
    month_prefix = f"{yr:04d}-{mo:02d}-"
    cur_month_flows: dict[str, float] = {}
    cur_month_cool: dict[str, float] = {}
    latest_day: str | None = None
    latest_rt: float | None = None
    latest_fwd: float | None = None
    latest_cool: float | None = None
    count = 0

    for row in rows:
        if not isinstance(row, dict):
            continue
        day_iso = _parse_cooling_day_iso(row, yr, mo)
        if not day_iso:
            continue
        row_used = False
        deg_out = _cooling_float(row.get("DegreesOut"))
        valid_out = deg_out is not None and 5.0 <= deg_out <= 95.0
        if valid_out:
            daily_rt[day_iso] = round(deg_out, 1)
            row_used = True
        deg_in = _cooling_float(row.get("DegreesIn"))
        valid_in = (
            deg_in is not None
            and 20.0 <= deg_in <= 130.0
            and (not valid_out or deg_in > deg_out)
        )
        if valid_in:
            daily_fwd[day_iso] = round(deg_in, 1)
            row_used = True
        if valid_out and valid_in and deg_in > deg_out:
            c_val = round(deg_in - deg_out, 2)
            daily_cool[day_iso] = c_val
            if day_iso.startswith(month_prefix):
                cur_month_cool[str(int(day_iso[8:10]))] = round(c_val, 1)
        if populate_m3:
            flow = _cooling_float(row.get("Flow"))
            if flow is not None and flow > 0.0:
                flow_v = round(flow, 3)
                daily_m3[day_iso] = flow_v
                if day_iso.startswith(month_prefix):
                    cur_month_flows[day_iso] = flow_v
                row_used = True
        if row_used:
            count += 1
            if (valid_out or valid_in) and (latest_day is None or day_iso >= latest_day):
                latest_day = day_iso
                if valid_out:
                    latest_rt = round(deg_out, 1)
                if valid_in:
                    latest_fwd = round(deg_in, 1)
                latest_cool = (
                    round(deg_in - deg_out, 1)
                    if (valid_out and valid_in and deg_in > deg_out)
                    else None
                )

    if daily_rt:
        state["daily_return_temp"] = daily_rt
    if daily_fwd:
        state["daily_forward_temp"] = daily_fwd
    if daily_cool:
        state["daily_cooling"] = daily_cool
        cool_dict = dict(state.get("cooling") or {})
        if cur_month_cool:
            cool_dict["daily_days"] = {
                **dict(cool_dict.get("daily_days") or {}),
                **cur_month_cool,
            }
        if latest_cool is not None and latest_day is not None:
            cool_dict["latest"] = latest_cool
            cool_dict["latest_date"] = latest_day
        state["cooling"] = cool_dict
    if populate_m3 and daily_m3:
        state["daily_m3_history"] = daily_m3
        if cur_month_flows:
            state["daily_m3"] = {
                "month": f"{M_FULL[mo - 1]} {yr}",
                "total": round(sum(cur_month_flows.values()), 2),
                "source": "kmd_cooling",
            }
    if latest_day is not None and (latest_rt is not None or latest_fwd is not None):
        latest_obj = dict(state.get("latest_reading") or {})
        latest_obj["date"] = latest_day
        if latest_rt is not None:
            latest_obj["temp_return"] = latest_rt
        if latest_fwd is not None:
            latest_obj["temp_forward"] = latest_fwd
        if latest_cool is not None:
            latest_obj["cooling"] = latest_cool
        state["latest_reading"] = latest_obj

    return count


def _populate_return_temp_from_hourly(state: dict[str, Any], yr: int) -> None:
    """Aggregate complete KMD hourly_temp points into monthly/annual return_temp."""
    series = state.get("hourly_temp") or []
    if not isinstance(series, list) or not series:
        return
    by_month: dict[str, list[float]] = {}
    for pt in series:
        if not isinstance(pt, dict) or not pt.get("IsComplete"):
            continue
        val = _cooling_float(pt.get("Value"))
        if val is None or not (5.0 <= val <= 95.0):
            continue
        parsed = parse_iso_dt(str(pt.get("DateFrom") or ""))
        if parsed is None:
            continue
        loc = hour_start_local(parsed)
        if loc.year != yr:
            continue
        by_month.setdefault(M_KEYS[loc.month - 1], []).append(val)
    if not by_month:
        return
    yr_s = str(yr)
    rt_monthly = {mk: round(sum(vs) / len(vs), 1) for mk, vs in by_month.items()}
    all_vals = [v for vs in by_month.values() for v in vs]
    rt_dict = dict(state.get("return_temp") or {})
    rt_dict[f"monthly_{yr_s}"] = rt_monthly
    ann_map = dict(rt_dict.get("annual") or {})
    ann_map[yr_s] = round(sum(all_vals) / len(all_vals), 1)
    rt_dict["annual"] = ann_map
    state["return_temp"] = rt_dict




def _safe_kmd_error_path(err: aiohttp.ClientResponseError) -> str:
    """Return a PII-free KMD API path (e.g. /api/profile/get) or empty string."""
    req_info = getattr(err, "request_info", None)
    url = getattr(req_info, "url", None) if req_info is not None else None
    path = getattr(url, "path", None) if url is not None else None
    if not isinstance(path, str) or not path.startswith("/api/"):
        return ""
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return ""
    safe_parts = parts[:3]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", p) for p in safe_parts):
        return ""
    return "/" + "/".join(safe_parts)


class KMDLoginError(RuntimeError):
    """KMD rejected the freshly issued MitID token (a real login failure)."""


class KMDEasyEnergyCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Session-based coordinator.

    There is no background polling against KMD: ``_async_update_data`` only
    re-reads the private cache. Each user sync is one MitID login, a fetch of
    everything since the last sync (plus Energy statistics import), after which
    the short-lived access token is discarded and never persisted.
    """

    # Class-level defaults (also used by tests that bypass __init__).
    backend: str = BACKEND_KMD
    started_auto_sync_signature: tuple[bool, int, int] | None = None
    _integration_version: str | None = None
    _AUTO_SYNC_RETRY_DELAY: int = 900  # 15 minutes
    _auto_retry_unsub: Callable[[], None] | None = None

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        portal_url: str = "https://minvarme.kredslob.dk/",
        *,
        integration_version: str | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
            config_entry=entry,
        )
        self.entry = entry
        self._portal_url = portal_url
        self._integration_version = integration_version
        # Only set for the duration of one sync; never persisted.
        self.client: KMDClient | None = None
        self.last_sync: datetime | None = None
        self._reminder_sig: tuple[Any, ...] | None = None
        utility_id = str(entry.data.get(CONF_UTILITY_ID, "kredslob")).strip() or "kredslob"
        self._utility_id = utility_id
        self._store = store_for(hass, entry.entry_id)
        self._legacy_paths = legacy_www_cache_paths(hass, utility_id)
        self._initial_setup_complete: bool | None = None
        self.sync_state: str = "idle"
        self.sync_message: str = ""
        self.mitid_otp_code: str | None = None
        self.mitid_qr_svg: str | None = None
        self.mitid_qr_frames: list[str] = []
        self._sync_task: asyncio.Task[None] | None = None
        backend = str(entry.data.get(CONF_BACKEND) or BACKEND_KMD).strip().lower()
        self.backend: str = backend if backend in BACKENDS else BACKEND_KMD
        self.started_auto_sync_signature: tuple[bool, int, int] | None = None
        self.registered_entity_capabilities: frozenset[str] | None = None
        self._auto_retry_unsub: Callable[[], None] | None = None

    @callback
    def _cancel_auto_retry(self) -> None:
        unsub = self._auto_retry_unsub
        self._auto_retry_unsub = None
        if unsub is not None:
            unsub()

    def _make_client(
        self,
        access_token: str,
        customer_id: str | None = None,
        customer_number: str | None = None,
    ) -> KMDClient:
        """Build a one-sync KMD client. The token lives only in this object."""
        customer_id = (
            customer_id
            or self.entry.data.get(CONF_CUSTOMER_ID)
            or self.entry.options.get(CONF_CUSTOMER_ID)
        )
        customer_number = (
            customer_number
            or self.entry.data.get(CONF_CUSTOMER_NUMBER)
            or self.entry.options.get(CONF_CUSTOMER_NUMBER)
        )
        return KMDClient(
            async_get_clientsession(self.hass),
            access_token,
            customer_id=customer_id,
            customer_number=customer_number,
            referer=self._portal_url,
        )

    @property
    def is_eforsyning(self) -> bool:
        return self.backend == BACKEND_EFORSYNING

    @property
    def is_wattson(self) -> bool:
        return self.backend == BACKEND_WATTSON

    @property
    def is_webtools(self) -> bool:
        return self.backend == BACKEND_WEBTOOLS

    @property
    def is_verdo(self) -> bool:
        return self.backend == BACKEND_VERDO

    @property
    def verdo_auth_method(self) -> str:
        raw = str(self._opt(CONF_VERDO_AUTH_METHOD, VERDO_AUTH_MITID) or VERDO_AUTH_MITID)
        return VERDO_AUTH_PASSWORD if raw.strip().lower() == VERDO_AUTH_PASSWORD else VERDO_AUTH_MITID

    @property
    def uses_mitid(self) -> bool:
        """KMD Easy Energy and Verdo MitID log in with MitID; the others sync on their own."""
        if self.is_verdo:
            return self.verdo_auth_method == VERDO_AUTH_MITID
        return self.backend not in AUTO_SYNC_BACKENDS

    @property
    def data_source(self) -> str:
        return {
            BACKEND_EFORSYNING: "E|Forsyning",
            BACKEND_WATTSON: "Watts On",
            BACKEND_WEBTOOLS: "KMD EnergyKey / Webtools",
            BACKEND_VERDO: "Verdo Selvbetjening",
        }.get(self.backend, "KMD Easy Energy")

    def _opt(self, key: str, default: Any = None) -> Any:
        value = self.entry.options.get(key)
        if value is None:
            value = self.entry.data.get(key, default)
        return value

    @property
    def sync_reminder_enabled(self) -> bool:
        default = (
            self.uses_mitid
            if self.is_verdo
            else DEFAULT_SYNC_REMINDER_BY_BACKEND.get(self.backend, DEFAULT_SYNC_REMINDER)
        )
        return bool(self._opt(CONF_SYNC_REMINDER, default))

    @property
    def auto_sync_enabled(self) -> bool:
        """Automatic daily sync — only for backends that need no MitID."""
        return (not self.uses_mitid) and bool(self._opt(CONF_AUTO_SYNC, DEFAULT_AUTO_SYNC))

    def _detected_capabilities_for(self, state: Mapping[str, Any] | None = None) -> list[str] | None:
        """Detected capabilities for ``state`` (Watts On / Webtools / Verdo data + settlement)."""
        src = state if state is not None else getattr(self, "data", None)
        detected: set[str] = set()
        if isinstance(src, Mapping):
            meta = src.get("wattson")
            if isinstance(meta, Mapping):
                detected.update(str(c) for c in (meta.get("detected") or []) if c)
            wt = src.get("webtools")
            if isinstance(wt, Mapping):
                detected.update(str(c) for c in (wt.get("detected") or []) if c)
            vd = src.get("verdo")
            if isinstance(vd, Mapping):
                detected.update(str(c) for c in (vd.get("detected") or []) if c)
            stl = src.get("settlement")
            rem = stl.get("remaining_dkk") if isinstance(stl, Mapping) else None
            if isinstance(rem, (int, float)) and not isinstance(rem, bool):
                detected.add(CAP_SETTLEMENT)
            if has_benchmark(src):
                detected.add(CAP_BENCHMARK)
            if has_forward_temp(src):
                detected.add(CAP_FORWARD_TEMP)
            if has_expected_return(src):
                detected.add(CAP_EXPECTED_RETURN)
            if _has_cooling(src):
                detected.add(CAP_COOLING)
            if has_expected_energy(src):
                detected.add(CAP_EXPECTED_ENERGY)
            if has_expected_volume(src):
                detected.add(CAP_EXPECTED_VOLUME)
        return sorted(detected) if detected else None

    @property
    def detected_capabilities(self) -> list[str] | None:
        """Data kinds actually available for optional entities (None before first sync)."""
        return self._detected_capabilities_for(getattr(self, "data", None))

    def _entity_capabilities_for(
        self, state: Mapping[str, Any] | None = None
    ) -> frozenset[str]:
        caps = entity_capabilities(
            self.backend, self._detected_capabilities_for(state)
        )
        if self.is_verdo:
            drop = {CAP_AUTO_SYNC} if self.uses_mitid else {CAP_MITID}
            caps = frozenset(c for c in caps if c not in drop)
        return caps

    @property
    def backend_capabilities(self) -> frozenset[str]:
        """Capabilities that decide which entities exist.

        Static for KMD and E|Forsyning; for Watts On / Webtools / Verdo,
        optional capabilities are only included once detected.
        """
        return self._entity_capabilities_for(getattr(self, "data", None))

    def capabilities(self, state: dict[str, Any] | None = None) -> list[str]:
        """Backend capabilities that the cached data can actually fill."""
        return effective_capabilities(
            self.backend,
            self.data if state is None else state,
            reminder_enabled=self.sync_reminder_enabled,
            auto_sync_enabled=self.auto_sync_enabled,
            mitid_enabled=self.uses_mitid,
        )

    @property
    def auto_sync_signature(self) -> tuple[bool, int, int]:
        return (self.auto_sync_enabled, self.auto_sync_hour, self.auto_sync_interval_hours)

    @property
    def auto_sync_hour(self) -> int:
        try:
            hour = int(self._opt(CONF_AUTO_SYNC_HOUR, DEFAULT_AUTO_SYNC_HOUR))
        except (TypeError, ValueError):
            hour = DEFAULT_AUTO_SYNC_HOUR
        return min(23, max(0, hour))

    @property
    def auto_sync_interval_hours(self) -> int:
        default = DEFAULT_AUTO_SYNC_INTERVAL_BY_BACKEND.get(
            self.backend, DEFAULT_AUTO_SYNC_INTERVAL_HOURS
        )
        try:
            interval = int(self._opt(CONF_AUTO_SYNC_INTERVAL_HOURS, default))
        except (TypeError, ValueError):
            interval = default
        return interval if interval in AUTO_SYNC_INTERVAL_HOURS else default

    def sync_reminder(self, now: datetime | None = None) -> dict[str, Any]:
        """Current soft-reminder attributes (computed locally, no KMD call)."""
        return compute_sync_reminder(
            self.last_sync, now or dt_util.utcnow(), self.sync_reminder_enabled
        )

    def _load_last_sync(self, state: dict[str, Any]) -> None:
        """Restore last sync time from cache (fallback: last fetch time ``updated``)."""
        parsed = parse_last_sync(state.get("last_sync"))
        if parsed is None and cache_has_sensor_data(state):
            parsed = parse_last_sync(state.get("updated"))
        if parsed is not None:
            self.last_sync = parsed

    @callback
    def async_start_reminder_timer(self) -> Callable[[], None]:
        """Re-evaluate the weekend reminder hourly (local only, no KMD call).

        Listeners are only updated when the reminder or the day count changes,
        so this costs at most a couple of state writes per day.
        """

        @callback
        def _tick(_now: datetime) -> None:
            self.async_refresh_reminder()

        return async_track_time_change(self.hass, _tick, minute=0, second=7)

    @callback
    def async_refresh_reminder(self) -> None:
        rem = self.sync_reminder()
        sig = (rem["sync_reminder"], rem["days_since_sync"], rem["sync_reminder_enabled"])
        if sig == self._reminder_sig:
            return
        self._reminder_sig = sig
        if self.data is not None:
            self.data = {**self.data, **rem}
            self.async_update_listeners()


    @property
    def has_usable_cache(self) -> bool:
        """Whether current/cached coordinator data can drive sensors."""
        return cache_has_sensor_data(self.data)

    async def async_initialize_cache(self) -> dict[str, Any]:
        """Load private store, migrate leftover www/ caches, and preload self.data."""
        state = await self._store.async_load()
        if not state:
            legacy = await self.hass.async_add_executor_job(
                read_legacy_www_cache, self._legacy_paths
            )
            if legacy:
                state = sanitize_cache(legacy)
                await self._store.async_save(state)
                await self.hass.async_add_executor_job(
                    delete_legacy_www_cache, self._legacy_paths
                )
            else:
                state = {}
                await self.hass.async_add_executor_job(
                    delete_legacy_www_cache, self._legacy_paths
                )
        state = sanitize_cache(state or {})
        await self.hass.async_add_executor_job(load_utilities)
        self._load_last_sync(state)
        state.update(self._base_meta())
        if _migrate_unscaled_kmd_cache(state):
            try:
                await self._async_import_statistics(state)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional post-migration Energy statistics import failed: %s", err)
            await self._store.async_save(sanitize_cache(state))
        if self._initial_setup_complete is None:
            self._initial_setup_complete = bool(
                state.get("initial_setup_complete", cache_has_sensor_data(state))
            )
        state["initial_setup_complete"] = self._initial_setup_complete
        self.data = state
        return state

    async def _async_load_cache(self) -> dict[str, Any]:
        if self.data:
            return dict(self.data)
        state = await self._store.async_load()
        return sanitize_cache(state or {})

    async def _async_save_cache(self, state: dict[str, Any]) -> None:
        await self._store.async_save(sanitize_cache(state))

    async def async_remove_storage(self) -> None:
        """Delete private store and any leftover public cache files."""
        await self._store.async_remove()
        await self.hass.async_add_executor_job(
            delete_legacy_www_cache, self._legacy_paths
        )

    def mitid_challenge_payload(self) -> dict[str, Any]:
        """Live MitID challenge for the card (contains the OTP / QR frames).

        Only delivered via the dispatcher signal + websocket subscription,
        never on the event bus (the recorder stores every bus event).
        """
        frames = list(getattr(self, "mitid_qr_frames", None) or [])
        if not frames and self.mitid_qr_svg:
            frames = [self.mitid_qr_svg]
        return {
            "entry_id": self.entry.entry_id,
            "utility_id": self._utility_id,
            "sync_state": self.sync_state,
            "sync_message": self.sync_message,
            "otp_code": self.mitid_otp_code,
            "qr_frames": frames,
        }

    def _fire_mitid_event(self) -> None:
        """Publish the MitID sync status (bus) and the live challenge (dispatcher)."""
        self.hass.bus.async_fire(
            EVENT_MITID_CHALLENGE,
            {
                "entry_id": self.entry.entry_id,
                "utility_id": self._utility_id,
                "sync_state": self.sync_state,
                "sync_message": self.sync_message,
                "has_otp": bool(self.mitid_otp_code),
                "has_qr": bool(self.mitid_qr_svg or getattr(self, "mitid_qr_frames", None)),
            },
        )
        async_dispatcher_send(
            self.hass, SIGNAL_MITID_CHALLENGE, self.mitid_challenge_payload()
        )

    async def _fetch_open_meteo_recent(self, lat: float, lon: float) -> dict[str, float]:
        """Open-Meteo daily means for the last 7 days + today (forecast API)."""
        session = async_get_clientsession(self.hass)
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lat}&longitude={lon}"
            "&daily=temperature_2m_mean"
            "&timezone=Europe/Copenhagen&past_days=7&forecast_days=1"
        )
        async with session.get(url) as resp:
            resp.raise_for_status()
            data = await resp.json()
        return _open_meteo_daily(data)

    async def _fetch_open_meteo_archive(
        self,
        lat: float,
        lon: float,
        start: dt_mod.date | None = None,
        end: dt_mod.date | None = None,
    ) -> dict[str, float]:
        session = async_get_clientsession(self.hass)
        start_d = (start or WEATHER_ARCHIVE_START).isoformat()
        end_d = (end or (copenhagen_today() - dt_mod.timedelta(days=1))).isoformat()
        url = (
            "https://archive-api.open-meteo.com/v1/archive"
            f"?latitude={lat}&longitude={lon}"
            f"&start_date={start_d}&end_date={end_d}"
            "&daily=temperature_2m_mean&timezone=Europe%2FCopenhagen"
        )
        async with session.get(url) as resp:
            resp.raise_for_status()
            meteo = await resp.json()
        return _open_meteo_daily(meteo)

    def _base_meta(self) -> dict[str, Any]:
        location = (
            self.entry.options.get(CONF_LOCATION_NAME)
            or self.entry.data.get(CONF_LOCATION_NAME)
            or ""
        )
        mitid_user = str(
            self.entry.options.get(CONF_MITID_USERNAME)
            or self.entry.data.get(CONF_MITID_USERNAME)
            or ""
        ).strip()
        masked_user = (
            f"{mitid_user[:2]}***{mitid_user[-1]}"
            if len(mitid_user) >= 4
            else ("***" if mitid_user else "")
        )
        notify_svc = str(
            self.entry.options.get(CONF_NOTIFY_SERVICE)
            or self.entry.data.get(CONF_NOTIFY_SERVICE)
            or ""
        ).strip()
        raw_utility_id = str(self.entry.data.get(CONF_UTILITY_ID, "kredslob")).strip() or "kredslob"
        utility_id = raw_utility_id
        utility_status = str(self.entry.data.get(CONF_UTILITY_STATUS, "confirmed") or "confirmed")
        cached = cached_utilities()
        matched = match_utility_for_entry(self.entry.data, cached) if cached is not None else None
        if matched:
            matched_id = str(matched.get("id") or "").strip()
            if raw_utility_id in ("custom", "eforsyning-custom", "webtools-custom") and matched_id not in (
                "",
                "custom",
                "eforsyning-custom",
                "webtools-custom",
            ):
                utility_id = matched_id
                utility_status = str(matched.get("status") or "confirmed")
            elif matched.get("status") == "confirmed" and utility_status == "pending_test":
                utility_status = "confirmed"
            if not location and matched.get("city"):
                location = str(matched["city"])
        return {
            "utility": self.entry.data.get(CONF_UTILITY) or self.entry.title or "KMD Easy Energy",
            "utility_id": utility_id,
            "utility_status": utility_status,
            "portal_url": self._portal_url,
            "location": location,
            "bonus_temp": float(
                self.entry.options.get(CONF_BONUS_TEMP)
                or self.entry.data.get(CONF_BONUS_TEMP)
                or 30.0
            ),
            "penalty_temp": float(
                self.entry.options.get(CONF_PENALTY_TEMP)
                or self.entry.data.get(CONF_PENALTY_TEMP)
                or 40.0
            ),
            "backend": self.backend,
            "data_source": self.data_source,
            "auto_sync": self.auto_sync_enabled,
            "auto_sync_hour": self.auto_sync_hour if self.auto_sync_enabled else None,
            "auto_sync_interval_hours": (
                self.auto_sync_interval_hours if self.auto_sync_enabled else None
            ),
            # Watts On: when the stored login (refresh token) expires if no sync
            # renews it (as reported by the token endpoint; None if unknown).
            "login_expires_at": self.entry.data.get(CONF_WATTS_REFRESH_EXPIRES_AT)
            if self.is_wattson
            else None,
            "has_mitid_username": bool(mitid_user),
            "mitid_username_masked": masked_user,
            "notify_service": notify_svc,
            "entry_id": self.entry.entry_id,
            "integration_version": self._integration_version,
            "sync_state": self.sync_state,
            "sync_message": self.sync_message,
            **self.sync_reminder(),
        }


    async def _async_backfill_history(
        self,
        state: dict[str, Any],
        mp: dict[str, Any],
        kwh_unit: dict[str, Any] | None,
        m3_unit: dict[str, Any] | None,
        today: dt_mod.date,
        first_sync: bool = False,
    ) -> None:
        """Extend daily/hourly history during a sync.

        Daily series (ZoomLevel=2) for this year and last year are fetched at
        most once per Copenhagen day. Hourly history: the first sync backfills
        up to a full year; later syncs fill up to a few still-missing months.
        Months already present are never re-fetched, so repeated syncs the
        same day cost no extra history requests.
        """
        if not self.client:
            return
        inst = mp.get("InstallationId")
        point = mp.get("MeasurementPointId")
        if not inst or not point:
            return

        energy_factor = KMDClient.energy_factor(kwh_unit)
        today_s = today.isoformat()
        if state.get("daily_history_fetched_on") != today_s and kwh_unit:
            history = dict(state.get("daily_kwh_history") or {})
            for year in (today.year - 1, today.year):
                raw = await self.client.get_consumption_timeseries(
                    inst,
                    point,
                    kwh_unit,
                    2,
                    datetime(year, 1, 1),
                    datetime(year, 12, 31),
                )
                series = raw.get("Series") or []
                rows = (series[0] or {}).get("Data") or [] if series else []
                for item in rows:
                    if not item.get("IsComplete") and not item.get("Value"):
                        continue
                    df = str(item.get("DateFrom") or "")[:10]
                    if len(df) == 10 and item.get("Value") is not None:
                        history[df] = _scale_num(item["Value"], energy_factor)
            state["daily_kwh_history"] = history
            state["daily_history_fetched_on"] = today_s

        existing = merge_hourly_points(state.get("hourly_kwh") or [])
        max_months = FIRST_SYNC_BACKFILL_MONTHS if first_sync else SYNC_BACKFILL_MONTHS
        covered_months: set[tuple[int, int]] = set()
        for item in existing:
            dt = None
            try:
                from .insights import parse_iso_dt, hour_start_local

                parsed = parse_iso_dt(str(item.get("DateFrom") or ""))
                if parsed:
                    loc = hour_start_local(parsed)
                    covered_months.add((loc.year, loc.month))
            except Exception:  # noqa: BLE001
                continue

        # Walk backwards from last month; fill up to two months not yet covered.
        cursor = (today.replace(day=1) - dt_mod.timedelta(days=1)).replace(day=1)
        end_limit = date_offset_months(today, -12)
        filled = 0
        while cursor >= end_limit and filled < max_months:
            key = (cursor.year, cursor.month)
            month_end = datetime(cursor.year, cursor.month, calendar.monthrange(cursor.year, cursor.month)[1]) + timedelta(days=1)
            month_start = datetime(cursor.year, cursor.month, 1)
            if key not in covered_months:
                if kwh_unit:
                    series = await self.client.get_hourly_with_fallback(
                        inst, point, kwh_unit, month_start, month_end
                    )
                    state["hourly_kwh"] = merge_hourly_points(
                        state.get("hourly_kwh") or [],
                        [p for x in series if (p := compact_hourly_point(x, factor=energy_factor))],
                    )
                if m3_unit:
                    series = await self.client.get_hourly_with_fallback(
                        inst, point, m3_unit, month_start, month_end
                    )
                    state["hourly_m3"] = merge_hourly_points(
                        state.get("hourly_m3") or [],
                        [p for x in series if (p := compact_hourly_point(x))],
                    )
                filled += 1
            cursor = (cursor - dt_mod.timedelta(days=1)).replace(day=1)
        state["hourly_backfill_fetched_on"] = today_s
        state["hourly_kwh_points"] = len(state.get("hourly_kwh") or [])

    @staticmethod
    def _expected_return_temp_from_state(state: dict[str, Any], year: int) -> float | None:
        """Best available expected return temperature from E|Forsyning (Forv_Retur)."""
        exp_ann = ((state.get("return_temp") or {}).get("expected_annual") or {}).get(str(year))
        if isinstance(exp_ann, (int, float)) and not isinstance(exp_ann, bool) and exp_ann > 0:
            return round(float(exp_ann), 1)
        latest_exp = (state.get("latest_reading") or {}).get("temp_expected_return")
        if isinstance(latest_exp, (int, float)) and not isinstance(latest_exp, bool) and latest_exp > 0:
            return round(float(latest_exp), 1)
        return None

    @staticmethod
    def _forward_temp_series_from_state(
        state: dict[str, Any],
        year: int,
        *,
        temp_weight_by: str = "volume",
    ) -> tuple[float | None, dict[str, float]]:
        """Annual and monthly weighted supply temperatures from cache or Watts On intervals."""
        from .insights import MONTH_LABELS_DA

        yr_s = str(year)
        rt = state.get("return_temp") or {}
        ann_val = (rt.get("forward_annual") or {}).get(yr_s)
        mon_val = rt.get(f"forward_monthly_{yr_s}")
        if (
            isinstance(ann_val, (int, float))
            and not isinstance(ann_val, bool)
            and ann_val > 0
            and isinstance(mon_val, dict)
            and mon_val
        ):
            return round(float(ann_val), 1), {
                str(k): float(v)
                for k, v in mon_val.items()
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
            }

        daily_fwd = state.get("daily_forward_temp") or {}
        if not daily_fwd and isinstance(state.get("wattson_hours"), dict):
            # Fallback for older Watts On caches before daily_forward_temp was populated.
            by_day: dict[str, list[tuple[float, float | None]]] = {}
            for iso_k, vals in state["wattson_hours"].items():
                if not isinstance(vals, list) or len(vals) < 3 or vals[2] is None:
                    continue
                try:
                    tf = float(vals[2])
                except (TypeError, ValueError):
                    continue
                if tf <= 0:
                    continue
                w = float(vals[1]) if (len(vals) > 1 and isinstance(vals[1], (int, float)) and vals[1] > 0) else None
                by_day.setdefault(str(iso_k)[:10], []).append((tf, w))
            daily_fwd = {}
            for day_s, pairs in by_day.items():
                num = sum(t * w for t, w in pairs if w)
                den = sum(w for _, w in pairs if w)
                daily_fwd[day_s] = round(num / den, 2) if den > 0 else round(sum(t for t, _ in pairs) / len(pairs), 2)

        daily_m3 = state.get("daily_m3_history") or {}
        daily_kwh = state.get("daily_kwh_history") or {}
        weights = (
            (daily_kwh if daily_kwh else daily_m3)
            if temp_weight_by == "energy"
            else (daily_m3 if daily_m3 else daily_kwh)
        )

        def _wavg(days: list[str]) -> float | None:
            num = den = 0.0
            plain: list[float] = []
            for d in days:
                raw_t = daily_fwd.get(d)
                if not isinstance(raw_t, (int, float)) or isinstance(raw_t, bool) or raw_t <= 0:
                    continue
                t = float(raw_t)
                plain.append(t)
                w = weights.get(d)
                if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
                    num += t * float(w)
                    den += float(w)
            if den > 0:
                return round(num / den, 1)
            return round(sum(plain) / len(plain), 1) if plain else None

        ydays = [d for d in sorted(daily_fwd) if str(d).startswith(f"{yr_s}-")]
        computed_ann = _wavg(ydays)
        computed_mon: dict[str, float] = {}
        for m in range(1, 13):
            mdays = [d for d in ydays if int(str(d)[5:7]) == m]
            mavg = _wavg(mdays)
            if mavg is not None:
                computed_mon[MONTH_LABELS_DA[m - 1]] = mavg

        if computed_ann is None and isinstance(ann_val, (int, float)) and ann_val > 0:
            computed_ann = round(float(ann_val), 1)
        if computed_ann is None:
            latest_fwd = (state.get("latest_reading") or {}).get("temp_forward")
            if isinstance(latest_fwd, (int, float)) and not isinstance(latest_fwd, bool) and latest_fwd > 0:
                computed_ann = round(float(latest_fwd), 1)
        return computed_ann, computed_mon

    @staticmethod
    def _portal_fixed_inputs_from_state(
        state: Mapping[str, Any],
    ) -> tuple[float | None, float | None]:
        """Extract automatic BBR area and annual fixed fee from portal data (e.g. E|Forsyning)."""
        bm = state.get("benchmark")
        portal_area_m2: float | None = None
        if isinstance(bm, Mapping):
            raw_area = bm.get("area_m2")
            if isinstance(raw_area, (int, float)) and not isinstance(raw_area, bool) and float(raw_area) > 0:
                portal_area_m2 = round(float(raw_area), 1)

        portal_annual_fixed_dkk: float | None = None
        ef_node = state.get("eforsyning")
        if isinstance(ef_node, Mapping):
            ef_summary = ef_node.get("billing_summary")
            if isinstance(ef_summary, Mapping):
                raw_fixed_ex = ef_summary.get("fixed_ex_vat_dkk")
                if (
                    isinstance(raw_fixed_ex, (int, float))
                    and not isinstance(raw_fixed_ex, bool)
                    and float(raw_fixed_ex) > 0
                ):
                    full_year = True
                    ym = ef_node.get("year_marker")
                    if isinstance(ym, Mapping):
                        s_raw = str(ym.get("start") or "")[:10]
                        e_raw = str(ym.get("end") or "")[:10]
                        if s_raw and e_raw:
                            try:
                                span_days = (
                                    dt_mod.date.fromisoformat(e_raw)
                                    - dt_mod.date.fromisoformat(s_raw)
                                ).days + 1
                                if span_days < 330:
                                    full_year = False
                            except ValueError:
                                pass
                    if full_year:
                        vat_mult = 1.25
                        raw_vat = ef_summary.get("vat_dkk")
                        raw_tot_ex = ef_summary.get("total_ex_vat_dkk")
                        if (
                            isinstance(raw_vat, (int, float))
                            and not isinstance(raw_vat, bool)
                            and isinstance(raw_tot_ex, (int, float))
                            and not isinstance(raw_tot_ex, bool)
                            and float(raw_tot_ex) > 0
                        ):
                            ratio = float(raw_vat) / float(raw_tot_ex)
                            if 0.20 <= ratio <= 0.30:
                                vat_mult = 1.0 + ratio
                        portal_annual_fixed_dkk = round(float(raw_fixed_ex) * vat_mult, 2)

        return portal_area_m2, portal_annual_fixed_dkk

    def _enrich_derived(self, state: dict[str, Any]) -> None:
        """Attach tariff, motivation, forecast and leak flags to coordinator data."""
        from dataclasses import asdict

        today = copenhagen_today()
        temp_weighting = resolve_tariff(self.entry, today=today).temp_weighting
        ef_expected_rt = self._expected_return_temp_from_state(state, today.year)
        portal_area_m2, portal_annual_fixed_dkk = self._portal_fixed_inputs_from_state(state)
        meter_fwd_annual, meter_fwd_monthly = self._forward_temp_series_from_state(
            state, today.year, temp_weight_by=temp_weighting
        )
        if meter_fwd_annual is not None or meter_fwd_monthly:
            rt_dict = dict(state.get("return_temp") or {})
            if meter_fwd_annual is not None:
                fwd_ann = dict(rt_dict.get("forward_annual") or {})
                fwd_ann[str(today.year)] = meter_fwd_annual
                rt_dict["forward_annual"] = fwd_ann
            if meter_fwd_monthly:
                rt_dict[f"forward_monthly_{today.year}"] = meter_fwd_monthly
            state["return_temp"] = rt_dict

        tariff = resolve_tariff(
            self.entry,
            today=today,
            expected_return_temp=ef_expected_rt,
            forward_temp=meter_fwd_annual,
            portal_area_m2=portal_area_m2,
            portal_annual_fixed_fee_dkk=portal_annual_fixed_dkk,
        )
        state["tariff"] = asdict(tariff)
        state["bonus_temp"] = tariff.bonus_temp
        state["penalty_temp"] = tariff.penalty_temp
        state["forward_temp"] = tariff.forward_temp
        state["forward_temp_source"] = tariff.forward_temp_source
        raw_b = self.entry.options.get(CONF_BONUS_TEMP)
        if raw_b is None:
            raw_b = self.entry.data.get(CONF_BONUS_TEMP)
        raw_p = self.entry.options.get(CONF_PENALTY_TEMP)
        if raw_p is None:
            raw_p = self.entry.data.get(CONF_PENALTY_TEMP)
        user_overrode_rt = False
        for raw_v in (raw_b, raw_p):
            try:
                if raw_v is not None and float(raw_v) > 0:
                    user_overrode_rt = True
            except (TypeError, ValueError):
                pass

        dyn_expected_rt: float | None = None
        if tariff.expected_return_by_forward_temp and tariff.forward_temp is not None:
            dyn_expected_rt = expected_return_from_forward_temp(
                tariff.forward_temp, tariff.expected_return_by_forward_temp
            )
        expected_rt = (
            dyn_expected_rt
            if (tariff.forward_temp_source == "manual" and dyn_expected_rt is not None)
            else (ef_expected_rt if ef_expected_rt is not None else dyn_expected_rt)
        )
        state["expected_return_temp"] = expected_rt
        expected_return_auto = bool(
            expected_rt is not None
            and not user_overrode_rt
            and tariff.forward_temp_source != "manual"
        )
        state["expected_return_auto"] = expected_return_auto

        if (
            ef_expected_rt is None
            and tariff.expected_return_by_forward_temp
            and tariff.forward_temp_source == "meter"
            and meter_fwd_monthly
            and not user_overrode_rt
        ):
            dyn_monthly: dict[str, float] = {}
            for m_lbl, m_fwd in meter_fwd_monthly.items():
                val = expected_return_from_forward_temp(
                    m_fwd, tariff.expected_return_by_forward_temp
                )
                if val is not None:
                    dyn_monthly[m_lbl] = val
            if dyn_monthly:
                rt_dict = dict(state.get("return_temp") or {})
                rt_dict[f"expected_monthly_{today.year}"] = dyn_monthly
                state["return_temp"] = rt_dict
        elif (
            ef_expected_rt is None
            and not state.get("daily_expected_return_temp")
            and isinstance(state.get("return_temp"), dict)
            and (tariff.forward_temp_source == "manual" or user_overrode_rt)
        ):
            rt_dict = dict(state.get("return_temp") or {})
            rt_dict.pop(f"expected_monthly_{today.year}", None)
            state["return_temp"] = rt_dict

        exp_monthly = (
            (state.get("return_temp") or {}).get(f"expected_monthly_{today.year}")
            if expected_return_auto
            else None
        )
        state["energy_price_dkk_per_kwh"] = tariff.price_dkk_per_kwh
        state["volume_price_dkk_per_m3"] = tariff.price_dkk_per_m3

        # Current return temperature: same rule as KMDReturnTempSensor
        rt_ann = (state.get("return_temp") or {}).get("annual") or {}
        yr_s = str(today.year)
        raw_ann_rt = rt_ann.get(yr_s)
        annual_return_temp: float | None = (
            float(raw_ann_rt)
            if isinstance(raw_ann_rt, (int, float))
            and not isinstance(raw_ann_rt, bool)
            and float(raw_ann_rt) > 0
            else None
        )

        return_temp: float | None = None
        if state.get("has_direct_temp") and self.backend != BACKEND_WATTSON:
            series = state.get("hourly_temp") or []
            complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
            if complete:
                return_temp = float(complete[-1]["Value"])
        if return_temp is None and state.get("latest_reading"):
            latest_rt = (state.get("latest_reading") or {}).get("temp_return")
            if isinstance(latest_rt, (int, float)) and latest_rt > 0:
                return_temp = float(latest_rt)
        if return_temp is None and annual_return_temp is not None:
            return_temp = annual_return_temp
        if return_temp is None and state.get("has_direct_temp"):
            series = state.get("hourly_temp") or []
            complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
            if complete:
                return_temp = float(complete[-1]["Value"])

        motivation_ref_temp = annual_return_temp if annual_return_temp is not None else return_temp
        state["motivation_return_temp"] = (
            round(motivation_ref_temp, 1) if motivation_ref_temp is not None else None
        )
        state["motivation_return_temp_basis"] = (
            "annual"
            if annual_return_temp is not None
            else ("current" if return_temp is not None else None)
        )

        max_adj = (
            (tariff.price_dkk_per_kwh * tariff.motivation_max_pct / 100.0)
            if (tariff.price_dkk_per_kwh and tariff.motivation_max_pct)
            else None
        )
        state["motivation_status"] = motivation_status(
            motivation_ref_temp,
            tariff.bonus_temp,
            tariff.penalty_temp,
            allow_bonus=tariff.motivation_bonus,
        )
        state["motivation_dkk_per_kwh"] = motivation_dkk_per_kwh(
            motivation_ref_temp,
            tariff.bonus_temp,
            tariff.penalty_temp,
            tariff.motivation_dkk_per_kwh_per_k,
            max_dkk_per_kwh=max_adj,
            allow_bonus=tariff.motivation_bonus,
            bonus_rate=tariff.motivation_bonus_dkk_per_kwh_per_k,
            penalty_rate=tariff.motivation_penalty_dkk_per_kwh_per_k,
        )

        exp_daily: dict[str, float] | None = None
        if expected_return_auto:
            raw_exp_daily = state.get("daily_expected_return_temp")
            if isinstance(raw_exp_daily, dict) and raw_exp_daily:
                exp_daily = raw_exp_daily
            elif (
                tariff.expected_return_by_forward_temp
                and tariff.forward_temp_source == "meter"
                and isinstance(state.get("daily_forward_temp"), dict)
            ):
                built_exp: dict[str, float] = {}
                for day_s, fwd_v in state["daily_forward_temp"].items():
                    if not str(day_s).startswith(f"{yr_s}-"):
                        continue
                    exp_v = expected_return_from_forward_temp(
                        fwd_v, tariff.expected_return_by_forward_temp
                    )
                    if exp_v is not None:
                        built_exp[str(day_s)] = exp_v
                if built_exp:
                    exp_daily = built_exp

        daily_month_start = self._parse_daily_month_start(state.get("daily"), today)
        daily_obj_cur = state.get("daily") or {}
        partial_day_iso: str | None = None
        if daily_obj_cur.get("latest_complete") is False and daily_obj_cur.get("latest_date"):
            partial_day_iso = str(daily_obj_cur["latest_date"])[:10]
        today_iso = today.isoformat()

        # Pre-upgrade cache backfill for cooling (ΔT = forward - return) when available.
        if self.backend in (BACKEND_EFORSYNING, BACKEND_KMD, BACKEND_WATTSON) and not _has_cooling(
            state
        ):
            raw_dfwd = state.get("daily_forward_temp") or {}
            raw_dret = state.get("daily_return_temp") or {}
            derived_cool: dict[str, float] = {}
            for d_iso, f_val in raw_dfwd.items():
                r_val = raw_dret.get(d_iso)
                if (
                    _is_num(f_val)
                    and _is_num(r_val)
                    and 0.0 < float(r_val) < float(f_val) < 150.0
                ):
                    derived_cool[str(d_iso)] = round(float(f_val) - float(r_val), 2)
            if derived_cool:
                derived_cool = dict(sorted(derived_cool.items()))
                state["daily_cooling"] = derived_cool
                w_map = (
                    (state.get("daily_kwh_history") or state.get("daily_m3_history") or {})
                    if temp_weighting == "energy"
                    else (state.get("daily_m3_history") or state.get("daily_kwh_history") or {})
                )

                def _cool_wavg(c_days: list[str]) -> float | None:
                    num = den = 0.0
                    plain: list[float] = []
                    for c_d in c_days:
                        c_v = derived_cool.get(c_d)
                        if c_v is None or c_v <= 0:
                            continue
                        plain.append(c_v)
                        c_w = w_map.get(c_d)
                        if _is_num(c_w) and float(c_w) > 0:
                            num += c_v * float(c_w)
                            den += float(c_w)
                    if den > 0:
                        return round(num / den, 1)
                    return round(sum(plain) / len(plain), 1) if plain else None

                cool_state: dict[str, Any] = {}
                cool_ann: dict[str, float] = {}
                for y in (today.year - 1, today.year):
                    ys = str(y)
                    c_ydays = [d for d in derived_cool if d.startswith(f"{ys}-")]
                    c_yavg = _cool_wavg(c_ydays)
                    if c_yavg is not None:
                        cool_ann[ys] = c_yavg
                    c_months: dict[str, float] = {}
                    for m_idx in range(1, 13):
                        c_mdays = [d for d in c_ydays if int(d[5:7]) == m_idx]
                        c_mavg = _cool_wavg(c_mdays)
                        if c_mavg is not None:
                            c_months[M_KEYS[m_idx - 1]] = c_mavg
                    if c_months:
                        cool_state[f"monthly_{ys}"] = c_months
                if cool_ann:
                    cool_state["annual"] = cool_ann
                last_c_day = max(derived_cool)
                cool_state["latest"] = round(derived_cool[last_c_day], 1)
                cool_state["latest_date"] = last_c_day
                state["cooling"] = cool_state
            elif isinstance(state.get("return_temp"), Mapping):
                rt_map = state["return_temp"]
                cool_state = {}
                cool_ann = {}
                for y in (today.year - 1, today.year):
                    ys = str(y)
                    fm_map = rt_map.get(f"forward_monthly_{ys}") or {}
                    rm_map = rt_map.get(f"monthly_{ys}") or {}
                    c_months = {}
                    if isinstance(fm_map, Mapping) and isinstance(rm_map, Mapping):
                        for mk in M_KEYS:
                            fv = fm_map.get(mk)
                            rv = rm_map.get(mk)
                            if (
                                _is_num(fv)
                                and _is_num(rv)
                                and 0.0 < float(rv) < float(fv) < 150.0
                            ):
                                c_months[mk] = round(float(fv) - float(rv), 1)
                    if c_months:
                        cool_state[f"monthly_{ys}"] = c_months
                    fa = (rt_map.get("forward_annual") or {}).get(ys)
                    ra = (rt_map.get("annual") or {}).get(ys)
                    if _is_num(fa) and _is_num(ra) and 0.0 < float(ra) < float(fa) < 150.0:
                        cool_ann[ys] = round(float(fa) - float(ra), 1)
                    elif c_months:
                        cool_ann[ys] = round(sum(c_months.values()) / len(c_months), 1)
                if cool_ann:
                    cool_state["annual"] = cool_ann
                if cool_state:
                    state["cooling"] = cool_state

        daily_kwh = daily_kwh_from_history(
            state.get("daily_kwh_history"),
            (state.get("daily") or {}).get("days"),
            daily_month_start,
        )
        weather = state.get("weather") or {}
        daily_hdd = daily_hdd_from_temps(weather.get("daily_temp"))
        state["daily_hdd"] = {d.isoformat(): v for d, v in daily_hdd.items()}

        forecast_as_of = self._latest_complete_reading_date(state, daily_kwh, today)
        insights = dict(state.get("insights") or {})
        window_kwh_hdd = kwh_per_hdd(
            daily_kwh,
            daily_hdd,
            end=min(today - dt_mod.timedelta(days=1), forecast_as_of),
        )
        yearly = insights.get("kwh_per_hdd") or {}
        if isinstance(yearly, dict) and yearly:
            # Prefer the latest complete-year figure when the short window is thin.
            latest_year = yearly.get(str(today.year)) or yearly.get(str(today.year - 1))
        else:
            latest_year = None
        kph = window_kwh_hdd or (float(latest_year) if latest_year is not None else None)
        ytd = (state.get("annual") or {}).get(str(today.year))
        if ytd is None:
            # Sum history for the current year when the annual map is empty.
            ytd_sum = sum(v for d, v in daily_kwh.items() if d.year == today.year)
            ytd = round(ytd_sum, 2) if ytd_sum else None
        forecast = forecast_annual(ytd, kph, tariff.normal_hdd_year, forecast_as_of)
        forecast["as_of_date"] = forecast_as_of.isoformat()
        state["degree_day"] = forecast

        fc_obj = state.get("forecast")
        if self.backend == BACKEND_KMD and isinstance(fc_obj, dict):
            kmd_actual = fc_obj.get("kmd_actual_kwh")
            if not (
                isinstance(kmd_actual, (int, float))
                and not isinstance(kmd_actual, bool)
                and float(kmd_actual) > 0
            ):
                raw_fc_exp = fc_obj.get("expected_kwh")
                if (
                    isinstance(raw_fc_exp, (int, float))
                    and not isinstance(raw_fc_exp, bool)
                    and float(raw_fc_exp) > 0
                ):
                    kmd_actual = round(float(raw_fc_exp))
                    fc_obj["kmd_actual_kwh"] = kmd_actual
            dd_fc = forecast.get("forecast_annual_kwh")
            use_degree_day = (
                self._is_calendar_year_period(
                    fc_obj.get("period"), state.get("settlement_period"), today.year
                )
                and forecast_as_of.year == today.year
                and isinstance(ytd, (int, float))
                and not isinstance(ytd, bool)
                and float(ytd) > 0
                and isinstance(dd_fc, (int, float))
                and not isinstance(dd_fc, bool)
                and float(dd_fc) > 0
            )
            if use_degree_day:
                fc_obj["expected_kwh"] = round(float(dd_fc))
                fc_obj["source"] = "degree_day"
            else:
                if (
                    isinstance(kmd_actual, (int, float))
                    and not isinstance(kmd_actual, bool)
                    and float(kmd_actual) > 0
                ):
                    fc_obj["expected_kwh"] = round(float(kmd_actual))
                fc_obj["source"] = "kmd"

        ef_summary = (state.get("eforsyning") or {}).get("billing_summary")
        if not isinstance(ef_summary, Mapping):
            ef_summary = {}

        forecast_kwh = forecast.get("forecast_annual_kwh")
        if forecast_kwh is None:
            raw_expected = (state.get("forecast") or {}).get("expected_kwh")
            if isinstance(raw_expected, (int, float)) and not isinstance(raw_expected, bool) and raw_expected > 0:
                forecast_kwh = float(raw_expected)
        if forecast_kwh is None:
            raw_ef_fc = ef_summary.get("energy_forecast_kwh")
            if isinstance(raw_ef_fc, (int, float)) and not isinstance(raw_ef_fc, bool) and raw_ef_fc > 0:
                forecast_kwh = float(raw_ef_fc)

        daily_m3_by_iso: dict[str, float] = {}
        for k, v in (state.get("daily_m3_history") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) >= 0:
                daily_m3_by_iso[str(k)[:10]] = float(v)
        hourly_m3_daily: dict[str, float] = {}
        hourly_m3_hours: dict[str, set[int]] = {}
        for pt in state.get("hourly_m3") or []:
            if not isinstance(pt, Mapping) or not pt.get("IsComplete"):
                continue
            val = pt.get("Value")
            if not isinstance(val, (int, float)) or isinstance(val, bool) or float(val) < 0:
                continue
            parsed_m3_dt = parse_iso_dt(str(pt.get("DateFrom") or ""))
            if parsed_m3_dt is None:
                continue
            loc_m3 = hour_start_local(parsed_m3_dt)
            d_iso = loc_m3.date().isoformat()
            hourly_m3_daily[d_iso] = hourly_m3_daily.get(d_iso, 0.0) + float(val)
            hourly_m3_hours.setdefault(d_iso, set()).add(loc_m3.hour)
        for d_iso, d_val in hourly_m3_daily.items():
            daily_m3_by_iso.setdefault(d_iso, round(d_val, 3))

        complete_daily_m3_by_iso: dict[str, float] = {}
        for k, v in (state.get("daily_m3_history") or {}).items():
            d_iso = str(k)[:10]
            if (
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and float(v) >= 0
                and d_iso < today_iso
                and (not partial_day_iso or d_iso != partial_day_iso)
            ):
                complete_daily_m3_by_iso[d_iso] = float(v)
        for d_iso, d_val in hourly_m3_daily.items():
            if (
                d_iso < today_iso
                and (not partial_day_iso or d_iso != partial_day_iso)
                and len(hourly_m3_hours.get(d_iso) or ()) >= 10
            ):
                complete_daily_m3_by_iso.setdefault(d_iso, round(d_val, 3))

        m3_prefix = daily_month_start.strftime("%Y-%m-")
        m3_month_label = f"{M_FULL[daily_month_start.month - 1]} {daily_month_start.year}"
        complete_m3_month_days = {
            str(int(d_iso[8:10])): round(val, 3)
            for d_iso, val in sorted(complete_daily_m3_by_iso.items())
            if d_iso.startswith(m3_prefix)
        }
        cur_month_hourly_m3_total = (
            round(
                sum(val for d_iso, val in hourly_m3_daily.items() if d_iso.startswith(m3_prefix)),
                3,
            )
            if any(d_iso.startswith(m3_prefix) for d_iso in hourly_m3_daily)
            else None
        )
        dm3 = dict(state.get("daily_m3") or {})
        is_kmd_hourly_m3 = (
            self.backend == BACKEND_KMD
            and bool(hourly_m3_daily)
            and dm3.get("source") != "kmd_cooling"
        )
        if is_kmd_hourly_m3:
            if complete_m3_month_days or cur_month_hourly_m3_total is not None:
                new_dm3: dict[str, Any] = {
                    "month": m3_month_label,
                    "total": (
                        cur_month_hourly_m3_total
                        if cur_month_hourly_m3_total is not None
                        else round(sum(complete_m3_month_days.values()), 3)
                    ),
                    "source": "hourly_m3",
                }
                if complete_m3_month_days:
                    new_dm3["days"] = complete_m3_month_days
                    new_dm3["latest_date"] = max(
                        d for d in complete_daily_m3_by_iso if d.startswith(m3_prefix)
                    )
                state["daily_m3"] = new_dm3
            elif dm3.get("month") != m3_month_label:
                state["daily_m3"] = {
                    "month": m3_month_label,
                    "total": None,
                    "source": "hourly_m3",
                }
        elif complete_m3_month_days:
            if not dm3.get("days"):
                dm3["days"] = complete_m3_month_days
                dm3.setdefault("month", m3_month_label)
                dm3.setdefault(
                    "latest_date",
                    max(d for d in complete_daily_m3_by_iso if d.startswith(m3_prefix)),
                )
                if dm3.get("total") is None:
                    dm3["total"] = round(sum(complete_m3_month_days.values()), 3)
                state["daily_m3"] = dm3

        monthly_m3_cur: dict[str, float] = {}
        raw_mon_m3 = (state.get("monthly_m3") or {}).get(yr_s)
        if isinstance(raw_mon_m3, Mapping):
            for mk, mv in raw_mon_m3.items():
                if isinstance(mv, (int, float)) and not isinstance(mv, bool) and float(mv) >= 0:
                    monthly_m3_cur[str(mk)] = float(mv)
        daily_m3_mon_sums: dict[str, float] = {}
        for d_iso, d_val in daily_m3_by_iso.items():
            if not d_iso.startswith(f"{yr_s}-"):
                continue
            try:
                m_idx = int(d_iso[5:7])
                mk = M_KEYS[m_idx - 1]
            except (ValueError, IndexError):
                continue
            daily_m3_mon_sums[mk] = daily_m3_mon_sums.get(mk, 0.0) + d_val
        for mk, m_sum in daily_m3_mon_sums.items():
            monthly_m3_cur.setdefault(mk, round(m_sum, 3))
        cur_m_m3 = (state.get("daily_m3") or {}).get("total")
        current_month_m3 = (
            float(cur_m_m3)
            if isinstance(cur_m_m3, (int, float)) and not isinstance(cur_m_m3, bool) and float(cur_m_m3) >= 0
            else monthly_m3_cur.get(M_KEYS[today.month - 1])
        )
        if current_month_m3 is not None:
            monthly_m3_cur.setdefault(M_KEYS[today.month - 1], current_month_m3)

        utilities_for_prices = cached_utilities()
        if utilities_for_prices is None:
            utilities_for_prices = load_utilities()
        monthly_base_prices: dict[str, float] = {}
        for m_idx, mk in enumerate(M_KEYS, start=1):
            m_tariff = resolve_tariff(
                self.entry,
                today=dt_mod.date(today.year, m_idx, 15),
                utilities=utilities_for_prices,
            )
            if m_tariff.price_dkk_per_kwh is not None and m_tariff.price_dkk_per_kwh > 0:
                monthly_base_prices[mk] = m_tariff.price_dkk_per_kwh

        state["cost_estimate"] = estimate_variable_costs(
            price_dkk_per_kwh=tariff.price_dkk_per_kwh,
            bonus_temp=tariff.bonus_temp,
            penalty_temp=tariff.penalty_temp,
            motivation_rate=tariff.motivation_dkk_per_kwh_per_k,
            current_return_temp=return_temp,
            daily=state.get("daily"),
            monthly_cur_year=(state.get("monthly") or {}).get(str(today.year)),
            return_temp_monthly=(state.get("return_temp") or {}).get(f"monthly_{today.year}"),
            today=today,
            max_pct=tariff.motivation_max_pct,
            expected_return_monthly=exp_monthly,
            allow_bonus=tariff.motivation_bonus,
            annual_fixed_fee_dkk=tariff.annual_fixed_fee_dkk,
            forecast_annual_kwh=forecast_kwh,
            bonus_rate=tariff.motivation_bonus_dkk_per_kwh_per_k,
            penalty_rate=tariff.motivation_penalty_dkk_per_kwh_per_k,
            annual_return_temp=annual_return_temp,
            daily_return_temp=state.get("daily_return_temp"),
            expected_return_daily=exp_daily,
            price_dkk_per_m3=tariff.price_dkk_per_m3,
            daily_m3_by_iso=daily_m3_by_iso or None,
            monthly_m3_cur_year=monthly_m3_cur or None,
            current_month_m3=current_month_m3,
            monthly_base_prices=monthly_base_prices or None,
            fixed_fees_complete=tariff.fixed_fees_complete,
        )
        if state["cost_estimate"].get("forecast_annual_dkk") is not None:
            state["degree_day"]["forecast_annual_dkk"] = float(
                state["cost_estimate"]["forecast_annual_dkk"]
            )
        elif forecast.get("forecast_annual_kwh") is not None and tariff.price_dkk_per_kwh:
            state["degree_day"]["forecast_annual_dkk"] = round(
                float(forecast["forecast_annual_kwh"]) * tariff.price_dkk_per_kwh
                + tariff.annual_fixed_fee_dkk,
                0,
            )

        raw_price_opt = self._opt(CONF_PRICE_DKK_PER_KWH)
        user_overrode_price = False
        try:
            if raw_price_opt is not None and raw_price_opt != "" and float(raw_price_opt) > 0:
                user_overrode_price = True
        except (TypeError, ValueError):
            pass
        state["settlement"] = self._build_settlement(
            state, tariff, user_overrode_price=user_overrode_price, today=today
        )

        # Leak/abnormal: last complete day (yesterday, or latest complete daily).
        target = today - dt_mod.timedelta(days=1)
        daily_obj = state.get("daily") or {}
        if daily_obj.get("latest_date") and daily_obj.get("latest_complete"):
            try:
                latest = dt_mod.date.fromisoformat(str(daily_obj["latest_date"])[:10])
                if latest < today:
                    target = latest
            except ValueError:
                pass
        state["abnormal_consumption"] = detect_abnormal_consumption(
            daily_kwh, daily_hdd, target
        )

        # Enrich latest_reading across backends (never clobbering existing fields).
        kwh_complete_by_iso = {
            d.isoformat(): v
            for d, v in daily_kwh.items()
            if d.isoformat() < today_iso
            and (not partial_day_iso or d.isoformat() != partial_day_iso)
        }
        latest_complete_iso = max(kwh_complete_by_iso) if kwh_complete_by_iso else None
        latest_obj = dict(state.get("latest_reading") or {})
        if latest_obj.get("kwh") is None:
            ref_d = latest_obj.get("date")
            if ref_d and ref_d in kwh_complete_by_iso:
                latest_obj["kwh"] = round(kwh_complete_by_iso[ref_d], 2)
            elif latest_complete_iso is not None:
                latest_obj["kwh"] = round(kwh_complete_by_iso[latest_complete_iso], 2)
                latest_obj.setdefault("date", latest_complete_iso)
        if latest_obj.get("m3") is None and complete_daily_m3_by_iso:
            ref_d = latest_obj.get("date") or latest_complete_iso
            if ref_d and ref_d in complete_daily_m3_by_iso:
                latest_obj["m3"] = round(complete_daily_m3_by_iso[ref_d], 3)
            else:
                m3_d = max(complete_daily_m3_by_iso)
                latest_obj["m3"] = round(complete_daily_m3_by_iso[m3_d], 3)
                if latest_obj.get("date") and m3_d != latest_obj["date"]:
                    latest_obj["m3_date"] = m3_d
                elif not latest_obj.get("date"):
                    latest_obj["date"] = m3_d
        if latest_obj.get("cooling") is None:
            cool_latest = (state.get("cooling") or {}).get("latest")
            if _is_num(cool_latest) and float(cool_latest) > 0:
                latest_obj["cooling"] = round(float(cool_latest), 1)
        if latest_obj.get("temp_expected_return") is None and expected_return_auto and exp_daily:
            exp_d = latest_obj.get("date")
            if exp_d and _is_num(exp_daily.get(exp_d)) and float(exp_daily[exp_d]) > 0:
                latest_obj["temp_expected_return"] = round(float(exp_daily[exp_d]), 1)
        if latest_obj:
            state["latest_reading"] = latest_obj

        # Current-month daily temp & cooling maps (only when missing & non-empty).
        m_pfx = daily_month_start.strftime("%Y-%m-")
        rt_cur = dict(state.get("return_temp") or {})
        rt_changed = False
        for src_map, dst_key in (
            (state.get("daily_return_temp"), "daily_return"),
            (state.get("daily_forward_temp"), "daily_forward"),
            (
                state.get("daily_expected_return_temp")
                or (exp_daily if expected_return_auto else None),
                "daily_expected",
            ),
        ):
            if not isinstance(src_map, Mapping) or rt_cur.get(dst_key):
                continue
            sub = {
                str(int(k[8:10])): round(float(v), 1)
                for k, v in sorted(src_map.items())
                if str(k).startswith(m_pfx)
                and _is_num(v)
                and float(v) > 0
                and str(k)[:10] < today_iso
                and (not partial_day_iso or str(k)[:10] != partial_day_iso)
            }
            if sub:
                rt_cur[dst_key] = sub
                rt_changed = True
        if rt_changed:
            state["return_temp"] = rt_cur

        daily_cool_map = state.get("daily_cooling")
        if isinstance(daily_cool_map, Mapping) and not (state.get("cooling") or {}).get("daily_days"):
            cool_sub = {
                str(int(k[8:10])): round(float(v), 1)
                for k, v in sorted(daily_cool_map.items())
                if str(k).startswith(m_pfx)
                and _is_num(v)
                and 0.0 < float(v) < 150.0
                and str(k)[:10] < today_iso
                and (not partial_day_iso or str(k)[:10] != partial_day_iso)
            }
            if cool_sub:
                cool_cur = dict(state.get("cooling") or {})
                cool_cur["daily_days"] = cool_sub
                state["cooling"] = cool_cur

        corr = analyze_temp_consumption_correlation(
            daily_kwh,
            weather.get("daily_temp"),
            today=today,
            partial_day_iso=partial_day_iso,
            price_dkk_per_kwh=tariff.price_dkk_per_kwh,
        )
        ins = dict(state.get("insights") or {})
        if corr:
            ins["daily_temp_corr"] = corr
            state["insights"] = ins
        elif "daily_temp_corr" in ins:
            ins.pop("daily_temp_corr", None)
            state["insights"] = ins

        outdoor = self._outdoor_temp_summary(state)
        state["outdoor_temp"] = outdoor
        state["temp_source"] = outdoor.get("source")
        state["backend_capabilities"] = sorted(self._entity_capabilities_for(state))
        state["capabilities"] = self.capabilities(state)
        if not state.get("available_units") and self.backend in (
            BACKEND_WATTSON,
            BACKEND_EFORSYNING,
            BACKEND_WEBTOOLS,
            BACKEND_VERDO,
        ):
            caps = set(state.get("capabilities") or ())
            inferred_units: list[dict[str, str]] = []
            if (
                caps & {"hourly", "daily", "monthly"}
                or state.get("hourly_kwh")
                or state.get("daily_kwh_history")
            ):
                inferred_units.append({"Name": "kWh"})
            if "volume" in caps:
                inferred_units.append({"Name": "m3"})
            if "temperatures" in caps or "cooling" in caps:
                inferred_units.append({"Name": "°C"})
            if inferred_units:
                state["available_units"] = inferred_units

    @staticmethod
    def _opt_num(val: Any) -> float | None:
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
            return float(val)
        return None

    @staticmethod
    def _parse_any_date(raw: Any) -> dt_mod.date | None:
        if not raw:
            return None
        text = str(raw).strip()
        if len(text) >= 10 and text[4] == "-" and text[7] == "-":
            try:
                return dt_mod.date.fromisoformat(text[:10])
            except ValueError:
                pass
        match = re.match(r"^(\d{2})[-.](\d{2})[-.](\d{4})", text)
        if match:
            try:
                return dt_mod.date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            except ValueError:
                pass
        return None

    @classmethod
    def _is_calendar_year_period(
        cls,
        period: Any,
        settlement_period: Mapping[str, Any] | None,
        year: int,
    ) -> bool:
        """Return True when the settlement period matches 01.01.<year> - 31.12.<year>."""
        if isinstance(period, str):
            parts = [p.strip() for p in period.split(" - ")]
            if (
                len(parts) == 2
                and parts[0] == f"01.01.{year}"
                and parts[1] == f"31.12.{year}"
            ):
                return True
        if isinstance(settlement_period, Mapping):
            sp_start = cls._parse_any_date(settlement_period.get("DateFrom"))
            sp_end = cls._parse_any_date(settlement_period.get("DateTo"))
            if (
                sp_start == dt_mod.date(year, 1, 1)
                and sp_end == dt_mod.date(year, 12, 31)
            ):
                return True
        return False

    @classmethod
    def _parse_daily_month_start(
        cls, daily_obj: Mapping[str, Any] | None, today: dt_mod.date
    ) -> dt_mod.date:
        if isinstance(daily_obj, Mapping):
            latest_d = cls._parse_any_date(daily_obj.get("latest_date"))
            if latest_d is not None:
                return latest_d.replace(day=1)
            raw_mon = str(daily_obj.get("month") or "").strip()
            parts = raw_mon.split()
            if len(parts) >= 2 and parts[-1].isdigit():
                yr = int(parts[-1])
                mon_low = parts[0].lower()
                for idx, (full_name, short_name) in enumerate(zip(M_FULL, M_KEYS), start=1):
                    if mon_low in (full_name.lower(), short_name.lower()):
                        return dt_mod.date(yr, idx, 1)
        return today.replace(day=1)

    @classmethod
    def _latest_complete_reading_date(
        cls,
        state: Mapping[str, Any],
        daily_kwh: Mapping[dt_mod.date, float],
        today: dt_mod.date,
    ) -> dt_mod.date:
        year_days = [d for d in daily_kwh if d.year == today.year and d <= today]
        if year_days:
            latest = max(year_days)
            daily_obj = state.get("daily")
            if (
                isinstance(daily_obj, Mapping)
                and daily_obj.get("latest_complete") is False
                and str(daily_obj.get("latest_date") or "")[:10] == latest.isoformat()
                and latest > dt_mod.date(today.year, 1, 1)
            ):
                latest = latest - dt_mod.timedelta(days=1)
            return latest
        monthly_cur = (state.get("monthly") or {}).get(str(today.year))
        if isinstance(monthly_cur, Mapping):
            for m_idx in range(12, 0, -1):
                val = monthly_cur.get(M_KEYS[m_idx - 1])
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    dim = calendar.monthrange(today.year, m_idx)[1]
                    return min(dt_mod.date(today.year, m_idx, dim), today)
        return today

    @classmethod
    def _build_settlement(
        cls,
        state: Mapping[str, Any],
        tariff: Any,
        *,
        user_overrode_price: bool,
        today: dt_mod.date,
    ) -> dict[str, Any]:
        """Compute expected year-end settlement balance against aconto."""
        ef_node = state.get("eforsyning")
        ef_raw = ef_node.get("billing_summary") if isinstance(ef_node, Mapping) else None
        ef_summary = ef_raw if isinstance(ef_raw, Mapping) else {}
        ym = ef_node.get("year_marker") if isinstance(ef_node, Mapping) else {}
        if not isinstance(ym, Mapping):
            ym = {}
        cost_est = state.get("cost_estimate")
        cost_map = cost_est if isinstance(cost_est, Mapping) else {}

        manual_aconto = cls._opt_num(getattr(tariff, "aconto_dkk_per_year", None))
        if manual_aconto is not None and manual_aconto <= 0:
            manual_aconto = None

        ef_rem = cls._opt_num(ef_summary.get("remaining_dkk"))
        ef_tot = cls._opt_num(ef_summary.get("expected_total_dkk"))
        ef_aconto_tot = cls._opt_num(ef_summary.get("aconto_total_dkk"))
        ef_aconto_paid = cls._opt_num(ef_summary.get("aconto_paid_dkk"))
        ef_aconto_upcoming = cls._opt_num(ef_summary.get("aconto_upcoming_dkk"))

        expected_total_dkk: float | None = None
        aconto_total_dkk: float | None = None
        aconto_paid_dkk: float | None = None
        aconto_upcoming_dkk: float | None = None
        excludes_fixed_fees = False
        excludes_m3_cost = bool(cost_map.get("excludes_m3_cost", False))
        source = ""
        period: str | None = None
        period_basis: str | None = None
        period_days_elapsed: int | None = None
        early_period = False
        subannual_billing_period: str | None = None

        if manual_aconto is None and ef_rem is not None:
            remaining_dkk = round(ef_rem, 2)
            expected_total_dkk = round(ef_tot, 2) if ef_tot is not None else None
            aconto_total_dkk = round(ef_aconto_tot, 2) if ef_aconto_tot is not None else None
            aconto_paid_dkk = round(ef_aconto_paid, 2) if ef_aconto_paid is not None else None
            aconto_upcoming_dkk = (
                round(ef_aconto_upcoming, 2) if ef_aconto_upcoming is not None else None
            )
            excludes_fixed_fees = False
            source = "eforsyning"
        elif manual_aconto is not None and ef_tot is not None and not user_overrode_price:
            expected_total_dkk = round(ef_tot, 2)
            aconto_total_dkk = round(manual_aconto, 2)
            remaining_dkk = round(expected_total_dkk - aconto_total_dkk, 2)
            aconto_paid_dkk = round(ef_aconto_paid, 2) if ef_aconto_paid is not None else None
            aconto_upcoming_dkk = (
                round(ef_aconto_upcoming, 2) if ef_aconto_upcoming is not None else None
            )
            excludes_fixed_fees = False
            source = "eforsyning_manual_aconto"
        elif manual_aconto is not None:
            excludes_fixed_fees = bool(cost_map.get("excludes_fixed_fees", True))
            fc_dkk = cls._opt_num(cost_map.get("forecast_annual_dkk"))
            # Model B: refuse to expose settlement vs. aconto without complete
            # fixed fees and required volume charges (prevents fake refunds).
            if excludes_fixed_fees or excludes_m3_cost or fc_dkk is None:
                return {
                    "status": (
                        "incomplete_fixed_fees"
                        if excludes_fixed_fees
                        else ("incomplete_m3_cost" if excludes_m3_cost else "unavailable")
                    ),
                    "blocked_reason": (
                        "missing_fixed_fees"
                        if excludes_fixed_fees
                        else ("missing_m3_volume" if excludes_m3_cost else "missing_forecast")
                    ),
                    "aconto_total_dkk": round(manual_aconto, 2),
                    "excludes_fixed_fees": excludes_fixed_fees,
                    "excludes_m3_cost": excludes_m3_cost,
                    "source": "manual_aconto_blocked",
                }
            expected_total_dkk = round(fc_dkk, 2)
            aconto_total_dkk = round(manual_aconto, 2)
            remaining_dkk = round(expected_total_dkk - aconto_total_dkk, 2)
            if ef_aconto_paid is not None:
                aconto_paid_dkk = round(ef_aconto_paid, 2)
            aconto_upcoming_dkk = (
                round(ef_aconto_upcoming, 2) if ef_aconto_upcoming is not None else None
            )
            source = "manual_aconto"
            period_basis = "calendar_year"
            period = f"01.01.{today.year} - 31.12.{today.year}"
            sp = state.get("settlement_period")
            if isinstance(sp, Mapping):
                sp_start = cls._parse_any_date(sp.get("DateFrom"))
                sp_end = cls._parse_any_date(sp.get("DateTo"))
                if sp_start is not None and sp_end is not None and (sp_end - sp_start).days < 330:
                    subannual_billing_period = f"{sp_start:%d.%m.%Y} - {sp_end:%d.%m.%Y}"
        else:
            return {}

        if source in ("eforsyning", "eforsyning_manual_aconto"):
            period_basis = "utility_year"
            ym_start = cls._parse_any_date(ym.get("aarsmaerke_start"))
            ym_end = cls._parse_any_date(ym.get("aarsmaerke_slut"))
            if ym_start is not None and ym_end is not None:
                period = f"{ym_start:%d.%m.%Y} - {ym_end:%d.%m.%Y}"
                period_days_elapsed = max(0, (min(today, ym_end) - ym_start).days)
                early_period = period_days_elapsed < 30

        status = "credit" if remaining_dkk < -50 else ("debit" if remaining_dkk > 50 else "balanced")
        ytd_cost_dkk = cls._opt_num(cost_map.get("ytd_dkk"))
        ytd_vs_paid_dkk = (
            round(ytd_cost_dkk - aconto_paid_dkk, 2)
            if (not excludes_fixed_fees and ytd_cost_dkk is not None and aconto_paid_dkk is not None)
            else None
        )
        energy_ytd_kwh = cls._opt_num(ef_summary.get("energy_ytd_kwh"))
        if energy_ytd_kwh is None:
            energy_ytd_kwh = cls._opt_num((state.get("annual") or {}).get(str(today.year)))
        energy_forecast_kwh = cls._opt_num(ef_summary.get("energy_forecast_kwh"))
        if energy_forecast_kwh is None:
            energy_forecast_kwh = cls._opt_num(cost_map.get("forecast_annual_kwh"))

        out: dict[str, Any] = {
            "remaining_dkk": remaining_dkk,
            "status": status,
            "expected_total_dkk": expected_total_dkk,
            "aconto_total_dkk": aconto_total_dkk,
            "aconto_paid_dkk": aconto_paid_dkk,
            "aconto_upcoming_dkk": aconto_upcoming_dkk,
            "ytd_cost_dkk": round(ytd_cost_dkk, 2) if ytd_cost_dkk is not None else None,
            "ytd_vs_paid_dkk": ytd_vs_paid_dkk,
            "energy_ytd_kwh": energy_ytd_kwh,
            "energy_forecast_kwh": energy_forecast_kwh,
            "excludes_fixed_fees": excludes_fixed_fees,
            "excludes_m3_cost": excludes_m3_cost,
            "source": source,
            "period": period,
            "period_basis": period_basis,
            "period_days_elapsed": period_days_elapsed,
            "early_period": early_period,
            "subannual_billing_period": subannual_billing_period,
        }
        return out

    def _schedule_reload_if_capabilities_grew(
        self, state: Mapping[str, Any], before: set[str]
    ) -> None:
        after = set(self._entity_capabilities_for(state))
        registered = getattr(self, "registered_entity_capabilities", None)
        grew = (after - before) or (registered is not None and (after - registered))
        lost_stl = (
            CAP_SETTLEMENT in (before - after)
            or (registered is not None and CAP_SETTLEMENT in (registered - after))
        )
        if grew or lost_stl:
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

    def _cost_statistics_signature(self, state: Mapping[str, Any]) -> str:
        """Fingerprint of variable tariff settings and energy series bounds."""
        tariff = state.get("tariff") if isinstance(state.get("tariff"), Mapping) else {}
        points = state.get("hourly_kwh") or state.get("daily_stat_kwh") or []
        first_dt = (
            str(points[0].get("DateFrom") or "")
            if points and isinstance(points[0], Mapping)
            else ""
        )
        last_dt = (
            str(points[-1].get("DateFrom") or "")
            if points and isinstance(points[-1], Mapping)
            else ""
        )
        payload = {
            "tariff": {
                key: tariff.get(key)
                for key in (
                    "utility_id",
                    "price_dkk_per_kwh",
                    "price_dkk_per_m3",
                    "bonus_temp",
                    "penalty_temp",
                    "forward_temp",
                    "forward_temp_source",
                    "motivation_dkk_per_kwh_per_k",
                    "motivation_pct_per_k",
                    "motivation_bonus_dkk_per_kwh_per_k",
                    "motivation_penalty_dkk_per_kwh_per_k",
                    "motivation_max_pct",
                    "motivation_bonus",
                )
            },
            "count": len(points),
            "first": first_dt,
            "last": last_dt,
        }
        raw = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    async def _async_import_statistics(
        self,
        state: dict[str, Any],
        *,
        day: dt_mod.date | None = None,
        kinds: tuple[str, ...] | None = None,
    ) -> dict[str, int]:
        """Anchor cumulative sums in the recorder and queue external statistics."""
        base_sums = await async_get_statistics_base_sums(
            self.hass, self.entry, state, kinds=kinds
        )
        kwargs: dict[str, Any] = {}
        if base_sums:
            kwargs["base_sums"] = base_sums
        if kinds is not None:
            kwargs["kinds"] = kinds
        imported = import_hourly_statistics(self.hass, self.entry, state, **kwargs)
        eff_day = (day or copenhagen_today()).isoformat()
        has_price = bool((state.get("tariff") or {}).get("price_dkk_per_kwh"))
        if kinds == ("cost",):
            prev = dict(state.get("statistics_imported") or {})
            prev["cost"] = imported.get("cost", 0)
            state["statistics_imported"] = prev
            if imported.get("cost", 0) > 0:
                state["statistics_imported_on"] = eff_day
            if imported.get("cost", 0) > 0 or not has_price:
                state["cost_statistics_sig"] = self._cost_statistics_signature(state)
        else:
            if any(imported.values()):
                state["statistics_imported_on"] = eff_day
                state["statistics_imported"] = imported
            if imported.get("cost", 0) > 0 or not has_price:
                state["cost_statistics_sig"] = self._cost_statistics_signature(state)
        return imported

    async def _async_update_data(self) -> dict[str, Any]:
        """Return cached data only. Never contacts KMD (no background polling).

        Used at start-up (restores sensors after an HA restart without any
        network call) and by the ``refresh`` service.
        """
        state = await self._async_load_cache()
        await self.hass.async_add_executor_job(load_utilities)
        self._load_last_sync(state)
        if self._initial_setup_complete is None:
            self._initial_setup_complete = bool(
                state.get("initial_setup_complete", cache_has_sensor_data(state))
            )
        state.pop("token_expired", None)
        state.update(self._base_meta())
        state["initial_setup_complete"] = self._initial_setup_complete
        _migrate_unscaled_kmd_cache(state)
        self._enrich_derived(state)
        components = getattr(getattr(self.hass, "config", None), "components", None)
        if (
            components
            and "recorder" in components
            and (state.get("hourly_kwh") or state.get("daily_stat_kwh"))
        ):
            sig = self._cost_statistics_signature(state)
            if state.get("cost_statistics_sig") != sig:
                try:
                    await self._async_import_statistics(state, kinds=("cost",))
                    await self._async_save_cache(state)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional cost statistics refresh failed: %s", err)
        return state

    @property
    def outdoor_temp_entity(self) -> str | None:
        value = str(self.entry.options.get(CONF_OUTDOOR_TEMP_ENTITY) or "").strip()
        return value or None

    @property
    def weather_location(self) -> Location | None:
        """Open-Meteo location: options override -> HA home -> utility coordinates."""
        return resolve_location(self.entry.options, self.entry.data, self.hass.config)

    @property
    def weather_signature(self) -> str:
        return source_signature(self.weather_location, self.outdoor_temp_entity)

    async def _async_sensor_days(
        self, start: dt_mod.date, end: dt_mod.date, today: dt_mod.date | None = None
    ) -> tuple[dict[str, float], str | None]:
        """Usable daily means from the optional HA sensor's long-term statistics."""
        entity_id = self.outdoor_temp_entity
        if not entity_id:
            return {}, None
        try:
            means, status = await async_sensor_daily_means(self.hass, entity_id, start, end)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Reading outdoor temperature statistics failed: %s", err)
            return {}, SENSOR_ERROR
        return usable_sensor_days(means, today), status

    async def _async_update_weather(self, state: dict[str, Any]) -> None:
        """Daily outdoor temperatures: HA sensor statistics first, Open-Meteo per missing day.

        HDD 7 d and the archive (monthly/daily temps, R², kWh/HDD) are each
        refreshed at most once a day, or when the configured source changes.
        """
        location = self.weather_location
        entity_id = self.outdoor_temp_entity
        signature = source_signature(location, entity_id)
        same_source = state.get("weather_source_sig") == signature
        today = copenhagen_today()
        today_s = today.isoformat()
        info = dict(state.get("outdoor_temp_parts") or {}) if same_source else {}
        sensor_status: str | None = state.get("outdoor_temp_sensor_status") if same_source else None

        if same_source and state.get("weather_7d_fetched_on") == today_s and state.get("hdd_7d") is not None:
            _LOGGER.debug("Skipping 7 d outdoor temperatures (already fetched %s)", today_s)
        else:
            window = [(today - dt_mod.timedelta(days=n)).isoformat() for n in range(7, -1, -1)]
            sensor, status = await self._async_sensor_days(
                today - dt_mod.timedelta(days=7), today, today
            )
            sensor_status = status or sensor_status
            meteo: dict[str, float] = {}
            if location and any(d not in sensor for d in window):
                try:
                    meteo = await self._fetch_open_meteo_recent(location.latitude, location.longitude)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional Open-Meteo 7d failed: %s", err)
            temps, by_day = merge_daily(window, sensor, meteo)
            if temps:
                state["hdd_7d"] = round(sum(max(0.0, HDD_BASE - t) for t in temps.values()), 1)
                state["weather_7d_fetched_on"] = today_s
                info["recent"] = part_summary(by_day, location)

        if same_source and state.get("weather_archive_fetched_on") == today_s and state.get("weather"):
            _LOGGER.debug("Skipping outdoor temperature archive (already fetched %s)", today_s)
        else:
            end = today - dt_mod.timedelta(days=1)
            days: list[str] = []
            cur = WEATHER_ARCHIVE_START
            while cur <= end:
                days.append(cur.isoformat())
                cur += dt_mod.timedelta(days=1)
            sensor, status = await self._async_sensor_days(WEATHER_ARCHIVE_START, end)
            sensor_status = status or sensor_status
            missing = [d for d in days if d not in sensor]
            meteo = {}
            meteo_failed = False
            if location and missing:
                try:
                    meteo = await self._fetch_open_meteo_archive(
                        location.latitude,
                        location.longitude,
                        dt_mod.date.fromisoformat(missing[0]),
                        dt_mod.date.fromisoformat(missing[-1]),
                    )
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional Open-Meteo archive failed: %s", err)
                    meteo_failed = True
            if meteo_failed and same_source and state.get("weather"):
                pass  # keep yesterday's complete history rather than a partial one
            else:
                daily_temp, by_day = merge_daily(days, sensor, meteo)
                if daily_temp:
                    computed = _compute_weather_and_insights(state, daily_temp)
                    weather = dict(computed["weather"])
                    months = source_by_month(by_day)
                    weather["temp_source_by_month"] = {
                        ym: src for ym, src in months.items() if ym in (weather.get("monthly_temp") or {})
                    }
                    state["weather"] = weather
                    state["insights"] = computed["insights"]
                    state["weather_archive_fetched_on"] = today_s
                    info["archive"] = part_summary(by_day, location)

        state["weather_source_sig"] = signature
        state["outdoor_temp_parts"] = info
        state["outdoor_temp_sensor_status"] = sensor_status if entity_id else None
        # Insights depend on monthly kWh, which may have changed since the
        # archive was fetched earlier today.
        refresh_insights(state)

    def _outdoor_temp_summary(self, state: dict[str, Any]) -> dict[str, Any]:
        """Non-recorded attribute: which source the temperatures come from (no coordinates)."""
        entity_id = self.outdoor_temp_entity
        location = self.weather_location
        parts = state.get("outdoor_temp_parts") or {}
        summary = combine_parts(parts)
        label = None
        if entity_id:
            st = self.hass.states.get(entity_id) if getattr(self.hass, "states", None) else None
            name = getattr(st, "name", None) if st is not None else None
            label = name if isinstance(name, str) and name else entity_id
        summary.update(
            {
                "entity_id": entity_id,
                "sensor_name": label,
                "sensor_status": state.get("outdoor_temp_sensor_status") if entity_id else None,
                "configured_location": location.kind if location else None,
                "pending": bool(state.get("weather_source_sig"))
                and state.get("weather_source_sig") != source_signature(location, entity_id),
            }
        )
        return summary

    async def async_refresh_weather(self) -> None:
        """Re-read outdoor temperatures after an options change (no utility call)."""
        if self._sync_task and not self._sync_task.done():
            return
        state = await self._async_load_cache()
        if not cache_has_sensor_data(state):
            return
        await self._async_update_weather(state)
        self._enrich_derived(state)
        await self._async_save_cache(state)
        self.async_set_updated_data(state)

    async def _async_fill_gap_since_last_sync(
        self,
        state: dict[str, Any],
        mp: dict[str, Any],
        kwh_unit: dict[str, Any] | None,
        m3_unit: dict[str, Any] | None,
        today: dt_mod.date,
    ) -> None:
        """Fetch hourly data from the last stored hour up to the current month.

        With sporadic (weekly) syncs the previous month's last days would
        otherwise be missing: the regular fetch covers the current month and
        the history backfill skips months that already have some points.
        """
        if not self.client:
            return
        inst = mp.get("InstallationId")
        point = mp.get("MeasurementPointId")
        if not inst or not point:
            return
        energy_factor = KMDClient.energy_factor(kwh_unit)
        month_start = today.replace(day=1)
        oldest = date_offset_months(today, -12)
        for key, unit, factor in (
            ("hourly_kwh", kwh_unit, energy_factor),
            ("hourly_m3", m3_unit, 1.0),
        ):
            if not unit:
                continue
            points = state.get(key) or []
            last_day = last_local_day(points)
            if last_day is None or last_day >= month_start:
                continue
            start = max(last_day, oldest)  # re-fetch the last (maybe partial) day
            series = await self.client.get_hourly_with_fallback(
                inst,
                point,
                unit,
                datetime(start.year, start.month, start.day),
                datetime(month_start.year, month_start.month, month_start.day),
            )
            state[key] = merge_hourly_points(
                points, [p for x in series if (p := compact_hourly_point(x, factor=factor))]
            )

    async def _async_fetch_from_kmd(self, state: dict[str, Any]) -> dict[str, Any]:
        """Fetch everything since the last sync with the one-sync client."""
        if not self.client:
            raise RuntimeError("Intet KMD-login i denne synkronisering")
        first_sync = not (state.get("hourly_kwh") or [])
        try:
            accounts = await self.client.discover_accounts()
            preferred_key = (
                self.entry.options.get(CONF_KMD_SUPPLY)
                or self.entry.data.get(CONF_KMD_SUPPLY)
            )
            preferred_mp = (
                self.entry.options.get(CONF_MEASUREMENT_POINT_ID)
                or self.entry.data.get(CONF_MEASUREMENT_POINT_ID)
            )
            preferred_cid = (
                self.entry.options.get(CONF_CUSTOMER_ID)
                or self.entry.data.get(CONF_CUSTOMER_ID)
            )
            choice = select_heat_meter(
                accounts,
                preferred_key=str(preferred_key).strip() if preferred_key else None,
                preferred_customer_id=str(preferred_cid).strip() if preferred_cid else None,
                preferred_measurement_point_id=str(preferred_mp).strip() if preferred_mp else None,
            )
            state["kmd_supplies"] = choice["supplies"]
            _LOGGER.info(
                "KMD supply selection status=%s customers=%s meters=%s kinds=%s selection=%s",
                choice["status"],
                choice["supplies"].get("customer_count"),
                choice["supplies"].get("meter_count"),
                choice["supplies"].get("kinds"),
                choice["supplies"].get("selection"),
            )
            if choice["status"] == "no_heat":
                state["meters"] = []
                state["available_units"] = []
                raise KMDSupplySelectionError(
                    format_no_heat_message(choice["supplies"]),
                    choice["supplies"],
                )
            if choice["status"] == "multiple":
                state["meters"] = []
                state["available_units"] = []
                raise KMDSupplySelectionError(MSG_MULTIPLE_HEAT, choice["supplies"])

            account = choice["account"] or {}
            mp = choice["meter"] or {}
            cid, cnum = account.get("customer_id"), account.get("customer_number")
            self.client.set_customer(
                str(cid) if cid else None,
                str(cnum) if cnum else None,
            )
            meters = list(account.get("meters") or [mp])
            new_supply = supply_key(
                str(cid) if cid else None,
                meter_point_id(mp),
            )
            units = mp.get("Units") or []
            kwh_unit = KMDClient.find_energy_unit(units)
            energy_factor = KMDClient.energy_factor(kwh_unit)
            prev_supply = state.get("selected_supply_key")
            prev_factor = state.get("kmd_energy_factor")
            if (
                (prev_supply and new_supply and prev_supply != new_supply)
                or (energy_factor != 1.0 and prev_factor != energy_factor)
                or (prev_factor is not None and prev_factor != energy_factor)
            ):
                _LOGGER.info(
                    "KMD selected meter or energy unit changed (kundeforhold %s, unit=%s, factor=%s); clearing cached consumption",
                    account.get("customer_index"),
                    (kwh_unit or {}).get("Name") if isinstance(kwh_unit, dict) else None,
                    energy_factor,
                )
                clear_consumption_cache(state)
                first_sync = True
            state["selected_supply_key"] = new_supply
            state["kmd_energy_factor"] = energy_factor
            state["kmd_energy_unit"] = str((kwh_unit or {}).get("Name") or "kWh")
            available_units = [
                {
                    "Id": u.get("Id"),
                    "Name": u.get("Name"),
                    "Description": u.get("Description"),
                    "Decimals": u.get("Decimals"),
                    "Order": u.get("Order"),
                }
                for u in units
                if isinstance(u, dict)
            ]
            _LOGGER.info(
                "KMD heat meter units (kundeforhold %s, kind=%s): %s",
                account.get("customer_index"),
                classify_kmd_meter(mp),
                available_units,
            )

            m3_unit = KMDClient.find_unit(units, "m3") or KMDClient.find_unit(units, "m³")
            temp_unit = KMDClient.find_unit(units, "°C") or KMDClient.find_unit(units, "C")

            now_local = dt_util.now()
            yr = now_local.year
            mo = now_local.month
            last_dom = calendar.monthrange(yr, mo)[1]
            cph_tz = await dt_util.async_get_time_zone("Europe/Copenhagen")

            state["meters"] = meters
            state["available_units"] = available_units
            state["has_direct_temp"] = bool(temp_unit)
            state["updated"] = now_local.isoformat(timespec="seconds")

            if kwh_unit:
                # 1. Monthly (ZoomLevel=1) for previous year + current year
                monthly_map = state.setdefault("monthly", {})
                annual_map = state.setdefault("annual", {})
                monthly_fetched_ok = False
                for target_yr in (yr - 1, yr):
                    yr_s = str(target_yr)
                    try:
                        m_raw = await self.client.get_consumption_timeseries(
                            mp["InstallationId"],
                            mp["MeasurementPointId"],
                            kwh_unit,
                            1,
                            datetime(target_yr, 1, 1),
                            datetime(target_yr, 12, 31),
                        )
                        monthly_fetched_ok = True
                        s_list = m_raw.get("Series") or []
                        m_data = (s_list[0] or {}).get("Data") or [] if s_list else []
                        if m_data:
                            yr_dict = monthly_map.setdefault(yr_s, {})
                            for item in m_data:
                                df_str = item.get("DateFrom") or ""
                                if len(df_str) >= 7 and item.get("Value") is not None:
                                    m_idx = int(df_str[5:7])
                                    v = float(item["Value"]) * energy_factor
                                    yr_dict[M_KEYS[m_idx - 1]] = int(v) if v.is_integer() else round(v, 2)
                            m_tot = m_raw.get("Total") if isinstance(m_raw, dict) else None
                            raw_m_tot = m_tot.get("Value") if isinstance(m_tot, dict) else None
                            if _is_num(raw_m_tot) and float(raw_m_tot) > 0:
                                annual_map[yr_s] = round(float(raw_m_tot) * energy_factor)
                            else:
                                annual_map[yr_s] = round(
                                    sum(v for v in yr_dict.values() if isinstance(v, (int, float)))
                                )
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Monthly fetch (%s) failed: %s", yr_s, err)

                if consumption_history_stale(state):
                    _LOGGER.info(
                        "KMD daily/hourly history does not match monthly totals; "
                        "clearing cached history for a full heat-meter backfill"
                    )
                    for key in (
                        "daily_kwh_history",
                        "daily_history_fetched_on",
                        "hourly_kwh",
                        "hourly_m3",
                        "hourly_temp",
                        "hourly_kwh_points",
                        "hourly_backfill_fetched_on",
                        "hourly",
                        "statistics_imported_on",
                        "statistics_imported",
                    ):
                        state.pop(key, None)
                    first_sync = True

                # 2. Daily (ZoomLevel=2) for current month
                d_raw: dict[str, Any] = {}
                try:
                    d_raw = await self.client.get_consumption_timeseries(
                        mp["InstallationId"],
                        mp["MeasurementPointId"],
                        kwh_unit,
                        2,
                        datetime(yr, mo, 1),
                        datetime(yr, mo, last_dom),
                    )
                except aiohttp.ClientResponseError as err:
                    if err.status in (401, 403) or not monthly_fetched_ok:
                        raise
                    _LOGGER.warning(
                        "Optional KMD daily fetch (%s-%02d) failed (HTTP %s); keeping monthly data",
                        yr,
                        mo,
                        err.status,
                    )
                except Exception as err:  # noqa: BLE001
                    if not monthly_fetched_ok:
                        raise
                    _LOGGER.warning(
                        "Optional KMD daily fetch (%s-%02d) failed: %s", yr, mo, err
                    )
                d_s_list = d_raw.get("Series") or []
                d_data = (d_s_list[0] or {}).get("Data") or [] if d_s_list else []
                days: dict[str, int | float] = {}
                complete_vals: list[int | float] = []
                complete_day_dts: list[datetime] = []
                latest_date: str | None = None
                latest_complete = False
                for item in d_data:
                    val = item.get("Value")
                    is_comp = bool(item.get("IsComplete"))
                    if is_comp or (val is not None and float(val) > 0):
                        df_str = item.get("DateFrom") or ""
                        if len(df_str) >= 10:
                            d_num = str(int(df_str[8:10]))
                            fv = float(val or 0) * energy_factor
                            num_v: int | float = int(fv) if fv.is_integer() else round(fv, 2)
                            days[d_num] = num_v
                            latest_date = df_str[:10]
                            latest_complete = is_comp
                            if is_comp:
                                complete_vals.append(num_v)
                                complete_day_dts.append(datetime.fromisoformat(latest_date))
                if days:
                    vals = list(days.values())
                    stat_vals = complete_vals or vals
                    d_tot = d_raw.get("Total") if isinstance(d_raw, dict) else None
                    raw_d_tot = d_tot.get("Value") if isinstance(d_tot, dict) else None
                    daily_total = (
                        round(float(raw_d_tot) * energy_factor, 2)
                        if _is_num(raw_d_tot) and float(raw_d_tot) > 0
                        else round(sum(vals), 2)
                    )
                    history = dict(state.get("daily_kwh_history") or {})
                    for d_num, val in days.items():
                        try:
                            history[f"{yr}-{mo:02d}-{int(d_num):02d}"] = val
                        except (TypeError, ValueError):
                            continue
                    state["daily_kwh_history"] = history
                    state["daily"] = {
                        "month": f"{M_FULL[mo - 1]} {yr}",
                        "days": days,
                        "total": daily_total,
                        "gennemsnit": round(sum(stat_vals) / len(stat_vals), 1),
                        "minimum": min(stat_vals),
                        "maksimum": max(stat_vals),
                        "latest_date": latest_date,
                        "latest_complete": latest_complete,
                    }

                # 3. Hourly (ZoomLevel=3) across complete MTD days
                if complete_day_dts:
                    h_series: list[dict[str, Any]] = []
                    try:
                        h_series = await self.client.get_hourly_with_fallback(
                            mp["InstallationId"],
                            mp["MeasurementPointId"],
                            kwh_unit,
                            complete_day_dts[0],
                            complete_day_dts[-1] + timedelta(days=1),
                        )
                    except aiohttp.ClientResponseError as err:
                        if err.status in (401, 403):
                            raise
                        _LOGGER.warning(
                            "Optional KMD hourly MTD fetch failed (HTTP %s); keeping daily/monthly data",
                            err.status,
                        )
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.warning("Optional KMD hourly MTD fetch failed: %s", err)
                    state["hourly_kwh_points"] = len(h_series)
                    state["hourly_kwh"] = merge_hourly_points(
                        state.get("hourly_kwh") or [],
                        [p for x in h_series if (p := compact_hourly_point(x, factor=energy_factor))],
                    )
                    valid_day_isos = {d.date().isoformat() for d in complete_day_dts}
                    by_day: dict[str, dict[int, list[float]]] = {}
                    for x in h_series:
                        df_raw = x.get("DateFrom") or ""
                        if not df_raw:
                            continue
                        dt_obj = _parse_iso_dt(df_raw)
                        if not dt_obj:
                            continue
                        dt_loc = dt_obj.astimezone(cph_tz) if dt_obj.tzinfo else dt_obj.replace(tzinfo=cph_tz)
                        day_iso = dt_loc.date().isoformat()
                        if day_iso not in valid_day_isos:
                            continue
                        by_day.setdefault(day_iso, {}).setdefault(dt_loc.hour, []).append(
                            float(x.get("Value") or 0) * energy_factor
                        )
                    buckets: list[list[float]] = [[] for _ in range(24)]
                    n_days = 0
                    for day_hrs in by_day.values():
                        if len(day_hrs) < 23:
                            continue
                        hr_avgs = {hr_idx: sum(vals) / len(vals) for hr_idx, vals in day_hrs.items()}
                        nonzero_hrs = sum(1 for v in hr_avgs.values() if v > 0)
                        if nonzero_hrs >= 12:
                            n_days += 1
                            for hr_idx, val in hr_avgs.items():
                                if 0 <= hr_idx < 24:
                                    buckets[hr_idx].append(val)
                    if h_series:
                        raw_sample = [
                            (x.get("DateFrom"), x.get("Value"), x.get("IsComplete"))
                            for x in (h_series[:3] + (h_series[-3:] if len(h_series) > 3 else []))
                        ]
                    else:
                        raw_sample = []
                    if n_days >= 1 and all(buckets):
                        avg_24 = [round(sum(b) / len(b), 2) for b in buckets]
                        _LOGGER.info(
                            "KMD hourly MTD profile: n_days=%d, points=%d, sum(avg_24)=%.2f kWh/d vs daily_avg=%s, sample=%s, avg_24=%s",
                            n_days,
                            len(h_series),
                            sum(avg_24),
                            (state.get("daily") or {}).get("gennemsnit"),
                            raw_sample,
                            avg_24,
                        )
                        hr_obj = state.setdefault("hourly", {})
                        hr_obj["period"] = f"{M_KEYS[mo - 1].lower()}-{yr} MTD ({n_days} dage)"
                        hr_obj["days_averaged"] = n_days
                        hr_obj["kwh"] = avg_24
                    elif h_series:
                        _LOGGER.info(
                            "KMD hourly MTD skipped: n_days=%d, points=%d, sample=%s",
                            n_days,
                            len(h_series),
                            raw_sample,
                        )
                        # Do not keep a previous meter's daily-rhythm profile.
                        state.pop("hourly", None)
                    else:
                        state.pop("hourly", None)

            cph_today = copenhagen_today(now_local)
            start_mo = datetime(yr, mo, 1)
            month_hourly_end = max(
                start_mo + timedelta(days=1),
                min(
                    datetime(yr, mo, last_dom) + timedelta(days=1),
                    datetime(cph_today.year, cph_today.month, cph_today.day) + timedelta(days=1),
                ),
            )
            if m3_unit:
                try:
                    m3_series = await self.client.get_hourly_with_fallback(
                        mp["InstallationId"],
                        mp["MeasurementPointId"],
                        m3_unit,
                        start_mo,
                        month_hourly_end,
                    )
                    state["hourly_m3"] = merge_hourly_points(
                        state.get("hourly_m3") or [],
                        [p for x in m3_series if (p := compact_hourly_point(x))],
                    )
                except aiohttp.ClientResponseError as err:
                    if err.status in (401, 403):
                        raise
                    _LOGGER.warning("Optional KMD hourly (m3) fetch failed (HTTP %s)", err.status)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional KMD hourly (m3) fetch failed: %s", err)
            if temp_unit:
                try:
                    state["hourly_temp"] = await self.client.get_hourly_with_fallback(
                        mp["InstallationId"],
                        mp["MeasurementPointId"],
                        temp_unit,
                        start_mo,
                        month_hourly_end,
                    )
                except aiohttp.ClientResponseError as err:
                    if err.status in (401, 403):
                        raise
                    _LOGGER.warning("Optional KMD hourly (temp) fetch failed (HTTP %s)", err.status)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.warning("Optional KMD hourly (temp) fetch failed: %s", err)

            # 3b. Optional cooling endpoint (return/supply temps + m³ flow when meter omits units)
            get_cooling_fn = getattr(self.client, "get_cooling_info", None)
            if get_cooling_fn and mp.get("MeasurementPointId"):
                try:
                    c_mon = await get_cooling_fn(
                        mp["MeasurementPointId"],
                        mp.get("MeterTypeId"),
                        2,
                        datetime(yr, 1, 1),
                        datetime(yr, 12, 31),
                    )
                    mon_counts = _apply_kmd_cooling_monthly(state, yr, mo, c_mon)
                    daily_rows = 0
                    if isinstance(c_mon, dict) and (c_mon.get("CoolingData") or []):
                        try:
                            c_day = await get_cooling_fn(
                                mp["MeasurementPointId"],
                                mp.get("MeterTypeId"),
                                3,
                                datetime(yr, mo, 1),
                                datetime(yr, mo, last_dom),
                            )
                            daily_rows = _apply_kmd_cooling_daily(
                                state,
                                yr,
                                mo,
                                c_day,
                                populate_m3=not bool(m3_unit),
                            )
                        except Exception as err:  # noqa: BLE001
                            _LOGGER.debug("Optional KMD daily cooling fetch failed: %s", err)
                    cooling_summary = {**mon_counts, "daily_rows": daily_rows}
                    state["kmd_cooling"] = cooling_summary
                    if any(cooling_summary.values()):
                        _LOGGER.info("KMD cooling summary: %s", cooling_summary)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Optional KMD cooling fetch failed: %s", err)

            if state.get("hourly_temp") and not (state.get("return_temp") or {}).get(f"monthly_{yr}"):
                _populate_return_temp_from_hourly(state, yr)

            # 4. Settlement period + Forecast overview
            try:
                sp = await self.client.get_current_settlement_period()
                state["settlement_period"] = sp
                if kwh_unit and isinstance(sp, dict):
                    df = _parse_iso_dt(sp.get("DateFrom"))
                    dt_end = _parse_iso_dt(sp.get("DateTo"))
                    if df and dt_end:
                        ov = await self.client.get_consumption_overview(
                            mp["InstallationId"], mp["MeasurementPointId"], kwh_unit, df, dt_end
                        )
                        state["overview"] = ov
                        if ov.get("Actual") and ov.get("Expected"):
                            df_p = str(sp.get("DateFrom"))[:10].split("-")
                            dt_p = str(sp.get("DateTo"))[:10].split("-")
                            act_kwh = round(float(ov["Actual"]["Value"]) * energy_factor)
                            state["forecast"] = {
                                "period": f"{df_p[2]}.{df_p[1]}.{df_p[0]} - {dt_p[2]}.{dt_p[1]}.{dt_p[0]}",
                                "expected_kwh": act_kwh,
                                "kmd_actual_kwh": act_kwh,
                                "budget_kwh": round(float(ov["Expected"]["Value"]) * energy_factor),
                                "source": "kmd",
                            }
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional settlement/overview failed: %s", err)

            # 5. Balance & Invoices
            try:
                bal = await self.client.get_balance()
                state["balance"] = bal
                bl_obj = state.setdefault("billing", {})
                if isinstance(bal, dict) and bal.get("Balance") is not None:
                    bl_obj["saldo_kr"] = round(float(bal["Balance"]), 2)
                stmt = await self.client.get_balance_statement(0, 10)
                invs = [x for x in stmt if x.get("Type") == "2" and (x.get("Amount") or 0) > 0]
                if invs:
                    latest = invs[0]
                    dt_p = str(latest["Date"])[:10].split("-")
                    bl_obj["last_bill_date"] = f"{dt_p[2]}.{dt_p[1]}.{dt_p[0]}"
                    bl_obj["last_bill_kr"] = round(float(latest["Amount"]), 2)
                    yr_sum = sum(float(x["Amount"]) for x in invs if str(x.get("Year")) == str(yr))
                    if yr_sum > 0:
                        bl_obj[f"total_{yr}_kr"] = round(yr_sum, 2)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional balance/statement failed: %s", err)

            # 6. Open-Meteo weather + insights
            await self._async_update_weather(state)

            try:
                await self._async_fill_gap_since_last_sync(
                    state, mp, kwh_unit, m3_unit, copenhagen_today(now_local)
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional gap fill since last sync failed: %s", err)
            try:
                await self._async_backfill_history(
                    state, mp, kwh_unit, m3_unit, copenhagen_today(now_local), first_sync
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional history backfill failed: %s", err)

            self._enrich_derived(state)
            try:
                await self._async_import_statistics(
                    state, day=copenhagen_today(now_local)
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional Energy statistics import failed: %s", err)

            return state
        except aiohttp.ClientResponseError as err:
            ep = _safe_kmd_error_path(err)
            if err.status in (401, 403):
                _LOGGER.warning(
                    "KMD auth error HTTP %s%s", err.status, f" on {ep}" if ep else ""
                )
                raise KMDLoginError(
                    f"KMD afviste login (HTTP {err.status}) — prøv at synkronisere igen"
                ) from err
            _LOGGER.warning(
                "KMD API error HTTP %s%s", err.status, f" on {ep}" if ep else ""
            )
            raise RuntimeError(
                f"KMD API-fejl (HTTP {err.status}{f' på {ep}' if ep else ''})"
            ) from err

    async def async_sync_with_token(
        self,
        access_token: str,
        customer_id: str | None = None,
        customer_number: str | None = None,
    ) -> None:
        """Run one sync with a fresh access token, then discard the token.

        The token is only held by a temporary KMD client for the duration of
        this call. It is never written to the config entry or the cache.
        Statistics are imported idempotently (one row per hour, upserted), so
        several syncs the same day never create duplicates.
        """
        state = await self._async_load_cache()
        before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
        state.pop("token_expired", None)
        self.client = self._make_client(access_token, customer_id, customer_number)
        try:
            state = await self._async_fetch_from_kmd(state)
        except KMDSupplySelectionError as err:
            state["kmd_supplies"] = err.supplies
            state.update(self._base_meta())
            await self._async_save_cache(state)
            self.async_set_updated_data(state)
            raise
        finally:
            self.client = None
        self.last_sync = dt_util.utcnow()
        state["last_sync"] = self.last_sync.isoformat(timespec="seconds")
        self._initial_setup_complete = True
        state["initial_setup_complete"] = True
        meta = self._base_meta()
        if state.get("bonus_temp") is not None:
            meta.pop("bonus_temp", None)
            meta.pop("penalty_temp", None)
        state.update(meta)
        await self._async_save_cache(state)
        self._reminder_sig = None
        self.async_set_updated_data(state)
        self._schedule_reload_if_capabilities_grew(state, before)

    async def async_update_token(
        self,
        access_token: str,
        customer_id: str | None = None,
        customer_number: str | None = None,
    ) -> None:
        """Backwards-compatible alias: one-shot sync with a pasted token (not stored)."""
        await self.async_sync_with_token(access_token, customer_id, customer_number)

    # ------------------------------------------------------------------
    # E|Forsyning backend (forbrugernummer + webpinkode, no MitID)
    # ------------------------------------------------------------------
    def _make_eforsyning_client(self) -> EforsyningClient:
        return EforsyningClient(
            async_get_clientsession(self.hass),
            str(self._opt(CONF_EF_USERNAME, "") or ""),
            str(self._opt(CONF_EF_PASSWORD, "") or ""),
            str(self._opt(CONF_EF_SUPPLIER_ID, "") or ""),
            self._opt(CONF_EF_INSTALLATION_ID),
        )

    async def async_sync_eforsyning(self) -> None:
        """One E|Forsyning sync: login -> daily readings -> map -> statistics.

        Raises KMDLoginError on rejected credentials (shown on the card, no
        reauth/repair) and RuntimeError on other failures. The cache is only
        written after a successful fetch, so a failure keeps the old values.
        """
        state = await self._async_load_cache()
        before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
        today = copenhagen_today()
        first_sync = not (state.get("daily_kwh_history") or {})
        client = self._make_eforsyning_client()
        try:
            fetched = await client.async_fetch(today, years_back=1 if first_sync else 0)
        except EforsyningLoginError as err:
            raise KMDLoginError(str(err)) from err
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(
                str(err)[:160] or f"E|Forsyning-fejl ({type(err).__name__})"
            ) from err
        finally:
            client.discard_credentials()
        apply_eforsyning_data(state, fetched, today)
        await self._async_finish_backend_sync(state, today)
        self._schedule_reload_if_capabilities_grew(state, before)

    async def _async_finish_backend_sync(self, state: dict[str, Any], today: dt_mod.date) -> None:
        """Shared tail of a non-MitID sync: derive, import statistics, save, publish."""
        state["updated"] = dt_util.now().isoformat(timespec="seconds")
        await self._async_update_weather(state)
        self._enrich_derived(state)
        try:
            await self._async_import_statistics(state, day=today)
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Optional Energy statistics import failed: %s", err)
        self.last_sync = dt_util.utcnow()
        state["last_sync"] = self.last_sync.isoformat(timespec="seconds")
        self._initial_setup_complete = True
        state["initial_setup_complete"] = True
        meta = self._base_meta()
        if state.get("bonus_temp") is not None:
            meta.pop("bonus_temp", None)
            meta.pop("penalty_temp", None)
        state.update(meta)
        await self._async_save_cache(state)
        self._reminder_sig = None
        self.async_set_updated_data(state)

    # ------------------------------------------------------------------
    # Watts On backend (Aalborg Forsyning; rotating Azure AD B2C refresh token)
    # ------------------------------------------------------------------
    async def _async_store_watts_token(self, token: str, expires_at: str | None) -> None:
        """Persist a rotated refresh token at once (losing it ends the session)."""
        data = {**self.entry.data, CONF_WATTS_REFRESH_TOKEN: token}
        if expires_at:
            data[CONF_WATTS_REFRESH_EXPIRES_AT] = expires_at
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    def _make_wattson_client(self) -> WattsOnClient:
        client = WattsOnClient(
            async_get_clientsession(self.hass),
            str(self.entry.data.get(CONF_WATTS_REFRESH_TOKEN) or ""),
            on_refresh_token=self._async_store_watts_token,
        )
        client.user_id = self.entry.data.get(CONF_WATTS_USER_ID) or None
        return client

    async def async_sync_wattson(self, *, automatic: bool = False) -> None:
        """One Watts On sync: refresh token -> heat intervals -> map -> statistics.

        A rejected refresh token raises KMDLoginError (shown calmly on the
        card; no reauth/repair — the user picks "Genkonfigurer" and logs in
        again in a browser). Other failures raise RuntimeError; the cache is
        only written after a successful fetch.
        """
        if not self.entry.data.get(CONF_WATTS_REFRESH_TOKEN):
            raise KMDLoginError("Watts On-login mangler — genkonfigurer integrationen")
        state = await self._async_load_cache()
        today = copenhagen_today()
        today_s = today.isoformat()
        yesterday_s = (today - dt_mod.timedelta(days=1)).isoformat()
        meta_prev = state.get("wattson") or {}
        client = self._make_wattson_client()
        device_id = str(self.entry.data.get(CONF_WATTS_DEVICE_ID) or "")
        device_meta = dict(meta_prev.get("device") or {})
        endpoint = str(self._opt(CONF_WATTS_ENDPOINT, "") or "").strip() or meta_prev.get("endpoint")
        stored = state.get("wattson_hours") or {}
        if stored:
            newest = datetime.fromisoformat(max(stored))
            start = dt_util.start_of_local_day(dt_util.as_local(newest) - timedelta(days=2))
        else:
            start = dt_util.start_of_local_day(dt_util.now().replace(month=1, day=1))
        util_fetched_on = meta_prev.get("utilisations_fetched_on")
        util_fetched_slot = meta_prev.get("utilisations_fetched_slot")
        now_slot = f"{today_s}:{dt_util.now(DK_TZ).hour // 6}"
        try:
            if not device_id or not device_meta:
                devices = await client.async_devices()
                heat = [d for d in devices if d.get("kind") == "heat"]
                chosen = (
                    next((d for d in devices if d["id"] == device_id), None)
                    if device_id
                    else None
                ) or (heat[0] if heat else None)
                if chosen is None:
                    kinds = sorted({str(d.get("kind") or d.get("type") or "?") for d in devices})
                    raise RuntimeError(
                        "Ingen varmemåler fundet i Watts On-kontoen (fandt: "
                        + (", ".join(kinds) or "ingen")
                        + ")"
                    )
                device_id = chosen["id"]
                device_meta = {k: chosen.get(k) for k in ("kind", "type", "unit")}
                if device_id != self.entry.data.get(CONF_WATTS_DEVICE_ID):
                    self.hass.config_entries.async_update_entry(
                        self.entry, data={**self.entry.data, CONF_WATTS_DEVICE_ID: device_id}
                    )
            used, items, probe = await client.async_heat_consumptions(
                device_id, start, endpoint or None
            )
            parsed = parse_heat_items(
                items,
                unit_hint=device_meta.get("unit"),
                unit_override=str(self._opt(CONF_WATTS_ENERGY_UNIT, "auto") or "auto"),
            )
            cached_utils = state.get("wattson_utilisations") or {}
            prev_util_status = meta_prev.get("utilisations_status")
            skip_util_fetch = automatic and (
                (isinstance(cached_utils, Mapping) and yesterday_s in cached_utils)
                or (prev_util_status == "not_found" and util_fetched_on == today_s)
                or (
                    util_fetched_slot == now_slot
                    and prev_util_status in ("ok", "empty", "not_found")
                )
            )
            utilisations: list[dict[str, Any]] = []
            if skip_util_fetch:
                util_status = str(prev_util_status or ("ok" if cached_utils else "cached"))
            else:
                cached_u_days = [
                    k for k in (cached_utils if isinstance(cached_utils, Mapping) else {})
                    if isinstance(k, str) and len(k) >= 10
                ]
                if cached_u_days:
                    last_rt = dt_mod.date.fromisoformat(max(cached_u_days)[:10])
                    util_start = dt_util.start_of_local_day(
                        datetime(last_rt.year, last_rt.month, last_rt.day, tzinfo=DK_TZ)
                        - timedelta(days=14)
                    )
                else:
                    util_start = dt_util.start_of_local_day(
                        datetime(today.year, today.month, today.day, tzinfo=DK_TZ)
                        - timedelta(days=365)
                    )
                try:
                    raw_utils = await client.async_heat_utilisations(device_id, util_start)
                except WattsOnNotFound:
                    util_status = "not_found"
                    util_fetched_on = today_s
                    util_fetched_slot = now_slot
                except (WattsOnRateLimited, WattsOnError) as err:
                    util_status = "error"
                    _LOGGER.debug(
                        "Optional Watts On utilisations fetch skipped: %s",
                        type(err).__name__,
                    )
                else:
                    utilisations = parse_heat_utilisations(raw_utils)
                    util_status = "ok" if (utilisations or cached_utils) else "empty"
                    util_fetched_on = today_s
                    util_fetched_slot = now_slot
        except WattsOnAuthError as err:
            # No reauth/repair (same calm policy as the other backends): the
            # card shows the message; the user picks "Genkonfigurer".
            raise KMDLoginError(
                "Watts On-login er udløbet — vælg Genkonfigurer på integrationen og log ind igen"
            ) from err
        except WattsOnRateLimited as err:
            raise RuntimeError("Watts On beder os vente (for mange forespørgsler)") from err
        except WattsOnNotFound as err:
            raise RuntimeError(
                "Fandt ikke Watts On-adressen til varmedata — se README (beta)"
            ) from err
        except WattsOnError as err:
            raise RuntimeError(str(err)[:160] or "Watts On-fejl") from err
        finally:
            client.discard()
        temp_weighting = resolve_tariff(self.entry, today=today).temp_weighting
        before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
        apply_wattson_data(
            state,
            parsed,
            today,
            {
                "endpoint": used,
                "probe": probe,
                "device": device_meta,
                "requests_last_sync": client.requests,
                "fetched_from": start.isoformat(),
                "utilisations_status": util_status,
                "utilisations_fetched_on": util_fetched_on,
                "utilisations_fetched_slot": util_fetched_slot,
            },
            utilisations=utilisations,
            temp_weight_by=temp_weighting,
        )
        await self._async_finish_backend_sync(state, today)
        self._schedule_reload_if_capabilities_grew(state, before)

    # ------------------------------------------------------------------
    # KMD EnergyKey / Webtools 3 backend (username + password, no MitID)
    # ------------------------------------------------------------------
    @staticmethod
    def _cached_webtools_hourly_days(state: Mapping[str, Any]) -> set[str]:
        by_day: dict[str, int] = {}
        store = state.get("webtools_hours")
        if not isinstance(store, Mapping):
            return set()
        for start_s in store:
            try:
                day_iso = datetime.fromisoformat(str(start_s)).astimezone(DK_TZ).date().isoformat()
            except ValueError:
                continue
            by_day[day_iso] = by_day.get(day_iso, 0) + 1
        return {d for d, cnt in by_day.items() if cnt >= 23}

    def _make_webtools_client(self, ssl_context: Any = None) -> WebtoolsClient:
        portal_url = str(self._opt(CONF_PORTAL_URL, self._portal_url) or self._portal_url or "")
        item_id = self._opt(CONF_WT_ITEM_ID)
        item_category = str(
            self._opt(CONF_WT_ITEM_CATEGORY, DEFAULT_WT_ITEM_CATEGORY)
            or DEFAULT_WT_ITEM_CATEGORY
        )
        return WebtoolsClient(
            portal_url,
            str(self._opt(CONF_WT_USERNAME, "") or ""),
            str(self._opt(CONF_WT_PASSWORD, "") or ""),
            item_id=str(item_id) if item_id else None,
            item_category=item_category,
            ssl_context=ssl_context,
        )

    async def async_sync_webtools(self) -> None:
        """One Webtools 3 sync: login -> meter/views -> daily/hourly/cooling -> statistics."""
        state = await self._async_load_cache()
        before = set(entity_capabilities(self.backend, self._detected_capabilities_for(state)))
        today = copenhagen_today()
        first_sync = not (state.get("daily_kwh_history") or {})
        cached_hourly_days = self._cached_webtools_hourly_days(state)
        ssl_ctx = await async_get_webtools_ssl_context(self.hass)
        client = self._make_webtools_client(ssl_context=ssl_ctx)
        try:
            fetched = await client.async_fetch(
                today,
                first_sync=first_sync,
                cached_hourly_days=cached_hourly_days,
            )
        except WebtoolsLoginError as err:
            raise KMDLoginError(str(err)) from err
        except WebtoolsError as err:
            raise RuntimeError(str(err)[:160] or "Webtools-fejl") from err
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err)[:160] or "Webtools-fejl") from err
        finally:
            await client.async_close()
            client.discard_credentials()

        meter = fetched.get("meter") if isinstance(fetched, Mapping) else None
        if isinstance(meter, Mapping) and meter.get("id"):
            meter_id = str(meter["id"])
            meter_cat = str(meter.get("category") or DEFAULT_WT_ITEM_CATEGORY)
            if (
                meter_id != self.entry.data.get(CONF_WT_ITEM_ID)
                or meter_cat != self.entry.data.get(CONF_WT_ITEM_CATEGORY)
            ):
                self.hass.config_entries.async_update_entry(
                    self.entry,
                    data={
                        **self.entry.data,
                        CONF_WT_ITEM_ID: meter_id,
                        CONF_WT_ITEM_CATEGORY: meter_cat,
                    },
                )

        apply_webtools_data(state, fetched, today)
        await self._async_finish_backend_sync(state, today)
        self._schedule_reload_if_capabilities_grew(state, before)

    # ------------------------------------------------------------------
    # Verdo Selvbetjening backend (MitID or email + password)
    # ------------------------------------------------------------------
    @staticmethod
    def _cached_verdo_hourly_days(state: Mapping[str, Any]) -> set[str]:
        by_day: dict[str, int] = {}
        store = state.get("verdo_hours")
        if not isinstance(store, Mapping):
            return set()
        for start_s in store:
            try:
                day_iso = datetime.fromisoformat(str(start_s)).astimezone(DK_TZ).date().isoformat()
            except ValueError:
                continue
            by_day[day_iso] = by_day.get(day_iso, 0) + 1
        return {d for d, cnt in by_day.items() if cnt >= 23}

    def _make_verdo_client(
        self,
        *,
        session: Any = None,
        user_token: str | None = None,
    ) -> VerdoClient:
        portal_url = str(
            self._opt(CONF_PORTAL_URL, self._portal_url)
            or self._portal_url
            or VERDO_DEFAULT_PORTAL_URL
        )
        contract = self._opt(CONF_VERDO_CONTRACT)
        cid = self._opt(CONF_VERDO_CID)
        return VerdoClient(
            portal_url,
            str(self._opt(CONF_VERDO_USERNAME, "") or ""),
            str(self._opt(CONF_VERDO_PASSWORD, "") or ""),
            contract=str(contract) if contract else None,
            cid=str(cid) if cid else None,
            session=session,
            user_token=user_token,
        )

    async def _async_finish_verdo_fetch(
        self,
        state: dict[str, Any],
        fetched: dict[str, Any],
        today: dt_mod.date,
        before: set[str],
    ) -> None:
        cmeta = fetched.get("contract_meta") if isinstance(fetched, Mapping) else None
        if isinstance(cmeta, Mapping) and cmeta.get("cid") and cmeta.get("contract"):
            cid_val = str(cmeta["cid"])
            contract_val = str(cmeta["contract"])
            if (
                cid_val != self.entry.data.get(CONF_VERDO_CID)
                or contract_val != self.entry.data.get(CONF_VERDO_CONTRACT)
            ):
                self.hass.config_entries.async_update_entry(
                    self.entry,
                    data={
                        **self.entry.data,
                        CONF_VERDO_CID: cid_val,
                        CONF_VERDO_CONTRACT: contract_val,
                    },
                )
        apply_verdo_data(
            state,
            fetched,
            today,
            cooling_low_limit=VERDO_COOLING_MIN_TARGET_C,
        )
        await self._async_finish_backend_sync(state, today)
        self._schedule_reload_if_capabilities_grew(state, before)

    @staticmethod
    def _verdo_sync_flags(
        state: Mapping[str, Any], today: dt_mod.date
    ) -> tuple[bool, bool]:
        """Return ``(first_sync, include_prev_year_monthly)`` for Verdo fetches."""
        daily_hist = state.get("daily_kwh_history") or {}
        verdo_meta = state.get("verdo") or {}
        prev_yr_s = str(today.year - 1)
        pos_months = {
            str(d)[:7]
            for d, v in daily_hist.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
        }
        first_sync = (not daily_hist) or (
            not verdo_meta.get("history_v2") and len(pos_months) < 6
        )
        has_prev_monthly = bool((state.get("monthly") or {}).get(prev_yr_s))
        cool = state.get("cooling") or {}
        has_prev_cool = bool(cool.get(f"monthly_{prev_yr_s}"))
        has_prev_cool_ann = bool((cool.get("annual") or {}).get(prev_yr_s))
        include_prev_year_monthly = (
            first_sync
            or (not has_prev_monthly)
            or (has_prev_cool_ann and not has_prev_cool)
        )
        return (first_sync, include_prev_year_monthly)

    async def async_sync_verdo(self) -> None:
        """One Verdo email+password sync: FoxIDs login -> contracts -> charts -> stats."""
        state = await self._async_load_cache()
        before = set(self._entity_capabilities_for(state))
        today = copenhagen_today()
        first_sync, include_prev_year_monthly = self._verdo_sync_flags(state, today)
        cached_hourly_days = self._cached_verdo_hourly_days(state)

        def _run() -> dict[str, Any]:
            client = self._make_verdo_client()
            try:
                return client.fetch(
                    today,
                    first_sync=first_sync,
                    include_prev_year_monthly=include_prev_year_monthly,
                    cached_hourly_days=cached_hourly_days,
                )
            finally:
                client.discard_credentials()

        try:
            fetched = await self.hass.async_add_executor_job(_run)
        except VerdoLoginError as err:
            raise KMDLoginError(str(err)) from err
        except VerdoError as err:
            raise RuntimeError(str(err)[:160] or "Verdo-fejl") from err
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err)[:160] or "Verdo-fejl") from err
        await self._async_finish_verdo_fetch(state, fetched, today, before)

    async def async_sync_verdo_with_session(self, session: Any, user_token: str) -> None:
        """One Verdo MitID sync using an already-authenticated session and token."""
        state = await self._async_load_cache()
        before = set(self._entity_capabilities_for(state))
        today = copenhagen_today()
        first_sync, include_prev_year_monthly = self._verdo_sync_flags(state, today)
        cached_hourly_days = self._cached_verdo_hourly_days(state)
        client = self._make_verdo_client(session=session, user_token=user_token)
        try:
            fetched = await self.hass.async_add_executor_job(
                lambda: client.fetch(
                    today,
                    first_sync=first_sync,
                    include_prev_year_monthly=include_prev_year_monthly,
                    cached_hourly_days=cached_hourly_days,
                )
            )
        except VerdoLoginError as err:
            raise KMDLoginError(str(err)) from err
        except VerdoError as err:
            raise RuntimeError(str(err)[:160] or "Verdo-fejl") from err
        except Exception as err:  # noqa: BLE001
            raise RuntimeError(str(err)[:160] or "Verdo-fejl") from err
        finally:
            client.discard_credentials()
        await self._async_finish_verdo_fetch(state, fetched, today, before)

    async def _async_run_eforsyning_sync(self, automatic: bool = False) -> None:
        await self._async_run_backend_sync(automatic)

    async def _async_run_backend_sync(
        self, automatic: bool = False, *, retry: bool = False
    ) -> None:
        """Run one E|Forsyning / Watts On / Webtools / Verdo password sync."""
        self._cancel_auto_retry()
        source = self.data_source
        try:
            self._push_sync_ui("fetching_data", f"Henter data fra {source}…")
            if self.is_wattson:
                if automatic:
                    await self.async_sync_wattson(automatic=True)
                else:
                    await self.async_sync_wattson()
            elif self.is_webtools:
                await self.async_sync_webtools()
            elif self.is_verdo:
                await self.async_sync_verdo()
            else:
                await self.async_sync_eforsyning()
            self._push_sync_ui("idle", "")
        except Exception as err:  # noqa: BLE001
            detail = str(err)[:220] or type(err).__name__
            _LOGGER.warning(
                "%s %s sync failed: %s", source, "automatic" if automatic else "manual", detail
            )
            if (
                automatic
                and not retry
                and not isinstance(err, KMDLoginError)
                and self.auto_sync_enabled
            ):
                @callback
                def _retry(_now: datetime) -> None:
                    self._auto_retry_unsub = None
                    self.hass.async_create_task(
                        self.async_start_sync(automatic=True, retry=True)
                    )

                self._auto_retry_unsub = async_call_later(
                    self.hass, self._AUTO_SYNC_RETRY_DELAY, _retry
                )
                self._push_sync_ui(
                    "error",
                    f"Fejl: {detail[:185]} — prøver igen om 15 min.",
                )
            else:
                self._push_sync_ui("error", f"Fejl: {detail}")

    async def async_start_sync(
        self, automatic: bool = False, *, retry: bool = False
    ) -> None:
        """Backend-independent "Synkroniser" (card, button, ``sync`` service)."""
        if self.uses_mitid:
            await self.async_start_mitid_sync()
            return
        if not automatic:
            self._cancel_auto_retry()
        if self._sync_task and not self._sync_task.done():
            _LOGGER.info("Sync already running")
            return
        self._sync_task = self.hass.async_create_task(
            self._async_run_backend_sync(automatic, retry=retry)
        )

    def needs_eforsyning_billing_backfill(self) -> bool:
        """Return True for upgraded E|Forsyning entries missing billing_summary."""
        if not self.is_eforsyning:
            return False
        ef_meta = (self.data or {}).get("eforsyning") if isinstance(self.data, Mapping) else None
        return bool(
            isinstance(ef_meta, Mapping)
            and (ef_meta.get("years") or ef_meta.get("readings_last_fetch"))
            and not ef_meta.get("billing_summary")
            and not ef_meta.get("billing_checked")
        )

    @callback
    def async_start_auto_sync(self) -> Callable[[], None]:
        """Scheduled automatic sync for E|Forsyning / Watts On / Webtools / Verdo password.

        Runs every ``auto_sync_interval_hours`` (default 1 h on Watts On, 24 h on
        daily portals) anchored at ``auto_sync_hour:17``, quickly (~10 s) on a
        fresh setup with no prior sync, ~15 s after upgrading an existing
        E|Forsyning cache lacking billing_summary, or ~2 minutes after start-up
        when the cached last sync is stale relative to the configured interval.
        """
        self.started_auto_sync_signature = self.auto_sync_signature
        if not self.auto_sync_enabled:
            return lambda: None

        @callback
        def _scheduled(_now: datetime) -> None:
            self.hass.async_create_task(self.async_start_sync(automatic=True))

        interval = self.auto_sync_interval_hours
        if interval >= 24:
            hour_spec: int | list[int] = self.auto_sync_hour
            stale_after = timedelta(hours=26)
        else:
            anchor = self.auto_sync_hour
            hour_spec = [h for h in range(24) if (h - anchor) % interval == 0]
            stale_after = timedelta(minutes=interval * 60 + 25)

        minute_spec = 17
        second_spec = 0
        if self.is_eforsyning:
            digest = int.from_bytes(
                hashlib.sha256(str(self.entry.entry_id).encode("utf-8")).digest()[:4],
                "big",
            )
            minute_spec = 2 + (digest % 56)  # :02..:57 within auto_sync_hour
            second_spec = (digest // 56) % 60

        unsub_daily = async_track_time_change(
            self.hass, _scheduled, hour=hour_spec, minute=minute_spec, second=second_spec
        )
        unsub_start: Callable[[], None] | None = None
        if self.last_sync is None:
            unsub_start = async_call_later(self.hass, 10, _scheduled)
        elif (dt_util.utcnow() - self.last_sync) > stale_after:
            unsub_start = async_call_later(self.hass, 120, _scheduled)
        elif self.needs_eforsyning_billing_backfill():
            unsub_start = async_call_later(self.hass, 15, _scheduled)

        def _unsub() -> None:
            unsub_daily()
            if unsub_start:
                unsub_start()
            self._cancel_auto_retry()

        return _unsub

    async def async_set_setup_state(
        self, complete: bool, meta_updates: dict[str, Any] | None = None
    ) -> None:
        """Update initial setup state and/or utility metadata without losing cached data."""
        if meta_updates:
            data = dict(self.entry.data)
            data.update(meta_updates)
            if meta_updates.get(CONF_PORTAL_URL):
                self._portal_url = str(meta_updates[CONF_PORTAL_URL]).strip()
            if meta_updates.get(CONF_UTILITY_ID):
                self._utility_id = str(meta_updates[CONF_UTILITY_ID]).strip()
                self._legacy_paths = legacy_www_cache_paths(self.hass, self._utility_id)
            self.hass.config_entries.async_update_entry(self.entry, data=data)

        self._initial_setup_complete = complete
        if not complete:
            self.sync_state = "idle"
            self.sync_message = ""
            self.mitid_otp_code = None
            self.mitid_qr_svg = None
            self.mitid_qr_frames = []
        await self.hass.async_add_executor_job(load_utilities)
        state = dict(self.data or await self._async_load_cache())
        if self.registered_entity_capabilities is not None:
            prev_caps = set(self.registered_entity_capabilities)
        elif isinstance(state.get("backend_capabilities"), (list, tuple, set)):
            prev_caps = {str(c) for c in state["backend_capabilities"]}
        else:
            prev_caps = set(self._entity_capabilities_for(state))
        state.update(self._base_meta())
        state["initial_setup_complete"] = complete
        self._enrich_derived(state)
        await self._async_save_cache(state)
        self.async_set_updated_data(state)
        self._schedule_reload_if_capabilities_grew(state, prev_caps)

    def _push_sync_ui(
        self,
        sync_state: str,
        sync_message: str,
        otp_code: str | None = None,
        qr_svg: str | None = None,
        qr_frames: list[str] | None = None,
        *,
        update_state: bool = True,
    ) -> None:
        self.sync_state = sync_state
        self.sync_message = sync_message
        self.mitid_otp_code = otp_code
        frames = [f for f in (qr_frames or []) if f]
        if not frames and qr_svg:
            frames = [qr_svg]
        self.mitid_qr_frames = frames
        self.mitid_qr_svg = frames[0] if frames else None
        if update_state:
            cur = dict(self.data or {})
            meta = self._base_meta()
            if cur.get("bonus_temp") is not None and not (
                self.entry.options.get(CONF_BONUS_TEMP) or self.entry.data.get(CONF_BONUS_TEMP)
            ):
                meta.pop("bonus_temp", None)
                meta.pop("penalty_temp", None)
            cur.update(meta)
            if self._initial_setup_complete is not None:
                cur["initial_setup_complete"] = self._initial_setup_complete
            self.async_set_updated_data(cur)
            self._fire_mitid_event()
        else:
            async_dispatcher_send(
                self.hass, SIGNAL_MITID_CHALLENGE, self.mitid_challenge_payload()
            )

    def _mitid_notification_id(self) -> str:
        return f"{DOMAIN}_mitid_{self.entry.entry_id}"

    async def _async_mitid_notification(self, message: str) -> None:
        """Show a transient persistent notification (code only in the body, not the title).

        Uses the helper directly instead of the ``persistent_notification.create``
        service: a service call fires a ``call_service`` bus event with the
        message, which the recorder would store.
        """
        try:
            persistent_notification.async_create(
                self.hass,
                message,
                title="MitID-godkendelse",
                notification_id=self._mitid_notification_id(),
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("persistent_notification create failed: %s", err)

    async def _async_dismiss_mitid_notification(self) -> None:
        try:
            persistent_notification.async_dismiss(self.hass, self._mitid_notification_id())
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("persistent_notification dismiss failed: %s", err)

    async def _async_notify(self, notify_svc: str, title: str, message: str) -> None:
        if not notify_svc:
            return
        svc = notify_svc.replace("notify.", "").strip()
        if not svc or not self.hass.services.has_service("notify", svc):
            return
        try:
            await self.hass.services.async_call(
                "notify",
                svc,
                {
                    "title": title,
                    "message": message,
                    "data": {"tag": "kmd-mitid", "priority": "high", "ttl": 0},
                },
                blocking=False,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Optional notify.%s failed: %s", svc, err)

    async def async_start_mitid_sync(
        self,
        mitid_username: str | None = None,
        notify_service: str | None = None,
    ) -> None:
        """Start 100% pure-Python MitID + OIDC sync inside Home Assistant.

        For the E|Forsyning backend (no MitID) this starts a normal sync, so
        the existing button entity and service keep working.
        """
        if not self.uses_mitid:
            await self.async_start_sync()
            return
        if mitid_username is not None or notify_service is not None:
            data = dict(self.entry.data)
            if mitid_username and mitid_username.strip():
                data[CONF_MITID_USERNAME] = mitid_username.strip()
            if notify_service is not None:
                data[CONF_NOTIFY_SERVICE] = notify_service.strip()
            self.hass.config_entries.async_update_entry(self.entry, data=data)

        username = str(
            self.entry.options.get(CONF_MITID_USERNAME)
            or self.entry.data.get(CONF_MITID_USERNAME)
            or ""
        ).strip()
        if not username:
            self._push_sync_ui("error", "Fejl: Indtast dit MitID Bruger-ID først")
            return

        if self._sync_task and not self._sync_task.done():
            _LOGGER.info("MitID sync already running")
            return

        notify_svc = str(
            self.entry.options.get(CONF_NOTIFY_SERVICE)
            or self.entry.data.get(CONF_NOTIFY_SERVICE)
            or ""
        ).strip()
        self._sync_task = self.hass.async_create_task(
            self._async_run_mitid_flow(username, notify_svc)
        )

    async def _async_run_mitid_flow(self, username: str, notify_svc: str) -> None:
        auth: KMDMitIDAuthenticator | VerdoMitIDAuthenticator
        if self.is_verdo:
            auth = await self.hass.async_add_executor_job(
                VerdoMitIDAuthenticator, self._portal_url
            )
        else:
            auth = await self.hass.async_add_executor_job(KMDMitIDAuthenticator)
        util_name = str(self.entry.data.get(CONF_UTILITY) or self.entry.title or "KMD Easy Energy")
        try:
            self._push_sync_ui("starting", "Starter MitID-login (100% i Home Assistant)…")
            await self.hass.async_add_executor_job(auth.start_session, self._portal_url, username)

            self._push_sync_ui("waiting_app", "Åbn MitID-appen på din telefon og lås den op…")
            await self._async_notify(
                notify_svc,
                f"🔥 {util_name}",
                "Åbn MitID-appen på din telefon og lås den op for at godkende.",
            )

            otp_notified = False
            last_otp: str | None = None
            last_qr_frames: list[str] | None = None
            deadline = asyncio.get_running_loop().time() + 120
            while asyncio.get_running_loop().time() < deadline:
                t0 = asyncio.get_running_loop().time()
                res = await self.hass.async_add_executor_job(auth.poll_once)
                elapsed = asyncio.get_running_loop().time() - t0
                st = res.get("status")
                if st == "otp_ready" and res.get("otp_code"):
                    code = str(res["otp_code"])
                    if code != last_otp:
                        last_otp = code
                        last_qr_frames = None
                        self._push_sync_ui(
                            "otp_ready",
                            "Indtast 4-cifret kode i MitID-appen (se notifikation eller dashboard-kortet).",
                            otp_code=code,
                        )
                        await self._async_mitid_notification(
                            f"Indtast engangskoden {code} i MitID-appen og godkend."
                        )
                    if not otp_notified:
                        await self._async_notify(
                            notify_svc,
                            "🔑 MitID-kode klar",
                            f"Indtast de 4 cifre ({code}) i MitID-appen og godkend.",
                        )
                        otp_notified = True
                elif st == "qr_ready" and (res.get("qr_frames") or res.get("qr_svg")):
                    frames = [str(f) for f in (res.get("qr_frames") or [res["qr_svg"]]) if f]
                    if frames != last_qr_frames:
                        first_qr = last_qr_frames is None
                        last_qr_frames = frames
                        last_otp = None
                        self._push_sync_ui(
                            "qr_ready",
                            "Scan QR-koden på Fjernvarme-kortet med MitID-appen på din telefon.",
                            qr_frames=frames,
                            update_state=first_qr,
                        )
                        if first_qr:
                            await self._async_mitid_notification(
                                "MitID venter på QR-scanning. QR-koden vises kun på dashboard-kortet "
                                "\"Dansk Fjernvarme: Dashboard\" (ikke på enheds-/integrationssiden) — "
                                "åbn kortet nu for at scanne den, eller tilføj det via Redigér dashboard → "
                                "Tilføj kort → Dansk Fjernvarme: Dashboard. Opsætter du på samme telefon som "
                                "MitID-appen (eller uden kortet åbent), kan du i stedet slå 4-cifrede "
                                "engangskoder til i MitID-appen."
                            )
                elif st == "verified":
                    # QR scanned / code entered: no code needed any more, just wait
                    # for the user to approve in the MitID app.
                    if self.sync_state != "verified":
                        last_otp = None
                        last_qr_frames = None
                        self._push_sync_ui("verified", "Kode/QR godkendt — bekræft i MitID-appen…")
                        await self._async_mitid_notification(
                            "Kode/QR er godkendt — bekræft login i MitID-appen."
                        )
                elif st == "completed":
                    break
                elif st == "error":
                    raise RuntimeError(str(res.get("message") or "MitID afvist eller annulleret"))
                await asyncio.sleep(0.15 if elapsed < 0.2 else 0)
            else:
                raise RuntimeError("MitID timeout (120s) — prøv igen")

            self._push_sync_ui("fetching_data", "Godkendt — henter fjernvarmedata siden sidste synkronisering…")
            await self._async_dismiss_mitid_notification()
            if self.is_verdo:
                assert isinstance(auth, VerdoMitIDAuthenticator)
                verdo_session, verdo_token = await self.hass.async_add_executor_job(
                    auth.finalize_and_get_session
                )
                try:
                    await self.async_sync_verdo_with_session(verdo_session, verdo_token)
                finally:
                    verdo_token = ""
                    verdo_session = None
                    auth = None
            else:
                access_token = await self.hass.async_add_executor_job(
                    auth.finalize_and_exchange_token
                )
                try:
                    await self.async_sync_with_token(access_token)
                finally:
                    # Session-based: the token is used for this one sync only.
                    access_token = ""
                    auth = None
            self._push_sync_ui("idle", "")
            await self._async_notify(notify_svc, f"✅ {util_name} opdateret", "Fjernvarmedata er hentet.")
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Native MitID sync failed: %s", err)
            self._push_sync_ui("error", f"Fejl: {str(err)[:220]}")
            await self._async_dismiss_mitid_notification()
            await self._async_notify(notify_svc, f"⚠️ {util_name} sync fejlede", str(err)[:220])
