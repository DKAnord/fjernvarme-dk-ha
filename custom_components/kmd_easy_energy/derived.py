"""Pure derived metrics, KMD cooling parsing, and settlement engine."""

from __future__ import annotations

import calendar
from collections.abc import Callable, Mapping
from dataclasses import asdict
import datetime as dt_mod
from datetime import datetime
import math
import re
from typing import Any

from .cache_store import _is_num
from .capabilities import _has_cooling
from .const import (
    BACKEND_EFORSYNING,
    BACKEND_FORSYNINGONLINE,
    BACKEND_KMD,
    BACKEND_VERDO,
    BACKEND_WATTSON,
    BACKEND_WEBTOOLS,
    CONF_BONUS_TEMP,
    CONF_PENALTY_TEMP,
    CONF_PRICE_DKK_PER_KWH,
)
from .insights import (
    DK_TZ,
    MONTH_LABELS_DA,
    analyze_temp_consumption_correlation,
    cooling_motivation_dkk_per_kwh,
    cooling_motivation_status,
    daily_hdd_from_temps,
    daily_kwh_from_history,
    detect_abnormal_consumption,
    estimate_dhw_baseload_kwh_day,
    estimate_variable_costs,
    forecast_annual,
    hour_start_local,
    kwh_per_hdd,
    motivation_dkk_per_kwh,
    motivation_status,
    parse_iso_dt,
)
from .tariff import expected_return_from_forward_temp, resolve_tariff
from .utilities_catalog import cached_utilities, load_utilities
from .weather import M_FULL, M_KEYS


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def date_offset_months(day: dt_mod.date, months: int) -> dt_mod.date:
    """Shift a date by a whole number of months, keeping day=1 for the result."""
    year = day.year
    month = day.month + months
    while month <= 0:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return dt_mod.date(year, month, 1)


_COOLING_MONTH_NAMES: dict[str, str] = {
    "jan": "Jan",
    "januar": "Jan",
    "january": "Jan",
    "feb": "Feb",
    "februar": "Feb",
    "february": "Feb",
    "mar": "Mar",
    "marts": "Mar",
    "march": "Mar",
    "apr": "Apr",
    "april": "Apr",
    "maj": "Maj",
    "may": "Maj",
    "jun": "Jun",
    "juni": "Jun",
    "june": "Jun",
    "jul": "Jul",
    "juli": "Jul",
    "july": "Jul",
    "aug": "Aug",
    "august": "Aug",
    "sep": "Sep",
    "sept": "Sep",
    "september": "Sep",
    "okt": "Okt",
    "oktober": "Okt",
    "oct": "Okt",
    "october": "Okt",
    "nov": "Nov",
    "november": "Nov",
    "dec": "Dec",
    "december": "Dec",
}


def _cooling_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _parse_cooling_month_key(row: dict[str, Any]) -> str | None:
    """Resolve M_KEYS ('Jan'..'Dec') from a KMD CoolingData row."""
    for key in ("DateFrom", "Date"):
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        parsed = parse_iso_dt(raw)
        if parsed is not None:
            return M_KEYS[parsed.astimezone(DK_TZ).month - 1]
        m = re.match(r"^\d{4}-(\d{1,2})\b", raw)
        if m:
            mo = int(m.group(1))
            if 1 <= mo <= 12:
                return M_KEYS[mo - 1]

    period = str(row.get("Period") or "").strip().lower()
    if not period:
        return None
    if period.isdigit():
        mo = int(period)
        return M_KEYS[mo - 1] if 1 <= mo <= 12 else None
    m_ym = re.match(r"^\d{4}[-/](\d{1,2})\b", period)
    if m_ym:
        mo = int(m_ym.group(1))
        if 1 <= mo <= 12:
            return M_KEYS[mo - 1]
    m_my = re.match(r"^(\d{1,2})[-/]\d{4}$", period)
    if m_my:
        mo = int(m_my.group(1))
        if 1 <= mo <= 12:
            return M_KEYS[mo - 1]
    for tok in re.findall(r"[a-zæøå]+", period):
        if tok in _COOLING_MONTH_NAMES:
            return _COOLING_MONTH_NAMES[tok]
        if len(tok) >= 3 and tok[:3] in _COOLING_MONTH_NAMES:
            return _COOLING_MONTH_NAMES[tok[:3]]
    return None


def _parse_cooling_day_iso(row: dict[str, Any], yr: int, mo: int) -> str | None:
    """Resolve YYYY-MM-DD in Copenhagen local time from a daily KMD CoolingData row."""
    for key in ("DateFrom", "Date"):
        raw = str(row.get(key) or "").strip()
        if not raw:
            continue
        parsed = parse_iso_dt(raw)
        if parsed is not None:
            return parsed.astimezone(DK_TZ).date().isoformat()
        m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})\b", raw)
        if m_iso:
            try:
                return dt_mod.date(
                    int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
                ).isoformat()
            except ValueError:
                pass

    period = str(row.get("Period") or "").strip()
    if not period:
        return None
    m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})\b", period)
    if m_iso:
        try:
            return dt_mod.date(
                int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            ).isoformat()
        except ValueError:
            return None
    m_dmy = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", period)
    if m_dmy:
        try:
            return dt_mod.date(
                int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1))
            ).isoformat()
        except ValueError:
            return None
    m_dm = re.match(r"^(\d{1,2})[./](\d{1,2})\.?$", period)
    if m_dm:
        try:
            return dt_mod.date(yr, int(m_dm.group(2)), int(m_dm.group(1))).isoformat()
        except ValueError:
            return None
    m_day = re.match(r"^(\d{1,2})\.?$", period)
    if m_day:
        try:
            return dt_mod.date(yr, mo, int(m_day.group(1))).isoformat()
        except ValueError:
            return None
    return None


def _weighted_cooling_avg(
    month_vals: dict[str, float],
    flow_w: dict[str, float],
    energy_w: dict[str, float],
) -> float | None:
    if not month_vals:
        return None
    for weights in (flow_w, energy_w):
        if all(weights.get(mk, 0.0) > 0.0 for mk in month_vals):
            total_w = sum(weights[mk] for mk in month_vals)
            return round(sum(val * weights[mk] for mk, val in month_vals.items()) / total_w, 1)
    for weights in (flow_w, energy_w):
        paired = [(val, weights[mk]) for mk, val in month_vals.items() if weights.get(mk, 0.0) > 0.0]
        if paired:
            total_w = sum(w for _, w in paired)
            return round(sum(v * w for v, w in paired) / total_w, 1)
    return round(sum(month_vals.values()) / len(month_vals), 1)


def _apply_kmd_cooling_monthly(
    state: dict[str, Any], yr: int, mo: int, payload: dict[str, Any] | None
) -> dict[str, int]:
    """Extract monthly DegreesOut (return °C), DegreesIn (supply °C) & Flow (m³)."""
    rows = (payload or {}).get("CoolingData") or []
    if not isinstance(rows, list):
        return {"monthly_rt": 0, "monthly_fwd": 0, "monthly_flow": 0}

    rt_monthly: dict[str, float] = {}
    fwd_monthly: dict[str, float] = {}
    cool_monthly: dict[str, float] = {}
    flow_monthly: dict[str, float] = {}
    energy_monthly: dict[str, float] = {}

    for row in rows:
        if not isinstance(row, dict):
            continue
        mk = _parse_cooling_month_key(row)
        if not mk:
            continue
        deg_out = _cooling_float(row.get("DegreesOut"))
        valid_out = deg_out is not None and 5.0 <= deg_out <= 95.0
        if valid_out:
            rt_monthly[mk] = round(deg_out, 1)
        deg_in = _cooling_float(row.get("DegreesIn"))
        valid_in = (
            deg_in is not None
            and 20.0 <= deg_in <= 130.0
            and (not valid_out or deg_in > deg_out)
        )
        if valid_in:
            fwd_monthly[mk] = round(deg_in, 1)
        if valid_out and valid_in and deg_in > deg_out:
            cool_monthly[mk] = round(deg_in - deg_out, 1)
        flow = _cooling_float(row.get("Flow"))
        if flow is not None and flow > 0.0:
            flow_monthly[mk] = round(flow, 2)
        energy = _cooling_float(row.get("Energy"))
        if energy is not None and energy > 0.0:
            energy_monthly[mk] = energy

    yr_s = str(yr)
    rt_dict = dict(state.get("return_temp") or {})
    if rt_monthly:
        rt_dict[f"monthly_{yr_s}"] = rt_monthly
        ann_rt = _weighted_cooling_avg(rt_monthly, flow_monthly, energy_monthly)
        if ann_rt is not None:
            ann_map = dict(rt_dict.get("annual") or {})
            ann_map[yr_s] = ann_rt
            rt_dict["annual"] = ann_map
    if fwd_monthly:
        rt_dict[f"forward_monthly_{yr_s}"] = fwd_monthly
        ann_fwd = _weighted_cooling_avg(fwd_monthly, flow_monthly, energy_monthly)
        if ann_fwd is not None:
            fwd_map = dict(rt_dict.get("forward_annual") or {})
            fwd_map[yr_s] = ann_fwd
            rt_dict["forward_annual"] = fwd_map
    if rt_monthly or fwd_monthly:
        state["return_temp"] = rt_dict

    if cool_monthly:
        cool_dict = dict(state.get("cooling") or {})
        cool_dict[f"monthly_{yr_s}"] = cool_monthly
        ann_cool = _weighted_cooling_avg(cool_monthly, flow_monthly, energy_monthly)
        if ann_cool is not None:
            c_ann_map = dict(cool_dict.get("annual") or {})
            c_ann_map[yr_s] = ann_cool
            cool_dict["annual"] = c_ann_map
        state["cooling"] = cool_dict

    if flow_monthly:
        mon_m3 = dict(state.get("monthly_m3") or {})
        mon_m3[yr_s] = dict(flow_monthly)
        state["monthly_m3"] = mon_m3

    cur_mk = M_KEYS[mo - 1]
    if (
        cur_mk in flow_monthly
        and not state.get("hourly_m3")
        and (
            not state.get("daily_m3_history")
            or (state.get("daily_m3") or {}).get("source") == "kmd_cooling"
        )
    ):
        state["daily_m3"] = {
            "month": f"{M_FULL[mo - 1]} {yr}",
            "total": round(flow_monthly[cur_mk], 2),
            "source": "kmd_cooling",
        }

    return {
        "monthly_rt": len(rt_monthly),
        "monthly_fwd": len(fwd_monthly),
        "monthly_flow": len(flow_monthly),
    }


