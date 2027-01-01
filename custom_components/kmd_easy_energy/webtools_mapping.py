"""Map normalized KMD EnergyKey / Webtools 3 data into coordinator state."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .capabilities import (
    CAP_COOLING,
    CAP_FORECAST,
    CAP_HOURLY,
    CAP_TEMPERATURES,
    CAP_VOLUME,
    _has_cooling,
    _has_return_temp,
)
from .mapping_common import (
    CPH_TZ,
    HOURLY_KEEP_DAYS,
    KEEP_DAYS,
    M_KEYS,
    PROFILE_DAYS,
    apply_daily_readings,
    build_hourly_profile,
    prune_hourly_store,
    weighted_temp as _weighted_or_mean,
)


def _hourly_profile(store: dict[str, float], today: date) -> dict[str, Any]:
    """Average 24-hour kWh profile over recent complete days (>= 23 hours), DST-safe."""
    return build_hourly_profile(
        store,
        today,
        profile_days=PROFILE_DAYS,
        clamp_zero=True,
        include_ret_temp=False,
    )


def _overview_year(ov: dict[str, Any], today: date) -> str:
    """Return the overview period end year when within [today.year - 1, today.year]."""
    period = str(ov.get("period") or "").strip()
    if " - " in period:
        end_part = period.split(" - ")[-1].strip()
        parts = end_part.split(".")
        if len(parts) == 3 and len(parts[2]) == 4 and parts[2].isdigit():
            yr = int(parts[2])
            if today.year - 1 <= yr <= today.year:
                return str(yr)
    return str(today.year)


def apply_webtools_data(
    state: dict[str, Any],
    fetched: dict[str, Any],
    today: date,
) -> dict[str, Any]:
    """Merge one Webtools 3 fetch into ``state`` (in place) and return it."""
    rows = [r for r in (fetched.get("daily_rows") or []) if isinstance(r, dict) and r.get("date")]
    apply_daily_readings(state, rows, today)

    ov = fetched.get("overview") if isinstance(fetched.get("overview"), dict) else {}
    ov_yr = _overview_year(ov, today)
    penalty_type = str(fetched.get("penalty_type") or ov.get("penalty_type") or "").strip()
    is_cooling_penalty = penalty_type.lower() == "cooling"
    is_return_penalty = penalty_type.lower() == "returntemperature"

    # Optional return-temperature annual fallback when portal measures return temp
    # (never populated from Cooling ΔT data).
    ov_temp = ov.get("temperature_value")
    if (
        is_return_penalty
        and isinstance(ov_temp, (int, float))
        and not isinstance(ov_temp, bool)
        and 0 < float(ov_temp) < 150
    ):
        rt = state.setdefault("return_temp", {})
        rt_ann = rt.setdefault("annual", {})
        if ov_yr not in rt_ann:
            rt_ann[ov_yr] = round(float(ov_temp), 1)
        if not state.get("latest_reading"):
            state["latest_reading"] = {
                "date": today.isoformat(),
                "temp_return": round(float(ov_temp), 1),
            }

    # Cooling (ΔT) kept strictly separate from return_temp.
    cutoff_day = (today - timedelta(days=KEEP_DAYS)).isoformat()
    today_s = today.isoformat()
    cool_hist: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_cooling") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) > 0
    }
    for d_iso, deg in (fetched.get("daily_cooling") or {}).items():
        if isinstance(deg, (int, float)) and not isinstance(deg, bool) and 0 < float(deg) < 150:
            cool_hist[str(d_iso)] = round(float(deg), 2)
    cool_hist = {
        k: v for k, v in sorted(cool_hist.items()) if cutoff_day <= k < today_s
    }
    state["daily_cooling"] = cool_hist

    weights = state.get("daily_m3_history") or state.get("daily_kwh_history") or {}
    cooling_state: dict[str, Any] = {}
    cool_annual: dict[str, float] = {}
    for yr in (today.year - 1, today.year):
        ys = str(yr)
        ydays = [d for d in cool_hist if d.startswith(f"{ys}-")]
        yavg = _weighted_or_mean(ydays, cool_hist, weights)
        if yavg is not None:
            cool_annual[ys] = yavg
        months: dict[str, float] = {}
        for mo in range(1, 13):
            mdays = [d for d in ydays if int(d[5:7]) == mo]
            mavg = _weighted_or_mean(mdays, cool_hist, weights)
            if mavg is not None:
                months[M_KEYS[mo - 1]] = mavg
        if months:
            cooling_state[f"monthly_{ys}"] = months

    if (
        is_cooling_penalty
        and isinstance(ov_temp, (int, float))
        and not isinstance(ov_temp, bool)
        and 0 < float(ov_temp) < 150
    ):
        cool_annual[ov_yr] = round(float(ov_temp), 1)

    if cool_annual:
        cooling_state["annual"] = cool_annual

    if cool_hist:
        last_cool_day = max(cool_hist)
        cooling_state["latest"] = round(cool_hist[last_cool_day], 1)
        cooling_state["latest_date"] = last_cool_day
    elif (
        is_cooling_penalty
        and isinstance(ov_temp, (int, float))
        and not isinstance(ov_temp, bool)
        and 0 < float(ov_temp) < 150
    ):
        cooling_state["latest"] = round(float(ov_temp), 1)
        cooling_state["latest_date"] = today_s

    if is_cooling_penalty or cool_hist:
        if ov.get("temperature_low_limit") is not None:
            cooling_state["low_limit"] = ov["temperature_low_limit"]
        if ov.get("temperature_high_limit") is not None:
            cooling_state["high_limit"] = ov["temperature_high_limit"]
        if penalty_type:
            cooling_state["penalty_type"] = penalty_type
        if ov.get("period"):
            cooling_state["period"] = ov["period"]
    state["cooling"] = cooling_state

    # Forecast / YTD budget from overviewDistrictHeating
    act_kwh = ov.get("consumption_actual_kwh")
    exp_kwh = ov.get("consumption_expected_kwh")
    if (
        isinstance(act_kwh, (int, float))
        and not isinstance(act_kwh, bool)
        and float(act_kwh) > 0
        and isinstance(exp_kwh, (int, float))
        and not isinstance(exp_kwh, bool)
        and float(exp_kwh) > 0
    ):
        state["forecast"] = {
            "period": str(ov.get("period") or ""),
            "expected_kwh": round(float(act_kwh)),
            "budget_kwh": round(float(exp_kwh)),
        }
    else:
        state.pop("forecast", None)

    # Hourly profile cache (statistics.build_hybrid_energy_buckets stitches daily_stat_kwh + webtools_hours).
    pruned_store = prune_hourly_store(
        state.get("webtools_hours"),
        fetched.get("hourly_intervals"),
        today,
        keep_days=HOURLY_KEEP_DAYS,
    )
    state["webtools_hours"] = pruned_store
    state["hourly_kwh"] = []
    state["hourly_m3"] = []
    state["hourly_temp"] = []
    state["hourly_kwh_points"] = len(pruned_store)
    state["hourly"] = _hourly_profile(pruned_store, today) if pruned_store else {}
    state["has_direct_temp"] = False
    state["data_granularity"] = "hourly" if (state.get("hourly") or {}).get("kwh") else "daily"

    # Available units & detected optional capabilities (no PII)
    units: list[dict[str, str]] = []
    if state.get("daily_kwh_history") or pruned_store:
        units.append({"Name": "kWh"})
    if state.get("daily_m3_history"):
        units.append({"Name": "m3"})
    if _has_return_temp(state) or _has_cooling(state):
        units.append({"Name": "°C"})
    state["available_units"] = units

    detected: set[str] = set()
    if (state.get("hourly") or {}).get("kwh"):
        detected.add(CAP_HOURLY)
    if state.get("daily_m3_history"):
        detected.add(CAP_VOLUME)
    if _has_return_temp(state):
        detected.add(CAP_TEMPERATURES)
    if _has_cooling(state):
        detected.add(CAP_COOLING)
    if (state.get("forecast") or {}).get("expected_kwh", 0) > 0:
        detected.add(CAP_FORECAST)

    state["webtools"] = {
        "energy_unit": fetched.get("energy_unit"),
        "penalty_type": penalty_type or None,
        "views_found": list(fetched.get("views_found") or []),
        "daily_rows_last_fetch": len(rows),
        "hourly_points_stored": len(pruned_store),
        "requests_last_sync": int(fetched.get("requests") or 0),
        "detected": sorted(detected),
    }
    return state
