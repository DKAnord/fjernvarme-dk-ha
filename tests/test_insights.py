"""Pure helpers for statistics, motivation, forecasts and leak detection."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from kmd_easy_energy.insights import (
    STATUS_BONUS,
    STATUS_NEUTRAL,
    STATUS_PENALTY,
    analyze_temp_consumption_correlation,
    cumulative_statistic_rows,
    detect_abnormal_consumption,
    forecast_annual,
    hour_start_local,
    hourly_points_to_buckets,
    kwh_per_hdd,
    merge_hourly_points,
    motivation_dkk_per_kwh,
    motivation_status,
)


def test_hourly_buckets_and_cumulative_sum() -> None:
    series = [
        {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1.0, "IsComplete": True},
        {"DateFrom": "2026-11-01T01:00:00.000Z", "Value": 2.0, "IsComplete": True},
        # incomplete last hour is skipped
        {"DateFrom": "2026-11-01T02:00:00.000Z", "Value": 9.0, "IsComplete": False},
        # duplicate hour averages
        {"DateFrom": "2026-11-01T01:00:00.000Z", "Value": 4.0, "IsComplete": True},
    ]
    buckets = hourly_points_to_buckets(series)
    assert len(buckets) == 2
    # 00:00 UTC on 1 Nov 2026 is 01:00 Copenhagen (CET, UTC+1)
    assert buckets[0][0] == datetime(2026, 11, 1, 1, 0, tzinfo=ZoneInfo("Europe/Copenhagen"))
    assert buckets[1][1] == 3.0  # avg of 2 and 4
    rows = cumulative_statistic_rows(buckets)
    assert rows[0]["state"] == 1.0
    assert rows[0]["sum"] == 1.0
    assert rows[1]["state"] == 3.0
    assert rows[1]["sum"] == 4.0


def test_merge_hourly_points_prefers_complete() -> None:
    merged = merge_hourly_points(
        [{"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1, "IsComplete": False}],
        [{"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 2, "IsComplete": True}],
    )
    assert len(merged) == 1
    assert merged[0]["Value"] == 2
    assert merged[0]["IsComplete"] is True


def test_merge_hourly_points_replaces_cached_complete_zero() -> None:
    """A complete 0 (KMD's zero-filled midnight hour) heals once the real value arrives."""
    key = "2026-12-11T23:00:00.000Z"  # 00:00 local time on 12 Dec
    cached = [{"DateFrom": key, "Value": 0, "IsComplete": True}]
    real = [{"DateFrom": key, "Value": 11, "IsComplete": True}]
    assert merge_hourly_points(cached, real)[0]["Value"] == 11
    # Never the other way round, and existing readings are left alone.
    assert merge_hourly_points(real, cached)[0]["Value"] == 11
    assert merge_hourly_points(real, [{"DateFrom": key, "Value": 12, "IsComplete": True}])[0]["Value"] == 11
    # An incomplete value must not replace a complete zero.
    assert merge_hourly_points(cached, [{"DateFrom": key, "Value": 5, "IsComplete": False}])[0]["Value"] == 0


def test_hour_start_local_floors() -> None:
    dt = datetime(2026, 11, 1, 10, 45, tzinfo=ZoneInfo("Europe/Copenhagen"))
    assert hour_start_local(dt).minute == 0


def test_motivation_status_and_rate() -> None:
    assert motivation_status(25.0, 30.0, 40.0) == STATUS_BONUS
    assert motivation_status(35.0, 30.0, 40.0) == STATUS_NEUTRAL
    assert motivation_status(42.0, 30.0, 40.0) == STATUS_PENALTY
    assert motivation_status(None, 30.0, 40.0) is None
    # 5 °C under 30 °C at 0.01 DKK/kWh/K → -0.05
    assert motivation_dkk_per_kwh(25.0, 30.0, 40.0, 0.01) == -0.05
    assert motivation_dkk_per_kwh(35.0, 30.0, 40.0, 0.01) == 0.0
    assert motivation_dkk_per_kwh(42.0, 30.0, 40.0, 0.01) == 0.02

    # Penalty-only mode (allow_bonus=False, e.g. Hillerød Forsyning): no bonus below threshold.
    assert motivation_status(32.0, 0.0, 47.0, allow_bonus=False) == STATUS_NEUTRAL
    assert motivation_status(47.0, 0.0, 47.0, allow_bonus=False) == STATUS_NEUTRAL
    assert motivation_status(49.0, 0.0, 47.0, allow_bonus=False) == STATUS_PENALTY
    assert motivation_dkk_per_kwh(32.0, 0.0, 47.0, 0.0067, allow_bonus=False) == 0.0
    assert motivation_dkk_per_kwh(49.0, 0.0, 47.0, 0.0067, allow_bonus=False) == round(2.0 * 0.0067, 5)


def test_kwh_per_hdd_and_forecast() -> None:
    end = date(2026, 11, 21)
    daily_kwh = {}
    daily_hdd = {}
    for i in range(14):
        day = end - timedelta(days=i)
        daily_kwh[day] = 20.0
        daily_hdd[day] = 10.0
    assert kwh_per_hdd(daily_kwh, daily_hdd, lookback_days=14, end=end) == 2.0
    result = forecast_annual(1000.0, 2.0, 3100.0, date(2026, 11, 22))
    assert result["normalized_annual_kwh"] == 6200.0
    assert result["forecast_annual_kwh"] is not None
    assert result["forecast_annual_kwh"] > 1000.0
    assert result["remaining_hdd_estimate"] > 0


def test_abnormal_consumption_hdd_adjusted() -> None:
    target = date(2026, 11, 21)  # Saturday
    daily_kwh = {target: 30.0}
    daily_hdd = {target: 10.0}
    for weeks in range(1, 6):
        prior = target - timedelta(days=7 * weeks)
        daily_kwh[prior] = 10.0
        daily_hdd[prior] = 10.0
    result = detect_abnormal_consumption(daily_kwh, daily_hdd, target)
    assert result["abnormal"] is True
    assert result["samples"] == 5
    assert result["expected_kwh"] == 10.0
    assert result["ratio"] == 3.0

    # Same kWh but a much colder day should not trip once HDD-adjusted
    daily_kwh[target] = 20.0
    daily_hdd[target] = 20.0
    ok = detect_abnormal_consumption(daily_kwh, daily_hdd, target)
    assert ok["abnormal"] is False
    assert ok["reason"] == "hdd_adjusted"

    thin = detect_abnormal_consumption({target: 30.0}, {}, target)
    assert thin["abnormal"] is False
    assert thin["reason"] == "insufficient_history"


def test_analyze_temp_consumption_correlation() -> None:
    today = date(2026, 12, 6)
    # 1. Clean winter linear relation: kwh = 60 - 2.5 * temp (slope = 2.5 kWh/°C)
    daily_kwh = {}
    daily_temp = {}
    for i in range(1, 21):
        d = today - timedelta(days=21 - i)
        t = -2.0 + (i * 0.6)  # -1.4 .. 10.0 °C
        daily_temp[d.isoformat()] = round(t, 1)
        daily_kwh[d] = round(60.0 - 2.5 * t, 1)
    # Add partial day and today (both must be excluded)
    partial_d = today - timedelta(days=1)
    daily_kwh[today] = 999.0
    daily_temp[today.isoformat()] = 5.0

    res = analyze_temp_consumption_correlation(
        daily_kwh,
        daily_temp,
        today=today,
        partial_day_iso=partial_d.isoformat(),
        price_dkk_per_kwh=0.80,
    )
    assert res["days"] == 19
    assert res["reliable"] is True
    assert res["r2_pct"] > 99.0
    assert res["slope_kwh_per_c"] == 2.5
    assert res["dkk_per_deg_c"] == 2.0
    assert res["intercept_at_0c"] == 60.0
    assert len(res["fit_line"]) == 2
    assert len(res["points"]) == 19
    assert res["latest_day"]["date"] == (today - timedelta(days=2)).isoformat()

    # 2. Mixed heating + warm summer days -> piecewise knee + warm_baseload_kwh_day
    mixed_kwh = {}
    mixed_temp = {}
    for i in range(15):
        d = date(2026, 10, 1) + timedelta(days=i)
        t = 1.0 + i * 0.8
        mixed_temp[d.isoformat()] = t
        mixed_kwh[d] = 40.0 - 2.0 * t
    for i in range(7):
        d = date(2026, 8, 1) + timedelta(days=i)
        mixed_temp[d.isoformat()] = 19.0 + i * 0.5
        mixed_kwh[d] = 8.0
    mixed_res = analyze_temp_consumption_correlation(
        mixed_kwh, mixed_temp, today=today
    )
    assert mixed_res["reliable"] is True
    assert mixed_res["warm_baseload_kwh_day"] == 8.0
    assert mixed_res["slope_kwh_per_c"] == 2.0
    assert len(mixed_res["fit_line"]) == 3
    assert mixed_res["fit_line"][1] == [16.0, 8.0]

    # 3. Too few days or narrow temperature spread -> {}
    assert analyze_temp_consumption_correlation(
        {date(2026, 11, d): 20.0 for d in range(1, 8)},
        {f"2026-11-{d:02d}": float(d) for d in range(1, 8)},
        today=today,
    ) == {}
    assert analyze_temp_consumption_correlation(
        {date(2026, 11, d): 20.0 + d for d in range(1, 15)},
        {f"2026-11-{d:02d}": 5.0 + (d % 2) * 0.5 for d in range(1, 15)},
        today=today,
    ) == {}

    # 4. Positive correlation (higher consumption when warmer) -> reliable=False
    pos_kwh = {date(2026, 11, d): 10.0 + d * 2.0 for d in range(1, 15)}
    pos_temp = {f"2026-11-{d:02d}": float(d) for d in range(1, 15)}
    pos_res = analyze_temp_consumption_correlation(pos_kwh, pos_temp, today=today)
    assert pos_res["reliable"] is False
    assert pos_res["slope_kwh_per_c"] is None
    assert pos_res["fit_line"] == []
