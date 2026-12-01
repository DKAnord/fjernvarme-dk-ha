"""Map normalized Verdo Selvbetjening data into coordinator state."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .capabilities import (
    CAP_COOLING,
    CAP_HOURLY,
    CAP_VOLUME,
    _has_cooling,
)
from .eforsyning_mapping import M_KEYS, apply_daily_readings
from .webtools_mapping import CPH_TZ, HOURLY_KEEP_DAYS, KEEP_DAYS, _hourly_profile, _weighted_or_mean


def _round_energy(val: float) -> int | float:
    return int(val) if float(val).is_integer() else round(float(val), 2)


def apply_verdo_data(
    state: dict[str, Any],
    fetched: dict[str, Any],
    today: date,
    *,
    cooling_low_limit: float | None = 25.0,
) -> dict[str, Any]:
    """Merge one Verdo Selvbetjening fetch into ``state`` (in place) and return it."""
    rows = [r for r in (fetched.get("daily_rows") or []) if isinstance(r, dict) and r.get("date")]
    apply_daily_readings(state, rows, today)

    # Overlay portal-supplied monthly/annual energy only where daily history does not
    # already cover that month/year (e.g. earlier in current/previous year beyond 12 months).
    monthly = state.setdefault("monthly", {})
    for yr, mmap in (fetched.get("monthly_energy") or {}).items():
        if not isinstance(mmap, dict):
            continue
        yr_s = str(yr)
        if int(yr_s) < today.year - 1:
            continue
        bucket = monthly.setdefault(yr_s, {})
        for mo_num, val in mmap.items():
            try:
                mk = M_KEYS[int(mo_num) - 1]
            except (IndexError, TypeError, ValueError):
                continue
            if mk not in bucket and isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                bucket[mk] = _round_energy(float(val))

    annual = state.setdefault("annual", {})
    for yr_s, val in (fetched.get("annual_energy") or {}).items():
        if (
            str(yr_s) not in annual
            and isinstance(val, (int, float))
            and not isinstance(val, bool)
            and float(val) > 0
        ):
            annual[str(yr_s)] = round(float(val))

    # Cooling (ΔT °C) kept strictly separate from return_temp.
    cutoff_day = (today - timedelta(days=KEEP_DAYS)).isoformat()
    today_s = today.isoformat()
    cool_hist: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_cooling") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < float(v) < 150
    }
    for d_iso, deg in (fetched.get("daily_cooling") or {}).items():
        if isinstance(deg, (int, float)) and not isinstance(deg, bool) and 0 < float(deg) < 150:
            cool_hist[str(d_iso)] = round(float(deg), 2)
    cool_hist = {k: v for k, v in sorted(cool_hist.items()) if cutoff_day <= k < today_s}
    state["daily_cooling"] = cool_hist

    weights = state.get("daily_m3_history") or state.get("daily_kwh_history") or {}
    cooling_state: dict[str, Any] = {}
    cool_annual: dict[str, float] = {}
    srv_monthly_cool = fetched.get("monthly_cooling") or {}
    srv_annual_cool = fetched.get("annual_cooling") or {}

    for yr in (today.year - 1, today.year):
        ys = str(yr)
        ydays = [d for d in cool_hist if d.startswith(f"{ys}-")]
        yavg = _weighted_or_mean(ydays, cool_hist, weights)
        if yavg is not None:
            cool_annual[ys] = yavg
        elif isinstance(srv_annual_cool.get(ys), (int, float)) and float(srv_annual_cool[ys]) > 0:
            cool_annual[ys] = round(float(srv_annual_cool[ys]), 1)

        months: dict[str, float] = {}
        srv_m = srv_monthly_cool.get(yr) or srv_monthly_cool.get(ys) or {}
        for mo in range(1, 13):
            mdays = [d for d in ydays if int(d[5:7]) == mo]
            mavg = _weighted_or_mean(mdays, cool_hist, weights)
            if mavg is None and isinstance(srv_m.get(mo), (int, float)) and float(srv_m[mo]) > 0:
                mavg = round(float(srv_m[mo]), 1)
            if mavg is not None:
                months[M_KEYS[mo - 1]] = mavg
        if months:
            cooling_state[f"monthly_{ys}"] = months

    if cool_annual:
        cooling_state["annual"] = cool_annual

    if cool_hist:
        last_cool_day = max(cool_hist)
        cooling_state["latest"] = round(cool_hist[last_cool_day], 1)
        cooling_state["latest_date"] = last_cool_day

    if cooling_state:
        if cooling_low_limit is not None:
            cooling_state["low_limit"] = cooling_low_limit
        cooling_state["penalty_type"] = "cooling"
    state["cooling"] = cooling_state

    # Hourly profile cache (keep state['hourly_kwh'] = [] so Energy dashboard uses daily_stat_kwh).
    hr_cutoff = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ) - timedelta(
        days=HOURLY_KEEP_DAYS
    )
    hr_ceil = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ)
    store: dict[str, float] = {}
    for k, v in (state.get("verdo_hours") or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            store[str(k)] = float(v)
    for it in fetched.get("hourly_intervals") or []:
        if not isinstance(it, dict):
            continue
        start_s = it.get("start")
        val = it.get("kwh")
        if start_s and isinstance(val, (int, float)) and not isinstance(val, bool):
            store[str(start_s)] = round(float(val), 4)

    pruned_store: dict[str, float] = {}
    for k, v in sorted(store.items()):
        try:
            dt = datetime.fromisoformat(k).astimezone(CPH_TZ)
        except ValueError:
            continue
        if hr_cutoff <= dt < hr_ceil:
            pruned_store[k] = v

    state["verdo_hours"] = pruned_store
    state["hourly_kwh"] = []
    state["hourly_m3"] = []
    state["hourly_temp"] = []
    state["hourly_kwh_points"] = len(pruned_store)
    state["hourly"] = _hourly_profile(pruned_store, today) if pruned_store else {}
    state["has_direct_temp"] = False
    state["data_granularity"] = "hourly" if (state.get("hourly") or {}).get("kwh") else "daily"

    units: list[dict[str, str]] = []
    if state.get("daily_kwh_history") or pruned_store:
        units.append({"Name": "kWh"})
    if state.get("daily_m3_history"):
        units.append({"Name": "m3"})
    if _has_cooling(state):
        units.append({"Name": "°C"})
    state["available_units"] = units

    detected: set[str] = set()
    if (state.get("hourly") or {}).get("kwh"):
        detected.add(CAP_HOURLY)
    if state.get("daily_m3_history"):
        detected.add(CAP_VOLUME)
    if _has_cooling(state):
        detected.add(CAP_COOLING)

    state["verdo"] = {
        "energy_unit": fetched.get("energy_unit"),
        "energy_source": fetched.get("energy_source"),
        "cooling_unit": fetched.get("cooling_unit"),
        "daily_rows_last_fetch": len(rows),
        "hourly_points_stored": len(pruned_store),
        "requests_last_sync": int(fetched.get("requests") or 0),
        "detected": sorted(detected),
    }
    return state
