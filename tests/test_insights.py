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
    assert pos_res["heat_loss_w_per_k"] is None
    assert pos_res["fit_line"] == []


def test_dst_spring_forward_and_fall_back_utc_buckets_and_merge() -> None:
    from datetime import timezone
    from kmd_easy_energy.insights import DK_TZ

    # 1. DST spring-forward: 2026-03-29 in Europe/Copenhagen has 23 hours (02:00 skipped)
    spring_start = datetime(2026, 3, 29, 0, 0, tzinfo=DK_TZ).astimezone(timezone.utc)
    spring_end = datetime(2026, 3, 30, 0, 0, tzinfo=DK_TZ).astimezone(timezone.utc)
    spring_hours = []
    cur = spring_start
    while cur < spring_end:
        spring_hours.append({"DateFrom": cur.isoformat(), "Value": 1.5, "IsComplete": True})
        cur += timedelta(hours=1)
    assert len(spring_hours) == 23
    spring_buckets = hourly_points_to_buckets(spring_hours)
    assert len(spring_buckets) == 23
    assert all(b[0].tzinfo == timezone.utc for b in spring_buckets)

    # 2. DST fall-back: 2026-10-25 in Europe/Copenhagen has 25 hours (02:00+02:00 & 02:00+01:00!)
    # Explicitly pass local offsets (+02:00 fold=0 and +01:00 fold=1) to catch PEP 495 collision!
    fall_start = datetime(2026, 10, 25, 0, 0, tzinfo=DK_TZ).astimezone(timezone.utc)
    fall_end = datetime(2026, 10, 26, 0, 0, tzinfo=DK_TZ).astimezone(timezone.utc)
    fall_hours = []
    cur = fall_start
    idx = 1
    while cur < fall_end:
        local_iso = cur.astimezone(DK_TZ).isoformat()
        fall_hours.append({"DateFrom": local_iso, "Value": float(idx), "IsComplete": True})
        cur += timedelta(hours=1)
        idx += 1
    assert len(fall_hours) == 25
    # Verify the two 02:00 local hours exist with distinct offsets
    assert any("T02:00:00+02:00" in h["DateFrom"] for h in fall_hours)
    assert any("T02:00:00+01:00" in h["DateFrom"] for h in fall_hours)

    fall_buckets = hourly_points_to_buckets(fall_hours)
    assert len(fall_buckets) == 25  # Neither 02:00 hour collapsed!
    assert sum(v for _, v in fall_buckets) == sum(range(1, 26))

    # merge_hourly_points sorts +02:00 BEFORE +01:00 chronologically and dedups Z vs +02:00
    merged = merge_hourly_points(
        [
            {"DateFrom": "2026-10-25T02:00:00+01:00", "Value": 4.0, "IsComplete": True},
            {"DateFrom": "2026-10-25T02:00:00+02:00", "Value": 3.0, "IsComplete": True},
            {"DateFrom": "2026-10-25T00:00:00Z", "Value": 3.0, "IsComplete": True},
        ]
    )
    assert len(merged) == 2
    assert merged[0]["Value"] == 3.0
    assert merged[1]["Value"] == 4.0


def test_non_finite_and_negative_values_guarded() -> None:
    from datetime import timezone

    series = [
        {"DateFrom": "2026-11-01T00:00:00Z", "Value": float("nan"), "IsComplete": True},
        {"DateFrom": "2026-11-01T01:00:00Z", "Value": float("inf"), "IsComplete": True},
        {"DateFrom": "2026-11-01T02:00:00Z", "Value": -3.5, "IsComplete": True},
        {"DateFrom": "2026-11-01T03:00:00Z", "Value": 5.0, "IsComplete": True},
    ]
    buckets = hourly_points_to_buckets(series)
    assert len(buckets) == 2
    assert buckets[0][1] == 0.0  # negative clamped to 0.0
    assert buckets[1][1] == 5.0
    rows = cumulative_statistic_rows(
        [
            (datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc), float("nan")),
            (datetime(2026, 11, 1, 1, 0, tzinfo=timezone.utc), -2.0),
            (datetime(2026, 11, 1, 2, 0, tzinfo=timezone.utc), 4.0),
        ]
    )
    assert [r["state"] for r in rows] == [0.0, 4.0]
    assert [r["sum"] for r in rows] == [0.0, 4.0]


