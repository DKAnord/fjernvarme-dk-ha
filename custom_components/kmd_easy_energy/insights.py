"""Pure helpers for tariffs, hourly statistics, motivation, forecasts and leak detection."""

from __future__ import annotations

import calendar
import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from statistics import mean, pstdev
from typing import Any
from zoneinfo import ZoneInfo

DK_TZ = ZoneInfo("Europe/Copenhagen")

STATUS_BONUS = "bonus"
STATUS_NEUTRAL = "neutral"
STATUS_PENALTY = "penalty"

# Approximate share of annual HDD17 by calendar month for a Danish climate.
# Used only when a full normal-year curve is not available; user-adjustable
# normal_hdd_year is the scale. Shares sum to 1.0.
_HDD_MONTH_SHARE = {
    1: 0.16,
    2: 0.14,
    3: 0.12,
    4: 0.08,
    5: 0.04,
    6: 0.02,
    7: 0.01,
    8: 0.02,
    9: 0.05,
    10: 0.09,
    11: 0.13,
    12: 0.14,
}

# Default annual HDD17 for Aarhus-area (user-adjustable estimate, not an official DMI normal).
DEFAULT_NORMAL_HDD_YEAR = 3100.0


def copenhagen_today(now: datetime | None = None) -> date:
    """Return today's date in Europe/Copenhagen."""
    if now is None:
        now = datetime.now(tz=DK_TZ)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=DK_TZ)
    return now.astimezone(DK_TZ).date()


def parse_iso_dt(value: str | None) -> datetime | None:
    """Parse an API ISO timestamp to an aware datetime (UTC if the input was naive Z/naive)."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=DK_TZ)
    return parsed


def hour_start_local(dt: datetime) -> datetime:
    """Floor to the local (Copenhagen) hour start, keeping tzinfo."""
    local = dt.astimezone(DK_TZ)
    return local.replace(minute=0, second=0, microsecond=0)


def hour_start_utc(dt: datetime) -> datetime:
    """Floor to the UTC hour start (unambiguous across PEP 495 DST fall-back)."""
    return dt.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


def _finite_float(val: Any) -> float | None:
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        fval = float(val)
        if math.isfinite(fval):
            return fval
    return None


def compact_hourly_point(item: dict[str, Any], *, factor: float = 1.0) -> dict[str, Any] | None:
    """Keep only the fields needed to rebuild Energy statistics."""
    date_from = item.get("DateFrom")
    if not date_from:
        return None
    val = item.get("Value")
    if val is not None:
        fval = _finite_float(val)
        if fval is None:
            return None
        val = round(fval * factor, 4) if factor != 1.0 else val
    return {
        "DateFrom": date_from,
        "Value": val,
        "IsComplete": bool(item.get("IsComplete")),
    }


def merge_hourly_points(*series: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate hourly points by parsed UTC timestamp, preferring complete rows.

    KMD can deliver an hour as a *complete* ``0`` (typically 00-01 local time)
    and only later return the real reading. A later complete, positive value
    therefore replaces a cached zero; a later zero never replaces a reading.
    """
    by_key: dict[tuple[int, Any], dict[str, Any]] = {}
    for group in series:
        for raw in group:
            point = compact_hourly_point(raw) if not (
                "DateFrom" in raw and set(raw) <= {"DateFrom", "Value", "IsComplete"}
            ) else {
                "DateFrom": raw["DateFrom"],
                "Value": raw.get("Value"),
                "IsComplete": bool(raw.get("IsComplete")),
            }
            if not point or not point["DateFrom"]:
                continue
            raw_val = point.get("Value")
            if raw_val is not None and _finite_float(raw_val) is None:
                continue
            raw_df = str(point["DateFrom"])
            parsed = parse_iso_dt(raw_df)
            key: tuple[int, Any] = (
                (0, parsed.astimezone(timezone.utc)) if parsed is not None else (1, raw_df)
            )
            existing = by_key.get(key)
            existing_val = _finite_float(existing["Value"]) if existing is not None else None
            point_val = _finite_float(point["Value"])
            if (
                existing is None
                or (point["IsComplete"] and not existing["IsComplete"])
                or (
                    point["IsComplete"]
                    and not existing_val
                    and (point_val is not None and point_val > 0)
                )
            ):
                by_key[key] = point
    return [by_key[k] for k in sorted(by_key)]


def last_local_day(points: Iterable[dict[str, Any]]) -> date | None:
    """Latest Copenhagen calendar day present in compact hourly points."""
    latest: date | None = None
    for item in points or []:
        parsed = parse_iso_dt(str(item.get("DateFrom") or ""))
        if not parsed:
            continue
        day = hour_start_local(parsed).date()
        if latest is None or day > latest:
            latest = day
    return latest


def hourly_points_to_buckets(
    series: Iterable[dict[str, Any]],
    *,
    complete_only: bool = True,
) -> list[tuple[datetime, float]]:
    """Group complete hourly readings into (UTC hour-start, non-negative kWh or m³).

    Keying by UTC hour-start prevents Python PEP 495 DST fall-back collisions
    where ``02:00+02:00`` (``fold=0``) and ``02:00+01:00`` (``fold=1``) hash equal.
    Non-finite values are skipped and negative meter corrections are clamped to 0.0.
    """
    buckets: dict[datetime, list[float]] = {}
    for item in series:
        if complete_only and not item.get("IsComplete"):
            continue
        fval = _finite_float(item.get("Value"))
        if fval is None:
            continue
        dt = parse_iso_dt(str(item.get("DateFrom") or ""))
        if dt is None:
            continue
        start = hour_start_utc(dt)
        buckets.setdefault(start, []).append(max(0.0, fval))
    out = [
        (start, sum(vals) / len(vals))
        for start, vals in sorted(buckets.items())
    ]
    return out


def cumulative_statistic_rows(
    buckets: list[tuple[datetime, float]],
    *,
    initial_sum: float = 0.0,
) -> list[dict[str, Any]]:
    """Build StatisticData-like dicts with a monotonic running sum from the first hour."""
    init = _finite_float(initial_sum)
    running = init if init is not None else 0.0
    rows: list[dict[str, Any]] = []
    for start, value in buckets:
        fval = _finite_float(value)
        if fval is None:
            continue
        clamped = max(0.0, fval)
        running += clamped
        rows.append(
            {
                "start": start,
                "state": round(clamped, 6),
                "sum": round(running, 6),
            }
        )
    return rows


def motivation_status(
    return_temp: float | None,
    bonus_temp: float | None,
    penalty_temp: float | None,
    *,
    allow_bonus: bool = True,
) -> str | None:
    """Return bonus / neutral / penalty, or None when unmonitored or unknown."""
    rt = _finite_float(return_temp)
    if rt is None:
        return None
    b_t = _finite_float(bonus_temp)
    p_t = _finite_float(penalty_temp)
    has_bonus = bool(allow_bonus and b_t is not None and b_t > 0)
    has_penalty = bool(p_t is not None and p_t > 0)
    if not has_bonus and not has_penalty:
        return None
    if has_bonus and b_t is not None and rt < b_t:
        return STATUS_BONUS
    if has_penalty and p_t is not None and rt > p_t:
        return STATUS_PENALTY
    return STATUS_NEUTRAL


