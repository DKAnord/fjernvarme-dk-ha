"""Open-Meteo weather fetching, local outdoor sensor merging, and HDD insights."""

from __future__ import annotations

import calendar
import datetime as dt_mod
import logging
import math
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .insights import copenhagen_today
from .outdoor_temp import (
    Location,
    merge_daily,
    part_summary,
    source_by_month,
    source_signature,
)

_LOGGER = logging.getLogger(__name__)

HDD_BASE = 17.0  # °C – common Danish district heating base
# Legacy constant preserved for backward-compatible imports; live archive fetches
# use archive_start_date(today) = date(today.year - 1, 1, 1).
WEATHER_ARCHIVE_START = dt_mod.date(2022, 1, 1)
_OPEN_METEO_TIMEOUT = aiohttp.ClientTimeout(total=20, connect=10, sock_read=15)

M_KEYS = ["Jan", "Feb", "Mar", "Apr", "Maj", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dec"]
M_FULL = [
    "Januar", "Februar", "Marts", "April", "Maj", "Juni",
    "Juli", "August", "September", "Oktober", "November", "December",
]


def archive_start_date(today: dt_mod.date | None = None) -> dt_mod.date:
    """Return Jan 1 of the previous calendar year (prev_year-01-01)."""
    ref = today or copenhagen_today()
    return dt_mod.date(ref.year - 1, 1, 1)


def _open_meteo_daily(payload: dict[str, Any]) -> dict[str, float]:
    daily = (payload or {}).get("daily") or {}
    out: dict[str, float] = {}
    for d, t in zip(daily.get("time") or [], daily.get("temperature_2m_mean") or []):
        if t is not None:
            out[str(d)] = round(float(t), 1)
    return out


def _approx_monthly_hdd(monthly_avg_t: dict[str, float]) -> dict[str, float]:
    """HDD17 from monthly mean temperature when the daily archive is not in cache."""
    out: dict[str, float] = {}
    for ym, temp in monthly_avg_t.items():
        try:
            year, month = int(ym[:4]), int(ym[5:7])
            days = calendar.monthrange(year, month)[1]
        except (TypeError, ValueError):
            continue
        out[ym] = round(max(0.0, HDD_BASE - float(temp)) * days, 1)
    return out


def _insights_from_monthly(
    state: dict[str, Any],
    monthly_avg_t: dict[str, float],
    mon_hdd: dict[str, float],
    *,
    today: dt_mod.date | None = None,
) -> dict[str, Any]:
    """R², baseload and kWh/HDD from the current monthly series and stored temps."""
    pairs: list[tuple[float, float]] = []
    summer_vals: list[float] = []
    yr_totals: dict[str, dict[str, Any]] = {}
    cur_ym = (today or copenhagen_today()).strftime("%Y-%m")
    for y, mmap in (state.get("monthly") or {}).items():
        if not isinstance(mmap, dict):
            continue
        yr_totals[y] = {"kwh": 0.0, "hdd": 0.0, "months": 0}
        for idx, mk in enumerate(M_KEYS, 1):
            val = mmap.get(mk)
            if not isinstance(val, (int, float)) or isinstance(val, bool) or float(val) <= 0:
                continue
            ym = f"{y}-{idx:02d}"
            if ym in monthly_avg_t and ym != cur_ym:
                kwh = float(val)
                pairs.append((monthly_avg_t[ym], kwh))
                if idx in (7, 8):
                    summer_vals.append(kwh)
                yr_totals[y]["kwh"] += kwh
                yr_totals[y]["hdd"] += mon_hdd.get(ym, 0.0)
                yr_totals[y]["months"] += 1

    r2: float | None = None
    if len(pairs) > 5:
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        denom = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
        if denom > 0:
            r = sum((x - mx) * (y - my) for x, y in pairs) / denom
            r2 = round(r * r * 100, 1)

    # No invented default: a guessed 124 kWh/month would fabricate kWh/HDD
    # when summer months are missing or zero.
    baseload = round(sum(summer_vals) / len(summer_vals), 1) if summer_vals else None
    kwh_per_hdd: dict[str, float] = {}
    for y, st in sorted(yr_totals.items()):
        if st["hdd"] <= 0 or st["months"] < 6:
            continue
        if baseload is None:
            continue
        space = st["kwh"] - baseload * st["months"]
        if space <= 0:
            continue
        kwh_per_hdd[y] = round(space / st["hdd"], 2)

    return {
        "temp_r2_pct": r2,
        "temp_r2_reliable": bool(r2 is not None and r2 >= 25),
        "baseload_kwh_mo": baseload,
        "kwh_per_hdd": kwh_per_hdd,
    }


def refresh_insights(
    state: dict[str, Any],
    *,
    today: dt_mod.date | None = None,
) -> None:
    """Rebuild insights from the current monthly series and cached weather."""
    weather = state.get("weather") or {}
    monthly_avg_t = {
        str(k): float(v)
        for k, v in (weather.get("monthly_temp") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    if not monthly_avg_t:
        return
    mon_hdd = {
        str(k): float(v)
        for k, v in (weather.get("monthly_hdd") or {}).items()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    if not mon_hdd:
        mon_hdd = _approx_monthly_hdd(monthly_avg_t)
    state["insights"] = _insights_from_monthly(state, monthly_avg_t, mon_hdd, today=today)


def _compute_weather_and_insights(
    state: dict[str, Any],
    daily_temp: dict[str, float],
    *,
    today: dt_mod.date | None = None,
) -> dict[str, Any]:
    """Compute monthly/daily temp, R², baseload, and kWh/HDD17 from archive temps."""
    ref_today = today or copenhagen_today()
    if not daily_temp:
        weather = state.get("weather") or {}
        refresh_insights(state, today=ref_today)
        return {"weather": weather, "insights": state.get("insights") or {}}

    mon_t: dict[str, list[float]] = {}
    mon_hdd: dict[str, float] = {}
    for d, t in daily_temp.items():
        ym = d[:7]
        mon_t.setdefault(ym, []).append(t)
        mon_hdd[ym] = mon_hdd.get(ym, 0.0) + max(0.0, HDD_BASE - t)

    monthly_avg_t = {ym: round(sum(vs) / len(vs), 1) for ym, vs in sorted(mon_t.items())}
    cur_yr = str(ref_today.year)
    prev_yr = str(ref_today.year - 1)
    year_prefixes = (prev_yr + "-", cur_yr + "-")
    compact_m_temp = {
        ym: v for ym, v in monthly_avg_t.items() if ym.startswith(year_prefixes)
    }
    compact_m_hdd = {
        ym: round(v, 1) for ym, v in mon_hdd.items() if ym.startswith(year_prefixes)
    }
    recent_d_temp = dict(sorted(daily_temp.items())[-120:])
    weather = {
        "monthly_temp": compact_m_temp,
        "monthly_hdd": compact_m_hdd,
        "daily_temp": recent_d_temp,
    }
    insights = _insights_from_monthly(state, monthly_avg_t, mon_hdd, today=ref_today)
    return {"weather": weather, "insights": insights}


async def async_fetch_open_meteo_recent(
    session: Any, lat: float, lon: float
) -> dict[str, float]:
    """Open-Meteo daily means for the last 7 days + today (forecast API)."""
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={lat}&longitude={lon}"
        "&daily=temperature_2m_mean"
        "&timezone=Europe/Copenhagen&past_days=7&forecast_days=1"
    )
    async with session.get(url, timeout=_OPEN_METEO_TIMEOUT) as resp:
        resp.raise_for_status()
        data = await resp.json()
    return _open_meteo_daily(data)


async def async_fetch_open_meteo_archive(
    session: Any,
    lat: float,
    lon: float,
    start: dt_mod.date | None = None,
    end: dt_mod.date | None = None,
    *,
    today: dt_mod.date | None = None,
) -> dict[str, float]:
    """Open-Meteo historical daily means from ``start`` (default prev_year-01-01) to yesterday."""
    ref_today = today or copenhagen_today()
    start_d = (start or archive_start_date(ref_today)).isoformat()
    end_d = (end or (ref_today - dt_mod.timedelta(days=1))).isoformat()
    url = (
        "https://archive-api.open-meteo.com/v1/archive"
        f"?latitude={lat}&longitude={lon}"
        f"&start_date={start_d}&end_date={end_d}"
        "&daily=temperature_2m_mean&timezone=Europe%2FCopenhagen"
    )
    async with session.get(url, timeout=_OPEN_METEO_TIMEOUT) as resp:
        resp.raise_for_status()
        meteo = await resp.json()
    return _open_meteo_daily(meteo)


async def async_update_weather(
    state: dict[str, Any],
    *,
    location: Location | None,
    entity_id: str | None,
    today: dt_mod.date,
    fetch_sensor_days: Callable[
        [dt_mod.date, dt_mod.date, dt_mod.date | None],
        Awaitable[tuple[dict[str, float], str | None]],
    ],
    fetch_recent: Callable[[float, float], Awaitable[dict[str, float]]],
    fetch_archive: Callable[
        [float, float, dt_mod.date | None, dt_mod.date | None],
        Awaitable[dict[str, float]],
    ],
) -> None:
    """Update 7d HDD and daily/monthly weather archive with Open-Meteo lag backfill.

    - ``hdd_7d`` sums the last 7 complete days (``today - 7`` .. ``today - 1``).
    - Archive starts at ``prev_year-01-01`` (2 calendar years) instead of 2022-01-01.
    - ``recent`` temperatures are merged into ``archive`` for any trailing days
      where Open-Meteo's ERA5 archive lags by 2–5 days.
    """
    signature = source_signature(location, entity_id)
    same_source = state.get("weather_source_sig") == signature
    today_s = today.isoformat()
    info = dict(state.get("outdoor_temp_parts") or {}) if same_source else {}
    sensor_status: str | None = state.get("outdoor_temp_sensor_status") if same_source else None

    recent_meteo: dict[str, float] = {}
    recent_fetched = False

    if (
        same_source
        and state.get("weather_7d_fetched_on") == today_s
        and state.get("hdd_7d") is not None
    ):
        _LOGGER.debug("Skipping 7 d outdoor temperatures (already fetched %s)", today_s)
    else:
        # Exactly 7 complete days: today-7 through today-1.
        window = [(today - dt_mod.timedelta(days=n)).isoformat() for n in range(7, 0, -1)]
        sensor, status = await fetch_sensor_days(
            today - dt_mod.timedelta(days=7), today - dt_mod.timedelta(days=1), today
        )
        sensor_status = status or sensor_status
        if location and any(d not in sensor for d in window):
            recent_fetched = True
            try:
                recent_meteo = await fetch_recent(location.latitude, location.longitude)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional Open-Meteo 7d failed: %s", err)
        temps, by_day = merge_daily(window, sensor, recent_meteo)
        if temps:
            state["hdd_7d"] = round(sum(max(0.0, HDD_BASE - t) for t in temps.values()), 1)
            state["weather_7d_fetched_on"] = today_s
            info["recent"] = part_summary(by_day, location)

    if same_source and state.get("weather_archive_fetched_on") == today_s and state.get("weather"):
        _LOGGER.debug("Skipping outdoor temperature archive (already fetched %s)", today_s)
    else:
        start = archive_start_date(today)
        end = today - dt_mod.timedelta(days=1)
        days: list[str] = []
        cur = start
        while cur <= end:
            days.append(cur.isoformat())
            cur += dt_mod.timedelta(days=1)
        sensor, status = await fetch_sensor_days(start, end, None)
        sensor_status = status or sensor_status
        missing = [d for d in days if d not in sensor]
        archive_meteo: dict[str, float] = {}
        meteo_failed = False
        if location and missing:
            try:
                archive_meteo = await fetch_archive(
                    location.latitude,
                    location.longitude,
                    dt_mod.date.fromisoformat(missing[0]),
                    dt_mod.date.fromisoformat(missing[-1]),
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Optional Open-Meteo archive failed: %s", err)
                meteo_failed = True
        if meteo_failed and same_source and state.get("weather"):
            pass  # keep yesterday's complete history rather than a partial one
        else:
            # Close Open-Meteo's 2–5 day ERA5 archive lag by backfilling missing
            # trailing days with the forecast/recent API values.
            end_s = end.isoformat()
            still_missing_recent = [
                d
                for d in missing
                if d not in archive_meteo
                and d <= end_s
                and d >= (today - dt_mod.timedelta(days=7)).isoformat()
            ]
            if location and still_missing_recent and not recent_fetched and not recent_meteo:
                recent_fetched = True
                try:
                    recent_meteo = await fetch_recent(location.latitude, location.longitude)
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug("Optional Open-Meteo lag backfill failed: %s", err)
            merged_meteo = {
                **{d: t for d, t in recent_meteo.items() if d <= end_s},
                **archive_meteo,
            }
            daily_temp, by_day = merge_daily(days, sensor, merged_meteo)
            if daily_temp:
                computed = _compute_weather_and_insights(state, daily_temp, today=today)
                weather = dict(computed["weather"])
                months = source_by_month(by_day)
                weather["temp_source_by_month"] = {
                    ym: src
                    for ym, src in months.items()
                    if ym in (weather.get("monthly_temp") or {})
                }
                state["weather"] = weather
                state["insights"] = computed["insights"]
                state["weather_archive_fetched_on"] = today_s
                info["archive"] = part_summary(by_day, location)

    state["weather_source_sig"] = signature
    state["outdoor_temp_parts"] = info
    state["outdoor_temp_sensor_status"] = sensor_status if entity_id else None
    refresh_insights(state, today=today)
