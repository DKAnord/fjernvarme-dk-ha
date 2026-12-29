"""Structured private cache storage, schema migration, and consumption reset helpers."""

from __future__ import annotations

import datetime as dt_mod
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .api.kmd_client import KMDClient
from .const import BACKEND_KMD, CACHE_SCHEMA_VERSION
from .insights import hour_start_local, parse_iso_dt
from .util import (
    cache_has_sensor_data,
    delete_legacy_www_cache,
    read_legacy_www_cache,
    sanitize_cache,
)
from .weather import M_KEYS, refresh_insights

_LOGGER = logging.getLogger(__name__)

# Private cache keys that belong to one meter / kundeforhold. Weather is kept
# (it is outdoor temperature, not consumption).
_CONSUMPTION_CACHE_KEYS = (
    "monthly",
    "monthly_m3",
    "annual",
    "daily",
    "daily_days",
    "daily_m3",
    "daily_kwh_history",
    "daily_history_fetched_on",
    "daily_stat_kwh",
    "daily_stat_m3",
    "data_granularity",
    "degree_day",
    "abnormal_consumption",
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
    "benchmark",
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
    "eforsyning",
    "wattson",
    "wattson_hours",
    "wattson_utilisations",
    "webtools",
    "webtools_hours",
    "verdo",
    "verdo_hours",
    "forsyningonline",
    "forsyningonline_hours",
)

_EXTRA_SENSITIVE_KEYS = frozenset(
    {
        "eforsyning_password",
        "forsyningonline_password",
        "mitid_qr_frames",
    }
)

_SAFE_METER_SUMMARY_KEYS = ("Type", "MeterTypeId", "MeterTypeName", "ConsumptionTypeId")


def sanitize_meters_for_cache(meters: Any) -> list[dict[str, Any]]:
    """Strip PII (InstallationId, MeasurementPointId, MeterNumber, Address) from meters."""
    if not isinstance(meters, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for item in meters:
        if isinstance(item, Mapping):
            clean_m = {k: item[k] for k in _SAFE_METER_SUMMARY_KEYS if k in item}
            out.append(clean_m)
    return out


def sanitize_state_for_storage(state: Mapping[str, Any]) -> dict[str, Any]:
    """Return a sanitized copy of state ready for private HA Store persistence."""
    clean = sanitize_cache(dict(state))
    for key in _EXTRA_SENSITIVE_KEYS:
        clean.pop(key, None)
    if "meters" in clean:
        clean["meters"] = sanitize_meters_for_cache(clean["meters"])
    clean["cache_schema_version"] = CACHE_SCHEMA_VERSION
    return clean


def migrate_cache_schema(state: dict[str, Any]) -> bool:
    """Migrate a v1 (unversioned) cache payload to ``CACHE_SCHEMA_VERSION`` in place.

    Returns True when any migration change was applied and the store should be re-saved.
    """
    changed = False
    raw_ver = state.get("cache_schema_version")
    try:
        ver = int(raw_ver) if raw_ver is not None else 1
    except (TypeError, ValueError):
        ver = 1

    for key in _EXTRA_SENSITIVE_KEYS:
        if key in state:
            state.pop(key, None)
            changed = True

    if isinstance(state.get("meters"), list):
        sanitized = sanitize_meters_for_cache(state["meters"])
        if sanitized != state["meters"]:
            state["meters"] = sanitized
            changed = True

    if ver < CACHE_SCHEMA_VERSION:
        state["cache_schema_version"] = CACHE_SCHEMA_VERSION
        changed = True
    return changed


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
    """True when daily/hourly history does not add up to the current monthly series."""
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
                if str(k).startswith(prefix)
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
            ]
            if len(days) < 20:
                continue
            got = sum(days)
            if abs(got - float(expected)) / float(expected) > tolerance:
                return True
    return False


class CacheStore:
    """Structured helper around HA's private Store + legacy www/ cache cleanup."""

    def __init__(self, hass: Any, store: Any, legacy_paths: list[Path]) -> None:
        self._hass = hass
        self._store = store
        self._legacy_paths = legacy_paths

    async def async_load_and_migrate_legacy(
        self, *, persist_changes: bool = True
    ) -> tuple[dict[str, Any], bool]:
        """Load private store, migrate any legacy www/ file, and run schema migration."""
        state = await self._store.async_load()
        migrated_legacy = False
        if not state:
            legacy = await self._hass.async_add_executor_job(
                read_legacy_www_cache, self._legacy_paths
            )
            if legacy:
                state = sanitize_cache(sanitize_state_for_storage(legacy))
                migrate_cache_schema(state)
                await self._store.async_save(state)
                migrated_legacy = True
            else:
                state = {}
            await self._hass.async_add_executor_job(
                delete_legacy_www_cache, self._legacy_paths
            )
        raw_state = state or {}
        clean = sanitize_cache(raw_state)
        cache_changed = clean != raw_state
        schema_changed = migrate_cache_schema(clean)
        dirty = bool(raw_state) and (cache_changed or schema_changed)
        if persist_changes and dirty:
            await self._store.async_save(clean)
        return clean, (migrated_legacy or dirty if persist_changes else dirty)

    async def async_load(self) -> dict[str, Any]:
        state = await self._store.async_load()
        clean = sanitize_cache(state or {})
        migrate_cache_schema(clean)
        return clean

    async def async_save(self, state: Mapping[str, Any]) -> None:
        await self._store.async_save(sanitize_state_for_storage(state))

    async def async_remove(self) -> None:
        await self._store.async_remove()
        await self._hass.async_add_executor_job(
            delete_legacy_www_cache, self._legacy_paths
        )