def motivation_dkk_per_kwh(
    return_temp: float | None,
    bonus_temp: float | None,
    penalty_temp: float | None,
    rate: float | None,
    *,
    max_dkk_per_kwh: float | None = None,
    allow_bonus: bool = True,
    bonus_rate: float | None = None,
    penalty_rate: float | None = None,
) -> float | None:
    """Variable motivation adjustment in DKK/kWh (negative is a bonus)."""
    rt = _finite_float(return_temp)
    if rt is None:
        return None
    status = motivation_status(
        rt, bonus_temp, penalty_temp, allow_bonus=allow_bonus
    )
    if status is None:
        return None
    eff_bonus_rate = bonus_rate if bonus_rate is not None else rate
    eff_penalty_rate = penalty_rate if penalty_rate is not None else rate
    if status == STATUS_BONUS:
        if eff_bonus_rate is None or eff_bonus_rate < 0 or bonus_temp is None:
            return None
        raw = -(float(bonus_temp) - rt) * eff_bonus_rate
    elif status == STATUS_PENALTY:
        if eff_penalty_rate is None or eff_penalty_rate < 0 or penalty_temp is None:
            return None
        raw = (rt - float(penalty_temp)) * eff_penalty_rate
    else:
        fallback_rate = rate if rate is not None else (
            eff_penalty_rate if eff_penalty_rate is not None else eff_bonus_rate
        )
        if fallback_rate is None or fallback_rate < 0:
            return None
        raw = 0.0
    if max_dkk_per_kwh is not None and max_dkk_per_kwh > 0:
        cap = float(max_dkk_per_kwh)
        raw = max(-cap, min(cap, raw))
    return round(raw, 5)


def cooling_motivation_status(
    cooling_c: float | None,
    *,
    bonus_min_c: float | None = None,
    penalty_max_c: float | None = None,
    tiers: Sequence[Mapping[str, Any]] | None = None,
    allow_bonus: bool = True,
) -> str | None:
    """ΔT cooling motivation status (higher ΔT is better; lower ΔT is penalty)."""
    dt_val = _finite_float(cooling_c)
    if dt_val is None:
        return None
    b_min = _finite_float(bonus_min_c)
    p_max = _finite_float(penalty_max_c)
    tier_thresholds: list[float] = []
    for tier in tiers or ():
        if isinstance(tier, Mapping):
            bc = _finite_float(tier.get("below_c"))
            if bc is not None and bc > 0:
                tier_thresholds.append(bc)
    eff_penalty = p_max
    if tier_thresholds:
        top_tier = max(tier_thresholds)
        eff_penalty = max(eff_penalty, top_tier) if eff_penalty is not None else top_tier
    has_bonus = bool(allow_bonus and b_min is not None and b_min > 0)
    has_penalty = bool(eff_penalty is not None and eff_penalty > 0)
    if not has_bonus and not has_penalty:
        return None
    if has_bonus and b_min is not None and dt_val > b_min:
        return STATUS_BONUS
    if has_penalty and eff_penalty is not None and dt_val < eff_penalty:
        return STATUS_PENALTY
    return STATUS_NEUTRAL


def cooling_motivation_dkk_per_kwh(
    cooling_c: float | None,
    *,
    bonus_min_c: float | None = None,
    penalty_max_c: float | None = None,
    rate: float | None = None,
    max_dkk_per_kwh: float | None = None,
    allow_bonus: bool = True,
    bonus_rate: float | None = None,
    penalty_rate: float | None = None,
    tiers: Sequence[Mapping[str, Any]] | None = None,
    base_price: float | None = None,
) -> float | None:
    """Variable ΔT cooling motivation adjustment in DKK/kWh (negative is a bonus)."""
    dt_val = _finite_float(cooling_c)
    if dt_val is None:
        return None

    parsed_tiers: list[tuple[float, float]] = []
    for tier in tiers or ():
        if not isinstance(tier, Mapping):
            continue
        bc = _finite_float(tier.get("below_c"))
        if bc is None or bc <= 0:
            continue
        t_dkk = _finite_float(tier.get("dkk_per_kwh"))
        if t_dkk is None:
            t_pct = _finite_float(tier.get("pct"))
            bp = _finite_float(base_price)
            if t_pct is not None and bp is not None and bp > 0:
                t_dkk = bp * (t_pct / 100.0)
        if t_dkk is not None and t_dkk >= 0:
            parsed_tiers.append((bc, t_dkk))

    if parsed_tiers:
        parsed_tiers.sort(key=lambda item: item[0])
        for below_c, surcharge in parsed_tiers:
            if dt_val < below_c:
                raw = surcharge
                if max_dkk_per_kwh is not None and max_dkk_per_kwh > 0:
                    cap = float(max_dkk_per_kwh)
                    raw = max(-cap, min(cap, raw))
                return round(raw, 5)
        b_min = _finite_float(bonus_min_c)
        eff_bonus_rate = bonus_rate if bonus_rate is not None else rate
        if (
            allow_bonus
            and b_min is not None
            and b_min > 0
            and dt_val > b_min
            and eff_bonus_rate is not None
            and eff_bonus_rate >= 0
        ):
            raw = -(dt_val - b_min) * eff_bonus_rate
            if max_dkk_per_kwh is not None and max_dkk_per_kwh > 0:
                cap = float(max_dkk_per_kwh)
                raw = max(-cap, min(cap, raw))
            return round(raw, 5)
        return 0.0

    status = cooling_motivation_status(
        dt_val,
        bonus_min_c=bonus_min_c,
        penalty_max_c=penalty_max_c,
        allow_bonus=allow_bonus,
    )
    if status is None:
        return None
    eff_bonus_rate = bonus_rate if bonus_rate is not None else rate
    eff_penalty_rate = penalty_rate if penalty_rate is not None else rate
    if status == STATUS_BONUS:
        if eff_bonus_rate is None or eff_bonus_rate < 0 or bonus_min_c is None:
            return None
        raw = -(dt_val - float(bonus_min_c)) * eff_bonus_rate
    elif status == STATUS_PENALTY:
        if eff_penalty_rate is None or eff_penalty_rate < 0 or penalty_max_c is None:
            return None
        raw = (float(penalty_max_c) - dt_val) * eff_penalty_rate
    else:
        fallback_rate = rate if rate is not None else (
            eff_penalty_rate if eff_penalty_rate is not None else eff_bonus_rate
        )
        if fallback_rate is None or fallback_rate < 0:
            return None
        raw = 0.0
    if max_dkk_per_kwh is not None and max_dkk_per_kwh > 0:
        cap = float(max_dkk_per_kwh)
        raw = max(-cap, min(cap, raw))
    return round(raw, 5)