def _apply_kmd_cooling_daily(
    state: dict[str, Any],
    yr: int,
    mo: int,
    payload: dict[str, Any] | None,
    *,
    populate_m3: bool,
) -> int:
    """Extract daily DegreesOut, DegreesIn and optional Flow (m³) for the current month."""
    rows = (payload or {}).get("CoolingData") or []
    if not isinstance(rows, list):
        return 0

    daily_rt = dict(state.get("daily_return_temp") or {})
    daily_fwd = dict(state.get("daily_forward_temp") or {})
    daily_cool = dict(state.get("daily_cooling") or {})
    daily_m3 = dict(state.get("daily_m3_history") or {})
    month_prefix = f"{yr:04d}-{mo:02d}-"
    cur_month_flows: dict[str, float] = {}
    cur_month_cool: dict[str, float] = {}
    latest_day: str | None = None
    latest_rt: float | None = None
    latest_fwd: float | None = None
    latest_cool: float | None = None
    count = 0

    for row in rows:
        if not isinstance(row, dict):
            continue
        day_iso = _parse_cooling_day_iso(row, yr, mo)
        if not day_iso:
            continue
        row_used = False
        deg_out = _cooling_float(row.get("DegreesOut"))
        valid_out = deg_out is not None and 5.0 <= deg_out <= 95.0
        if valid_out:
            daily_rt[day_iso] = round(deg_out, 1)
            row_used = True
        deg_in = _cooling_float(row.get("DegreesIn"))
        valid_in = (
            deg_in is not None
            and 20.0 <= deg_in <= 130.0
            and (not valid_out or deg_in > deg_out)
        )
        if valid_in:
            daily_fwd[day_iso] = round(deg_in, 1)
            row_used = True
        if valid_out and valid_in and deg_in > deg_out:
            c_val = round(deg_in - deg_out, 2)
            daily_cool[day_iso] = c_val
            if day_iso.startswith(month_prefix):
                cur_month_cool[str(int(day_iso[8:10]))] = round(c_val, 1)
        if populate_m3:
            flow = _cooling_float(row.get("Flow"))
            if flow is not None and flow > 0.0:
                flow_v = round(flow, 3)
                daily_m3[day_iso] = flow_v
                if day_iso.startswith(month_prefix):
                    cur_month_flows[day_iso] = flow_v
                row_used = True
        if row_used:
            count += 1
            if (valid_out or valid_in) and (latest_day is None or day_iso >= latest_day):
                latest_day = day_iso
                if valid_out:
                    latest_rt = round(deg_out, 1)
                if valid_in:
                    latest_fwd = round(deg_in, 1)
                latest_cool = (
                    round(deg_in - deg_out, 1)
                    if (valid_out and valid_in and deg_in > deg_out)
                    else None
                )

    if daily_rt:
        state["daily_return_temp"] = daily_rt
    if daily_fwd:
        state["daily_forward_temp"] = daily_fwd
    if daily_cool:
        state["daily_cooling"] = daily_cool
        cool_dict = dict(state.get("cooling") or {})
        if cur_month_cool:
            cool_dict["daily_days"] = {
                **dict(cool_dict.get("daily_days") or {}),
                **cur_month_cool,
            }
        if latest_cool is not None and latest_day is not None:
            cool_dict["latest"] = latest_cool
            cool_dict["latest_date"] = latest_day
        state["cooling"] = cool_dict
    if populate_m3 and daily_m3:
        state["daily_m3_history"] = daily_m3
        if cur_month_flows:
            state["daily_m3"] = {
                "month": f"{M_FULL[mo - 1]} {yr}",
                "total": round(sum(cur_month_flows.values()), 2),
                "source": "kmd_cooling",
            }
    if latest_day is not None and (latest_rt is not None or latest_fwd is not None):
        latest_obj = dict(state.get("latest_reading") or {})
        latest_obj["date"] = latest_day
        if latest_rt is not None:
            latest_obj["temp_return"] = latest_rt
        if latest_fwd is not None:
            latest_obj["temp_forward"] = latest_fwd
        if latest_cool is not None:
            latest_obj["cooling"] = latest_cool
        state["latest_reading"] = latest_obj

    return count


def _populate_return_temp_from_hourly(state: dict[str, Any], yr: int) -> None:
    """Aggregate complete KMD hourly_temp points into monthly/annual return_temp."""
    series = state.get("hourly_temp") or []
    if not isinstance(series, list) or not series:
        return
    by_month: dict[str, list[float]] = {}
    for pt in series:
        if not isinstance(pt, dict) or not pt.get("IsComplete"):
            continue
        val = _cooling_float(pt.get("Value"))
        if val is None or not (5.0 <= val <= 95.0):
            continue
        parsed = parse_iso_dt(str(pt.get("DateFrom") or ""))
        if parsed is None:
            continue
        loc = hour_start_local(parsed)
        if loc.year != yr:
            continue
        by_month.setdefault(M_KEYS[loc.month - 1], []).append(val)
    if not by_month:
        return
    yr_s = str(yr)
    rt_monthly = {mk: round(sum(vs) / len(vs), 1) for mk, vs in by_month.items()}
    all_vals = [v for vs in by_month.values() for v in vs]
    rt_dict = dict(state.get("return_temp") or {})
    rt_dict[f"monthly_{yr_s}"] = rt_monthly
    ann_map = dict(rt_dict.get("annual") or {})
    ann_map[yr_s] = round(sum(all_vals) / len(all_vals), 1)
    rt_dict["annual"] = ann_map
    state["return_temp"] = rt_dict


# ---------------------------------------------------------------------------
# Pure derived helpers (settlement, temperatures, volume, enrichment)
# ---------------------------------------------------------------------------


