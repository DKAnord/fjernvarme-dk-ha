"""Map parsed Watts On heat intervals into the coordinator's state format.

Watts On is expected to deliver hourly heat intervals (the Watts app product
sheet says district heating is shown per hour). Field names for heat are not
verified, so everything here is defensive: whatever the parser could not
identify stays absent, the matching capability is not detected, and the card
hides that part. Daily/monthly/annual values reuse the shared daily mapping.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .capabilities import (
    CAP_COOLING,
    CAP_EXPECTED_RETURN,
    CAP_FORWARD_TEMP,
    _has_cooling,
    _has_return_temp,
    has_expected_return,
    has_forward_temp,
)
from .eforsyning_mapping import M_FULL, M_KEYS, YEAR_START_SLACK_DAYS, _num, apply_daily_readings

CPH_TZ = ZoneInfo("Europe/Copenhagen")
KEEP_DAYS = 400
HOURLY_TEMP_DAYS = 31
PROFILE_DAYS = 30


def _local_day(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(CPH_TZ).date().isoformat()


def _weighted(pairs: list[tuple[float, float | None]]) -> float | None:
    """m³-weighted mean of temperatures, plain mean when no volume."""
    num = den = 0.0
    plain: list[float] = []
    for temp, weight in pairs:
        plain.append(temp)
        if weight and weight > 0:
            num += temp * weight
            den += weight
    if den > 0:
        return round(num / den, 1)
    return round(sum(plain) / len(plain), 1) if plain else None


def apply_wattson_data(
    state: dict[str, Any],
    parsed: Any,
    today: date,
    meta: dict[str, Any] | None = None,
    *,
    utilisations: list[dict[str, Any]] | None = None,
    temp_weight_by: str = "volume",
) -> dict[str, Any]:
    """Merge one Watts On fetch (a ``HeatParse``) into ``state`` and return it."""
    meta = dict(meta or {})
    cutoff = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ) - timedelta(days=KEEP_DAYS)
    now_utc = datetime.now(CPH_TZ)

    # 1. Merge intervals into the compact private store {start: [kwh, m3, tf, tr, h]}.
    store: dict[str, list[Any]] = {
        k: v for k, v in (state.get("wattson_hours") or {}).items() if isinstance(v, list)
    }
    for it in parsed.intervals:
        store[it["start"]] = [it.get("kwh"), it.get("m3"), it.get("t_fwd"), it.get("t_ret"), it.get("hours", 1.0)]
    store = {
        k: v
        for k, v in sorted(store.items())
        if cutoff <= datetime.fromisoformat(k) <= now_utc
    }
    state["wattson_hours"] = store

    # 2. Per local day aggregates; complete days (< today, >= 22.5 h) go into
    # daily history, while trailing partial days (today or a still-uploading
    # yesterday right after midnight) update live MTD/YTD totals.
    days: dict[str, dict[str, Any]] = {}
    for start, (kwh, m3, tf, tr, hrs) in store.items():
        d = days.setdefault(_local_day(start), {"hours": 0.0, "kwh": None, "m3": None, "tr": [], "tf": []})
        d["hours"] += float(hrs or 1.0)
        if kwh is not None:
            d["kwh"] = (d["kwh"] or 0.0) + kwh
        if m3 is not None:
            d["m3"] = (d["m3"] or 0.0) + m3
        temp_w = kwh if temp_weight_by == "energy" else m3
        if tr is not None:
            d["tr"].append((tr, temp_w))
        if tf is not None:
            d["tf"].append((tf, temp_w))
    today_s = today.isoformat()
    yesterday_s = (today - timedelta(days=1)).isoformat()
    cutoff_day = (today - timedelta(days=KEEP_DAYS)).isoformat()
    rows: list[dict[str, Any]] = []
    for day, agg in sorted(days.items()):
        if day >= today_s or agg["hours"] < 22.5:
            continue
        rows.append(
            {
                "date": day,
                "days": 1,
                "kwh": round(agg["kwh"], 4) if agg["kwh"] is not None else None,
                "m3": round(agg["m3"], 4) if agg["m3"] is not None else None,
                "temp_return": _weighted(agg["tr"]),
                "temp_forward": _weighted(agg["tf"]),
            }
        )

    # Persist and merge HeatingUtilisationService daily records across hourly syncs.
    util_store: dict[str, list[Any]] = {
        str(k): list(v)
        for k, v in (state.get("wattson_utilisations") or {}).items()
        if isinstance(v, list) and len(v) >= 4 and cutoff_day <= str(k) <= today_s
    }
    for u in utilisations or []:
        if not isinstance(u, dict) or not u.get("date"):
            continue
        u_day = str(u["date"])
        if cutoff_day <= u_day <= today_s:
            util_store[u_day] = [
                u.get("temp_forward"),
                u.get("temp_return"),
                u.get("temp_expected_return"),
                u.get("cooling"),
            ]
    util_store = {k: util_store[k] for k in sorted(util_store)}
    if util_store:
        state["wattson_utilisations"] = util_store
    else:
        state.pop("wattson_utilisations", None)

    util_by_day_all = {
        d: {
            "date": d,
            "temp_forward": vals[0],
            "temp_return": vals[1],
            "temp_expected_return": vals[2],
            "cooling": vals[3],
        }
        for d, vals in util_store.items()
        if d < today_s
    }
    if util_by_day_all:
        util_remaining = dict(util_by_day_all)
        for row in rows:
            u = util_remaining.pop(row["date"], None)
            if not u:
                continue
            # HeatingUtilisationService reads the meter's true volume/energy-weighted
            # E8/E9 registers, whereas consumption/recent TI/TO are top-of-hour spot
            # snapshots; prefer utilisations whenever present.
            if u.get("temp_return") is not None:
                row["temp_return"] = u["temp_return"]
            if u.get("temp_forward") is not None:
                row["temp_forward"] = u["temp_forward"]
            if u.get("temp_expected_return") is not None:
                row["temp_expected_return"] = u["temp_expected_return"]
            if u.get("cooling") is not None:
                row["cooling"] = u["cooling"]
        for day, u in sorted(util_remaining.items()):
            rows.append(
                {
                    "date": day,
                    "days": 1,
                    "kwh": None,
                    "m3": None,
                    "temp_return": u.get("temp_return"),
                    "temp_forward": u.get("temp_forward"),
                    "temp_expected_return": u.get("temp_expected_return"),
                    "cooling": u.get("cooling"),
                }
            )
        rows.sort(key=lambda r: r["date"])
    apply_daily_readings(state, rows, today, temp_weight_by=temp_weight_by)

    # If HeatingUtilisationService covers days in a year, anchor annual return,
    # forward, expected-return and cooling averages on those authoritative records
    # so older months of top-of-hour spot TI/TO do not skew the annual figures.
    if util_by_day_all:
        kwh_hist = state.get("daily_kwh_history") or {}
        m3_hist = state.get("daily_m3_history") or {}
        use_energy_w = temp_weight_by == "energy"
        w_map = (kwh_hist or m3_hist) if use_energy_w else (m3_hist or kwh_hist)
        rt_obj = dict(state.get("return_temp") or {})
        rt_ann = dict(rt_obj.get("annual") or {})
        fwd_ann = dict(rt_obj.get("forward_annual") or {})
        exp_ann = dict(rt_obj.get("expected_annual") or {})
        cool_obj = dict(state.get("cooling") or {})
        cool_ann = dict(cool_obj.get("annual") or {})
        for y in (today.year - 1, today.year):
            ys = str(y)
            u_ydays = [d for d in sorted(util_by_day_all) if d.startswith(f"{ys}-")]
            if not u_ydays:
                continue
            tr_pairs = [
                (float(util_by_day_all[d]["temp_return"]), w_map.get(d))
                for d in u_ydays
                if util_by_day_all[d].get("temp_return") is not None
            ]
            tf_pairs = [
                (float(util_by_day_all[d]["temp_forward"]), w_map.get(d))
                for d in u_ydays
                if util_by_day_all[d].get("temp_forward") is not None
            ]
            te_pairs = [
                (float(util_by_day_all[d]["temp_expected_return"]), w_map.get(d))
                for d in u_ydays
                if util_by_day_all[d].get("temp_expected_return") is not None
            ]
            c_pairs = [
                (float(util_by_day_all[d]["cooling"]), w_map.get(d))
                for d in u_ydays
                if util_by_day_all[d].get("cooling") is not None
            ]
            if tr_pairs:
                rt_ann[ys] = _weighted(tr_pairs)
            if tf_pairs:
                fwd_ann[ys] = _weighted(tf_pairs)
            if te_pairs:
                exp_ann[ys] = _weighted(te_pairs)
            if c_pairs:
                cool_ann[ys] = _weighted(c_pairs)
        rt_obj["annual"] = rt_ann
        if fwd_ann:
            rt_obj["forward_annual"] = fwd_ann
        if exp_ann:
            rt_obj["expected_annual"] = exp_ann
        state["return_temp"] = rt_obj
        if cool_ann:
            cool_obj["annual"] = cool_ann
            state["cooling"] = cool_obj

    # Fold trailing in-progress days (today, and yesterday right after midnight
    # while its final hours are still uploading) into live MTD/YTD totals without
    # polluting complete-day averages, correlations or latest_reading.
    partial_days: list[tuple[str, dict[str, Any]]] = []
    y_agg = days.get(yesterday_s)
    if y_agg and 0 < y_agg["hours"] < 22.5:
        partial_days.append((yesterday_s, y_agg))
    t_agg = days.get(today_s)
    if t_agg and t_agg["hours"] > 0:
        partial_days.append((today_s, t_agg))

    if partial_days:
        yr, mo = today.year, today.month
        cur_prefix = f"{yr}-{mo:02d}-"
        daily_obj = dict(state.get("daily") or {"month": f"{M_FULL[mo - 1]} {yr}", "days": {}, "total": None})
        complete_days_map = dict(daily_obj.get("days") or {})
        complete_vals = list(complete_days_map.values())
        merged_days_map = dict(complete_days_map)
        daily_m3_obj = dict(state.get("daily_m3") or {"month": f"{M_FULL[mo - 1]} {yr}", "total": None})
        m3_total = float(daily_m3_obj.get("total") or 0.0)
        has_m3_total = daily_m3_obj.get("total") is not None
        monthly_all = {k: dict(v) for k, v in (state.get("monthly") or {}).items() if isinstance(v, dict)}
        annual_all = dict(state.get("annual") or {})
        kwh_hist = state.get("daily_kwh_history") or {}
        first_hist_day = min(kwh_hist) if kwh_hist else partial_days[0][0]

        for p_day, p_agg in partial_days:
            p_yr_s = p_day[:4]
            p_mo = int(p_day[5:7])
            p_mk = M_KEYS[p_mo - 1]
            p_kwh = p_agg.get("kwh")
            p_m3 = p_agg.get("m3")
            if p_kwh is not None:
                if int(p_yr_s) >= yr - 1:
                    yr_bucket = monthly_all.setdefault(p_yr_s, {})
                    yr_bucket[p_mk] = _num(float(yr_bucket.get(p_mk, 0.0)) + float(p_kwh))
                    year_start = date(int(p_yr_s), 1, 1)
                    if date.fromisoformat(first_hist_day) <= year_start + timedelta(days=YEAR_START_SLACK_DAYS):
                        base_ann = sum(v for k, v in kwh_hist.items() if k.startswith(f"{p_yr_s}-"))
                        extra_ann = sum(
                             float(pa["kwh"])
                            for pd, pa in partial_days
                            if pd.startswith(f"{p_yr_s}-") and pa.get("kwh") is not None
                        )
                        annual_all[p_yr_s] = round(base_ann + extra_ann)
                if p_day.startswith(cur_prefix):
                    d_num = str(int(p_day[8:10]))
                    merged_days_map[d_num] = _num(float(p_kwh))
                    daily_obj["latest_date"] = p_day
                    daily_obj["latest_complete"] = False
            if p_m3 is not None and p_day.startswith(cur_prefix):
                m3_total += float(p_m3)
                has_m3_total = True

        if merged_days_map:
            all_vals = list(merged_days_map.values())
            stat_vals = complete_vals or all_vals
            daily_obj["days"] = merged_days_map
            daily_obj["total"] = round(sum(float(v) for v in all_vals), 2)
            daily_obj["gennemsnit"] = round(sum(float(v) for v in stat_vals) / len(stat_vals), 1)
            daily_obj["minimum"] = min(stat_vals)
            daily_obj["maksimum"] = max(stat_vals)
            state["daily"] = daily_obj
        if has_m3_total:
            daily_m3_obj["total"] = round(m3_total, 3)
            state["daily_m3"] = daily_m3_obj
        state["monthly"] = {y: monthly_all[y] for y in sorted(monthly_all) if int(y) >= yr - 1}
        state["annual"] = annual_all

    # 3. Hourly series (only when the data really is hourly).
    interval = parsed.interval_hours or meta.get("interval_hours")
    hourly = bool(store) and (interval or 1.0) <= 1.5
    hourly_kwh = [
        {"DateFrom": k, "Value": v[0], "IsComplete": True} for k, v in store.items() if v[0] is not None
    ]
    hourly_m3 = [
        {"DateFrom": k, "Value": v[1], "IsComplete": True} for k, v in store.items() if v[1] is not None
    ]
    temp_cut = datetime(today.year, today.month, today.day, tzinfo=CPH_TZ) - timedelta(days=HOURLY_TEMP_DAYS)
    hourly_temp = [
        {"DateFrom": k, "Value": v[3], "IsComplete": True}
        for k, v in store.items()
        if v[3] is not None and datetime.fromisoformat(k) >= temp_cut
    ]
    if hourly:
        if hourly_kwh:
            state["hourly_kwh"] = hourly_kwh
            state["daily_stat_kwh"] = []
        if hourly_m3:
            state["hourly_m3"] = hourly_m3
            state["daily_stat_m3"] = []
        state["hourly_kwh_points"] = len(hourly_kwh)
        state["hourly_temp"] = hourly_temp
        state["has_direct_temp"] = bool(hourly_temp)
        state["data_granularity"] = "hourly" if hourly_kwh else "daily"
        state["hourly"] = _hourly_profile(store, today) if hourly_kwh else {}
    else:
        state["hourly_kwh"] = []
        state["hourly_m3"] = []
        state["hourly_temp"] = []

    detected: set[str] = set()
    if (rows and any(r["kwh"] is not None for r in rows)) or (state.get("daily") or {}).get("total") is not None:
        detected.update({"daily", "monthly"})
    if hourly and (state.get("hourly") or {}).get("kwh"):
        detected.add("hourly")
    if any(v[1] is not None for v in store.values()):
        detected.add("volume")
    if any(v[3] is not None for v in store.values()) or _has_return_temp(state):
        detected.add("temperatures")
    if has_forward_temp(state):
        detected.add(CAP_FORWARD_TEMP)
    if has_expected_return(state):
        detected.add(CAP_EXPECTED_RETURN)
    if _has_cooling(state):
        detected.add(CAP_COOLING)
    wattson_units: list[dict[str, str]] = []
    if hourly_kwh or any(r.get("kwh") is not None for r in rows) or any(v[0] is not None for v in store.values()):
        wattson_units.append({"Name": "kWh"})
    if "volume" in detected:
        wattson_units.append({"Name": "m3"})
    if "temperatures" in detected or CAP_FORWARD_TEMP in detected or CAP_COOLING in detected:
        wattson_units.append({"Name": "°C"})
    state["available_units"] = wattson_units
    state["wattson"] = {
        **meta,
        "keys_seen": getattr(parsed, "keys_seen", []),
        "quality_seen": getattr(parsed, "quality_seen", {}),
        "energy_unit": getattr(parsed, "energy_unit", None),
        "interval_hours": interval,
        "skipped": getattr(parsed, "skipped", {}),
        "assumptions": getattr(parsed, "assumptions", []),
        "intervals_last_fetch": len(parsed.intervals),
        "stored_intervals": len(store),
        "utilisations_days": len(util_store),
        "detected": sorted(detected),
    }
    return state


def _hourly_profile(store: dict[str, list[Any]], today: date) -> dict[str, Any]:
    """Average 24-hour kWh profile over recent complete days (as the KMD card expects)."""
    by_day: dict[str, dict[int, float]] = {}
    # Return temperature per (day, hour), so the card can draw its "Retur °C"
    # line (it reads ``ret_temp``; without it only the axis is drawn).
    ret_by_day: dict[str, dict[int, float]] = {}
    first = (today - timedelta(days=PROFILE_DAYS)).isoformat()
    month_prefix = today.strftime("%Y-%m-")
    for start, values in store.items():
        kwh = values[0]
        if kwh is None:
            continue
        loc = datetime.fromisoformat(start).astimezone(CPH_TZ)
        day = loc.date().isoformat()
        if not (first <= day < today.isoformat()):
            continue
        by_day.setdefault(day, {})[loc.hour] = by_day.get(day, {}).get(loc.hour, 0.0) + kwh
        t_ret = values[3] if len(values) > 3 else None
        if t_ret is not None:
            ret_by_day.setdefault(day, {})[loc.hour] = t_ret
    complete = {d: h for d, h in by_day.items() if len(h) >= 23}
    month_days = {d: h for d, h in complete.items() if d.startswith(month_prefix)}
    use = month_days if len(month_days) >= 3 else complete
    if not use:
        return {}
    buckets: list[list[float]] = [[] for _ in range(24)]
    for hours in use.values():
        for hr, val in hours.items():
            buckets[hr].append(val)
    if not all(buckets):
        return {}
    label = (
        f"{M_KEYS[today.month - 1].lower()}-{today.year} MTD ({len(use)} dage)"
        if use is month_days
        else f"seneste {len(use)} dage"
    )
    profile: dict[str, Any] = {
        "period": label,
        "days_averaged": len(use),
        "kwh": [round(sum(b) / len(b), 2) for b in buckets],
    }
    ret_buckets: list[list[float]] = [[] for _ in range(24)]
    for day in use:
        for hr, val in ret_by_day.get(day, {}).items():
            ret_buckets[hr].append(val)
    if any(ret_buckets):
        profile["ret_temp"] = [round(sum(b) / len(b), 1) if b else None for b in ret_buckets]
    return profile