def motivation_margin_c(
    *,
    mode: str | None = "return_temp",
    return_temp: float | None = None,
    penalty_temp: float | None = None,
    cooling_c: float | None = None,
    cooling_min_c: float | None = None,
    cooling_tiers: Sequence[Mapping[str, Any]] | None = None,
) -> float | None:
    """Headroom in °C to the penalty threshold (>= 0 safe, < 0 in penalty)."""
    if mode == "cooling":
        dt_val = _finite_float(cooling_c)
        if dt_val is None:
            return None
        threshold = _finite_float(cooling_min_c)
        tier_thresholds = [
            bc
            for t in (cooling_tiers or ())
            if isinstance(t, Mapping)
            and (bc := _finite_float(t.get("below_c"))) is not None
            and bc > 0
        ]
        if tier_thresholds:
            top = max(tier_thresholds)
            threshold = max(threshold, top) if threshold is not None else top
        if threshold is None or threshold <= 0:
            return None
        return round(dt_val - threshold, 1)
    if mode in ("return_temp", None):
        rt = _finite_float(return_temp)
        pt = _finite_float(penalty_temp)
        if rt is None or pt is None or pt <= 0:
            return None
        return round(pt - rt, 1)
    return None


def estimate_dhw_baseload_kwh_day(
    daily_kwh: Mapping[date, float] | None,
    daily_hdd: Mapping[date, float] | None = None,
    *,
    min_warm_days: int = 5,
) -> float | None:
    """Estimate daily domestic hot-water (DHW) baseload from warm/summer days."""
    if not daily_kwh:
        return None
    warm_vals: list[float] = []
    if daily_hdd:
        for d, raw in daily_kwh.items():
            fval = _finite_float(raw)
            hdd = _finite_float(daily_hdd.get(d))
            if fval is not None and fval >= 0.0 and hdd is not None and hdd == 0.0:
                warm_vals.append(fval)
    if len(warm_vals) >= min_warm_days:
        return round(mean(warm_vals), 2)
    summer_vals = [
        fval
        for d, raw in daily_kwh.items()
        if d.month in (7, 8)
        and (fval := _finite_float(raw)) is not None
        and fval >= 0.0
    ]
    if len(summer_vals) >= min_warm_days:
        return round(mean(summer_vals), 2)
    return None


def kwh_per_hdd(
    daily_kwh: dict[date, float],
    daily_hdd: dict[date, float],
    *,
    lookback_days: int = 28,
    end: date | None = None,
    baseload_kwh_day: float | None = None,
    min_hdd: float = 60.0,
) -> float | None:
    """Space-heating kWh per HDD17 over complete days in the lookback window.

    Subtracts estimated domestic hot-water (DHW) baseload when provided (or
    derivable from warm days in ``daily_kwh``) and requires ``used_hdd >= min_hdd``
    so shoulder-season mild weeks do not inflate forecasts.
    """
    if not daily_kwh or not daily_hdd:
        return None
    end = end or max(daily_kwh)
    start = end - timedelta(days=lookback_days - 1)
    base_opt = _finite_float(baseload_kwh_day)
    if base_opt is None:
        base_opt = estimate_dhw_baseload_kwh_day(daily_kwh, daily_hdd)
    base_day = max(0.0, base_opt) if base_opt is not None else 0.0
    used_kwh = 0.0
    used_hdd = 0.0
    days = 0
    cursor = start
    while cursor <= end:
        kwh = _finite_float(daily_kwh.get(cursor))
        hdd = _finite_float(daily_hdd.get(cursor))
        if kwh is not None and hdd is not None and hdd > 0:
            used_kwh += max(0.0, kwh - base_day)
            used_hdd += hdd
            days += 1
        cursor += timedelta(days=1)
    if days < 5 or used_hdd <= 0 or used_hdd < float(min_hdd):
        return None
    return round(used_kwh / used_hdd, 3)


def _hdd_share_until(day: date) -> float:
    """Fraction of annual HDD elapsed at the end of `day` (inclusive)."""
    total = 0.0
    for month, share in _HDD_MONTH_SHARE.items():
        if month < day.month:
            total += share
        elif month == day.month:
            days_in_month = (
                date(day.year + (1 if day.month == 12 else 0), 1 if day.month == 12 else day.month + 1, 1)
                - timedelta(days=1)
            ).day
            total += share * (day.day / days_in_month)
    return min(1.0, max(0.0, total))


def forecast_annual(
    ytd_kwh: float | None,
    kwh_per_hdd_value: float | None,
    normal_hdd_year: float,
    today: date,
    *,
    baseload_kwh_day: float | None = None,
) -> dict[str, float | None]:
    """Year forecast and degree-day-normalised annual consumption (DHW-aware)."""
    elapsed = _hdd_share_until(today)
    remaining_hdd = max(0.0, (1.0 - elapsed) * normal_hdd_year)
    elapsed_hdd = elapsed * normal_hdd_year
    days_in_year = 366 if calendar.isleap(today.year) else 365
    remaining_days = max(0, (date(today.year, 12, 31) - today).days)
    base_opt = _finite_float(baseload_kwh_day)
    base_day = max(0.0, base_opt) if (base_opt is not None and base_opt > 0.0) else 0.0
    normalized = (
        round(kwh_per_hdd_value * normal_hdd_year + base_day * days_in_year, 1)
        if kwh_per_hdd_value is not None
        else None
    )
    remaining_kwh = (
        round(kwh_per_hdd_value * remaining_hdd + base_day * remaining_days, 1)
        if kwh_per_hdd_value is not None
        else None
    )
    forecast = None
    if ytd_kwh is not None and remaining_kwh is not None:
        forecast = round(ytd_kwh + remaining_kwh, 1)
    elif normalized is not None:
        forecast = normalized
    return {
        "kwh_per_hdd": kwh_per_hdd_value,
        "normal_hdd_year": normal_hdd_year,
        "elapsed_hdd_estimate": round(elapsed_hdd, 1),
        "remaining_hdd_estimate": round(remaining_hdd, 1),
        "normalized_annual_kwh": normalized,
        "forecast_annual_kwh": forecast,
        "ytd_kwh": ytd_kwh,
        "dhw_baseload_kwh_day": round(base_day, 2) if base_day > 0.0 else None,
    }


