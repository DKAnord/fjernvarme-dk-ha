"""Shared mapping helpers used by E|Forsyning, Watts On, Verdo, and Webtools mappers.

Eliminates cross-imports between backend mappers and provides DST-safe hourly
profile aggregation, multi-day temperature spreading, same-day meter-swap
accumulation, and hourly store pruning.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

CPH_TZ = ZoneInfo("Europe/Copenhagen")
M_KEYS = ["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"]
M_FULL = [
    "Januar", "Februar", "Marts", "April", "Maj", "Juni",
    "Juli", "August", "September", "Oktober", "November", "December",
]
KEEP_DAYS = 800
HOURLY_KEEP_DAYS = 45
PROFILE_DAYS = 30
YEAR_START_SLACK_DAYS = 7


def num_fmt(v: float) -> int | float:
    """Format a float cleanly as int when whole, else 2 decimals."""
    return int(v) if float(v).is_integer() else round(float(v), 2)


def is_valid_temp(v: Any) -> bool:
    """True for finite numeric temperatures in the district-heating range (0, 150)."""
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
        and 0 < float(v) < 150
    )


def spread_daily_values(rows: list[dict[str, Any]], key: str) -> dict[str, float]:
    """Per-day energy/volume values; sums same-day rows (e.g. meter swaps) and spreads multi-day lines."""
    out: dict[str, float] = {}
    for row in rows:
        val = row.get(key)
        if val is None or isinstance(val, bool):
            continue
        fval = float(val)
        if not math.isfinite(fval):
            continue
        days = int(row.get("days") or 1)
        if days <= 1:
            day_iso = row["date"]
            out[day_iso] = out.get(day_iso, 0.0) + fval
            continue
        start = date.fromisoformat(row["date_from"])
        share = fval / days
        for n in range(days):
            day_iso = (start + timedelta(days=n)).isoformat()
            out[day_iso] = out.get(day_iso, 0.0) + share
    return out


def _row_dates(row: dict[str, Any]) -> list[str]:
    """Return every ISO day covered by a single- or multi-day reading row."""
    days = int(row.get("days") or 1)
    if days <= 1 or not row.get("date_from"):
        return [row["date"]]
    start = date.fromisoformat(row["date_from"])
    return [(start + timedelta(days=n)).isoformat() for n in range(days)]


def midnight_iso(day: str) -> str:
    d = date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, tzinfo=CPH_TZ).isoformat()


def weighted_temp(
    days: list[str],
    temps: dict[str, float],
    weights: dict[str, float],
) -> float | None:
    """Volume- or energy-weighted mean of temperatures, falling back to plain mean."""
    num = 0.0
    den = 0.0
    plain: list[float] = []
    for d in days:
        t = temps.get(d)
        if t is None or t <= 0:
            continue
        plain.append(t)
        w = weights.get(d)
        if w and w > 0:
            num += t * w
            den += w
    if den > 0:
        return round(num / den, 1)
    if plain:
        return round(sum(plain) / len(plain), 1)
    return None


def weighted_pairs(pairs: list[tuple[float, float | None]]) -> float | None:
    """Weighted mean from explicit ``(temp, weight)`` pairs, plain mean if no weights."""
    num = 0.0
    den = 0.0
    plain: list[float] = []
    for temp, weight in pairs:
        plain.append(temp)
        if weight and weight > 0:
            num += temp * weight
            den += weight
    if den > 0:
        return round(num / den, 1)
    return round(sum(plain) / len(plain), 1) if plain else None


def prune_hourly_store(
    existing: dict[str, Any] | None,
    intervals: list[dict[str, Any]] | None,
    today: date,
    *,
    keep_days: int = HOURLY_KEEP_DAYS,
) -> dict[str, float]:
    """Merge scalar hourly kWh intervals into a bounded local-midnight window ``[cutoff, today)``."""
    hr_cutoff = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ) - timedelta(days=keep_days)
    hr_ceil = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ)
    store: dict[str, float] = {}
    for k, v in (existing or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
            store[str(k)] = float(v)
    for it in intervals or []:
        if not isinstance(it, dict):
            continue
        start_s = it.get("start")
        val = it.get("kwh")
        if (
            start_s
            and isinstance(val, (int, float))
            and not isinstance(val, bool)
            and math.isfinite(float(val))
            and float(val) >= 0
        ):
            store[str(start_s)] = round(float(val), 4)

    pruned: dict[str, float] = {}
    for k, v in sorted(store.items()):
        try:
            raw_dt = datetime.fromisoformat(k)
            dt = raw_dt.astimezone(CPH_TZ) if raw_dt.tzinfo is not None else raw_dt.replace(tzinfo=CPH_TZ)
        except ValueError:
            continue
        if hr_cutoff <= dt < hr_ceil:
            pruned[k] = v
    return pruned


def build_hourly_profile(
    store: dict[str, Any],
    today: date,
    *,
    profile_days: int = PROFILE_DAYS,
    clamp_zero: bool = True,
    include_ret_temp: bool = False,
) -> dict[str, Any]:
    """Build an average 24-hour kWh (and optional return-temp) profile over recent complete days.

    DST-safe: on 25-hour fall-back days where local ``hour == 2`` occurs twice,
    the two samples are averaged for that day's hour-2 bucket rather than summed.
    Supports both scalar stores (``{iso: kwh}``) and Watts On tuple/list stores
    (``{iso: [kwh, m3, t_fwd, t_ret, hours]}``).
    """
    # Map day -> hour -> list of samples (so DST fall-back averages instead of doubling).
    by_day_samples: dict[str, dict[int, list[float]]] = {}
    ret_by_day_samples: dict[str, dict[int, list[float]]] = {}
    first = (today - timedelta(days=profile_days)).isoformat()
    today_s = today.isoformat()
    month_prefix = today.strftime("%Y-%m-")

    for start_iso, raw_val in store.items():
        t_ret: float | None = None
        if isinstance(raw_val, (list, tuple)):
            kwh = raw_val[0] if len(raw_val) > 0 else None
            t_ret = raw_val[3] if include_ret_temp and len(raw_val) > 3 else None
        else:
            kwh = raw_val
        if (
            not isinstance(kwh, (int, float))
            or isinstance(kwh, bool)
            or not math.isfinite(float(kwh))
        ):
            continue
        try:
            raw_loc = datetime.fromisoformat(start_iso)
            loc = raw_loc.astimezone(CPH_TZ) if raw_loc.tzinfo is not None else raw_loc.replace(tzinfo=CPH_TZ)
        except ValueError:
            continue
        day = loc.date().isoformat()
        if not (first <= day < today_s):
            continue
        if not (0 <= loc.hour < 24):
            continue
        by_day_samples.setdefault(day, {}).setdefault(loc.hour, []).append(float(kwh))
        if (
            include_ret_temp
            and isinstance(t_ret, (int, float))
            and not isinstance(t_ret, bool)
            and math.isfinite(float(t_ret))
        ):
            ret_by_day_samples.setdefault(day, {}).setdefault(loc.hour, []).append(float(t_ret))

    # Collapse per-(day, hour) lists via mean (preserves 1-sample hours identically and
    # averages repeated 02:00 hours on 25-hour autumn DST days).
    by_day: dict[str, dict[int, float]] = {
        d: {hr: sum(vals) / len(vals) for hr, vals in hrs.items()}
        for d, hrs in by_day_samples.items()
    }
    complete = {d: hrs for d, hrs in by_day.items() if len(hrs) >= 23}
    month_days = {d: hrs for d, hrs in complete.items() if d.startswith(month_prefix)}
    use = month_days if len(month_days) >= 3 else complete
    if not use:
        return {}

    buckets: list[list[float]] = [[] for _ in range(24)]
    for hrs in use.values():
        for hr, val in hrs.items():
            buckets[hr].append(val)
    if not all(buckets):
        return {}

    label = (
        f"{M_KEYS[today.month - 1].lower()}-{today.year} MTD ({len(use)} dage)"
        if use is month_days
        else f"seneste {len(use)} dage"
    )
    kwh_avg = [
        round(max(0.0, sum(b) / len(b)) if clamp_zero else (sum(b) / len(b)), 2)
        for b in buckets
    ]
    profile: dict[str, Any] = {
        "period": label,
        "days_averaged": len(use),
        "kwh": kwh_avg,
    }
    if include_ret_temp:
        ret_buckets: list[list[float]] = [[] for _ in range(24)]
        for day in use:
            for hr, vals in ret_by_day_samples.get(day, {}).items():
                ret_buckets[hr].append(sum(vals) / len(vals))
        if any(ret_buckets):
            profile["ret_temp"] = [
                round(sum(b) / len(b), 1) if b else None for b in ret_buckets
            ]
    return profile


def apply_daily_readings(
    state: dict[str, Any],
    rows: list[dict[str, Any]],
    today: date,
    *,
    temp_weight_by: str = "volume",
) -> dict[str, Any]:
    """Merge normalised daily rows into ``state`` (shared by daily backends).

    Each row: ``date`` (ISO, local day), optional ``kwh``, ``m3``,
    ``temp_return``, ``temp_forward``, ``temp_expected_return``, ``cooling``,
    and ``days``/``date_from`` for multi-day readings. Multi-day energy/volume
    values are spread evenly across every day; multi-day temperatures are
    attached to every covered day so weighted averages preserve their true weight.
    Same-day rows (e.g. mid-day meter swap) accumulate energy/volume cleanly.
    """
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    today_s = today.isoformat()

    def merged(key: str, new: dict[str, float]) -> dict[str, float]:
        cur = {
            k: float(v)
            for k, v in (state.get(key) or {}).items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
        }
        cur.update(new)
        return {k: round(v, 4) for k, v in sorted(cur.items()) if cutoff <= k < today_s}

    kwh = merged("daily_kwh_history", spread_daily_values(rows, "kwh"))
    m3 = merged("daily_m3_history", spread_daily_values(rows, "m3"))
    exp_kwh = merged("daily_expected_kwh_history", spread_daily_values(rows, "expected_kwh"))
    exp_m3 = merged("daily_expected_m3_history", spread_daily_values(rows, "expected_m3"))
    has_pos_exp_kwh = any(v > 0 for v in exp_kwh.values())
    has_pos_exp_m3 = any(v > 0 for v in exp_m3.values())
    temps: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_return_temp") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
    }
    fwd: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_forward_temp") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
    }
    exp_ret: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_expected_return_temp") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))
    }
    cool: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_cooling") or {}).items()
        if is_valid_temp(v)
    }
    for row in rows:
        covered_days = _row_dates(row)
        raw_tr = row.get("temp_return")
        raw_tf = row.get("temp_forward")
        raw_te = row.get("temp_expected_return")
        raw_c = row.get("cooling")
        for day_iso in covered_days:
            if is_valid_temp(raw_tr):
                temps[day_iso] = round(float(raw_tr), 2)
            if is_valid_temp(raw_tf):
                fwd[day_iso] = round(float(raw_tf), 2)
            if is_valid_temp(raw_te):
                exp_ret[day_iso] = round(float(raw_te), 2)
            if is_valid_temp(raw_c):
                cool[day_iso] = round(float(raw_c), 2)
            elif is_valid_temp(raw_tf) and is_valid_temp(raw_tr) and float(raw_tr) < float(raw_tf):
                cool[day_iso] = round(float(raw_tf) - float(raw_tr), 2)
    temps = {k: v for k, v in sorted(temps.items()) if cutoff <= k < today_s}
    fwd = {k: v for k, v in sorted(fwd.items()) if cutoff <= k < today_s}
    exp_ret = {k: v for k, v in sorted(exp_ret.items()) if cutoff <= k < today_s}
    cool = {k: v for k, v in sorted(cool.items()) if cutoff <= k < today_s}

    state["daily_kwh_history"] = kwh
    state["daily_m3_history"] = m3
    if has_pos_exp_kwh:
        state["daily_expected_kwh_history"] = exp_kwh
    else:
        state.pop("daily_expected_kwh_history", None)
    if has_pos_exp_m3:
        state["daily_expected_m3_history"] = exp_m3
    else:
        state.pop("daily_expected_m3_history", None)
    state["daily_return_temp"] = temps
    state["daily_forward_temp"] = fwd
    state["daily_expected_return_temp"] = exp_ret

    # Current month ("daily") in the same shape as the KMD backend.
    yr, mo = today.year, today.month
    prefix = f"{yr}-{mo:02d}-"
    days = {str(int(k[8:10])): num_fmt(v) for k, v in kwh.items() if k.startswith(prefix)}
    if days:
        vals = list(days.values())
        latest = max(k for k in kwh if k.startswith(prefix))
        daily_obj: dict[str, Any] = {
            "month": f"{M_FULL[mo - 1]} {yr}",
            "days": days,
            "total": round(sum(vals), 2),
            "gennemsnit": round(sum(vals) / len(vals), 1),
            "minimum": min(vals),
            "maksimum": max(vals),
            "latest_date": latest,
            "latest_complete": True,
        }
        if has_pos_exp_kwh:
            exp_days = {
                str(int(k[8:10])): num_fmt(v)
                for k, v in exp_kwh.items()
                if k.startswith(prefix) and v > 0
            }
            if exp_days:
                daily_obj["expected_days"] = exp_days
        state["daily"] = daily_obj
    else:
        state["daily"] = {"month": f"{M_FULL[mo - 1]} {yr}", "days": {}, "total": None}
    m3_days = {
        str(int(k[8:10])): round(v, 3)
        for k, v in m3.items()
        if k.startswith(prefix)
    }
    daily_m3_obj: dict[str, Any] = {
        "month": f"{M_FULL[mo - 1]} {yr}",
        "total": round(sum(m3_days.values()), 3) if m3_days else None,
    }
    if m3_days:
        daily_m3_obj["days"] = m3_days
        daily_m3_obj["latest_date"] = max(k for k in m3 if k.startswith(prefix))
    if has_pos_exp_m3:
        exp_m3_days = {
            str(int(k[8:10])): round(v, 3)
            for k, v in exp_m3.items()
            if k.startswith(prefix) and v > 0
        }
        if exp_m3_days:
            daily_m3_obj["expected_days"] = exp_m3_days
    state["daily_m3"] = daily_m3_obj

    # Monthly / annual from daily history (only years we can actually cover).
    first_day = min(kwh) if kwh else None
    monthly: dict[str, dict[str, int | float]] = {}
    for k, v in kwh.items():
        y, m = k[:4], int(k[5:7])
        bucket = monthly.setdefault(y, {})
        bucket[M_KEYS[m - 1]] = bucket.get(M_KEYS[m - 1], 0.0) + v
    for y, bucket in monthly.items():
        for mk in list(bucket):
            bucket[mk] = num_fmt(bucket[mk])
    state["monthly"] = {y: monthly[y] for y in sorted(monthly) if int(y) >= yr - 1}
    annual: dict[str, int] = {}
    if first_day:
        for y in state["monthly"]:
            year_start = date(int(y), 1, 1)
            if date.fromisoformat(first_day) <= year_start + timedelta(days=YEAR_START_SLACK_DAYS):
                annual[y] = round(sum(v for k, v in kwh.items() if k.startswith(f"{y}-")))
    state["annual"] = annual

    # Return temperature: m³- or kWh-weighted averages per month and per year.
    rt: dict[str, Any] = {"annual": {}}
    exp_annual: dict[str, float] = {}
    fwd_annual: dict[str, float] = {}
    use_energy_weight = temp_weight_by == "energy"
    rt_weights = (kwh if kwh else m3) if use_energy_weight else m3
    fwd_weights = (kwh if kwh else m3) if use_energy_weight else (m3 if m3 else kwh)
    cool_weights = (kwh if kwh else m3) if use_energy_weight else (m3 if m3 else kwh)
    for y in (yr - 1, yr):
        ys = str(y)
        ydays = [d for d in temps if d.startswith(f"{ys}-")]
        avg = weighted_temp(ydays, temps, rt_weights)
        if avg is not None:
            rt["annual"][ys] = avg
        months: dict[str, float] = {}
        for m in range(1, 13):
            mdays = [d for d in ydays if int(d[5:7]) == m]
            mavg = weighted_temp(mdays, temps, rt_weights)
            if mavg is not None:
                months[M_KEYS[m - 1]] = mavg
        if months:
            rt[f"monthly_{ys}"] = months

        fydays = [d for d in fwd if d.startswith(f"{ys}-")]
        favg = weighted_temp(fydays, fwd, fwd_weights)
        if favg is not None:
            fwd_annual[ys] = favg
        fmonths: dict[str, float] = {}
        for m in range(1, 13):
            fmdays = [d for d in fydays if int(d[5:7]) == m]
            fmavg = weighted_temp(fmdays, fwd, fwd_weights)
            if fmavg is not None:
                fmonths[M_KEYS[m - 1]] = fmavg
        if fmonths:
            rt[f"forward_monthly_{ys}"] = fmonths

        eydays = [d for d in exp_ret if d.startswith(f"{ys}-")]
        eavg = weighted_temp(eydays, exp_ret, rt_weights)
        if eavg is not None:
            exp_annual[ys] = eavg
        emonths: dict[str, float] = {}
        for m in range(1, 13):
            emdays = [d for d in eydays if int(d[5:7]) == m]
            emavg = weighted_temp(emdays, exp_ret, rt_weights)
            if emavg is not None:
                emonths[M_KEYS[m - 1]] = emavg
        if emonths:
            rt[f"expected_monthly_{ys}"] = emonths
    if fwd_annual:
        rt["forward_annual"] = fwd_annual
    if exp_annual:
        rt["expected_annual"] = exp_annual
    rt_daily_ret = {
        str(int(k[8:10])): round(v, 1) for k, v in temps.items() if k.startswith(prefix)
    }
    rt_daily_fwd = {
        str(int(k[8:10])): round(v, 1) for k, v in fwd.items() if k.startswith(prefix)
    }
    rt_daily_exp = {
        str(int(k[8:10])): round(v, 1) for k, v in exp_ret.items() if k.startswith(prefix)
    }
    if rt_daily_ret:
        rt["daily_return"] = rt_daily_ret
    if rt_daily_fwd:
        rt["daily_forward"] = rt_daily_fwd
    if rt_daily_exp:
        rt["daily_expected"] = rt_daily_exp
    state["return_temp"] = rt

    if cool:
        state["daily_cooling"] = cool
        cool_state: dict[str, Any] = {}
        cool_annual: dict[str, float] = {}
        for y in (yr - 1, yr):
            ys = str(y)
            cydays = [d for d in cool if d.startswith(f"{ys}-")]
            cavg = weighted_temp(cydays, cool, cool_weights)
            if cavg is not None:
                cool_annual[ys] = cavg
            cmonths: dict[str, float] = {}
            for m in range(1, 13):
                cmdays = [d for d in cydays if int(d[5:7]) == m]
                cmavg = weighted_temp(cmdays, cool, cool_weights)
                if cmavg is not None:
                    cmonths[M_KEYS[m - 1]] = cmavg
            if cmonths:
                cool_state[f"monthly_{ys}"] = cmonths
        if cool_annual:
            cool_state["annual"] = cool_annual
        last_cool_day = max(cool)
        cool_state["latest"] = round(cool[last_cool_day], 1)
        cool_state["latest_date"] = last_cool_day
        cool_daily_days = {
            str(int(k[8:10])): round(v, 1)
            for k, v in cool.items()
            if k.startswith(prefix)
        }
        if cool_daily_days:
            cool_state["daily_days"] = cool_daily_days
        state["cooling"] = cool_state

    all_days = set(kwh) | set(m3) | set(temps) | set(fwd) | set(exp_ret) | set(cool)
    if all_days:
        last_day = max(all_days)
        latest_entry: dict[str, Any] = {
            "date": last_day,
            "temp_return": temps.get(last_day),
            "temp_forward": fwd.get(last_day),
            "kwh": kwh.get(last_day),
            "m3": m3.get(last_day),
        }
        if last_day in exp_ret:
            latest_entry["temp_expected_return"] = exp_ret[last_day]
        if last_day in cool:
            latest_entry["cooling"] = round(cool[last_day], 1)
        if has_pos_exp_kwh and last_day in exp_kwh and exp_kwh[last_day] > 0:
            latest_entry["expected_kwh"] = exp_kwh[last_day]
        if has_pos_exp_m3 and last_day in exp_m3 and exp_m3[last_day] > 0:
            latest_entry["expected_m3"] = exp_m3[last_day]
        state["latest_reading"] = latest_entry
    else:
        state["latest_reading"] = {}

    # Energy statistics from daily rows (no hourly data by default).
    state["daily_stat_kwh"] = [
        {"DateFrom": midnight_iso(k), "Value": v, "IsComplete": True} for k, v in kwh.items()
    ]
    state["daily_stat_m3"] = [
        {"DateFrom": midnight_iso(k), "Value": v, "IsComplete": True} for k, v in m3.items()
    ]
    state["hourly"] = {}
    state["has_direct_temp"] = False
    state["data_granularity"] = "daily"
    units: list[dict[str, str]] = []
    if kwh:
        units.append({"Name": "kWh"})
    if m3:
        units.append({"Name": "m3"})
    if temps or fwd:
        units.append({"Name": "°C"})
    state["available_units"] = units
    return state
