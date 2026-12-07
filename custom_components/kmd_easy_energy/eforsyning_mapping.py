"""Map normalised E|Forsyning readings into the coordinator's state format.

E|Forsyning delivers daily (reading-based) values, not hourly data. This
module fills the same keys the KMD backend fills (``daily``, ``monthly``,
``annual``, ``daily_kwh_history``, ``return_temp`` ...) and leaves the hourly
keys untouched/empty so sensors and the card show "unknown" instead of
invented values. Energy statistics are built from daily rows (one row per
day at local midnight) via ``daily_stat_kwh`` / ``daily_stat_m3``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

CPH_TZ = ZoneInfo("Europe/Copenhagen")
M_KEYS = ["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"]
M_FULL = [
    "Januar", "Februar", "Marts", "April", "Maj", "Juni",
    "Juli", "August", "September", "Oktober", "November", "December",
]
# Keep roughly two years of daily rows in the private cache.
KEEP_DAYS = 800
# A year total is only reported when history starts within this many days of 1 Jan.
YEAR_START_SLACK_DAYS = 7


def _num(v: float) -> int | float:
    return int(v) if float(v).is_integer() else round(float(v), 2)


def _spread(rows: list[dict[str, Any]], key: str) -> dict[str, float]:
    """Per-day values; multi-day lines are spread evenly over their days."""
    out: dict[str, float] = {}
    for row in rows:
        val = row.get(key)
        if val is None:
            continue
        days = int(row.get("days") or 1)
        if days <= 1:
            out[row["date"]] = float(val)
            continue
        start = date.fromisoformat(row["date_from"])
        share = float(val) / days
        for n in range(days):
            out[(start + timedelta(days=n)).isoformat()] = share
    return out


def _midnight_iso(day: str) -> str:
    d = date.fromisoformat(day)
    return datetime(d.year, d.month, d.day, tzinfo=CPH_TZ).isoformat()


def _weighted_temp(days: list[str], temps: dict[str, float], m3: dict[str, float]) -> float | None:
    num = 0.0
    den = 0.0
    plain: list[float] = []
    for d in days:
        t = temps.get(d)
        if t is None or t <= 0:
            continue
        plain.append(t)
        w = m3.get(d)
        if w and w > 0:
            num += t * w
            den += w
    if den > 0:
        return round(num / den, 1)
    if plain:
        return round(sum(plain) / len(plain), 1)
    return None


def _merge_monthly_temps(
    prev_mt: dict[str, Any], new_mt: dict[str, Any], today: date
) -> dict[str, Any]:
    """Merge server monthly/annual temperature caches, keeping current + previous year."""
    keep_years = {str(today.year - 1), str(today.year)}
    monthly: dict[str, dict[str, dict[str, float]]] = {}
    annual: dict[str, dict[str, float]] = {}

    for src in (prev_mt, new_mt):
        if not isinstance(src, dict):
            continue
        raw_m = src.get("monthly")
        if isinstance(raw_m, dict):
            for ys, kinds in raw_m.items():
                if str(ys) not in keep_years or not isinstance(kinds, dict):
                    continue
                dst_y = monthly.setdefault(str(ys), {})
                for kind, mmap in kinds.items():
                    if not isinstance(mmap, dict):
                        continue
                    dst_k = dst_y.setdefault(str(kind), {})
                    for mk, val in mmap.items():
                        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                            dst_k[str(mk)] = round(float(val), 2)
        raw_a = src.get("annual")
        if isinstance(raw_a, dict):
            for ys, amap in raw_a.items():
                if str(ys) not in keep_years or not isinstance(amap, dict):
                    continue
                dst_a = annual.setdefault(str(ys), {})
                for kind, val in amap.items():
                    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                        dst_a[str(kind)] = round(float(val), 2)

    out: dict[str, Any] = {}
    if monthly:
        out["monthly"] = monthly
    if annual:
        out["annual"] = annual
    return out


def _apply_server_monthly_temps(
    state: dict[str, Any], monthly_temps: dict[str, Any], today: date
) -> None:
    """Overlay server-computed afMaanedsvis temperatures onto state['return_temp']."""
    if not monthly_temps:
        return
    rt = state.setdefault("return_temp", {})
    m_all = monthly_temps.get("monthly") or {}
    a_all = monthly_temps.get("annual") or {}
    for y in (today.year - 1, today.year):
        ys = str(y)
        m_yr = m_all.get(ys) or {}
        a_yr = a_all.get(ys) or {}
        for kind, mon_key, ann_key in (
            ("return", f"monthly_{ys}", "annual"),
            ("forward", f"forward_monthly_{ys}", "forward_annual"),
            ("expected_return", f"expected_monthly_{ys}", "expected_annual"),
        ):
            src_m = m_yr.get(kind)
            if isinstance(src_m, dict) and src_m:
                dst_m = rt.setdefault(mon_key, {})
                for mk, val in src_m.items():
                    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                        dst_m[mk] = round(float(val), 1)
            a_val = a_yr.get(kind)
            if isinstance(a_val, (int, float)) and not isinstance(a_val, bool) and a_val > 0:
                rt.setdefault(ann_key, {})[ys] = round(float(a_val), 1)
            elif isinstance(src_m, dict) and src_m:
                ann_dict = rt.get(ann_key)
                if not isinstance(ann_dict, dict) or ys not in ann_dict:
                    cur_m = rt.get(mon_key) or {}
                    vals = [
                        float(v)
                        for v in cur_m.values()
                        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                    ]
                    if vals:
                        rt.setdefault(ann_key, {})[ys] = round(sum(vals) / len(vals), 1)

    cool_dict = dict(state.get("cooling") or {})
    cool_changed = False
    for y in (today.year - 1, today.year):
        ys = str(y)
        m_yr = m_all.get(ys) or {}
        a_yr = a_all.get(ys) or {}
        src_c = m_yr.get("cooling")
        src_f = m_yr.get("forward") or {}
        src_r = m_yr.get("return") or {}
        mon_key = f"monthly_{ys}"
        dst_c = dict(cool_dict.get(mon_key) or {})
        if isinstance(src_c, dict):
            for mk, val in src_c.items():
                if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                    dst_c[mk] = round(float(val), 1)
        for mk, f_val in src_f.items():
            r_val = src_r.get(mk)
            if (
                mk not in dst_c
                and isinstance(f_val, (int, float))
                and not isinstance(f_val, bool)
                and isinstance(r_val, (int, float))
                and not isinstance(r_val, bool)
                and f_val > r_val > 0
            ):
                dst_c[mk] = round(float(f_val) - float(r_val), 1)
        if dst_c:
            cool_dict[mon_key] = dst_c
            cool_changed = True
        a_c = a_yr.get("cooling")
        a_f = a_yr.get("forward")
        a_r = a_yr.get("return")
        ann_c: float | None = None
        if isinstance(a_c, (int, float)) and not isinstance(a_c, bool) and a_c > 0:
            ann_c = round(float(a_c), 1)
        elif (
            isinstance(a_f, (int, float))
            and not isinstance(a_f, bool)
            and isinstance(a_r, (int, float))
            and not isinstance(a_r, bool)
            and a_f > a_r > 0
        ):
            ann_c = round(float(a_f) - float(a_r), 1)
        elif dst_c:
            ann_dict = cool_dict.get("annual")
            if not isinstance(ann_dict, dict) or ys not in ann_dict:
                vals = [
                    float(v)
                    for v in dst_c.values()
                    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
                ]
                if vals:
                    ann_c = round(sum(vals) / len(vals), 1)
        if ann_c is not None:
            cool_dict.setdefault("annual", {})[ys] = ann_c
            cool_changed = True
    if cool_changed:
        state["cooling"] = cool_dict


def apply_eforsyning_data(
    state: dict[str, Any], fetched: dict[str, Any], today: date
) -> dict[str, Any]:
    """Merge one E|Forsyning fetch into ``state`` (in place) and return it."""
    prev_ef = state.get("eforsyning") or {}
    prev_mt = prev_ef.get("monthly_temps") or {}
    merged_mt = _merge_monthly_temps(prev_mt, fetched.get("monthly_temps") or {}, today)
    rows = [r for r in (fetched.get("readings") or []) if isinstance(r, dict) and r.get("date")]
    apply_daily_readings(state, rows, today)
    _apply_server_monthly_temps(state, merged_mt, today)
    new_marker = fetched.get("year_marker") or {}
    prev_marker = prev_ef.get("year_marker") or {}
    new_bs = fetched.get("billing_summary")
    prev_bs = prev_ef.get("billing_summary")
    billing_summary: dict[str, Any] | None = None
    if isinstance(new_bs, dict) and new_bs:
        billing_summary = dict(new_bs)
    elif (
        isinstance(prev_bs, dict)
        and prev_bs
        and new_marker.get("aarsmaerke") is not None
        and new_marker.get("aarsmaerke") == prev_marker.get("aarsmaerke")
    ):
        billing_summary = dict(prev_bs)
    ef_meta: dict[str, Any] = {
        "years": fetched.get("years") or [],
        "year_marker": new_marker,
        "installation": fetched.get("installation") or {},
        "readings_last_fetch": len(rows),
    }
    if merged_mt:
        ef_meta["monthly_temps"] = merged_mt
    if fetched.get("billing_checked") or prev_ef.get("billing_checked"):
        ef_meta["billing_checked"] = True
    if billing_summary:
        ef_meta["billing_summary"] = billing_summary
    state["eforsyning"] = ef_meta
    # Normtal benchmark: key absent = not fetched this time (keep the cached
    # value); an empty dict = the utility offers no benchmark (drop it).
    if "benchmark" in fetched:
        new_bm = fetched.get("benchmark")
        if isinstance(new_bm, dict) and new_bm:
            state["benchmark"] = dict(new_bm)
        else:
            state.pop("benchmark", None)
    return state


def apply_daily_readings(
    state: dict[str, Any],
    rows: list[dict[str, Any]],
    today: date,
    *,
    temp_weight_by: str = "volume",
) -> dict[str, Any]:
    """Merge normalised daily rows into ``state`` (shared by daily backends).

    Each row: ``date`` (ISO, local day), optional ``kwh``, ``m3``,
    ``temp_return``, ``temp_forward`` and ``days``/``date_from`` for
    multi-day readings. Hourly keys are cleared; a backend with hourly data
    sets them afterwards.
    """
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    today_s = today.isoformat()

    def merged(key: str, new: dict[str, float]) -> dict[str, float]:
        cur = {k: float(v) for k, v in (state.get(key) or {}).items() if isinstance(v, (int, float))}
        cur.update(new)
        return {k: round(v, 4) for k, v in sorted(cur.items()) if cutoff <= k < today_s}

    kwh = merged("daily_kwh_history", _spread(rows, "kwh"))
    m3 = merged("daily_m3_history", _spread(rows, "m3"))
    exp_kwh = merged("daily_expected_kwh_history", _spread(rows, "expected_kwh"))
    exp_m3 = merged("daily_expected_m3_history", _spread(rows, "expected_m3"))
    has_pos_exp_kwh = any(v > 0 for v in exp_kwh.values())
    has_pos_exp_m3 = any(v > 0 for v in exp_m3.values())
    temps: dict[str, float] = {
        k: float(v) for k, v in (state.get("daily_return_temp") or {}).items()
        if isinstance(v, (int, float))
    }
    fwd: dict[str, float] = {
        k: float(v) for k, v in (state.get("daily_forward_temp") or {}).items()
        if isinstance(v, (int, float))
    }
    exp_ret: dict[str, float] = {
        k: float(v) for k, v in (state.get("daily_expected_return_temp") or {}).items()
        if isinstance(v, (int, float))
    }
    cool: dict[str, float] = {
        k: float(v)
        for k, v in (state.get("daily_cooling") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < float(v) < 150
    }
    for row in rows:
        if row.get("temp_return") is not None and row["temp_return"] > 0:
            temps[row["date"]] = round(float(row["temp_return"]), 2)
        if row.get("temp_forward") is not None and row["temp_forward"] > 0:
            fwd[row["date"]] = round(float(row["temp_forward"]), 2)
        if row.get("temp_expected_return") is not None and row["temp_expected_return"] > 0:
            exp_ret[row["date"]] = round(float(row["temp_expected_return"]), 2)
        raw_c = row.get("cooling")
        if isinstance(raw_c, (int, float)) and not isinstance(raw_c, bool) and 0 < float(raw_c) < 150:
            cool[row["date"]] = round(float(raw_c), 2)
        else:
            rf = row.get("temp_forward")
            rr = row.get("temp_return")
            if (
                isinstance(rf, (int, float))
                and not isinstance(rf, bool)
                and isinstance(rr, (int, float))
                and not isinstance(rr, bool)
                and 0 < float(rr) < float(rf) < 150
            ):
                cool[row["date"]] = round(float(rf) - float(rr), 2)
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
    days = {str(int(k[8:10])): _num(v) for k, v in kwh.items() if k.startswith(prefix)}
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
                str(int(k[8:10])): _num(v)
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
            bucket[mk] = _num(bucket[mk])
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
        avg = _weighted_temp(ydays, temps, rt_weights)
        if avg is not None:
            rt["annual"][ys] = avg
        months: dict[str, float] = {}
        for m in range(1, 13):
            mdays = [d for d in ydays if int(d[5:7]) == m]
            mavg = _weighted_temp(mdays, temps, rt_weights)
            if mavg is not None:
                months[M_KEYS[m - 1]] = mavg
        if months:
            rt[f"monthly_{ys}"] = months

        fydays = [d for d in fwd if d.startswith(f"{ys}-")]
        favg = _weighted_temp(fydays, fwd, fwd_weights)
        if favg is not None:
            fwd_annual[ys] = favg
        fmonths: dict[str, float] = {}
        for m in range(1, 13):
            fmdays = [d for d in fydays if int(d[5:7]) == m]
            fmavg = _weighted_temp(fmdays, fwd, fwd_weights)
            if fmavg is not None:
                fmonths[M_KEYS[m - 1]] = fmavg
        if fmonths:
            rt[f"forward_monthly_{ys}"] = fmonths

        eydays = [d for d in exp_ret if d.startswith(f"{ys}-")]
        eavg = _weighted_temp(eydays, exp_ret, rt_weights)
        if eavg is not None:
            exp_annual[ys] = eavg
        emonths: dict[str, float] = {}
        for m in range(1, 13):
            emdays = [d for d in eydays if int(d[5:7]) == m]
            emavg = _weighted_temp(emdays, exp_ret, rt_weights)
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
            cavg = _weighted_temp(cydays, cool, cool_weights)
            if cavg is not None:
                cool_annual[ys] = cavg
            cmonths: dict[str, float] = {}
            for m in range(1, 13):
                cmdays = [d for d in cydays if int(d[5:7]) == m]
                cmavg = _weighted_temp(cmdays, cool, cool_weights)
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

    # Energy statistics from daily rows (no hourly data from E|Forsyning).
    state["daily_stat_kwh"] = [
        {"DateFrom": _midnight_iso(k), "Value": v, "IsComplete": True} for k, v in kwh.items()
    ]
    state["daily_stat_m3"] = [
        {"DateFrom": _midnight_iso(k), "Value": v, "IsComplete": True} for k, v in m3.items()
    ]
    # Never pretend to have hourly data.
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