def detect_abnormal_consumption(
    daily_kwh: dict[date, float],
    daily_hdd: dict[date, float] | None,
    target: date,
    *,
    min_samples: int = 3,
    ratio: float = 1.5,
    sigma: float = 2.0,
    min_hdd_for_scaling: float = 3.0,
    min_excess_kwh: float = 5.0,
    heating_signature: Mapping[str, Any] | None = None,
    target_temp_c: float | None = None,
) -> dict[str, Any]:
    """Compare `target` kWh with the same weekday in previous weeks.

    HDD-adjusts when possible (pairing kWh/HDD strictly and requiring sufficient
    heating load). Returns a dict with `abnormal` (bool), expected kWh, ratio
    and a short reason. Not enough history yields abnormal=False and
    reason="insufficient_history".
    """
    actual_raw = daily_kwh.get(target)
    actual = _finite_float(actual_raw)
    result: dict[str, Any] = {
        "abnormal": False,
        "target": target.isoformat(),
        "actual_kwh": actual,
        "expected_kwh": None,
        "ratio": None,
        "samples": 0,
        "reason": "no_data",
    }
    if actual is None:
        return result

    samples: list[float] = []
    paired_hdd: list[tuple[float, float]] = []
    for weeks_back in range(1, 9):
        prior = target - timedelta(days=7 * weeks_back)
        value = _finite_float(daily_kwh.get(prior))
        if value is None:
            continue
        samples.append(value)
        if daily_hdd and prior in daily_hdd:
            hdd_val = _finite_float(daily_hdd[prior])
            if hdd_val is not None:
                paired_hdd.append((value, hdd_val))

    result["samples"] = len(samples)
    target_t = _finite_float(target_temp_c)
    sig_slope = (
        _finite_float(heating_signature.get("slope_kwh_per_c"))
        if isinstance(heating_signature, Mapping)
        else None
    )
    sig_intercept = (
        _finite_float(heating_signature.get("intercept_at_0c"))
        if isinstance(heating_signature, Mapping)
        else None
    )
    sig_days_raw = (
        _finite_float(heating_signature.get("days"))
        if isinstance(heating_signature, Mapping)
        else None
    )
    sig_can_use = bool(
        isinstance(heating_signature, Mapping)
        and heating_signature.get("reliable") is True
        and target_t is not None
        and -40.0 <= target_t <= 45.0
        and sig_slope is not None
        and sig_slope > 0.0
        and sig_intercept is not None
    )
    has_enough_sig_days = sig_can_use and (
        sig_days_raw is not None and sig_days_raw >= 10.0
    )
    if len(samples) < min_samples and not has_enough_sig_days:
        result["reason"] = "insufficient_history"
        return result

    avg = mean(samples) if samples else 0.0
    target_hdd = _finite_float((daily_hdd or {}).get(target))
    sig_used = False
    residuals: list[float] = []
    if (
        sig_can_use
        and isinstance(heating_signature, Mapping)
        and target_t is not None
        and sig_slope is not None
        and sig_intercept is not None
    ):
        slope = float(sig_slope)
        intercept = float(sig_intercept)
        base = _finite_float(heating_signature.get("warm_baseload_kwh_day")) or 0.0
        expected = max(base, intercept - slope * target_t)
        result["reason"] = "signature_adjusted"
        result["target_temp_c"] = round(target_t, 1)
        result["signature_slope_kwh_per_c"] = round(slope, 2)
        sig_r2 = _finite_float(heating_signature.get("r2_pct"))
        if sig_r2 is not None:
            result["signature_r2_pct"] = round(sig_r2, 1)
        raw_pts = heating_signature.get("points")
        target_iso = target.isoformat()
        if isinstance(raw_pts, Sequence) and not isinstance(raw_pts, (str, bytes)):
            for pt in raw_pts:
                if (
                    isinstance(pt, Sequence)
                    and not isinstance(pt, (str, bytes))
                    and len(pt) >= 3
                    and str(pt[0])[:10] != target_iso
                ):
                    pt_t = _finite_float(pt[1])
                    pt_k = _finite_float(pt[2])
                    if pt_t is not None and pt_k is not None:
                        residuals.append(pt_k - max(base, intercept - slope * pt_t))
        sig_used = True

    if not sig_used:
        if (
            target_hdd is not None
            and target_hdd >= float(min_hdd_for_scaling)
            and len(paired_hdd) >= min_samples
            and mean(h for _, h in paired_hdd) >= float(min_hdd_for_scaling)
        ):
            paired_kwh_avg = mean(k for k, _ in paired_hdd)
            paired_hdd_avg = mean(h for _, h in paired_hdd)
            expected = paired_kwh_avg * (target_hdd / paired_hdd_avg)
            result["reason"] = "hdd_adjusted"
        else:
            expected = avg
            result["reason"] = "weekday_average"

    result["expected_kwh"] = round(expected, 2)
    result["ratio"] = round(actual / expected, 3) if expected > 0 else None
    if sig_used:
        result["excess_kwh"] = round(actual - expected, 2)
    spread = (
        pstdev(residuals)
        if (sig_used and len(residuals) >= 2)
        else (pstdev(samples) if len(samples) >= 2 else 0.0)
    )
    threshold = max(expected * ratio, expected + sigma * spread) if expected > 0 else actual + 1
    if actual > threshold and (actual - expected) >= float(min_excess_kwh) and expected > 0:
        result["abnormal"] = True
        result["reason"] = f"{result['reason']}_high"
    return result


def daily_kwh_from_history(
    history: dict[str, Any] | None,
    current_month_days: dict[str, Any] | None,
    month: date,
) -> dict[date, float]:
    """Merge ISO-date history with the dashboard's day-of-month map."""
    out: dict[date, float] = {}
    for key, value in (history or {}).items():
        try:
            day = date.fromisoformat(str(key)[:10])
        except ValueError:
            continue
        if isinstance(value, (int, float)):
            out[day] = float(value)
    if current_month_days:
        for day_s, value in current_month_days.items():
            if not isinstance(value, (int, float)):
                continue
            try:
                day_num = int(day_s)
                out[date(month.year, month.month, day_num)] = float(value)
            except (ValueError, TypeError):
                continue
    return out


def daily_hdd_from_temps(
    daily_temp: dict[str, Any] | None,
    *,
    base: float = 17.0,
) -> dict[date, float]:
    """HDD17 per ISO date from Open-Meteo mean temperatures."""
    out: dict[date, float] = {}
    for key, temp in (daily_temp or {}).items():
        try:
            day = date.fromisoformat(str(key)[:10])
        except ValueError:
            continue
        if not isinstance(temp, (int, float)):
            continue
        out[day] = max(0.0, base - float(temp))
    return out


