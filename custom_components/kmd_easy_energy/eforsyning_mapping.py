"""Map normalised E|Forsyning readings into the coordinator's state format.

E|Forsyning delivers daily (reading-based) values, not hourly data. This
module fills the same keys the KMD backend fills (``daily``, ``monthly``,
``annual``, ``daily_kwh_history``, ``return_temp`` ...) and leaves the hourly
keys untouched/empty so sensors and the card show "unknown" instead of
invented values. Energy statistics are built from daily rows (one row per
day at local midnight) via ``daily_stat_kwh`` / ``daily_stat_m3``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .mapping_common import (
    CPH_TZ,
    KEEP_DAYS,
    M_FULL,
    M_KEYS,
    YEAR_START_SLACK_DAYS,
    apply_daily_readings,
    midnight_iso as _midnight_iso,
    num_fmt as _num,
    spread_daily_values as _spread,
    weighted_temp as _weighted_temp,
)

__all__ = [
    "CPH_TZ",
    "KEEP_DAYS",
    "M_FULL",
    "M_KEYS",
    "YEAR_START_SLACK_DAYS",
    "_midnight_iso",
    "_num",
    "_spread",
    "_weighted_temp",
    "apply_daily_readings",
    "apply_eforsyning_data",
]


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
