"""Map normalized KMD EnergyKey / Webtools 3 data into coordinator state."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .capabilities import (
    CAP_COOLING,
    CAP_FORECAST,
    CAP_HOURLY,
    CAP_TEMPERATURES,
    CAP_VOLUME,
    _has_cooling,
    _has_return_temp,
)
from .eforsyning_mapping import M_KEYS, apply_daily_readings

CPH_TZ = ZoneInfo("Europe/Copenhagen")
KEEP_DAYS = 800
HOURLY_KEEP_DAYS = 45
PROFILE_DAYS = 30


def _weighted_or_mean(days: list[str], temps: dict[str, float], weights: dict[str, float]) -> float | None:
    num = 0.0
    den = 0.0
    plain: list[float] = []
    for d in days:
        val = temps.get(d)
        if val is None or val <= 0:
            continue
        plain.append(val)
        w = weights.get(d)
        if w and w > 0:
            num += val * w
            den += w
    if den > 0:
        return round(num / den, 1)
    if plain:
        return round(sum(plain) / len(plain), 1)
    return None


def _hourly_profile(store: dict[str, float], today: date) -> dict[str, Any]:
    """Average 24-hour kWh profile over recent complete days (>= 23 hours)."""
    by_day: dict[str, dict[int, float]] = {}
    first = (today - timedelta(days=PROFILE_DAYS)).isoformat()
    today_s = today.isoformat()
    month_prefix = today.strftime("%Y-%m-")

    for start_iso, kwh in store.items():
        if not isinstance(kwh, (int, float)) or isinstance(kwh, bool):
            continue
        try:
            loc = datetime.fromisoformat(start_iso).astimezone(CPH_TZ)
        except ValueError:
            continue
        day = loc.date().isoformat()
        if not (first <= day < today_s):
            continue
        day_map = by_day.setdefault(day, {})
        day_map[loc.hour] = day_map.get(loc.hour, 0.0) + float(kwh)

    complete = {d: hrs for d, hrs in by_day.items() if len(hrs) >= 23}
    month_days = {d: hrs for d, hrs in complete.items() if d.startswith(month_prefix)}
    use = month_days if len(month_days) >= 3 else complete
    if not use:
        return {}

    buckets: list[list[float]] = [[] for _ in range(24)]
    for hrs in use.values():
        for hr, val in hrs.items():
            if 0 <= hr < 24:
                buckets[hr].append(val)
    if not all(buckets):
        return {}

    label = (
        f"{M_KEYS[today.month - 1].lower()}-{today.year} MTD ({len(use)} dage)"
        if use is month_days
        else f"seneste {len(use)} dage"
    )
    return {
        "period": label,
        "days_averaged": len(use),
        # Clamp individual bucket averages at 0.0 so a minor meter correction hour
        # never produces a negative SVG bar on the card.
        "kwh": [round(max(0.0, sum(b) / len(b)), 2) for b in buckets],
    }


def apply_webtools_data(
    state: dict[str, Any],
    fetched: dict[str, Any],
    today: date,
) -> dict[str, Any]:
    """Merge one Webtools 3 fetch into ``state`` (in place) and return it."""
    rows = [r for r in (fetched.get("daily_rows") or []) if isinstance(r, dict) and r.get("date")]
    apply_daily_readings(state, rows, today)

    ov = fetched.get("overview") if isinstance(fetched.get("overview"), dict) else {}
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
        if str(today.year) not in rt_ann:
            rt_ann[str(today.year)] = round(float(ov_temp), 1)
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
        cool_annual[str(today.year)] = round(float(ov_temp), 1)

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

    # Hourly profile cache (keep state['hourly_kwh'] = [] so Energy dashboard uses full daily_stat_kwh)
    hr_cutoff = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ) - timedelta(
        days=HOURLY_KEEP_DAYS
    )
    hr_ceil = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ)
    store: dict[str, float] = {}
    for k, v in (state.get("webtools_hours") or {}).items():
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