def analyze_temp_consumption_correlation(
    daily_kwh: Mapping[date | str, float] | None,
    daily_temp: Mapping[str, Any] | None,
    *,
    today: date | None = None,
    partial_day_iso: str | None = None,
    price_dkk_per_kwh: float | None = None,
    min_days: int = 10,
    min_temp_spread: float = 3.0,
    max_points: int = 90,
) -> dict[str, Any]:
    """Correlate daily kWh with outdoor mean temperature and fit a heating signature."""
    if not daily_kwh or not daily_temp:
        return {}
    ref_today = today or copenhagen_today()
    today_s = ref_today.isoformat()
    partial_s = str(partial_day_iso)[:10] if partial_day_iso else None

    kwh_by_iso: dict[str, float] = {}
    for k, v in daily_kwh.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        fv = float(v)
        if not math.isfinite(fv) or fv < 0.0:
            continue
        if isinstance(k, datetime):
            d_iso = k.date().isoformat()
        elif isinstance(k, date):
            d_iso = k.isoformat()
        else:
            try:
                d_iso = date.fromisoformat(str(k)[:10]).isoformat()
            except ValueError:
                continue
        if d_iso >= today_s or (partial_s and d_iso == partial_s):
            continue
        kwh_by_iso[d_iso] = fv

    temp_by_iso: dict[str, float] = {}
    for k, v in daily_temp.items():
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        ft = float(v)
        if not math.isfinite(ft) or not (-40.0 <= ft <= 45.0):
            continue
        try:
            d_iso = date.fromisoformat(str(k)[:10]).isoformat()
        except ValueError:
            continue
        temp_by_iso[d_iso] = ft

    pairs = sorted(
        (d_iso, temp_by_iso[d_iso], kwh_by_iso[d_iso])
        for d_iso in kwh_by_iso.keys() & temp_by_iso.keys()
    )
    if not pairs:
        return {}
    pairs = pairs[-120:]
    if len(pairs) < min_days:
        return {}

    temps_all = [p[1] for p in pairs]
    if (max(temps_all) - min(temps_all)) < min_temp_spread:
        return {}

    heating_pairs = [p for p in pairs if p[1] <= 17.0]
    warm_pairs = [p for p in pairs if p[1] > 17.0]
    if (
        len(heating_pairs) >= min_days
        and (max(p[1] for p in heating_pairs) - min(p[1] for p in heating_pairs)) >= min_temp_spread
    ):
        fit_pairs = heating_pairs
    else:
        fit_pairs = pairs

    warm_baseload_kwh_day = (
        round(mean(p[2] for p in warm_pairs), 1) if len(warm_pairs) >= 5 else None
    )

    n_fit = len(fit_pairs)
    mx = sum(p[1] for p in fit_pairs) / n_fit
    my = sum(p[2] for p in fit_pairs) / n_fit
    sxx = sum((p[1] - mx) ** 2 for p in fit_pairs)
    syy = sum((p[2] - my) ** 2 for p in fit_pairs)
    sxy = sum((p[1] - mx) * (p[2] - my) for p in fit_pairs)
    if sxx <= 0 or syy <= 0:
        return {}
    denom = math.sqrt(sxx * syy)
    if denom <= 0:
        return {}
    b = sxy / sxx
    a = my - b * mx
    r = sxy / denom
    r2_pct = round(r * r * 100.0, 1)

    slope_kwh_per_c = round(-b, 2) if b < 0 else None
    reliable = bool(
        r < 0 and r2_pct >= 25.0 and slope_kwh_per_c is not None and slope_kwh_per_c > 0
    )
    heat_loss_w_per_k = (
        round(slope_kwh_per_c * 1000.0 / 24.0, 1)
        if (reliable and slope_kwh_per_c is not None and slope_kwh_per_c > 0)
        else None
    )
    dkk_per_deg_c = (
        round(slope_kwh_per_c * float(price_dkk_per_kwh), 2)
        if (
            reliable
            and isinstance(price_dkk_per_kwh, (int, float))
            and not isinstance(price_dkk_per_kwh, bool)
            and float(price_dkk_per_kwh) > 0
        )
        else None
    )
    intercept_at_0c = round(a, 1) if reliable else None

    def _pred(t: float) -> float:
        base = warm_baseload_kwh_day if warm_baseload_kwh_day is not None else 0.0
        return max(base, a + b * t)

    scatter_pairs = pairs[-max_points:] if max_points > 0 else []
    fit_line: list[list[float]] = []
    latest_day: dict[str, Any] | None = None
    if reliable:
        ref_pairs = scatter_pairs or pairs
        t_min_all = min(p[1] for p in ref_pairs)
        t_max_all = max(p[1] for p in ref_pairs)
        if warm_baseload_kwh_day is not None and b < 0:
            t_knee = (warm_baseload_kwh_day - a) / b
            if t_min_all < t_knee < t_max_all:
                fit_line = [
                    [round(t_min_all, 1), round(_pred(t_min_all), 1)],
                    [round(t_knee, 1), round(warm_baseload_kwh_day, 1)],
                    [round(t_max_all, 1), round(warm_baseload_kwh_day, 1)],
                ]
            else:
                fit_line = [
                    [round(t_min_all, 1), round(_pred(t_min_all), 1)],
                    [round(t_max_all, 1), round(_pred(t_max_all), 1)],
                ]
        else:
            fit_line = [
                [round(t_min_all, 1), round(_pred(t_min_all), 1)],
                [round(t_max_all, 1), round(_pred(t_max_all), 1)],
            ]

        d_last, t_last, kwh_last = pairs[-1]
        p_last = _pred(t_last)
        if p_last > 0:
            latest_day = {
                "date": d_last,
                "temp_c": round(t_last, 1),
                "kwh": round(kwh_last, 1),
                "expected_kwh": round(p_last, 1),
                "diff_pct": round((kwh_last - p_last) / p_last * 100.0, 1),
            }

    return {
        "days": len(pairs),
        "heating_days": len(heating_pairs),
        "r2_pct": r2_pct,
        "reliable": reliable,
        "slope_kwh_per_c": slope_kwh_per_c,
        "heat_loss_w_per_k": heat_loss_w_per_k,
        "dkk_per_deg_c": dkk_per_deg_c,
        "intercept_at_0c": intercept_at_0c,
        "warm_baseload_kwh_day": warm_baseload_kwh_day,
        "fit_line": fit_line,
        "latest_day": latest_day,
        "points": [[d, round(t, 1), round(k, 1)] for d, t, k in scatter_pairs],
    }


MONTH_LABELS_DA = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "Maj",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Okt",
    "Nov",
    "Dec",
)


