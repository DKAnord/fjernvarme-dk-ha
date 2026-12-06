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

    # Snapshot cached monthly/annual/cooling before apply_daily_readings rebuilds them
    # from daily history alone (incremental syncs skip prior-year monthly charts).
    prev_monthly: dict[str, dict[str, Any]] = {
        str(yr): dict(mmap)
        for yr, mmap in (state.get("monthly") or {}).items()
        if isinstance(mmap, dict)
    }
    prev_annual: dict[str, Any] = dict(state.get("annual") or {})
    prev_cooling_raw = state.get("cooling")
    prev_cooling: dict[str, Any] = (
        {
            k: (dict(v) if isinstance(v, dict) else v)
            for k, v in prev_cooling_raw.items()
        }
        if isinstance(prev_cooling_raw, dict)
        else {}
    )

    def _is_pos(v: Any) -> bool:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) > 0

    pos_energy_months: set[tuple[int, int]] = set()
    for yr, mmap in (fetched.get("monthly_energy") or {}).items():
        if not isinstance(mmap, dict):
            continue
        for mo_num, val in mmap.items():
            try:
                if _is_pos(val):
                    pos_energy_months.add((int(yr), int(mo_num)))
            except (TypeError, ValueError):
                continue
    m_key_to_num = {mk: idx + 1 for idx, mk in enumerate(M_KEYS)}
    for yr_s, mmap in prev_monthly.items():
        try:
            yr_i = int(yr_s)
        except (TypeError, ValueError):
            continue
        if yr_i < today.year - 1:
            continue
        for mk, val in mmap.items():
            mo_i = m_key_to_num.get(mk)
            if mo_i and _is_pos(val):
                pos_energy_months.add((yr_i, mo_i))

    # Purge stale all-zero daily months from pre-upgrade caches so portal monthly totals show.
    if pos_energy_months:
        row_pos_m3_months: set[tuple[int, int]] = set()
        for r in rows:
            if _is_pos(r.get("m3")):
                try:
                    d_s = str(r["date"])
                    row_pos_m3_months.add((int(d_s[:4]), int(d_s[5:7])))
                except (ValueError, IndexError):
                    continue
        for hist_key, skip_months in (
            ("daily_kwh_history", set()),
            ("daily_m3_history", row_pos_m3_months),
        ):
            hist = state.get(hist_key)
            if not isinstance(hist, dict) or not hist:
                continue
            by_ym: dict[tuple[int, int], list[str]] = {}
            for d_s in list(hist):
                try:
                    ym = (int(str(d_s)[:4]), int(str(d_s)[5:7]))
                except (ValueError, IndexError):
                    continue
                by_ym.setdefault(ym, []).append(str(d_s))
            for ym, mdays in by_ym.items():
                if (
                    ym in pos_energy_months
                    and ym not in skip_months
                    and all(not _is_pos(hist.get(d)) for d in mdays)
                ):
                    for d in mdays:
                        hist.pop(d, None)

    apply_daily_readings(state, rows, today)

    # Overlay portal-supplied monthly/annual energy where daily history does not
    # provide positive totals (e.g. earlier months without daily granularity or prior year),
    # then preserve cached prior-year months omitted from incremental fetches.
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
            if not _is_pos(bucket.get(mk)) and _is_pos(val):
                bucket[mk] = _round_energy(float(val))
    for yr_s, prev_mmap in prev_monthly.items():
        try:
            if int(yr_s) < today.year - 1:
                continue
        except (TypeError, ValueError):
            continue
        bucket = monthly.setdefault(yr_s, {})
        for mk, prev_val in prev_mmap.items():
            if not _is_pos(bucket.get(mk)) and _is_pos(prev_val):
                bucket[mk] = _round_energy(float(prev_val))

    annual = state.setdefault("annual", {})
    for yr_s, val in (fetched.get("annual_energy") or {}).items():
        ys = str(yr_s)
        if not _is_pos(annual.get(ys)) and _is_pos(val):
            annual[ys] = round(float(val))
    for yr_s, prev_val in prev_annual.items():
        ys = str(yr_s)
        if not _is_pos(annual.get(ys)) and _is_pos(prev_val):
            annual[ys] = round(float(prev_val))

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
    prev_cool_annual = prev_cooling.get("annual") if isinstance(prev_cooling.get("annual"), dict) else {}

    for yr in (today.year - 1, today.year):
        ys = str(yr)
        ydays = [d for d in cool_hist if d.startswith(f"{ys}-")]
        yavg = _weighted_or_mean(ydays, cool_hist, weights)
        if yavg is not None:
            cool_annual[ys] = yavg
        elif _is_pos(srv_annual_cool.get(ys)):
            cool_annual[ys] = round(float(srv_annual_cool[ys]), 1)
        elif _is_pos(prev_cool_annual.get(ys)):
            cool_annual[ys] = round(float(prev_cool_annual[ys]), 1)

        months: dict[str, float] = {}
        srv_m = srv_monthly_cool.get(yr) or srv_monthly_cool.get(ys) or {}
        prev_m_cool = prev_cooling.get(f"monthly_{ys}") if isinstance(prev_cooling.get(f"monthly_{ys}"), dict) else {}
        for mo in range(1, 13):
            mk = M_KEYS[mo - 1]
            mdays = [d for d in ydays if int(d[5:7]) == mo]
            mavg = _weighted_or_mean(mdays, cool_hist, weights)
            if mavg is None and _is_pos(srv_m.get(mo)):
                mavg = round(float(srv_m[mo]), 1)
            if mavg is None and _is_pos(prev_m_cool.get(mk)):
                mavg = round(float(prev_m_cool[mk]), 1)
            if mavg is not None:
                months[mk] = mavg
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
        "history_v2": True,
    }
    return state
