"""Map normalized Forsyning Online (365Portal) data into coordinator state."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .capabilities import (
    CAP_COOLING,
    CAP_HOURLY,
    CAP_TEMPERATURES,
    CAP_VOLUME,
    _has_cooling,
    _has_return_temp,
)
from .mapping_common import (
    HOURLY_KEEP_DAYS,
    KEEP_DAYS,
    M_KEYS,
    apply_daily_readings,
    build_hourly_profile,
    num_fmt as _round_energy,
    prune_hourly_store,
    weighted_temp as _weighted_or_mean,
)


def _is_pos(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) > 0


def apply_forsyningonline_data(
    state: dict[str, Any],
    fetched: dict[str, Any],
    today: date,
) -> dict[str, Any]:
    """Merge one Forsyning Online fetch into ``state`` (in place) and return it.

    If ``probe_only`` is True (login succeeded, 0 heat rows extracted), existing
    cached consumption data is preserved intact while ``probe_log`` is updated
    so the user can inspect and copy the test report.
    """
    probe_only = bool(fetched.get("probe_only"))
    rows = [r for r in (fetched.get("daily_rows") or []) if isinstance(r, dict) and r.get("date")]
    monthly_in = fetched.get("monthly_energy") if isinstance(fetched.get("monthly_energy"), dict) else {}
    annual_in = fetched.get("annual_energy") if isinstance(fetched.get("annual_energy"), dict) else {}
    hourly_in = fetched.get("hourly_intervals") if isinstance(fetched.get("hourly_intervals"), list) else []

    if not probe_only:
        prev_monthly: dict[str, dict[str, Any]] = {
            str(yr): dict(mmap)
            for yr, mmap in (state.get("monthly") or {}).items()
            if isinstance(mmap, dict)
        }
        prev_annual: dict[str, Any] = dict(state.get("annual") or {})
        prev_cooling_raw = state.get("cooling")
        prev_cooling: dict[str, Any] = (
            {k: (dict(v) if isinstance(v, dict) else v) for k, v in prev_cooling_raw.items()}
            if isinstance(prev_cooling_raw, dict)
            else {}
        )

        if rows:
            apply_daily_readings(state, rows, today)
        else:
            state.setdefault("monthly", {})
            state.setdefault("annual", {})

        # Overlay portal-supplied monthly/annual energy where daily history does not
        # already supply positive totals, then preserve cached prior-year entries.
        monthly = state.setdefault("monthly", {})
        for yr, mmap in monthly_in.items():
            if not isinstance(mmap, dict):
                continue
            yr_s = str(yr)
            try:
                if int(yr_s) < today.year - 1:
                    continue
            except (TypeError, ValueError):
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
        for yr_s, val in annual_in.items():
            ys = str(yr_s)
            if not _is_pos(annual.get(ys)) and _is_pos(val):
                annual[ys] = round(float(val))
        for yr_s, prev_val in prev_annual.items():
            ys = str(yr_s)
            if not _is_pos(annual.get(ys)) and _is_pos(prev_val):
                annual[ys] = round(float(prev_val))

        # Backfill annual totals from monthly totals if portal supplied only monthly rows.
        for yr_s, mmap in monthly.items():
            if not _is_pos(annual.get(yr_s)) and isinstance(mmap, dict):
                vals = [float(v) for v in mmap.values() if _is_pos(v)]
                if vals:
                    annual[yr_s] = round(sum(vals))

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
        prev_cool_annual = (
            prev_cooling.get("annual") if isinstance(prev_cooling.get("annual"), dict) else {}
        )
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
            prev_m_cool = (
                prev_cooling.get(f"monthly_{ys}")
                if isinstance(prev_cooling.get(f"monthly_{ys}"), dict)
                else {}
            )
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
            cooling_state["penalty_type"] = "cooling"
        state["cooling"] = cooling_state

        pruned_store = prune_hourly_store(
            state.get("forsyningonline_hours"),
            hourly_in,
            today,
            keep_days=HOURLY_KEEP_DAYS,
        )
        state["forsyningonline_hours"] = pruned_store
        state["hourly_kwh"] = []
        state["hourly_m3"] = []
        state["hourly_temp"] = []
        state["hourly_kwh_points"] = len(pruned_store)
        state["hourly"] = (
            build_hourly_profile(pruned_store, today, clamp_zero=True, include_ret_temp=False)
            if pruned_store
            else {}
        )
        state["has_direct_temp"] = _has_return_temp(state)
        state["data_granularity"] = (
            "hourly"
            if (state.get("hourly") or {}).get("kwh")
            else ("daily" if state.get("daily_kwh_history") else "monthly")
        )

        units: list[dict[str, str]] = []
        if state.get("daily_kwh_history") or pruned_store or monthly or annual:
            units.append({"Name": "kWh"})
        if state.get("daily_m3_history"):
            units.append({"Name": "m3"})
        if _has_cooling(state) or _has_return_temp(state):
            units.append({"Name": "°C"})
        state["available_units"] = units
    else:
        pruned_store = (
            state.get("forsyningonline_hours")
            if isinstance(state.get("forsyningonline_hours"), dict)
            else {}
        )

    detected: set[str] = set()
    if (state.get("hourly") or {}).get("kwh"):
        detected.add(CAP_HOURLY)
    if state.get("daily_m3_history"):
        detected.add(CAP_VOLUME)
    if _has_cooling(state):
        detected.add(CAP_COOLING)
    if _has_return_temp(state):
        detected.add(CAP_TEMPERATURES)

    prev_meta = state.get("forsyningonline") if isinstance(state.get("forsyningonline"), dict) else {}
    state["forsyningonline"] = {
        "energy_unit": fetched.get("energy_unit") or prev_meta.get("energy_unit"),
        "energy_source": fetched.get("energy_source") or prev_meta.get("energy_source"),
        "daily_rows_last_fetch": len(rows),
        "monthly_points_last_fetch": sum(
            len(v) for v in monthly_in.values() if isinstance(v, dict)
        ),
        "annual_years_last_fetch": len(annual_in),
        "hourly_points_stored": len(pruned_store),
        "requests_last_sync": int(fetched.get("requests") or 0),
        "detected": sorted(detected),
        "probe_only": probe_only,
        "probe_log": fetched.get("probe_log") if isinstance(fetched.get("probe_log"), dict) else {},
        "feedback_notified_mode": prev_meta.get("feedback_notified_mode"),
    }
    return state