def estimate_variable_costs(
    *,
    price_dkk_per_kwh: float | None,
    bonus_temp: float | None,
    penalty_temp: float | None,
    motivation_rate: float | None,
    current_return_temp: float | None,
    daily: dict[str, Any] | None,
    monthly_cur_year: dict[str, Any] | None,
    return_temp_monthly: dict[str, Any] | None,
    today: date | None = None,
    max_pct: float | None = None,
    expected_return_monthly: dict[str, Any] | None = None,
    allow_bonus: bool = True,
    annual_fixed_fee_dkk: float = 0.0,
    forecast_annual_kwh: float | None = None,
    bonus_rate: float | None = None,
    penalty_rate: float | None = None,
    annual_return_temp: float | None = None,
    daily_return_temp: dict[str, Any] | None = None,
    expected_return_daily: dict[str, Any] | None = None,
    price_dkk_per_m3: float | None = None,
    daily_m3_by_iso: Mapping[str, Any] | None = None,
    monthly_m3_cur_year: Mapping[str, Any] | None = None,
    current_month_m3: float | None = None,
    monthly_base_prices: Mapping[str, float] | None = None,
    fixed_fees_complete: bool | None = None,
    latest_day_base_price: float | None = None,
    scale_motivation_with_base: bool = True,
    motivation_mode: str | None = None,
    current_cooling_c: float | None = None,
    annual_cooling_c: float | None = None,
    cooling_monthly: Mapping[str, Any] | None = None,
    daily_cooling: Mapping[str, Any] | None = None,
    cooling_min_temp: float | None = None,
    cooling_bonus_temp: float | None = None,
    cooling_tiers: Sequence[Mapping[str, Any]] | None = None,
    neutral_band_above_k: float = 0.0,
    neutral_band_below_k: float = 0.0,
) -> dict[str, Any]:
    """Estimate heating cost in DKK (variable + volume + optional prorated fixed fees)."""
    if price_dkk_per_kwh is None or price_dkk_per_kwh <= 0:
        return {}
    today = today or copenhagen_today()
    base_price = float(price_dkk_per_kwh)
    max_adj = (base_price * (float(max_pct) / 100.0)) if (max_pct is not None and max_pct > 0) else None
    is_cooling_mode = motivation_mode == "cooling"
    deadband_above = max(0.0, float(neutral_band_above_k or 0.0))
    deadband_below = max(0.0, float(neutral_band_below_k or 0.0))

    def _is_num(val: Any) -> bool:
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))

    m3_price = (
        float(price_dkk_per_m3)
        if (_is_num(price_dkk_per_m3) and float(price_dkk_per_m3) > 0)
        else 0.0
    )

    def _calc_adj_raw(
        rt: float | None,
        b_temp: float | None,
        p_temp: float | None,
        ref_base: float = base_price,
        cool_val: float | None = None,
    ) -> float | None:
        scale = (ref_base / base_price) if (scale_motivation_with_base and base_price > 0) else 1.0
        ref_max = (
            ref_base * (float(max_pct) / 100.0)
            if (max_pct is not None and max_pct > 0)
            else None
        )
        m_rate = (motivation_rate * scale) if motivation_rate is not None else None
        b_rate = (bonus_rate * scale) if bonus_rate is not None else None
        p_rate = (penalty_rate * scale) if penalty_rate is not None else None
        if is_cooling_mode:
            return cooling_motivation_dkk_per_kwh(
                cool_val,
                bonus_min_c=cooling_bonus_temp,
                penalty_max_c=cooling_min_temp,
                rate=m_rate,
                max_dkk_per_kwh=ref_max,
                allow_bonus=allow_bonus,
                bonus_rate=b_rate,
                penalty_rate=p_rate,
                tiers=cooling_tiers,
                base_price=ref_base,
            )
        return motivation_dkk_per_kwh(
            rt,
            b_temp,
            p_temp,
            m_rate,
            max_dkk_per_kwh=ref_max,
            allow_bonus=allow_bonus,
            bonus_rate=b_rate,
            penalty_rate=p_rate,
        )

    def _calc_adj(
        rt: float | None,
        b_temp: float | None,
        p_temp: float | None,
        cool_val: float | None = None,
    ) -> float:
        return _calc_adj_raw(rt, b_temp, p_temp, base_price, cool_val) or 0.0

    def _calc_adj_for(
        rt: float | None,
        b_temp: float | None,
        p_temp: float | None,
        ref_base: float = base_price,
        cool_val: float | None = None,
    ) -> float:
        return _calc_adj_raw(rt, b_temp, p_temp, ref_base, cool_val) or 0.0

    has_annual_rt = _is_num(annual_return_temp)
    annual_ref_rt = float(annual_return_temp) if has_annual_rt else current_return_temp
    has_annual_cool = _is_num(annual_cooling_c)
    annual_ref_cool = float(annual_cooling_c) if has_annual_cool else (
        float(current_cooling_c) if _is_num(current_cooling_c) else None
    )
    return_temp_basis: str | None = (
        "annual"
        if (has_annual_cool if is_cooling_mode else has_annual_rt)
        else (
            "current"
            if (annual_ref_cool is not None if is_cooling_mode else current_return_temp is not None)
            else None
        )
    )
    adj_opt = _calc_adj_raw(annual_ref_rt, bonus_temp, penalty_temp, base_price, annual_ref_cool)
    adj = adj_opt or 0.0
    annual_effective_price_raw = max(0.0, base_price + adj)
    effective_price = round(annual_effective_price_raw, 4)
    adjustment_pct = round((adj / base_price) * 100.0, 1)

    annual_fixed = round(max(0.0, float(annual_fixed_fee_dkk or 0.0)), 2)
    has_fixed = annual_fixed > 0.0
    is_fixed_complete = (
        bool(fixed_fees_complete) if fixed_fees_complete is not None else has_fixed
    ) and has_fixed
    days_in_year = 366 if calendar.isleap(today.year) else 365
    daily_fixed = (annual_fixed / days_in_year) if has_fixed else 0.0

    cur_label = MONTH_LABELS_DA[today.month - 1]
    daily_obj = daily or {}
    days_map = daily_obj.get("days") or {}
    numeric_days: list[tuple[int, float]] = []
    for k, v in days_map.items():
        if not _is_num(v):
            continue
        try:
            numeric_days.append((int(k), float(v)))
        except (TypeError, ValueError):
            continue

    cur_dim = calendar.monthrange(today.year, today.month)[1]
    daily_matches_cur_month = (
        str(daily_obj.get("latest_date") or "").startswith(f"{today.year:04d}-{today.month:02d}-")
        or str(daily_obj.get("month") or "").strip().lower().startswith(cur_label.lower())
    )
    base_mon_map = monthly_base_prices or {}

    latest_day_dkk: int | None = None
    latest_day_kwh: float | None = None
    latest_day_label: str | None = None
    latest_day_num: int | None = None
    latest_day_effective_price: float | None = None
    latest_day_return_temp: float | None = None
    if numeric_days:
        numeric_days.sort(key=lambda pair: pair[0])
        if daily_obj.get("latest_complete") is False and len(numeric_days) > 1:
            day_num, day_kwh = numeric_days[-2]
        else:
            day_num, day_kwh = numeric_days[-1]
        latest_day_num = day_num
        latest_day_kwh = round(day_kwh, 1)

        raw_latest_date = str(daily_obj.get("latest_date") or "")
        latest_day_iso: str | None = None
        if len(raw_latest_date) >= 10 and raw_latest_date[4] == "-" and raw_latest_date[7] == "-":
            latest_day_iso = f"{raw_latest_date[:8]}{day_num:02d}"
        elif daily_matches_cur_month:
            latest_day_iso = f"{today.year:04d}-{today.month:02d}-{day_num:02d}"

        latest_day_month_label = cur_label
        if latest_day_iso is not None:
            try:
                latest_day_month_label = MONTH_LABELS_DA[int(latest_day_iso[5:7]) - 1]
            except (ValueError, IndexError):
                latest_day_month_label = cur_label

        if _is_num(latest_day_base_price) and float(latest_day_base_price) > 0:
            day_base = float(latest_day_base_price)
        elif (
            latest_day_iso is not None
            and latest_day_iso.startswith(f"{today.year:04d}-")
            and _is_num(base_mon_map.get(latest_day_month_label))
            and float(base_mon_map[latest_day_month_label]) > 0
        ):
            day_base = float(base_mon_map[latest_day_month_label])
        else:
            day_base = base_price

        raw_day_rt = (daily_return_temp or {}).get(latest_day_iso) if latest_day_iso else None
        if _is_num(raw_day_rt):
            day_rt: float | None = float(raw_day_rt)
        elif current_return_temp is not None:
            day_rt = float(current_return_temp)
        else:
            day_rt = annual_ref_rt

        raw_day_cool = (daily_cooling or {}).get(latest_day_iso) if latest_day_iso else None
        if _is_num(raw_day_cool):
            day_cool: float | None = float(raw_day_cool)
        elif _is_num(current_cooling_c):
            day_cool = float(current_cooling_c)
        else:
            day_cool = annual_ref_cool

        raw_day_exp = (expected_return_daily or {}).get(latest_day_iso) if latest_day_iso else None
        if not (_is_num(raw_day_exp) and float(raw_day_exp) > 0):
            raw_day_exp = (expected_return_monthly or {}).get(latest_day_month_label)
        if _is_num(raw_day_exp) and float(raw_day_exp) > 0:
            day_bonus: float | None = (
                round(float(raw_day_exp) - deadband_below, 1) if allow_bonus else 0.0
            )
            day_penalty: float | None = round(float(raw_day_exp) + deadband_above, 1)
        else:
            day_bonus = bonus_temp if allow_bonus else 0.0
            day_penalty = penalty_temp

        day_adj = _calc_adj_for(day_rt, day_bonus, day_penalty, day_base, day_cool)
        day_price = max(0.0, day_base + day_adj)
        latest_day_effective_price = round(day_price, 4)
        latest_day_return_temp = round(float(day_rt), 1) if day_rt is not None else None
        raw_day_m3 = (daily_m3_by_iso or {}).get(latest_day_iso) if latest_day_iso else None
        day_m3_var = (
            float(raw_day_m3) * m3_price
            if (m3_price > 0 and _is_num(raw_day_m3) and float(raw_day_m3) >= 0)
            else 0.0
        )
        latest_day_dkk = int(round(day_kwh * day_price + day_m3_var + daily_fixed))
        month_name = str(daily_obj.get("month") or cur_label).strip()
        latest_day_label = f"{day_num}. {month_name}"

    if daily_matches_cur_month and latest_day_num is not None:
        cur_month_elapsed_days = min(cur_dim, max(1, latest_day_num))
    else:
        cur_month_elapsed_days = today.day

    rt_map = return_temp_monthly or {}
    cool_mon_map = cooling_monthly or {}
    monthly_map = monthly_cur_year or {}
    m3_mon_map = monthly_m3_cur_year or {}
    monthly_dkk: dict[str, int] = {}
    monthly_variable_dkk: dict[str, int] = {}
    monthly_fixed_total = 0.0
    current_month_fixed = 0.0
    ytd_kwh_sum = 0.0
    ytd_m3_sum = 0.0
    ytd_m3_covered_kwh = 0.0
    ytd_annual_rt_energy_sum = 0.0
    midyear_base_differs = False
    current_month_effective_price: float | None = None
    current_month_return_temp: float | None = None
    for month_idx, label in enumerate(MONTH_LABELS_DA, start=1):
        raw_kwh = monthly_map.get(label)
        if not _is_num(raw_kwh):
            continue
        raw_m_base = base_mon_map.get(label)
        m_base = (
            float(raw_m_base)
            if (_is_num(raw_m_base) and float(raw_m_base) > 0)
            else base_price
        )
        if m_base != base_price:
            midyear_base_differs = True
        raw_rt = rt_map.get(label)
        m_rt = float(raw_rt) if _is_num(raw_rt) else annual_ref_rt
        raw_cool = cool_mon_map.get(label)
        m_cool = float(raw_cool) if _is_num(raw_cool) else annual_ref_cool
        raw_exp = (expected_return_monthly or {}).get(label)
        if _is_num(raw_exp) and float(raw_exp) > 0:
            m_bonus: float | None = (
                round(float(raw_exp) - deadband_below, 1) if allow_bonus else 0.0
            )
            m_penalty: float | None = round(float(raw_exp) + deadband_above, 1)
        else:
            m_bonus = bonus_temp if allow_bonus else 0.0
            m_penalty = penalty_temp
        m_adj = _calc_adj_for(m_rt, m_bonus, m_penalty, m_base, m_cool)
        m_price = max(0.0, m_base + m_adj)
        raw_m3 = m3_mon_map.get(label)
        m_m3 = float(raw_m3) if (_is_num(raw_m3) and float(raw_m3) >= 0) else None
        if m_m3 is not None:
            ytd_m3_sum += m_m3
            ytd_m3_covered_kwh += float(raw_kwh)
        m3_var_m = (m_m3 * m3_price) if (m3_price > 0 and m_m3 is not None) else 0.0
        var_m = float(raw_kwh) * m_price + m3_var_m
        ytd_kwh_sum += float(raw_kwh)
        if has_annual_cool if is_cooling_mode else has_annual_rt:
            ann_m_adj = _calc_adj_for(annual_ref_rt, bonus_temp, penalty_temp, m_base, annual_ref_cool)
            ytd_annual_rt_energy_sum += float(raw_kwh) * max(0.0, m_base + ann_m_adj)
        dim = calendar.monthrange(today.year, month_idx)[1]
        m_days = cur_month_elapsed_days if month_idx == today.month else dim
        fix_m = (annual_fixed * (m_days / days_in_year)) if has_fixed else 0.0
        monthly_variable_dkk[label] = int(round(var_m))
        monthly_dkk[label] = int(round(var_m + fix_m))
        monthly_fixed_total += fix_m
        if label == cur_label:
            current_month_fixed = fix_m
            current_month_effective_price = round(m_price, 4)
            current_month_return_temp = round(float(m_rt), 1) if m_rt is not None else None

    current_month_dkk: int | None = monthly_dkk.get(cur_label)
    current_month_kwh: float | None = (
        float(monthly_map[cur_label])
        if _is_num(monthly_map.get(cur_label))
        else None
    )
    if current_month_dkk is None and daily_matches_cur_month and _is_num(daily_obj.get("total")):
        current_month_kwh = float(daily_obj["total"])
        current_month_fixed = (annual_fixed * (cur_month_elapsed_days / days_in_year)) if has_fixed else 0.0
        raw_cur_rt = rt_map.get(cur_label)
        cur_m_rt = float(raw_cur_rt) if _is_num(raw_cur_rt) else annual_ref_rt
        raw_cur_cool = cool_mon_map.get(cur_label)
        cur_m_cool = float(raw_cur_cool) if _is_num(raw_cur_cool) else annual_ref_cool
        raw_cur_exp = (expected_return_monthly or {}).get(cur_label)
        if _is_num(raw_cur_exp) and float(raw_cur_exp) > 0:
            cur_m_bonus: float | None = (
                round(float(raw_cur_exp) - deadband_below, 1) if allow_bonus else 0.0
            )
            cur_m_penalty: float | None = round(float(raw_cur_exp) + deadband_above, 1)
        else:
            cur_m_bonus = bonus_temp if allow_bonus else 0.0
            cur_m_penalty = penalty_temp
        cur_m_adj = _calc_adj(cur_m_rt, cur_m_bonus, cur_m_penalty, cur_m_cool)
        cur_m_price = max(0.0, base_price + cur_m_adj)
        current_month_effective_price = round(cur_m_price, 4)
        current_month_return_temp = round(float(cur_m_rt), 1) if cur_m_rt is not None else None
        cur_m3_var = (
            float(current_month_m3) * m3_price
            if (m3_price > 0 and _is_num(current_month_m3) and float(current_month_m3) >= 0)
            else 0.0
        )
        current_month_dkk = int(round(current_month_kwh * cur_m_price + cur_m3_var + current_month_fixed))

    ytd_m3_dkk = (ytd_m3_sum * m3_price) if m3_price > 0 else 0.0
    if monthly_dkk:
        if has_annual_cool if is_cooling_mode else has_annual_rt:
            ytd_energy_var = (
                ytd_annual_rt_energy_sum
                if midyear_base_differs
                else (ytd_kwh_sum * annual_effective_price_raw)
            )
            ytd_variable_dkk: int | None = int(round(ytd_energy_var + ytd_m3_dkk))
            ytd_dkk: int | None = int(round(ytd_energy_var + ytd_m3_dkk + monthly_fixed_total))
        else:
            ytd_dkk = int(sum(monthly_dkk.values()))
            ytd_variable_dkk = int(sum(monthly_variable_dkk.values()))
    else:
        ytd_dkk = None
        ytd_variable_dkk = None
    ytd_fixed_dkk = int(round(monthly_fixed_total)) if (has_fixed and monthly_dkk) else 0

    excludes_m3_cost = False
    if _is_num(forecast_annual_kwh) and float(forecast_annual_kwh) > 0:
        fc_kwh: float | None = round(float(forecast_annual_kwh), 1)
        fc_m3_var = 0.0
        if m3_price > 0:
            if ytd_m3_sum > 0 and ytd_m3_covered_kwh > 0:
                fc_m3 = fc_kwh * (ytd_m3_sum / ytd_m3_covered_kwh)
                fc_m3_var = fc_m3 * m3_price
            elif (
                _is_num(current_month_m3)
                and float(current_month_m3) > 0
                and current_month_kwh is not None
                and current_month_kwh > 0
            ):
                fc_m3 = fc_kwh * (float(current_month_m3) / current_month_kwh)
                fc_m3_var = fc_m3 * m3_price
            else:
                excludes_m3_cost = True
        fc_var_dkk: int | None = int(round(fc_kwh * effective_price + fc_m3_var))
        fc_total_dkk: int | None = int(round(fc_kwh * effective_price + fc_m3_var + annual_fixed))
    else:
        if m3_price > 0 and ytd_m3_sum <= 0 and not (_is_num(current_month_m3) and float(current_month_m3) > 0):
            excludes_m3_cost = True
        fc_kwh = None
        fc_var_dkk = None
        fc_total_dkk = None

    est_annual_bonus_penalty_kr: int | None = None
    if adj_opt is not None and fc_kwh is not None and fc_kwh > 0:
        est_annual_bonus_penalty_kr = int(round(fc_kwh * adj_opt))

    margin_c = motivation_margin_c(
        mode="cooling" if is_cooling_mode else "return_temp",
        return_temp=annual_ref_rt,
        penalty_temp=penalty_temp,
        cooling_c=annual_ref_cool,
        cooling_min_c=cooling_min_temp,
        cooling_tiers=cooling_tiers,
    )

    return {
        "year": today.year,
        "base_price_dkk_per_kwh": round(base_price, 4),
        "effective_price_dkk_per_kwh": effective_price,
        "volume_price_dkk_per_m3": round(m3_price, 4) if m3_price > 0 else None,
        "excludes_m3_cost": excludes_m3_cost,
        "adjustment_dkk_per_kwh": round(adj, 5),
        "adjustment_pct": adjustment_pct,
        "est_annual_bonus_penalty_kr": est_annual_bonus_penalty_kr,
        "margin_to_threshold_c": margin_c,
        "current_return_temp": round(float(current_return_temp), 1)
        if current_return_temp is not None
        else None,
        "annual_return_temp": round(float(annual_return_temp), 1) if has_annual_rt else None,
        "return_temp_basis": return_temp_basis,
        "latest_day_dkk": latest_day_dkk,
        "latest_day_kwh": latest_day_kwh,
        "latest_day_label": latest_day_label,
        "latest_day_effective_price_dkk_per_kwh": latest_day_effective_price,
        "latest_day_return_temp": latest_day_return_temp,
        "current_month_dkk": current_month_dkk,
        "current_month_kwh": round(current_month_kwh, 1)
        if current_month_kwh is not None
        else None,
        "current_month_effective_price_dkk_per_kwh": current_month_effective_price,
        "current_month_return_temp": current_month_return_temp,
        "ytd_dkk": ytd_dkk,
        "monthly_dkk": monthly_dkk,
        "excludes_fixed_fees": not is_fixed_complete,
        "annual_fixed_fee_dkk": annual_fixed,
        "daily_fixed_fee_dkk": round(daily_fixed, 2),
        "current_month_fixed_dkk": int(round(current_month_fixed))
        if (has_fixed and current_month_dkk is not None)
        else 0,
        "ytd_fixed_dkk": ytd_fixed_dkk,
        "ytd_variable_dkk": ytd_variable_dkk,
        "forecast_annual_kwh": fc_kwh,
        "forecast_annual_variable_dkk": fc_var_dkk,
        "forecast_annual_dkk": fc_total_dkk,
    }