def opt_num(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
        return float(val)
    return None


def parse_any_date(raw: Any) -> dt_mod.date | None:
    if not raw:
        return None
    text = str(raw).strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        try:
            return dt_mod.date.fromisoformat(text[:10])
        except ValueError:
            pass
    match = re.match(r"^(\d{2})[-.](\d{2})[-.](\d{4})", text)
    if match:
        try:
            return dt_mod.date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
        except ValueError:
            pass
    return None


def is_calendar_year_period(
    period: Any,
    settlement_period: Mapping[str, Any] | None,
    year: int,
) -> bool:
    """Return True when the settlement period matches 01.01.<year> - 31.12.<year>."""
    if isinstance(period, str):
        parts = [p.strip() for p in period.split(" - ")]
        if (
            len(parts) == 2
            and parts[0] == f"01.01.{year}"
            and parts[1] == f"31.12.{year}"
        ):
            return True
    if isinstance(settlement_period, Mapping):
        sp_start = parse_any_date(settlement_period.get("DateFrom"))
        sp_end = parse_any_date(settlement_period.get("DateTo"))
        if sp_start == dt_mod.date(year, 1, 1) and sp_end == dt_mod.date(year, 12, 31):
            return True
    return False


def parse_daily_month_start(
    daily_obj: Mapping[str, Any] | None, today: dt_mod.date
) -> dt_mod.date:
    if isinstance(daily_obj, Mapping):
        latest_d = parse_any_date(daily_obj.get("latest_date"))
        if latest_d is not None:
            return latest_d.replace(day=1)
        raw_mon = str(daily_obj.get("month") or "").strip()
        parts = raw_mon.split()
        if len(parts) >= 2 and parts[-1].isdigit():
            yr = int(parts[-1])
            mon_low = parts[0].lower()
            for idx, (full_name, short_name) in enumerate(zip(M_FULL, M_KEYS), start=1):
                if mon_low in (full_name.lower(), short_name.lower()):
                    return dt_mod.date(yr, idx, 1)
    return today.replace(day=1)


def latest_complete_reading_date(
    state: Mapping[str, Any],
    daily_kwh: Mapping[dt_mod.date, float],
    today: dt_mod.date,
) -> dt_mod.date:
    year_days = [d for d in daily_kwh if d.year == today.year and d <= today]
    if year_days:
        latest = max(year_days)
        daily_obj = state.get("daily")
        if (
            isinstance(daily_obj, Mapping)
            and daily_obj.get("latest_complete") is False
            and str(daily_obj.get("latest_date") or "")[:10] == latest.isoformat()
            and latest > dt_mod.date(today.year, 1, 1)
        ):
            latest = latest - dt_mod.timedelta(days=1)
        return latest
    monthly_cur = (state.get("monthly") or {}).get(str(today.year))
    if isinstance(monthly_cur, Mapping):
        for m_idx in range(12, 0, -1):
            val = monthly_cur.get(M_KEYS[m_idx - 1])
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                dim = calendar.monthrange(today.year, m_idx)[1]
                return min(dt_mod.date(today.year, m_idx, dim), today)
    return today


def expected_return_temp_from_state(state: dict[str, Any], year: int) -> float | None:
    """Best available expected return temperature from E|Forsyning (Forv_Retur)."""
    exp_ann = ((state.get("return_temp") or {}).get("expected_annual") or {}).get(str(year))
    if isinstance(exp_ann, (int, float)) and not isinstance(exp_ann, bool) and exp_ann > 0:
        return round(float(exp_ann), 1)
    latest_exp = (state.get("latest_reading") or {}).get("temp_expected_return")
    if isinstance(latest_exp, (int, float)) and not isinstance(latest_exp, bool) and latest_exp > 0:
        return round(float(latest_exp), 1)
    return None


def forward_temp_series_from_state(
    state: dict[str, Any],
    year: int,
    *,
    temp_weight_by: str = "volume",
) -> tuple[float | None, dict[str, float]]:
    """Annual and monthly weighted supply temperatures from cache or Watts On intervals."""
    yr_s = str(year)
    rt = state.get("return_temp") or {}
    ann_val = (rt.get("forward_annual") or {}).get(yr_s)
    mon_val = rt.get(f"forward_monthly_{yr_s}")
    if (
        isinstance(ann_val, (int, float))
        and not isinstance(ann_val, bool)
        and ann_val > 0
        and isinstance(mon_val, dict)
        and mon_val
    ):
        return round(float(ann_val), 1), {
            str(k): float(v)
            for k, v in mon_val.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0
        }

    daily_fwd = state.get("daily_forward_temp") or {}
    if not daily_fwd and isinstance(state.get("wattson_hours"), dict):
        by_day: dict[str, list[tuple[float, float | None]]] = {}
        for iso_k, vals in state["wattson_hours"].items():
            if not isinstance(vals, list) or len(vals) < 3 or vals[2] is None:
                continue
            try:
                tf = float(vals[2])
            except (TypeError, ValueError):
                continue
            if tf <= 0:
                continue
            w = (
                float(vals[1])
                if (len(vals) > 1 and isinstance(vals[1], (int, float)) and vals[1] > 0)
                else None
            )
            by_day.setdefault(str(iso_k)[:10], []).append((tf, w))
        daily_fwd = {}
        for day_s, pairs in by_day.items():
            num = sum(t * w for t, w in pairs if w)
            den = sum(w for _, w in pairs if w)
            daily_fwd[day_s] = (
                round(num / den, 2)
                if den > 0
                else round(sum(t for t, _ in pairs) / len(pairs), 2)
            )

    daily_m3 = state.get("daily_m3_history") or {}
    daily_kwh = state.get("daily_kwh_history") or {}
    weights = (
        (daily_kwh if daily_kwh else daily_m3)
        if temp_weight_by == "energy"
        else (daily_m3 if daily_m3 else daily_kwh)
    )

    def _wavg(days: list[str]) -> float | None:
        num = den = 0.0
        plain: list[float] = []
        for d in days:
            raw_t = daily_fwd.get(d)
            if not isinstance(raw_t, (int, float)) or isinstance(raw_t, bool) or raw_t <= 0:
                continue
            t = float(raw_t)
            plain.append(t)
            w = weights.get(d)
            if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
                num += t * float(w)
                den += float(w)
        if den > 0:
            return round(num / den, 1)
        return round(sum(plain) / len(plain), 1) if plain else None

    ydays = [d for d in sorted(daily_fwd) if str(d).startswith(f"{yr_s}-")]
    computed_ann = _wavg(ydays)
    computed_mon: dict[str, float] = {}
    for m in range(1, 13):
        mdays = [d for d in ydays if int(str(d)[5:7]) == m]
        mavg = _wavg(mdays)
        if mavg is not None:
            computed_mon[MONTH_LABELS_DA[m - 1]] = mavg

    if computed_ann is None and isinstance(ann_val, (int, float)) and ann_val > 0:
        computed_ann = round(float(ann_val), 1)
    if computed_ann is None:
        latest_fwd = (state.get("latest_reading") or {}).get("temp_forward")
        if isinstance(latest_fwd, (int, float)) and not isinstance(latest_fwd, bool) and latest_fwd > 0:
            computed_ann = round(float(latest_fwd), 1)
    return computed_ann, computed_mon


def portal_fixed_inputs_from_state(
    state: Mapping[str, Any],
) -> tuple[float | None, float | None]:
    """Extract automatic BBR area and annual fixed fee from portal data (e.g. E|Forsyning)."""
    bm = state.get("benchmark")
    portal_area_m2: float | None = None
    if isinstance(bm, Mapping):
        raw_area = bm.get("area_m2")
        if isinstance(raw_area, (int, float)) and not isinstance(raw_area, bool) and float(raw_area) > 0:
            portal_area_m2 = round(float(raw_area), 1)

    portal_annual_fixed_dkk: float | None = None
    ef_node = state.get("eforsyning")
    if isinstance(ef_node, Mapping):
        ef_summary = ef_node.get("billing_summary")
        if isinstance(ef_summary, Mapping):
            raw_fixed_ex = ef_summary.get("fixed_ex_vat_dkk")
            if (
                isinstance(raw_fixed_ex, (int, float))
                and not isinstance(raw_fixed_ex, bool)
                and float(raw_fixed_ex) > 0
            ):
                full_year = True
                ym = ef_node.get("year_marker")
                if isinstance(ym, Mapping):
                    s_raw = str(ym.get("start") or "")[:10]
                    e_raw = str(ym.get("end") or "")[:10]
                    if s_raw and e_raw:
                        try:
                            span_days = (
                                dt_mod.date.fromisoformat(e_raw)
                                - dt_mod.date.fromisoformat(s_raw)
                            ).days + 1
                            if span_days < 330:
                                full_year = False
                        except ValueError:
                            pass
                if full_year:
                    vat_mult = 1.25
                    raw_vat = ef_summary.get("vat_dkk")
                    raw_tot_ex = ef_summary.get("total_ex_vat_dkk")
                    if (
                        isinstance(raw_vat, (int, float))
                        and not isinstance(raw_vat, bool)
                        and isinstance(raw_tot_ex, (int, float))
                        and not isinstance(raw_tot_ex, bool)
                        and float(raw_tot_ex) > 0
                    ):
                        ratio = float(raw_vat) / float(raw_tot_ex)
                        if 0.20 <= ratio <= 0.30:
                            vat_mult = 1.0 + ratio
                    portal_annual_fixed_dkk = round(float(raw_fixed_ex) * vat_mult, 2)

    return portal_area_m2, portal_annual_fixed_dkk


def build_settlement(
    state: Mapping[str, Any],
    tariff: Any,
    *,
    user_overrode_price: bool,
    today: dt_mod.date,
) -> dict[str, Any]:
    """Compute expected year-end settlement balance against aconto."""
    ef_node = state.get("eforsyning")
    ef_raw = ef_node.get("billing_summary") if isinstance(ef_node, Mapping) else None
    ef_summary = ef_raw if isinstance(ef_raw, Mapping) else {}
    ym = ef_node.get("year_marker") if isinstance(ef_node, Mapping) else {}
    if not isinstance(ym, Mapping):
        ym = {}
    cost_est = state.get("cost_estimate")
    cost_map = cost_est if isinstance(cost_est, Mapping) else {}

    manual_aconto = opt_num(getattr(tariff, "aconto_dkk_per_year", None))
    if manual_aconto is not None and manual_aconto <= 0:
        manual_aconto = None

    ef_rem = opt_num(ef_summary.get("remaining_dkk"))
    ef_tot = opt_num(ef_summary.get("expected_total_dkk"))
    ef_aconto_tot = opt_num(ef_summary.get("aconto_total_dkk"))
    ef_aconto_paid = opt_num(ef_summary.get("aconto_paid_dkk"))
    ef_aconto_upcoming = opt_num(ef_summary.get("aconto_upcoming_dkk"))

    expected_total_dkk: float | None = None
    aconto_total_dkk: float | None = None
    aconto_paid_dkk: float | None = None
    aconto_upcoming_dkk: float | None = None
    excludes_fixed_fees = False
    excludes_m3_cost = bool(cost_map.get("excludes_m3_cost", False))
    source = ""
    period: str | None = None
    period_basis: str | None = None
    period_days_elapsed: int | None = None
    early_period = False
    subannual_billing_period: str | None = None

    if manual_aconto is None and ef_rem is not None:
        remaining_dkk = round(ef_rem, 2)
        expected_total_dkk = round(ef_tot, 2) if ef_tot is not None else None
        aconto_total_dkk = round(ef_aconto_tot, 2) if ef_aconto_tot is not None else None
        aconto_paid_dkk = round(ef_aconto_paid, 2) if ef_aconto_paid is not None else None
        aconto_upcoming_dkk = (
            round(ef_aconto_upcoming, 2) if ef_aconto_upcoming is not None else None
        )
        excludes_fixed_fees = False
        source = "eforsyning"
    elif manual_aconto is not None and ef_tot is not None and not user_overrode_price:
        expected_total_dkk = round(ef_tot, 2)
        aconto_total_dkk = round(manual_aconto, 2)
        remaining_dkk = round(expected_total_dkk - aconto_total_dkk, 2)
        aconto_paid_dkk = round(ef_aconto_paid, 2) if ef_aconto_paid is not None else None
        aconto_upcoming_dkk = (
            round(ef_aconto_upcoming, 2) if ef_aconto_upcoming is not None else None
        )
        excludes_fixed_fees = False
        source = "eforsyning_manual_aconto"
    elif manual_aconto is not None:
        excludes_fixed_fees = bool(cost_map.get("excludes_fixed_fees", True))
        fc_dkk = opt_num(cost_map.get("forecast_annual_dkk"))
        if excludes_fixed_fees or excludes_m3_cost or fc_dkk is None:
            return {
                "status": (
                    "incomplete_fixed_fees"
                    if excludes_fixed_fees
                    else ("incomplete_m3_cost" if excludes_m3_cost else "unavailable")
                ),
                "blocked_reason": (
                    "missing_fixed_fees"
                    if excludes_fixed_fees
                    else ("missing_m3_volume" if excludes_m3_cost else "missing_forecast")
                ),
                "aconto_total_dkk": round(manual_aconto, 2),
                "excludes_fixed_fees": excludes_fixed_fees,
                "excludes_m3_cost": excludes_m3_cost,
                "source": "manual_aconto_blocked",
            }
        expected_total_dkk = round(fc_dkk, 2)
        aconto_total_dkk = round(manual_aconto, 2)
        remaining_dkk = round(expected_total_dkk - aconto_total_dkk, 2)
        if ef_aconto_paid is not None:
            aconto_paid_dkk = round(ef_aconto_paid, 2)
        aconto_upcoming_dkk = (
            round(ef_aconto_upcoming, 2) if ef_aconto_upcoming is not None else None
        )
        source = "manual_aconto"
        period_basis = "calendar_year"
        period = f"01.01.{today.year} - 31.12.{today.year}"
        sp = state.get("settlement_period")
        if isinstance(sp, Mapping):
            sp_start = parse_any_date(sp.get("DateFrom"))
            sp_end = parse_any_date(sp.get("DateTo"))
            if sp_start is not None and sp_end is not None and (sp_end - sp_start).days < 330:
                subannual_billing_period = f"{sp_start:%d.%m.%Y} - {sp_end:%d.%m.%Y}"
    else:
        return {}

    if source in ("eforsyning", "eforsyning_manual_aconto"):
        period_basis = "utility_year"
        ym_start = parse_any_date(ym.get("aarsmaerke_start"))
        ym_end = parse_any_date(ym.get("aarsmaerke_slut"))
        if ym_start is not None and ym_end is not None:
            period = f"{ym_start:%d.%m.%Y} - {ym_end:%d.%m.%Y}"
            period_days_elapsed = max(0, (min(today, ym_end) - ym_start).days)
            early_period = period_days_elapsed < 30

    status = "credit" if remaining_dkk < -50 else ("debit" if remaining_dkk > 50 else "balanced")
    ytd_cost_dkk = opt_num(cost_map.get("ytd_dkk"))
    ytd_vs_paid_dkk = (
        round(ytd_cost_dkk - aconto_paid_dkk, 2)
        if (not excludes_fixed_fees and ytd_cost_dkk is not None and aconto_paid_dkk is not None)
        else None
    )
    energy_ytd_kwh = opt_num(ef_summary.get("energy_ytd_kwh"))
    if energy_ytd_kwh is None:
        energy_ytd_kwh = opt_num((state.get("annual") or {}).get(str(today.year)))
    energy_forecast_kwh = opt_num(ef_summary.get("energy_forecast_kwh"))
    if energy_forecast_kwh is None:
        energy_forecast_kwh = opt_num(cost_map.get("forecast_annual_kwh"))

    return {
        "remaining_dkk": remaining_dkk,
        "status": status,
        "expected_total_dkk": expected_total_dkk,
        "aconto_total_dkk": aconto_total_dkk,
        "aconto_paid_dkk": aconto_paid_dkk,
        "aconto_upcoming_dkk": aconto_upcoming_dkk,
        "ytd_cost_dkk": round(ytd_cost_dkk, 2) if ytd_cost_dkk is not None else None,
        "ytd_vs_paid_dkk": ytd_vs_paid_dkk,
        "energy_ytd_kwh": energy_ytd_kwh,
        "energy_forecast_kwh": energy_forecast_kwh,
        "excludes_fixed_fees": excludes_fixed_fees,
        "excludes_m3_cost": excludes_m3_cost,
        "source": source,
        "period": period,
        "period_basis": period_basis,
        "period_days_elapsed": period_days_elapsed,
        "early_period": early_period,
        "subannual_billing_period": subannual_billing_period,
    }


def _backfill_cooling_from_temps(
    state: dict[str, Any],
    *,
    backend: str,
    today: dt_mod.date,
    temp_weighting: str,
) -> None:
    """Pre-upgrade cache backfill for cooling (ΔT = forward - return) when available."""
    if backend not in (BACKEND_EFORSYNING, BACKEND_KMD, BACKEND_WATTSON) or _has_cooling(state):
        return
    raw_dfwd = state.get("daily_forward_temp") or {}
    raw_dret = state.get("daily_return_temp") or {}
    derived_cool: dict[str, float] = {}
    for d_iso, f_val in raw_dfwd.items():
        r_val = raw_dret.get(d_iso)
        if _is_num(f_val) and _is_num(r_val) and 0.0 < float(r_val) < float(f_val) < 150.0:
            derived_cool[str(d_iso)] = round(float(f_val) - float(r_val), 2)
    if derived_cool:
        derived_cool = dict(sorted(derived_cool.items()))
        state["daily_cooling"] = derived_cool
        w_map = (
            (state.get("daily_kwh_history") or state.get("daily_m3_history") or {})
            if temp_weighting == "energy"
            else (state.get("daily_m3_history") or state.get("daily_kwh_history") or {})
        )

        def _cool_wavg(c_days: list[str]) -> float | None:
            num = den = 0.0
            plain: list[float] = []
            for c_d in c_days:
                c_v = derived_cool.get(c_d)
                if c_v is None or c_v <= 0:
                    continue
                plain.append(c_v)
                c_w = w_map.get(c_d)
                if _is_num(c_w) and float(c_w) > 0:
                    num += c_v * float(c_w)
                    den += float(c_w)
            if den > 0:
                return round(num / den, 1)
            return round(sum(plain) / len(plain), 1) if plain else None

        cool_state: dict[str, Any] = {}
        cool_ann: dict[str, float] = {}
        for y in (today.year - 1, today.year):
            ys = str(y)
            c_ydays = [d for d in derived_cool if d.startswith(f"{ys}-")]
            c_yavg = _cool_wavg(c_ydays)
            if c_yavg is not None:
                cool_ann[ys] = c_yavg
            c_months: dict[str, float] = {}
            for m_idx in range(1, 13):
                c_mdays = [d for d in c_ydays if int(d[5:7]) == m_idx]
                c_mavg = _cool_wavg(c_mdays)
                if c_mavg is not None:
                    c_months[M_KEYS[m_idx - 1]] = c_mavg
            if c_months:
                cool_state[f"monthly_{ys}"] = c_months
        if cool_ann:
            cool_state["annual"] = cool_ann
        last_c_day = max(derived_cool)
        cool_state["latest"] = round(derived_cool[last_c_day], 1)
        cool_state["latest_date"] = last_c_day
        state["cooling"] = cool_state
    elif isinstance(state.get("return_temp"), Mapping):
        rt_map = state["return_temp"]
        cool_state = {}
        cool_ann = {}
        for y in (today.year - 1, today.year):
            ys = str(y)
            fm_map = rt_map.get(f"forward_monthly_{ys}") or {}
            rm_map = rt_map.get(f"monthly_{ys}") or {}
            c_months = {}
            if isinstance(fm_map, Mapping) and isinstance(rm_map, Mapping):
                for mk in M_KEYS:
                    fv = fm_map.get(mk)
                    rv = rm_map.get(mk)
                    if _is_num(fv) and _is_num(rv) and 0.0 < float(rv) < float(fv) < 150.0:
                        c_months[mk] = round(float(fv) - float(rv), 1)
            if c_months:
                cool_state[f"monthly_{ys}"] = c_months
            fa = (rt_map.get("forward_annual") or {}).get(ys)
            ra = (rt_map.get("annual") or {}).get(ys)
            if _is_num(fa) and _is_num(ra) and 0.0 < float(ra) < float(fa) < 150.0:
                cool_ann[ys] = round(float(fa) - float(ra), 1)
            elif c_months:
                cool_ann[ys] = round(sum(c_months.values()) / len(c_months), 1)
        if cool_ann:
            cool_state["annual"] = cool_ann
        if cool_state:
            state["cooling"] = cool_state


def _enrich_volume_series(
    state: dict[str, Any],
    *,
    backend: str,
    today: dt_mod.date,
    daily_month_start: dt_mod.date,
    partial_day_iso: str | None,
) -> tuple[dict[str, float], dict[str, float], dict[str, float], float | None]:
    """Build daily/monthly m³ volume summaries and update ``daily_m3``."""
    yr_s = str(today.year)
    today_iso = today.isoformat()

    daily_m3_by_iso: dict[str, float] = {}
    for k, v in (state.get("daily_m3_history") or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) >= 0:
            daily_m3_by_iso[str(k)[:10]] = float(v)
    hourly_m3_daily: dict[str, float] = {}
    hourly_m3_hours: dict[str, set[int]] = {}
    for pt in state.get("hourly_m3") or []:
        if not isinstance(pt, Mapping) or not pt.get("IsComplete"):
            continue
        val = pt.get("Value")
        if not isinstance(val, (int, float)) or isinstance(val, bool) or float(val) < 0:
            continue
        parsed_m3_dt = parse_iso_dt(str(pt.get("DateFrom") or ""))
        if parsed_m3_dt is None:
            continue
        loc_m3 = hour_start_local(parsed_m3_dt)
        d_iso = loc_m3.date().isoformat()
        hourly_m3_daily[d_iso] = hourly_m3_daily.get(d_iso, 0.0) + float(val)
        hourly_m3_hours.setdefault(d_iso, set()).add(loc_m3.hour)
    for d_iso, d_val in hourly_m3_daily.items():
        daily_m3_by_iso.setdefault(d_iso, round(d_val, 3))

    complete_daily_m3_by_iso: dict[str, float] = {}
    for k, v in (state.get("daily_m3_history") or {}).items():
        d_iso = str(k)[:10]
        if (
            isinstance(v, (int, float))
            and not isinstance(v, bool)
            and float(v) >= 0
            and d_iso < today_iso
            and (not partial_day_iso or d_iso != partial_day_iso)
        ):
            complete_daily_m3_by_iso[d_iso] = float(v)
    for d_iso, d_val in hourly_m3_daily.items():
        if (
            d_iso < today_iso
            and (not partial_day_iso or d_iso != partial_day_iso)
            and len(hourly_m3_hours.get(d_iso) or ()) >= 10
        ):
            complete_daily_m3_by_iso.setdefault(d_iso, round(d_val, 3))

    m3_prefix = daily_month_start.strftime("%Y-%m-")
    m3_month_label = f"{M_FULL[daily_month_start.month - 1]} {daily_month_start.year}"
    complete_m3_month_days = {
        str(int(d_iso[8:10])): round(val, 3)
        for d_iso, val in sorted(complete_daily_m3_by_iso.items())
        if d_iso.startswith(m3_prefix)
    }
    cur_month_hourly_m3_total = (
        round(
            sum(val for d_iso, val in hourly_m3_daily.items() if d_iso.startswith(m3_prefix)),
            3,
        )
        if any(d_iso.startswith(m3_prefix) for d_iso in hourly_m3_daily)
        else None
    )
    dm3 = dict(state.get("daily_m3") or {})
    is_kmd_hourly_m3 = (
        backend == BACKEND_KMD
        and bool(hourly_m3_daily)
        and dm3.get("source") != "kmd_cooling"
    )
    if is_kmd_hourly_m3:
        if complete_m3_month_days or cur_month_hourly_m3_total is not None:
            new_dm3: dict[str, Any] = {
                "month": m3_month_label,
                "total": (
                    cur_month_hourly_m3_total
                    if cur_month_hourly_m3_total is not None
                    else round(sum(complete_m3_month_days.values()), 3)
                ),
                "source": "hourly_m3",
            }
            if complete_m3_month_days:
                new_dm3["days"] = complete_m3_month_days
                new_dm3["latest_date"] = max(
                    d for d in complete_daily_m3_by_iso if d.startswith(m3_prefix)
                )
            state["daily_m3"] = new_dm3
        elif dm3.get("month") != m3_month_label:
            state["daily_m3"] = {
                "month": m3_month_label,
                "total": None,
                "source": "hourly_m3",
            }
    elif complete_m3_month_days:
        if not dm3.get("days"):
            dm3["days"] = complete_m3_month_days
            dm3.setdefault("month", m3_month_label)
            dm3.setdefault(
                "latest_date",
                max(d for d in complete_daily_m3_by_iso if d.startswith(m3_prefix)),
            )
            if dm3.get("total") is None:
                dm3["total"] = round(sum(complete_m3_month_days.values()), 3)
            state["daily_m3"] = dm3

    monthly_m3_cur: dict[str, float] = {}
    raw_mon_m3 = (state.get("monthly_m3") or {}).get(yr_s)
    if isinstance(raw_mon_m3, Mapping):
        for mk, mv in raw_mon_m3.items():
            if isinstance(mv, (int, float)) and not isinstance(mv, bool) and float(mv) >= 0:
                monthly_m3_cur[str(mk)] = float(mv)
    daily_m3_mon_sums: dict[str, float] = {}
    for d_iso, d_val in daily_m3_by_iso.items():
        if not d_iso.startswith(f"{yr_s}-"):
            continue
        try:
            m_idx = int(d_iso[5:7])
            mk = M_KEYS[m_idx - 1]
        except (ValueError, IndexError):
            continue
        daily_m3_mon_sums[mk] = daily_m3_mon_sums.get(mk, 0.0) + d_val
    for mk, m_sum in daily_m3_mon_sums.items():
        monthly_m3_cur.setdefault(mk, round(m_sum, 3))
    cur_m_m3 = (state.get("daily_m3") or {}).get("total")
    current_month_m3 = (
        float(cur_m_m3)
        if isinstance(cur_m_m3, (int, float)) and not isinstance(cur_m_m3, bool) and float(cur_m_m3) >= 0
        else monthly_m3_cur.get(M_KEYS[today.month - 1])
    )
    if current_month_m3 is not None:
        monthly_m3_cur.setdefault(M_KEYS[today.month - 1], current_month_m3)

    return daily_m3_by_iso, complete_daily_m3_by_iso, monthly_m3_cur, current_month_m3


def _enrich_latest_reading_and_daily_maps(
    state: dict[str, Any],
    *,
    daily_kwh: Mapping[dt_mod.date, float],
    complete_daily_m3_by_iso: Mapping[str, float],
    today_iso: str,
    partial_day_iso: str | None,
    daily_month_start: dt_mod.date,
    expected_return_auto: bool,
    exp_daily: Mapping[str, float] | None,
) -> None:
    """Backfill latest_reading and current-month daily temp/cooling maps."""
    kwh_complete_by_iso = {
        d.isoformat(): v
        for d, v in daily_kwh.items()
        if d.isoformat() < today_iso and (not partial_day_iso or d.isoformat() != partial_day_iso)
    }
    latest_complete_iso = max(kwh_complete_by_iso) if kwh_complete_by_iso else None
    latest_obj = dict(state.get("latest_reading") or {})
    if latest_obj.get("kwh") is None:
        ref_d = latest_obj.get("date")
        if ref_d and ref_d in kwh_complete_by_iso:
            latest_obj["kwh"] = round(kwh_complete_by_iso[ref_d], 2)
        elif latest_complete_iso is not None:
            latest_obj["kwh"] = round(kwh_complete_by_iso[latest_complete_iso], 2)
            latest_obj.setdefault("date", latest_complete_iso)
    if latest_obj.get("m3") is None and complete_daily_m3_by_iso:
        ref_d = latest_obj.get("date") or latest_complete_iso
        if ref_d and ref_d in complete_daily_m3_by_iso:
            latest_obj["m3"] = round(complete_daily_m3_by_iso[ref_d], 3)
        else:
            m3_d = max(complete_daily_m3_by_iso)
            latest_obj["m3"] = round(complete_daily_m3_by_iso[m3_d], 3)
            if latest_obj.get("date") and m3_d != latest_obj["date"]:
                latest_obj["m3_date"] = m3_d
            elif not latest_obj.get("date"):
                latest_obj["date"] = m3_d
    if latest_obj.get("cooling") is None:
        cool_latest = (state.get("cooling") or {}).get("latest")
        if _is_num(cool_latest) and float(cool_latest) > 0:
            latest_obj["cooling"] = round(float(cool_latest), 1)
    if latest_obj.get("temp_expected_return") is None and expected_return_auto and exp_daily:
        exp_d = latest_obj.get("date")
        if exp_d and _is_num(exp_daily.get(exp_d)) and float(exp_daily[exp_d]) > 0:
            latest_obj["temp_expected_return"] = round(float(exp_daily[exp_d]), 1)
    if latest_obj:
        state["latest_reading"] = latest_obj

    m_pfx = daily_month_start.strftime("%Y-%m-")
    rt_cur = dict(state.get("return_temp") or {})
    rt_changed = False
    for src_map, dst_key in (
        (state.get("daily_return_temp"), "daily_return"),
        (state.get("daily_forward_temp"), "daily_forward"),
        (
            state.get("daily_expected_return_temp") or (exp_daily if expected_return_auto else None),
            "daily_expected",
        ),
    ):
        if not isinstance(src_map, Mapping) or rt_cur.get(dst_key):
            continue
        sub = {
            str(int(k[8:10])): round(float(v), 1)
            for k, v in sorted(src_map.items())
            if str(k).startswith(m_pfx)
            and _is_num(v)
            and float(v) > 0
            and str(k)[:10] < today_iso
            and (not partial_day_iso or str(k)[:10] != partial_day_iso)
        }
        if sub:
            rt_cur[dst_key] = sub
            rt_changed = True
    if rt_changed:
        state["return_temp"] = rt_cur

    daily_cool_map = state.get("daily_cooling")
    if isinstance(daily_cool_map, Mapping) and not (state.get("cooling") or {}).get("daily_days"):
        cool_sub = {
            str(int(k[8:10])): round(float(v), 1)
            for k, v in sorted(daily_cool_map.items())
            if str(k).startswith(m_pfx)
            and _is_num(v)
            and 0.0 < float(v) < 150.0
            and str(k)[:10] < today_iso
            and (not partial_day_iso or str(k)[:10] != partial_day_iso)
        }
        if cool_sub:
            cool_cur = dict(state.get("cooling") or {})
            cool_cur["daily_days"] = cool_sub
            state["cooling"] = cool_cur


def enrich_derived(
    state: dict[str, Any],
    *,
    entry: Any,
    backend: str,
    today: dt_mod.date,
    opt_fn: Callable[[str, Any], Any],
    outdoor_temp_summary_fn: Callable[[dict[str, Any]], dict[str, Any]],
    entity_capabilities_fn: Callable[[Mapping[str, Any]], frozenset[str]],
    effective_capabilities_fn: Callable[[dict[str, Any]], list[str]],
    utilities: list[dict[str, Any]] | None = None,
) -> None:
    """Attach tariff, motivation, forecast, settlement, and leak flags to state."""
    utilities_for_prices = utilities if utilities is not None else cached_utilities()
    if utilities_for_prices is None:
        utilities_for_prices = load_utilities()

    temp_weighting = resolve_tariff(
        entry, today=today, utilities=utilities_for_prices
    ).temp_weighting
    ef_expected_rt = expected_return_temp_from_state(state, today.year)
    portal_area_m2, portal_annual_fixed_dkk = portal_fixed_inputs_from_state(state)
    meter_fwd_annual, meter_fwd_monthly = forward_temp_series_from_state(
        state, today.year, temp_weight_by=temp_weighting
    )
    if meter_fwd_annual is not None or meter_fwd_monthly:
        rt_dict = dict(state.get("return_temp") or {})
        if meter_fwd_annual is not None:
            fwd_ann = dict(rt_dict.get("forward_annual") or {})
            fwd_ann[str(today.year)] = meter_fwd_annual
            rt_dict["forward_annual"] = fwd_ann
        if meter_fwd_monthly:
            rt_dict[f"forward_monthly_{today.year}"] = meter_fwd_monthly
        state["return_temp"] = rt_dict

    tariff = resolve_tariff(
        entry,
        today=today,
        utilities=utilities_for_prices,
        expected_return_temp=ef_expected_rt,
        forward_temp=meter_fwd_annual,
        portal_area_m2=portal_area_m2,
        portal_annual_fixed_fee_dkk=portal_annual_fixed_dkk,
    )
    state["tariff"] = asdict(tariff)
    state["bonus_temp"] = tariff.bonus_temp
    state["penalty_temp"] = tariff.penalty_temp
    state["forward_temp"] = tariff.forward_temp
    state["forward_temp_source"] = tariff.forward_temp_source

    raw_b = entry.options.get(CONF_BONUS_TEMP)
    if raw_b is None:
        raw_b = entry.data.get(CONF_BONUS_TEMP)
    raw_p = entry.options.get(CONF_PENALTY_TEMP)
    if raw_p is None:
        raw_p = entry.data.get(CONF_PENALTY_TEMP)
    user_overrode_rt = False
    for raw_v in (raw_b, raw_p):
        try:
            if raw_v is not None and float(raw_v) > 0:
                user_overrode_rt = True
        except (TypeError, ValueError):
            pass

    if tariff.disable_motivation:
        expected_rt: float | None = None
        expected_return_auto = False
        state["expected_return_temp"] = None
        state["expected_return_auto"] = False
        if isinstance(state.get("return_temp"), dict):
            rt_dict = dict(state["return_temp"])
            rt_dict.pop(f"expected_monthly_{today.year}", None)
            rt_dict.pop("thresholds", None)
            state["return_temp"] = rt_dict
        if isinstance(state.get("cooling"), dict):
            cool_copy = dict(state["cooling"])
            cool_copy.pop("low_limit", None)
            cool_copy.pop("high_limit", None)
            cool_copy.pop("penalty_type", None)
            state["cooling"] = cool_copy
    else:
        dyn_expected_rt: float | None = None
        if tariff.expected_return_by_forward_temp and tariff.forward_temp is not None:
            dyn_expected_rt = expected_return_from_forward_temp(
                tariff.forward_temp, tariff.expected_return_by_forward_temp
            )
        expected_rt = (
            dyn_expected_rt
            if (tariff.forward_temp_source == "manual" and dyn_expected_rt is not None)
            else (ef_expected_rt if ef_expected_rt is not None else dyn_expected_rt)
        )
        state["expected_return_temp"] = expected_rt
        expected_return_auto = bool(
            expected_rt is not None
            and not user_overrode_rt
            and tariff.forward_temp_source != "manual"
        )
        state["expected_return_auto"] = expected_return_auto

        if (
            ef_expected_rt is None
            and tariff.expected_return_by_forward_temp
            and tariff.forward_temp_source == "meter"
            and meter_fwd_monthly
            and not user_overrode_rt
        ):
            dyn_monthly: dict[str, float] = {}
            for m_lbl, m_fwd in meter_fwd_monthly.items():
                val = expected_return_from_forward_temp(
                    m_fwd, tariff.expected_return_by_forward_temp
                )
                if val is not None:
                    dyn_monthly[m_lbl] = val
            if dyn_monthly:
                rt_dict = dict(state.get("return_temp") or {})
                rt_dict[f"expected_monthly_{today.year}"] = dyn_monthly
                state["return_temp"] = rt_dict
        elif (
            ef_expected_rt is None
            and not state.get("daily_expected_return_temp")
            and isinstance(state.get("return_temp"), dict)
            and (tariff.forward_temp_source == "manual" or user_overrode_rt)
        ):
            rt_dict = dict(state.get("return_temp") or {})
            rt_dict.pop(f"expected_monthly_{today.year}", None)
            state["return_temp"] = rt_dict

    exp_monthly = (
        (state.get("return_temp") or {}).get(f"expected_monthly_{today.year}")
        if expected_return_auto
        else None
    )
    state["energy_price_dkk_per_kwh"] = tariff.price_dkk_per_kwh
    state["volume_price_dkk_per_m3"] = tariff.price_dkk_per_m3

    rt_ann = (state.get("return_temp") or {}).get("annual") or {}
    yr_s = str(today.year)
    raw_ann_rt = rt_ann.get(yr_s)
    annual_return_temp: float | None = (
        float(raw_ann_rt)
        if isinstance(raw_ann_rt, (int, float))
        and not isinstance(raw_ann_rt, bool)
        and float(raw_ann_rt) > 0
        else None
    )

    return_temp: float | None = None
    if state.get("has_direct_temp") and backend != BACKEND_WATTSON:
        series = state.get("hourly_temp") or []
        complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
        if complete:
            return_temp = float(complete[-1]["Value"])
    if return_temp is None and state.get("latest_reading"):
        latest_rt = (state.get("latest_reading") or {}).get("temp_return")
        if isinstance(latest_rt, (int, float)) and latest_rt > 0:
            return_temp = float(latest_rt)
    if return_temp is None and annual_return_temp is not None:
        return_temp = annual_return_temp
    if return_temp is None and state.get("has_direct_temp"):
        series = state.get("hourly_temp") or []
        complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
        if complete:
            return_temp = float(complete[-1]["Value"])

    motivation_ref_temp = annual_return_temp if annual_return_temp is not None else return_temp
    state["motivation_return_temp"] = (
        round(motivation_ref_temp, 1) if motivation_ref_temp is not None else None
    )
    state["motivation_return_temp_basis"] = (
        "annual"
        if annual_return_temp is not None
        else ("current" if return_temp is not None else None)
    )

    max_adj = (
        (tariff.price_dkk_per_kwh * tariff.motivation_max_pct / 100.0)
        if (tariff.price_dkk_per_kwh and tariff.motivation_max_pct)
        else None
    )

    _backfill_cooling_from_temps(
        state, backend=backend, today=today, temp_weighting=temp_weighting
    )

    cool_dict = state.get("cooling") if isinstance(state.get("cooling"), Mapping) else {}
    raw_ann_cool = (cool_dict.get("annual") or {}).get(yr_s) if isinstance(cool_dict.get("annual"), Mapping) else None
    annual_cooling_c = (
        float(raw_ann_cool)
        if isinstance(raw_ann_cool, (int, float)) and not isinstance(raw_ann_cool, bool) and float(raw_ann_cool) > 0
        else None
    )
    raw_cur_cool = (state.get("latest_reading") or {}).get("cooling")
    if not (isinstance(raw_cur_cool, (int, float)) and not isinstance(raw_cur_cool, bool) and float(raw_cur_cool) > 0):
        raw_cur_cool = cool_dict.get("latest")
    current_cooling_c = (
        float(raw_cur_cool)
        if isinstance(raw_cur_cool, (int, float)) and not isinstance(raw_cur_cool, bool) and float(raw_cur_cool) > 0
        else annual_cooling_c
    )
    cooling_ref = annual_cooling_c if annual_cooling_c is not None else current_cooling_c

    if tariff.motivation_mode == "cooling":
        if isinstance(state.get("cooling"), dict) and state["cooling"]:
            cool_mut = state["cooling"]
            if cool_mut.get("low_limit") is None:
                tier_top = max(
                    (
                        float(t["below_c"])
                        for t in (tariff.cooling_tiers or ())
                        if isinstance(t, Mapping) and _is_num(t.get("below_c")) and float(t["below_c"]) > 0
                    ),
                    default=0.0,
                )
                eff_low = tariff.cooling_min_temp or (tier_top if tier_top > 0 else None)
                if eff_low is not None:
                    cool_mut["low_limit"] = round(float(eff_low), 1)
            if (
                cool_mut.get("high_limit") is None
                and tariff.motivation_bonus
                and tariff.cooling_bonus_temp is not None
            ):
                cool_mut["high_limit"] = round(float(tariff.cooling_bonus_temp), 1)
            if not cool_mut.get("penalty_type"):
                cool_mut["penalty_type"] = "cooling"
        state["motivation_status"] = cooling_motivation_status(
            cooling_ref,
            bonus_min_c=tariff.cooling_bonus_temp,
            penalty_max_c=tariff.cooling_min_temp,
            allow_bonus=tariff.motivation_bonus,
            tiers=tariff.cooling_tiers,
        )
        state["motivation_dkk_per_kwh"] = cooling_motivation_dkk_per_kwh(
            cooling_ref,
            bonus_min_c=tariff.cooling_bonus_temp,
            penalty_max_c=tariff.cooling_min_temp,
            rate=tariff.motivation_dkk_per_kwh_per_k,
            max_dkk_per_kwh=max_adj,
            allow_bonus=tariff.motivation_bonus,
            bonus_rate=tariff.motivation_bonus_dkk_per_kwh_per_k,
            penalty_rate=tariff.motivation_penalty_dkk_per_kwh_per_k,
            tiers=tariff.cooling_tiers,
            base_price=tariff.price_dkk_per_kwh,
        )
    elif tariff.motivation_mode is None:
        state["motivation_status"] = None
        state["motivation_dkk_per_kwh"] = None
    else:
        state["motivation_status"] = motivation_status(
            motivation_ref_temp,
            tariff.bonus_temp,
            tariff.penalty_temp,
            allow_bonus=tariff.motivation_bonus,
        )
        state["motivation_dkk_per_kwh"] = motivation_dkk_per_kwh(
            motivation_ref_temp,
            tariff.bonus_temp,
            tariff.penalty_temp,
            tariff.motivation_dkk_per_kwh_per_k,
            max_dkk_per_kwh=max_adj,
            allow_bonus=tariff.motivation_bonus,
            bonus_rate=tariff.motivation_bonus_dkk_per_kwh_per_k,
            penalty_rate=tariff.motivation_penalty_dkk_per_kwh_per_k,
        )

    exp_daily: dict[str, float] | None = None
    if expected_return_auto:
        raw_exp_daily = state.get("daily_expected_return_temp")
        if isinstance(raw_exp_daily, dict) and raw_exp_daily:
            exp_daily = raw_exp_daily
        elif (
            tariff.expected_return_by_forward_temp
            and tariff.forward_temp_source == "meter"
            and isinstance(state.get("daily_forward_temp"), dict)
        ):
            built_exp: dict[str, float] = {}
            for day_s, fwd_v in state["daily_forward_temp"].items():
                if not str(day_s).startswith(f"{yr_s}-"):
                    continue
                exp_v = expected_return_from_forward_temp(
                    fwd_v, tariff.expected_return_by_forward_temp
                )
                if exp_v is not None:
                    built_exp[str(day_s)] = exp_v
            if built_exp:
                exp_daily = built_exp

    daily_month_start = parse_daily_month_start(state.get("daily"), today)
    daily_obj_cur = state.get("daily") or {}
    partial_day_iso: str | None = None
    if daily_obj_cur.get("latest_complete") is False and daily_obj_cur.get("latest_date"):
        partial_day_iso = str(daily_obj_cur["latest_date"])[:10]
    today_iso = today.isoformat()

    daily_kwh = daily_kwh_from_history(
        state.get("daily_kwh_history"),
        (state.get("daily") or {}).get("days"),
        daily_month_start,
    )
    weather = state.get("weather") or {}
    daily_hdd = daily_hdd_from_temps(weather.get("daily_temp"))
    state["daily_hdd"] = {d.isoformat(): v for d, v in daily_hdd.items()}

    forecast_as_of = latest_complete_reading_date(state, daily_kwh, today)
    insights = dict(state.get("insights") or {})
    dhw_baseload_day = estimate_dhw_baseload_kwh_day(daily_kwh, daily_hdd)
    window_kwh_hdd = kwh_per_hdd(
        daily_kwh,
        daily_hdd,
        end=min(today - dt_mod.timedelta(days=1), forecast_as_of),
        baseload_kwh_day=dhw_baseload_day,
    )
    yearly = insights.get("kwh_per_hdd") or {}
    if isinstance(yearly, dict) and yearly:
        latest_year = yearly.get(str(today.year)) or yearly.get(str(today.year - 1))
    else:
        latest_year = None
    kph = window_kwh_hdd or (float(latest_year) if latest_year is not None else None)
    ytd = (state.get("annual") or {}).get(str(today.year))
    if ytd is None:
        ytd_sum = sum(v for d, v in daily_kwh.items() if d.year == today.year)
        ytd = round(ytd_sum, 2) if ytd_sum else None
    forecast = forecast_annual(
        ytd,
        kph,
        tariff.normal_hdd_year,
        forecast_as_of,
        baseload_kwh_day=dhw_baseload_day,
    )
    forecast["as_of_date"] = forecast_as_of.isoformat()
    state["degree_day"] = forecast

    fc_obj = state.get("forecast")
    if backend == BACKEND_KMD and isinstance(fc_obj, dict):
        kmd_actual = fc_obj.get("kmd_actual_kwh")
        if not (
            isinstance(kmd_actual, (int, float))
            and not isinstance(kmd_actual, bool)
            and float(kmd_actual) > 0
        ):
            raw_fc_exp = fc_obj.get("expected_kwh")
            if (
                isinstance(raw_fc_exp, (int, float))
                and not isinstance(raw_fc_exp, bool)
                and float(raw_fc_exp) > 0
            ):
                kmd_actual = round(float(raw_fc_exp))
                fc_obj["kmd_actual_kwh"] = kmd_actual
        dd_fc = forecast.get("forecast_annual_kwh")
        use_degree_day = (
            is_calendar_year_period(
                fc_obj.get("period"), state.get("settlement_period"), today.year
            )
            and forecast_as_of.year == today.year
            and isinstance(ytd, (int, float))
            and not isinstance(ytd, bool)
            and float(ytd) > 0
            and isinstance(dd_fc, (int, float))
            and not isinstance(dd_fc, bool)
            and float(dd_fc) > 0
        )
        if use_degree_day:
            fc_obj["expected_kwh"] = round(float(dd_fc))
            fc_obj["source"] = "degree_day"
        else:
            if (
                isinstance(kmd_actual, (int, float))
                and not isinstance(kmd_actual, bool)
                and float(kmd_actual) > 0
            ):
                fc_obj["expected_kwh"] = round(float(kmd_actual))
            fc_obj["source"] = "kmd"

    ef_summary = (state.get("eforsyning") or {}).get("billing_summary")
    if not isinstance(ef_summary, Mapping):
        ef_summary = {}

    forecast_kwh = forecast.get("forecast_annual_kwh")
    if forecast_kwh is None:
        raw_expected = (state.get("forecast") or {}).get("expected_kwh")
        if isinstance(raw_expected, (int, float)) and not isinstance(raw_expected, bool) and raw_expected > 0:
            forecast_kwh = float(raw_expected)
    if forecast_kwh is None:
        raw_ef_fc = ef_summary.get("energy_forecast_kwh")
        if isinstance(raw_ef_fc, (int, float)) and not isinstance(raw_ef_fc, bool) and raw_ef_fc > 0:
            forecast_kwh = float(raw_ef_fc)

    daily_m3_by_iso, complete_daily_m3_by_iso, monthly_m3_cur, current_month_m3 = (
        _enrich_volume_series(
            state,
            backend=backend,
            today=today,
            daily_month_start=daily_month_start,
            partial_day_iso=partial_day_iso,
        )
    )

    monthly_base_prices: dict[str, float] = {}
    for m_idx, mk in enumerate(M_KEYS, start=1):
        m_tariff = resolve_tariff(
            entry,
            today=dt_mod.date(today.year, m_idx, 15),
            utilities=utilities_for_prices,
        )
        if m_tariff.price_dkk_per_kwh is not None and m_tariff.price_dkk_per_kwh > 0:
            monthly_base_prices[mk] = m_tariff.price_dkk_per_kwh

    state["cost_estimate"] = estimate_variable_costs(
        price_dkk_per_kwh=tariff.price_dkk_per_kwh,
        bonus_temp=None if tariff.disable_motivation else tariff.bonus_temp,
        penalty_temp=None if tariff.disable_motivation else tariff.penalty_temp,
        motivation_rate=None if tariff.disable_motivation else tariff.motivation_dkk_per_kwh_per_k,
        current_return_temp=return_temp,
        daily=state.get("daily"),
        monthly_cur_year=(state.get("monthly") or {}).get(str(today.year)),
        return_temp_monthly=(state.get("return_temp") or {}).get(f"monthly_{today.year}"),
        today=today,
        max_pct=None if tariff.disable_motivation else tariff.motivation_max_pct,
        expected_return_monthly=None if tariff.disable_motivation else exp_monthly,
        allow_bonus=False if tariff.disable_motivation else tariff.motivation_bonus,
        annual_fixed_fee_dkk=tariff.annual_fixed_fee_dkk,
        forecast_annual_kwh=forecast_kwh,
        bonus_rate=None if tariff.disable_motivation else tariff.motivation_bonus_dkk_per_kwh_per_k,
        penalty_rate=None if tariff.disable_motivation else tariff.motivation_penalty_dkk_per_kwh_per_k,
        annual_return_temp=annual_return_temp,
        daily_return_temp=state.get("daily_return_temp"),
        expected_return_daily=None if tariff.disable_motivation else exp_daily,
        price_dkk_per_m3=tariff.price_dkk_per_m3,
        daily_m3_by_iso=daily_m3_by_iso or None,
        monthly_m3_cur_year=monthly_m3_cur or None,
        current_month_m3=current_month_m3,
        monthly_base_prices=monthly_base_prices or None,
        fixed_fees_complete=tariff.fixed_fees_complete,
        motivation_mode=None if tariff.disable_motivation else tariff.motivation_mode,
        current_cooling_c=current_cooling_c,
        annual_cooling_c=annual_cooling_c,
        cooling_monthly=(state.get("cooling") or {}).get(f"monthly_{today.year}"),
        daily_cooling=state.get("daily_cooling"),
        cooling_min_temp=None if tariff.disable_motivation else tariff.cooling_min_temp,
        cooling_bonus_temp=None if tariff.disable_motivation else tariff.cooling_bonus_temp,
        cooling_tiers=None if tariff.disable_motivation else tariff.cooling_tiers,
        neutral_band_above_k=0.0 if tariff.disable_motivation else tariff.neutral_band_above_k,
        neutral_band_below_k=0.0 if tariff.disable_motivation else tariff.neutral_band_below_k,
    )
    if state["cost_estimate"].get("forecast_annual_dkk") is not None:
        state["degree_day"]["forecast_annual_dkk"] = float(
            state["cost_estimate"]["forecast_annual_dkk"]
        )
    elif forecast.get("forecast_annual_kwh") is not None and tariff.price_dkk_per_kwh:
        state["degree_day"]["forecast_annual_dkk"] = round(
            float(forecast["forecast_annual_kwh"]) * tariff.price_dkk_per_kwh
            + tariff.annual_fixed_fee_dkk,
            0,
        )

    raw_price_opt = opt_fn(CONF_PRICE_DKK_PER_KWH, None)
    user_overrode_price = False
    try:
        if raw_price_opt is not None and raw_price_opt != "" and float(raw_price_opt) > 0:
            user_overrode_price = True
    except (TypeError, ValueError):
        pass
    state["settlement"] = build_settlement(
        state, tariff, user_overrode_price=user_overrode_price, today=today
    )

    target = today - dt_mod.timedelta(days=1)
    daily_obj = state.get("daily") or {}
    if daily_obj.get("latest_date") and daily_obj.get("latest_complete"):
        try:
            latest = dt_mod.date.fromisoformat(str(daily_obj["latest_date"])[:10])
            if latest < today:
                target = latest
        except ValueError:
            pass

    _enrich_latest_reading_and_daily_maps(
        state,
        daily_kwh=daily_kwh,
        complete_daily_m3_by_iso=complete_daily_m3_by_iso,
        today_iso=today_iso,
        partial_day_iso=partial_day_iso,
        daily_month_start=daily_month_start,
        expected_return_auto=expected_return_auto,
        exp_daily=exp_daily,
    )

    raw_daily_temp = weather.get("daily_temp")
    corr = analyze_temp_consumption_correlation(
        daily_kwh,
        raw_daily_temp,
        today=today,
        partial_day_iso=partial_day_iso,
        price_dkk_per_kwh=tariff.price_dkk_per_kwh,
    )
    ins = dict(state.get("insights") or {})
    if corr:
        ins["daily_temp_corr"] = corr
        state["insights"] = ins
    elif "daily_temp_corr" in ins:
        ins.pop("daily_temp_corr", None)
        state["insights"] = ins

    target_temp_c: float | None = None
    if isinstance(raw_daily_temp, Mapping):
        raw_tt = raw_daily_temp.get(target.isoformat())
        if raw_tt is None and target in raw_daily_temp:
            raw_tt = raw_daily_temp[target]
        if _is_num(raw_tt) and -40.0 <= float(raw_tt) <= 45.0:
            target_temp_c = float(raw_tt)

    baseline_sig: Mapping[str, Any] | None = None
    if target_temp_c is not None and daily_kwh:
        if target in daily_kwh and len(daily_kwh) > 10:
            prior_corr = analyze_temp_consumption_correlation(
                {d: v for d, v in daily_kwh.items() if d != target},
                raw_daily_temp,
                today=today,
                partial_day_iso=partial_day_iso,
                price_dkk_per_kwh=tariff.price_dkk_per_kwh,
            )
            if prior_corr.get("reliable") is True:
                baseline_sig = prior_corr
        if baseline_sig is None and corr.get("reliable") is True:
            baseline_sig = corr

    state["abnormal_consumption"] = detect_abnormal_consumption(
        daily_kwh,
        daily_hdd,
        target,
        heating_signature=baseline_sig,
        target_temp_c=target_temp_c,
    )

    outdoor = outdoor_temp_summary_fn(state)
    state["outdoor_temp"] = outdoor
    state["temp_source"] = outdoor.get("source")
    state["backend_capabilities"] = sorted(entity_capabilities_fn(state))
    state["capabilities"] = effective_capabilities_fn(state)
    if not state.get("available_units") and backend in (
        BACKEND_WATTSON,
        BACKEND_EFORSYNING,
        BACKEND_WEBTOOLS,
        BACKEND_VERDO,
        BACKEND_FORSYNINGONLINE,
    ):
        caps = set(state.get("capabilities") or ())
        inferred_units: list[dict[str, str]] = []
        if (
            caps & {"hourly", "daily", "monthly"}
            or state.get("hourly_kwh")
            or state.get("daily_kwh_history")
        ):
            inferred_units.append({"Name": "kWh"})
        if "volume" in caps:
            inferred_units.append({"Name": "m3"})
        if "temperatures" in caps or "cooling" in caps:
            inferred_units.append({"Name": "°C"})
        if inferred_units:
            state["available_units"] = inferred_units