def test_cooling_motivation_and_dhw_aware_prognose_and_energisignatur() -> None:
    from kmd_easy_energy.insights import (
        cooling_motivation_dkk_per_kwh,
        cooling_motivation_status,
        motivation_margin_c,
    )

    # Unmotivated utility (None/0 thresholds) -> None (not neutral/penalty)
    assert motivation_status(45.0, None, None) is None
    assert motivation_status(45.0, 0.0, 0.0) is None

    # ΔT cooling linear + deadband
    assert cooling_motivation_status(22.0, bonus_min_c=36.0, penalty_max_c=25.0) == STATUS_PENALTY
    assert cooling_motivation_status(30.0, bonus_min_c=36.0, penalty_max_c=25.0) == STATUS_NEUTRAL
    assert cooling_motivation_status(39.0, bonus_min_c=36.0, penalty_max_c=25.0) == STATUS_BONUS
    assert cooling_motivation_dkk_per_kwh(22.0, bonus_min_c=36.0, penalty_max_c=25.0, rate=0.01) == 0.03
    assert cooling_motivation_dkk_per_kwh(39.0, bonus_min_c=36.0, penalty_max_c=25.0, rate=0.01) == -0.03
    assert motivation_margin_c(mode="cooling", cooling_c=30.0, cooling_min_c=25.0) == 5.0
    assert motivation_margin_c(mode="cooling", cooling_c=22.0, cooling_min_c=25.0) == -3.0

    # ΔT cooling tiered brackets (Galten style: <30, <20, <10 °C)
    tiers = [
        {"below_c": 10.0, "dkk_per_kwh": 0.10},
        {"below_c": 20.0, "dkk_per_kwh": 0.05},
        {"below_c": 30.0, "dkk_per_kwh": 0.025},
    ]
    assert cooling_motivation_status(25.0, tiers=tiers) == STATUS_PENALTY
    assert cooling_motivation_status(32.0, tiers=tiers) == STATUS_NEUTRAL
    assert cooling_motivation_dkk_per_kwh(8.0, tiers=tiers) == 0.10
    assert cooling_motivation_dkk_per_kwh(18.0, tiers=tiers) == 0.05
    assert cooling_motivation_dkk_per_kwh(25.0, tiers=tiers) == 0.025
    assert cooling_motivation_dkk_per_kwh(32.0, tiers=tiers) == 0.0

    # DHW-aware kwh_per_hdd & forecast_annual:
    # 1) Mild shoulder season (<60 HDD over 28d) -> returns None (prevents 5x spike)
    end = date(2026, 9, 28)
    mild_kwh = {end - timedelta(days=i): 8.0 for i in range(28)}
    mild_hdd = {end - timedelta(days=i): 1.0 for i in range(28)}  # 28 HDD < 60
    assert kwh_per_hdd(mild_kwh, mild_hdd, end=end) is None

    # 2) Heating + warm summer baseload (5 kWh/day DHW + 2.0 kWh/HDD space heating)
    end_w = date(2026, 11, 20)
    dhw_kwh = {}
    dhw_hdd = {}
    for i in range(10):
        d = date(2026, 7, 1) + timedelta(days=i)
        dhw_kwh[d] = 5.0
        dhw_hdd[d] = 0.0
    for i in range(20):
        d = end_w - timedelta(days=i)
        dhw_kwh[d] = 5.0 + 2.0 * 10.0  # 25 kWh/day (5 DHW + 20 space heating)
        dhw_hdd[d] = 10.0
    # Space-heating kWh/HDD is cleanly 2.0 (NOT inflated to 2.5!)
    assert kwh_per_hdd(dhw_kwh, dhw_hdd, end=end_w) == 2.0
    fc = forecast_annual(8000.0, 2.0, 3100.0, date(2026, 11, 20), baseload_kwh_day=5.0)
    assert fc["dhw_baseload_kwh_day"] == 5.0
    assert fc["normalized_annual_kwh"] == round(2.0 * 3100.0 + 5.0 * 365, 1)
    assert fc["forecast_annual_kwh"] > 8000.0

    # Energisignatur heat_loss_w_per_k = slope_kwh_per_c * 1000 / 24
    today = date(2026, 12, 6)
    sig_kwh = {today - timedelta(days=21 - i): round(60.0 - 2.4 * (-2.0 + i * 0.6), 2) for i in range(1, 20)}
    sig_temp = {(today - timedelta(days=21 - i)).isoformat(): round(-2.0 + i * 0.6, 1) for i in range(1, 20)}
    sig = analyze_temp_consumption_correlation(sig_kwh, sig_temp, today=today, price_dkk_per_kwh=0.75)
    assert sig["reliable"] is True
    assert sig["slope_kwh_per_c"] == 2.4
    assert sig["heat_loss_w_per_k"] == 100.0  # 2.4 kWh/°C/day = 100 W/K
    assert sig["dkk_per_deg_c"] == 1.8

    # Leak detection: summer low-kWh noise (4.5 vs 2.5 kWh) must NOT trigger (<5 kWh excess)
    t_sum = date(2026, 7, 20)
    sum_kwh = {t_sum: 4.5, **{t_sum - timedelta(days=7 * w): 2.5 for w in range(1, 6)}}
    sum_hdd = {t_sum: 0.5, **{t_sum - timedelta(days=7 * w): 0.5 for w in range(1, 6)}}
    sum_res = detect_abnormal_consumption(sum_kwh, sum_hdd, t_sum)
    assert sum_res["abnormal"] is False
    assert sum_res["reason"] == "weekday_average"  # below 3.0 HDD scaling floor


