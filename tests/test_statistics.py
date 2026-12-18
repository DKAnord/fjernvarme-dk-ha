"""Energy dashboard statistics import."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kmd_easy_energy.const import (
    CONF_FIXED_FEE_DKK_PER_YEAR,
    CONF_HEATED_AREA_M2,
    CONF_PRICE_DKK_PER_KWH,
    CONF_UTILITY_ID,
)
from kmd_easy_energy.statistics import (
    async_get_statistics_base_sums,
    build_cost_buckets,
    cost_statistic_id,
    energy_statistic_id,
    import_hourly_statistics,
    volume_statistic_id,
)


def test_statistic_ids() -> None:
    assert energy_statistic_id("abc") == "kmd_easy_energy:energy_abc"
    assert volume_statistic_id("abc") == "kmd_easy_energy:volume_abc"
    assert cost_statistic_id("abc") == "kmd_easy_energy:cost_abc"


def test_statistic_ids_normalize_uppercase_ulid() -> None:
    from homeassistant.components.recorder.statistics import valid_statistic_id

    ulid = "01M80451DZVEQJHQM9NP0W3ZBW"
    esid = energy_statistic_id(ulid)
    vsid = volume_statistic_id(ulid)
    csid = cost_statistic_id(ulid)
    assert esid == "kmd_easy_energy:energy_01m80451dzveqjhqm9np0w3zbw"
    assert vsid == "kmd_easy_energy:volume_01m80451dzveqjhqm9np0w3zbw"
    assert csid == "kmd_easy_energy:cost_01m80451dzveqjhqm9np0w3zbw"
    assert valid_statistic_id(esid)
    assert valid_statistic_id(vsid)
    assert valid_statistic_id(csid)
    assert valid_statistic_id(energy_statistic_id("Entry-With-Hyphens"))
    assert valid_statistic_id(cost_statistic_id("Entry-With-Hyphens"))


def test_import_skips_without_recorder() -> None:
    hass = MagicMock()
    hass.config.components = set()
    entry = SimpleNamespace(entry_id="e1", title="Kredsløb")
    result = import_hourly_statistics(
        hass,
        entry,
        {
            "hourly_kwh": [
                {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1, "IsComplete": True}
            ]
        },
    )
    assert result == {"energy": 0, "volume": 0, "cost": 0}


def test_import_queues_external_statistics() -> None:
    hass = MagicMock()
    hass.config.components = {"recorder"}
    entry = SimpleNamespace(entry_id="e1", title="Kredsløb")
    state = {
        "hourly_kwh": [
            {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1.0, "IsComplete": True},
            {"DateFrom": "2026-11-01T01:00:00.000Z", "Value": 2.0, "IsComplete": True},
        ],
        "hourly_m3": [
            {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 0.1, "IsComplete": True},
        ],
    }
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        result = import_hourly_statistics(hass, entry, state)
    assert result == {"energy": 2, "volume": 1, "cost": 0}
    assert add.call_count == 2
    energy_meta = add.call_args_list[0].args[1]
    assert energy_meta["statistic_id"] == "kmd_easy_energy:energy_e1"
    assert energy_meta["source"] == "kmd_easy_energy"
    assert energy_meta["has_sum"] is True
    assert energy_meta["unit_class"] == "energy"
    rows = list(add.call_args_list[0].args[2])
    assert rows[-1]["sum"] == 3.0


def test_import_queues_external_statistics_with_cost_for_kredslob() -> None:
    from homeassistant.components.recorder.models.statistics import StatisticMeanType

    hass = MagicMock()
    hass.config.components = {"recorder"}
    entry = SimpleNamespace(
        entry_id="e1",
        title="Kredsløb",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    state = {
        "hourly_kwh": [
            {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1.0, "IsComplete": True},
            {"DateFrom": "2026-11-01T01:00:00.000Z", "Value": 2.0, "IsComplete": True},
        ],
        "hourly_m3": [
            {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 0.1, "IsComplete": True},
        ],
    }
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        result = import_hourly_statistics(hass, entry, state)
    assert result == {"energy": 2, "volume": 1, "cost": 2}
    assert add.call_count == 3
    cost_meta = add.call_args_list[2].args[1]
    assert cost_meta["statistic_id"] == "kmd_easy_energy:cost_e1"
    assert cost_meta["name"] == "Kredsløb cost"
    assert cost_meta["source"] == "kmd_easy_energy"
    assert cost_meta["unit_of_measurement"] == "DKK"
    assert cost_meta["unit_class"] is None
    assert cost_meta["has_sum"] is True
    assert cost_meta["mean_type"] == StatisticMeanType.NONE
    cost_rows = list(add.call_args_list[2].args[2])
    assert [r["state"] for r in cost_rows] == [0.668, 1.336]
    assert [r["sum"] for r in cost_rows] == [0.668, 2.004]


def test_cost_statistics_cross_year_and_effective_from_transitions() -> None:
    hass = MagicMock()
    hass.config.components = {"recorder"}

    kred_entry = SimpleNamespace(
        entry_id="k1",
        title="Kredsløb",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    kred_state = {
        "hourly_kwh": [
            {"DateFrom": "2026-12-31T11:00:00Z", "Value": 10.0, "IsComplete": True},
            {"DateFrom": "2027-01-01T11:00:00Z", "Value": 10.0, "IsComplete": True},
        ]
    }
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        res = import_hourly_statistics(hass, kred_entry, kred_state, kinds=("cost",))
    assert res == {"energy": 0, "volume": 0, "cost": 2}
    rows = list(add.call_args_list[0].args[2])
    assert [r["state"] for r in rows] == [6.68, 7.175]
    assert [r["sum"] for r in rows] == [6.68, 13.855]

    silk_entry = SimpleNamespace(
        entry_id="s1",
        title="Silkeborg",
        data={CONF_UTILITY_ID: "silkeborg-forsyning"},
        options={},
    )
    silk_state = {
        "hourly_kwh": [
            {"DateFrom": "2027-01-31T11:00:00Z", "Value": 10.0, "IsComplete": True},
            {"DateFrom": "2027-02-01T11:00:00Z", "Value": 10.0, "IsComplete": True},
        ]
    }
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        res = import_hourly_statistics(hass, silk_entry, silk_state, kinds=("cost",))
    assert res["cost"] == 2
    rows = list(add.call_args_list[0].args[2])
    assert [r["state"] for r in rows] == [8.55, 10.4]
    assert [r["sum"] for r in rows] == [8.55, 18.95]


def test_cost_statistics_pre_2026_history_falls_back_to_earliest_tariff() -> None:
    entry = SimpleNamespace(
        entry_id="k1",
        title="Kredsløb",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    buckets = [
        (datetime(2025, 12, 15, 12, 0, tzinfo=timezone.utc), 10.0),
        (datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc), 10.0),
    ]
    cost = build_cost_buckets(entry, {}, buckets)
    assert len(cost) == 2
    assert cost[0][1] == pytest.approx(6.68)
    assert cost[1][1] == pytest.approx(6.68)


def test_cost_statistics_motivation_monthly_dynamic_asymmetric_cap_and_fallback() -> None:
    # 1) Kredsløb monthly bonus/penalty + missing month fallback
    kred_entry = SimpleNamespace(
        entry_id="k1",
        title="Kredsløb",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    kred_state = {
        "return_temp": {"monthly_2026": {"Jan": 28.0, "Feb": 42.0, "Mar": 35.0}}
    }
    kred_buckets = [
        (datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 28° -> 0.648
        (datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 42° -> 0.688
        (datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 35° -> 0.668
        (datetime(2026, 4, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # missing -> 0.668
    ]
    assert [round(v, 5) for _, v in build_cost_buckets(kred_entry, kred_state, kred_buckets)] == [
        6.48,
        6.88,
        6.68,
        6.68,
    ]

    # 2) Hillerød penalty-only + dynamic forward temperature curve
    hil_entry = SimpleNamespace(
        entry_id="h1",
        title="Hillerød",
        data={CONF_UTILITY_ID: "hillerod-forsyning"},
        options={},
    )
    hil_state = {
        "return_temp": {
            "forward_monthly_2026": {"Jan": 58.0, "Feb": 68.0},
            "monthly_2026": {"Jan": 42.0, "Feb": 42.0},
        }
    }
    hil_buckets = [
        (datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # exp 47°, rt 42° -> no bonus -> 0.67
        (datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # exp 37°, rt 42° -> +5% -> 0.7035
    ]
    assert [round(v, 5) for _, v in build_cost_buckets(hil_entry, hil_state, hil_buckets)] == [
        6.7,
        7.035,
    ]

    # 3) Fixed DKK/kWh/K asymmetric rates in 2026 (synthetic utility)
    asym_utilities = [
        {
            "id": "synthetic-asym-varme",
            "tariffs": [
                {
                    "year": 2026,
                    "effective_from": "2026-01-01",
                    "price_dkk_per_kwh": 0.6925,
                    "motivation_dkk_per_kwh_per_k": 0.01076,
                    "motivation_bonus_dkk_per_kwh_per_k": 0.00538,
                    "bonus_temp": 41.0,
                    "penalty_temp": 41.0,
                }
            ],
        }
    ]
    asym_entry = SimpleNamespace(
        entry_id="asym",
        title="Asym",
        data={CONF_UTILITY_ID: "synthetic-asym-varme"},
        options={},
    )
    asym_state = {"return_temp": {"monthly_2026": {"Jan": 39.0, "Feb": 43.0}}}
    asym_buckets = [
        (datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 0.6925 - 2*0.00538 = 0.68174
        (datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 0.6925 + 2*0.01076 = 0.71402
    ]
    assert [
        round(v, 5)
        for _, v in build_cost_buckets(asym_entry, asym_state, asym_buckets, utilities=asym_utilities)
    ] == [
        6.8174,
        7.1402,
    ]

    # 4) Middelfart ±20 % cap
    mid_entry = SimpleNamespace(
        entry_id="mid",
        title="Middelfart",
        data={CONF_UTILITY_ID: "middelfart-fjernvarme"},
        options={},
    )
    mid_state = {"return_temp": {"monthly_2026": {"Jan": 10.0, "Feb": 65.0}}}
    mid_buckets = [
        (datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 0.705 * 0.8 = 0.564
        (datetime(2026, 2, 10, 12, 0, tzinfo=timezone.utc), 10.0),  # 0.705 * 1.2 = 0.846
    ]
    assert [round(v, 5) for _, v in build_cost_buckets(mid_entry, mid_state, mid_buckets)] == [
        5.64,
        8.46,
    ]


def test_cost_statistics_excludes_fixed_fees_and_handles_custom_utility() -> None:
    silk_entry = SimpleNamespace(
        entry_id="s1",
        title="Silkeborg",
        data={CONF_UTILITY_ID: "silkeborg-forsyning"},
        options={CONF_HEATED_AREA_M2: 150.0, CONF_FIXED_FEE_DKK_PER_YEAR: 1100.0},
    )
    buckets = [(datetime(2027, 2, 1, 12, 0, tzinfo=timezone.utc), 10.0)]
    cost = build_cost_buckets(silk_entry, {}, buckets)
    assert cost[0][1] == pytest.approx(10.4)

    custom_no_price = SimpleNamespace(
        entry_id="c1",
        title="Custom",
        data={CONF_UTILITY_ID: "custom"},
        options={},
    )
    assert build_cost_buckets(custom_no_price, {}, buckets) == []

    custom_with_price = SimpleNamespace(
        entry_id="c2",
        title="Custom",
        data={CONF_UTILITY_ID: "custom"},
        options={CONF_PRICE_DKK_PER_KWH: 0.9},
    )
    assert build_cost_buckets(custom_with_price, {}, buckets)[0][1] == pytest.approx(9.0)


def test_cost_statistics_eforsyning_daily_buckets() -> None:
    from datetime import date
    from kmd_easy_energy.eforsyning_mapping import apply_eforsyning_data

    hass = MagicMock()
    hass.config.components = {"recorder"}
    readings = [
        {"date": "2026-11-02", "kwh": 25.0, "m3": 1.0, "temp_return": 37.0},
        {"date": "2026-11-03", "kwh": 30.0, "m3": 1.2, "temp_return": 37.0},
    ]
    state = apply_eforsyning_data({}, {"readings": readings}, date(2026, 11, 5))
    entry = SimpleNamespace(
        entry_id="ef1",
        title="Hjørring",
        data={CONF_UTILITY_ID: "hjorring-varmeforsyning"},
        options={},
    )
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        res = import_hourly_statistics(hass, entry, state)
    assert res == {"energy": 2, "volume": 2, "cost": 2}
    energy_meta = add.call_args_list[0].args[1]
    assert energy_meta["name"] == "Hjørring energy (daily)"
    assert "has_mean" not in energy_meta
    cost_rows = list(add.call_args_list[2].args[2])
    from kmd_easy_energy.insights import DK_TZ

    assert cost_rows[0]["start"].tzinfo == timezone.utc
    assert cost_rows[0]["start"].astimezone(DK_TZ).hour == 0
    assert [r["state"] for r in cost_rows] == [12.65625, 15.1875]
    assert [r["sum"] for r in cost_rows] == [12.65625, 27.84375]


@pytest.mark.asyncio
async def test_base_sums_anchoring_and_kinds_filter() -> None:
    hass = MagicMock()
    hass.config.components = {"recorder"}
    entry = SimpleNamespace(
        entry_id="e1",
        title="Kredsløb",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    state = {
        "hourly_kwh": [
            {"DateFrom": "2026-11-01T00:00:00.000Z", "Value": 1.0, "IsComplete": True},
            {"DateFrom": "2026-11-01T01:00:00.000Z", "Value": 2.0, "IsComplete": True},
        ],
    }

    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        res = import_hourly_statistics(
            hass,
            entry,
            state,
            base_sums={"energy": 100.0, "cost": 66.8},
        )
    assert res == {"energy": 2, "volume": 0, "cost": 2}
    assert add.call_count == 2
    energy_rows = list(add.call_args_list[0].args[2])
    cost_rows = list(add.call_args_list[1].args[2])
    assert [r["sum"] for r in energy_rows] == [101.0, 103.0]
    assert [r["sum"] for r in cost_rows] == [67.468, 68.804]

    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        res = import_hourly_statistics(hass, entry, state, kinds=("cost",))
    assert res == {"energy": 0, "volume": 0, "cost": 2}
    assert add.call_count == 1
    assert add.call_args_list[0].args[1]["statistic_id"] == "kmd_easy_energy:cost_e1"

    # Without recorder -> {}
    no_rec_hass = MagicMock()
    no_rec_hass.config.components = set()
    assert await async_get_statistics_base_sums(no_rec_hass, entry, state) == {}

    # With recorder -> queries statistic_during_period strictly before first bucket
    recorder = SimpleNamespace(
        async_add_executor_job=AsyncMock(side_effect=lambda fn, *a: fn(*a))
    )

    def fake_stat_during_period(_hass, start_time, end_time, stat_id, types, units):
        assert start_time is None
        assert end_time == datetime(2026, 11, 1, 0, 0, tzinfo=timezone.utc)
        assert types == {"change"}
        assert units is None
        if stat_id == "kmd_easy_energy:energy_e1":
            return {"change": 100.0}
        if stat_id == "kmd_easy_energy:cost_e1":
            return {"change": 66.8}
        return {"change": None}

    with (
        patch("homeassistant.components.recorder.get_instance", return_value=recorder),
        patch(
            "homeassistant.components.recorder.statistics.statistic_during_period",
            side_effect=fake_stat_during_period,
        ),
    ):
        base = await async_get_statistics_base_sums(hass, entry, state)
    assert base == {"energy": 100.0, "cost": 66.8}

    # Recorder lookup failure returns {} gracefully
    with patch(
        "homeassistant.components.recorder.get_instance",
        side_effect=KeyError("missing"),
    ):
        assert await async_get_statistics_base_sums(hass, entry, state) == {}


def test_cost_statistics_include_volume_m3_price() -> None:
    greve_entry = SimpleNamespace(
        entry_id="gr1",
        title="Greve",
        data={CONF_UTILITY_ID: "greve-fjernvarme"},
        options={},
    )
    state = {
        "hourly_kwh": [
            {"DateFrom": "2026-11-01T11:00:00Z", "Value": 10.0, "IsComplete": True},
        ],
        "hourly_m3": [
            {"DateFrom": "2026-11-01T11:00:00Z", "Value": 0.5, "IsComplete": True},
        ],
    }
    energy_buckets = [
        (datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc).astimezone(), 10.0)
    ]
    from kmd_easy_energy.insights import hourly_points_to_buckets

    eb = hourly_points_to_buckets(state["hourly_kwh"], complete_only=True)
    cost = build_cost_buckets(greve_entry, state, eb)
    assert len(cost) == 1
    # 10.0 kWh * 0.3375 + 0.5 m³ * 6.48 = 3.375 + 3.24 = 6.615 DKK
    assert cost[0][1] == pytest.approx(6.615)


def test_metadata_omits_has_mean_when_mean_type_present_and_includes_on_legacy() -> None:
    from homeassistant.components.recorder.models.statistics import StatisticMeanType
    from kmd_easy_energy.statistics import _metadata

    modern = _metadata(statistic_id="kmd_easy_energy:energy_a", name="A", unit="kWh", unit_class="energy")
    assert modern["mean_type"] == StatisticMeanType.NONE
    assert "has_mean" not in modern

    with patch("kmd_easy_energy.statistics._mean_type_none", return_value=None):
        legacy = _metadata(statistic_id="kmd_easy_energy:energy_a", name="A", unit="kWh", unit_class="energy")
    assert legacy["has_mean"] is False
    assert "mean_type" not in legacy


def test_build_cost_buckets_uses_copenhagen_local_day_at_year_rollover() -> None:
    # 2026-12-31T23:00:00Z is 2027-01-01 00:00 CET in Europe/Copenhagen -> MUST use 2027 Kredsløb tariff (0.7175)!
    entry = SimpleNamespace(
        entry_id="k1",
        title="Kredsløb",
        data={CONF_UTILITY_ID: "kredslob"},
        options={},
    )
    buckets = [
        (datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc), 10.0),  # 23:00 CET Dec 31 2026 -> 0.668
        (datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc), 10.0),  # 00:00 CET Jan 1 2027  -> 0.7175
    ]
    cost = build_cost_buckets(entry, {}, buckets)
    assert [round(v, 5) for _, v in cost] == [6.68, 7.175]


def test_build_cost_buckets_prorates_daily_m3_fallback_and_handles_cooling_motivation() -> None:
    greve_entry = SimpleNamespace(
        entry_id="gr1",
        title="Greve",
        data={CONF_UTILITY_ID: "greve-fjernvarme"},
        options={},
    )
    # Hourly m³ present ONLY for Nov 2; Nov 1 must fall back to daily_m3_history prorated by kWh share.
    state = {
        "hourly_m3": [
            {"DateFrom": "2026-11-02T10:00:00Z", "Value": 0.5, "IsComplete": True},
        ],
        "daily_m3_history": {"2026-11-01": 1.0},
    }
    energy_buckets = [
        (datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc), 10.0),  # 25% of Nov 1 kWh -> 0.25 m³
        (datetime(2026, 11, 1, 11, 0, tzinfo=timezone.utc), 30.0),  # 75% of Nov 1 kWh -> 0.75 m³
        (datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc), 10.0),  # hourly m³ 0.5
    ]
    cost = build_cost_buckets(greve_entry, state, energy_buckets)
    assert cost[0][1] == pytest.approx(10.0 * 0.3375 + 0.25 * 6.48)
    assert cost[1][1] == pytest.approx(30.0 * 0.3375 + 0.75 * 6.48)
    assert cost[2][1] == pytest.approx(10.0 * 0.3375 + 0.5 * 6.48)

    # ΔT cooling tiered motivation in build_cost_buckets
    cool_utils = [
        {
            "id": "galten-sim",
            "tariffs": [
                {
                    "year": 2026,
                    "price_dkk_per_kwh": 0.50,
                    "motivation_mode": "cooling",
                    "cooling_tiers": [
                        {"below_c": 10.0, "dkk_per_kwh": 0.10},
                        {"below_c": 20.0, "dkk_per_kwh": 0.05},
                        {"below_c": 30.0, "dkk_per_kwh": 0.025},
                    ],
                }
            ],
        }
    ]
    cool_entry = SimpleNamespace(entry_id="g1", title="Galten", data={CONF_UTILITY_ID: "galten-sim"}, options={})
    cool_state = {"daily_cooling": {"2026-11-01": 15.0, "2026-11-02": 32.0}}
    cool_buckets = [
        (datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc), 10.0),  # 15 °C < 20 -> +0.05 -> 0.55
        (datetime(2026, 11, 2, 10, 0, tzinfo=timezone.utc), 10.0),  # 32 °C >= 30 -> 0.0 -> 0.50
    ]
    cool_cost = build_cost_buckets(cool_entry, cool_state, cool_buckets, utilities=cool_utils)
    assert [round(v, 4) for _, v in cool_cost] == [5.5, 5.0]


def test_hybrid_daily_and_hourly_statistics_stitching() -> None:
    from kmd_easy_energy.statistics import build_hybrid_energy_buckets

    hass = MagicMock()
    hass.config.components = {"recorder"}
    entry = SimpleNamespace(
        entry_id="vd1",
        title="Verdo",
        data={CONF_UTILITY_ID: "verdo-randers"},
        options={},
    )
    # 2 older daily points (Nov 1, Nov 2) + overlapping daily point (Nov 3) + 2 hourly points on Nov 3
    state = {
        "daily_stat_kwh": [
            {"DateFrom": "2026-11-01T00:00:00+01:00", "Value": 20.0, "IsComplete": True},
            {"DateFrom": "2026-11-02T00:00:00+01:00", "Value": 25.0, "IsComplete": True},
            {"DateFrom": "2026-11-03T00:00:00+01:00", "Value": 999.0, "IsComplete": True},  # dropped (hourly covers Nov 3)
        ],
        "verdo_hours": {
            "2026-11-03T00:00:00+01:00": 1.5,
            "2026-11-03T01:00:00+01:00": 2.5,
        },
        "hourly_kwh": [],
    }
    buckets, is_hourly = build_hybrid_energy_buckets(state)
    assert is_hourly is True
    assert len(buckets) == 4  # Nov 1 daily + Nov 2 daily + 2 Nov 3 hours (NO duplicate Nov 3 daily!)
    assert [v for _, v in buckets] == [20.0, 25.0, 1.5, 2.5]
    # Strictly monotonic UTC timestamps
    assert all(buckets[i][0] < buckets[i + 1][0] for i in range(len(buckets) - 1))

    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add:
        res = import_hourly_statistics(hass, entry, state)
    assert res["energy"] == 4
    energy_meta = add.call_args_list[0].args[1]
    assert energy_meta["name"] == "Verdo energy (hourly)"
    rows = list(add.call_args_list[0].args[2])
    assert [r["sum"] for r in rows] == [20.0, 45.0, 46.5, 49.0]


def test_verdo_and_webtools_mappers_feed_hybrid_external_statistics_end_to_end() -> None:
    from datetime import date

    from kmd_easy_energy.coordinator import KMDEasyEnergyCoordinator
    from kmd_easy_energy.verdo_mapping import apply_verdo_data
    from kmd_easy_energy.webtools_mapping import apply_webtools_data

    today = date(2026, 11, 5)
    hass = MagicMock()
    hass.config.components = {"recorder"}

    # 1. Verdo: 800-day daily_stat_kwh + recent verdo_hours + daily_stat_m3
    verdo_state: dict = {"tariff": {"price_dkk_per_kwh": 0.80}}
    apply_verdo_data(
        verdo_state,
        {
            "daily_rows": [
                {"date": "2026-11-01", "kwh": 30.0, "m3": 0.9},
                {"date": "2026-11-02", "kwh": 25.0, "m3": 0.7},
                {"date": "2026-11-03", "kwh": 40.0, "m3": 1.1},  # replaced by hourly on Nov 3
            ],
            "hourly_intervals": [
                {"start": "2026-11-03T00:00:00+01:00", "kwh": 1.5},
                {"start": "2026-11-03T01:00:00+01:00", "kwh": 2.5},
                {"start": "2026-11-04T00:00:00+01:00", "kwh": 3.0},
            ],
        },
        today,
    )
    assert verdo_state["hourly_kwh"] == []
    assert len(verdo_state["daily_stat_kwh"]) == 3
    assert len(verdo_state["verdo_hours"]) == 3

    verdo_entry = SimpleNamespace(
        entry_id="verdo-e2e",
        title="Verdo",
        data={CONF_UTILITY_ID: "verdo-randers"},
        options={"price_dkk_per_kwh": 0.80},
    )
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add_v:
        res_v = import_hourly_statistics(hass, verdo_entry, verdo_state)
    # 2 older daily buckets (Nov 1, Nov 2) + 3 hourly buckets (Nov 3-4) = 5 monotonic rows
    assert res_v["energy"] == 5
    assert res_v["volume"] == 3
    assert res_v["cost"] == 5
    energy_meta_v, energy_rows_v = add_v.call_args_list[0].args[1], list(add_v.call_args_list[0].args[2])
    vol_meta_v = add_v.call_args_list[1].args[1]
    assert energy_meta_v["name"] == "Verdo energy (hourly)"
    assert vol_meta_v["name"] == "Verdo volume (daily)"
    assert [r["sum"] for r in energy_rows_v] == [30.0, 55.0, 56.5, 59.0, 62.0]

    # Coordinator cost signature reflects hybrid hourly updates
    dummy_coord = KMDEasyEnergyCoordinator.__new__(KMDEasyEnergyCoordinator)
    sig_before = dummy_coord._cost_statistics_signature(verdo_state)
    verdo_state["verdo_hours"]["2026-11-04T01:00:00+01:00"] = 2.0
    sig_after = dummy_coord._cost_statistics_signature(verdo_state)
    assert sig_before != sig_after

    # 2. Webtools: daily_stat_kwh + webtools_hours + daily_stat_m3
    wt_state: dict = {"tariff": {"price_dkk_per_kwh": 0.90}}
    apply_webtools_data(
        wt_state,
        {
            "daily_rows": [
                {"date": "2026-10-30", "kwh": 18.0, "m3": 0.5},
                {"date": "2026-11-03", "kwh": 99.0, "m3": 2.0},  # replaced by hourly on Nov 3
            ],
            "hourly_intervals": [
                {"start": "2026-11-03T06:00:00+01:00", "kwh": 2.0},
                {"start": "2026-11-03T07:00:00+01:00", "kwh": 3.0},
            ],
        },
        today,
    )
    wt_entry = SimpleNamespace(
        entry_id="wt-e2e",
        title="Frederiksberg",
        data={CONF_UTILITY_ID: "frederiksberg-forsyning"},
        options={"price_dkk_per_kwh": 0.90},
    )
    with patch(
        "homeassistant.components.recorder.statistics.async_add_external_statistics"
    ) as add_wt:
        res_wt = import_hourly_statistics(hass, wt_entry, wt_state)
    assert res_wt["energy"] == 3  # Oct 30 daily + 2 Nov 3 hours
    assert res_wt["volume"] == 2
    assert res_wt["cost"] == 3
    energy_meta_wt, energy_rows_wt = add_wt.call_args_list[0].args[1], list(add_wt.call_args_list[0].args[2])
    assert energy_meta_wt["name"] == "Frederiksberg energy (hourly)"
    assert [r["sum"] for r in energy_rows_wt] == [18.0, 20.0, 23.0]