def test_detect_abnormal_consumption_with_heating_signature_context() -> None:
    today = date(2026, 12, 10)
    target = today - timedelta(days=1)

    # Build 15 prior days following kwh = 60 - 2.5 * temp (only 2 same-weekday samples)
    daily_kwh: dict[date, float] = {}
    daily_temp: dict[str, float] = {}
    for offset in range(2, 17):
        d = today - timedelta(days=offset)
        t = -2.0 + (offset * 0.7)
        daily_temp[d.isoformat()] = round(t, 1)
        daily_kwh[d] = round(60.0 - 2.5 * t, 2)

    sig = analyze_temp_consumption_correlation(daily_kwh, daily_temp, today=today)
    assert sig["reliable"] is True

    # 1. Cold snap on target (-6.0 °C -> expected 75.0 kWh): 76.0 kWh is normal for -6 °C
    daily_kwh[target] = 76.0
    cold_ok = detect_abnormal_consumption(
        daily_kwh,
        None,
        target,
        heating_signature=sig,
        target_temp_c=-6.0,
    )
    assert cold_ok["abnormal"] is False
    assert cold_ok["reason"] == "signature_adjusted"
    assert cold_ok["expected_kwh"] == 75.0
    assert cold_ok["target_temp_c"] == -6.0
    assert cold_ok["excess_kwh"] == 1.0
    assert cold_ok["signature_slope_kwh_per_c"] == 2.5

    # 2. Mild-day leak on target (8.0 °C -> expected 40.0 kWh): 72.0 kWh (+80%, +32 kWh) trips alert
    daily_kwh[target] = 72.0
    leak_res = detect_abnormal_consumption(
        daily_kwh,
        None,
        target,
        heating_signature=sig,
        target_temp_c=8.0,
    )
    assert leak_res["abnormal"] is True
    assert leak_res["reason"] == "signature_adjusted_high"
    assert leak_res["expected_kwh"] == 40.0
    assert leak_res["target_temp_c"] == 8.0
    assert leak_res["excess_kwh"] == 32.0
