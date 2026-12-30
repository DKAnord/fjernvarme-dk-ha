"""Capability-driven entities and card data for all backends."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from kmd_easy_energy.capabilities import (
    BACKEND_CAPABILITIES,
    data_capabilities,
    effective_capabilities,
)

FULL_KMD_STATE = {
    "hourly": {"kwh": [0.5] * 24},
    "hourly_kwh": [{"DateFrom": "x", "Value": 1, "IsComplete": True}],
    "daily": {"days": {"1": 10}},
    "monthly": {"2026": {"Jan": 100}},
    "return_temp": {
        "annual": {"2026": 31.0},
        "forward_annual": {"2026": 66.0},
        "expected_annual": {"2026": 35.0},
    },
    "cooling": {"latest": 35.0, "annual": {"2026": 35.0}},
    "latest_reading": {
        "date": "2026-11-01",
        "temp_return": 31.0,
        "temp_forward": 66.0,
        "temp_expected_return": 35.0,
    },
    "hourly_m3": [{"DateFrom": "x", "Value": 0.1, "IsComplete": True}],
    "energy_price_dkk_per_kwh": 0.668,
    "billing": {"saldo_kr": -12.0},
    "settlement": {"remaining_dkk": -250.0},
    "forecast": {"expected_kwh": 9000},
}


def test_static_backend_capabilities() -> None:
    assert {"hourly", "mitid", "billing", "settlement", "forward_temp", "expected_return", "cooling"} <= BACKEND_CAPABILITIES["kmd"]
    ef = BACKEND_CAPABILITIES["eforsyning"]
    assert {
        "daily",
        "monthly",
        "temperatures",
        "forward_temp",
        "expected_return",
        "cooling",
        "volume",
        "expected_energy",
        "expected_volume",
        "settlement",
    } <= ef
    assert not ef & {"hourly", "mitid", "billing", "forecast"}
    wt = BACKEND_CAPABILITIES["webtools"]
    assert {"hourly", "daily", "monthly", "cooling", "temperatures", "volume", "cost", "forecast", "auto_sync"} <= wt
    assert not wt & {"mitid", "billing"}
    vd = BACKEND_CAPABILITIES["verdo"]
    assert {"hourly", "daily", "monthly", "cooling", "volume", "cost", "settlement", "mitid", "reminder", "auto_sync"} <= vd
    assert not vd & {"temperatures", "billing", "forecast"}


def test_kmd_full_data_has_everything() -> None:
    caps = effective_capabilities("kmd", FULL_KMD_STATE)
    assert set(caps) == BACKEND_CAPABILITIES["kmd"]


def test_kmd_without_hourly_or_temps_hides_them() -> None:
    state = {
        k: v
        for k, v in FULL_KMD_STATE.items()
        if k not in ("hourly", "hourly_kwh", "return_temp", "latest_reading", "cooling")
    }
    caps = effective_capabilities("kmd", state)
    assert "hourly" not in caps and "temperatures" not in caps and "forward_temp" not in caps
    assert "daily" in caps and "mitid" in caps


def test_empty_values_do_not_count_as_data() -> None:
    state = {"hourly": {"kwh": []}, "billing": {}, "forecast": {"expected_kwh": None}, "return_temp": {"annual": {}}}
    assert data_capabilities(state) == set()


def test_eforsyning_never_claims_hourly_even_if_data_present() -> None:
    caps = effective_capabilities("eforsyning", FULL_KMD_STATE, reminder_enabled=False, auto_sync_enabled=True)
    assert "hourly" not in caps and "billing" not in caps
    assert "reminder" not in caps and "auto_sync" in caps


def test_never_synced_kmd_still_offers_mitid() -> None:
    assert effective_capabilities("kmd", {}) == ["mitid", "reminder"]


def _coord(backend: str, detected=None):
    from kmd_easy_energy.capabilities import entity_capabilities

    coord = MagicMock()
    coord.backend_capabilities = entity_capabilities(backend, detected)
    coord.data = {}
    return coord


def test_sensors_only_created_when_backend_can_fill_them() -> None:
    from kmd_easy_energy.sensor import sensors_for

    entry = SimpleNamespace(entry_id="e1", title="T")
    kmd = {type(s).__name__ for s in sensors_for(_coord("kmd"), entry)}
    ef = {type(s).__name__ for s in sensors_for(_coord("eforsyning"), entry)}
    assert len(kmd) == 26
    assert {
        "KMDAnnualFixedFeeSensor",
        "KMDMonthlyFixedFeeSensor",
        "KMDMotivationBonusSensor",
        "KMDAnnualReturnTempSensor",
        "KMDHeatLossSlopeSensor",
        "KMDMarginalColdCostSensor",
        "KMDSummerBaseloadSensor",
    } <= kmd
    assert "KMDBalanceSensor" in kmd and "KMDBalanceSensor" not in ef
    assert "KMDSettlementSensor" not in kmd and "KMDSettlementSensor" not in ef
    assert {
        "KMDVolumeSensor",
        "KMDLatestDayVolumeSensor",
        "KMDLatestDayEnergySensor",
        "KMDReturnTempSensor",
        "KMDEnergySensor",
        "KMDLastSyncSensor",
        "KMDEffectivePriceSensor",
        "KMDAnnualFixedFeeSensor",
        "KMDMonthlyFixedFeeSensor",
        "KMDYearCostSensor",
    } <= ef
    assert not ef & {
        "KMDForwardTempSensor",
        "KMDExpectedReturnTempSensor",
        "KMDCoolingSensor",
        "KMDLatestDayExpectedEnergySensor",
        "KMDLatestDayExpectedVolumeSensor",
    }

    kmd_stl = {type(s).__name__ for s in sensors_for(_coord("kmd", ["settlement"]), entry)}
    ef_stl = {type(s).__name__ for s in sensors_for(_coord("eforsyning", ["settlement"]), entry)}
    w_stl = {type(s).__name__ for s in sensors_for(_coord("wattson", ["settlement"]), entry)}
    assert len(kmd_stl) == 27 and "KMDSettlementSensor" in kmd_stl
    assert "KMDSettlementSensor" in ef_stl and "KMDSettlementSensor" in w_stl

    # Motivation sensors are also gated on CAP_COOLING for ΔT-only backends (e.g. Verdo)
    verdo_cool = {type(s).__name__ for s in sensors_for(_coord("verdo", ["cooling"]), entry)}
    assert {
        "KMDMotivationStatusSensor",
        "KMDMotivationAdjustmentSensor",
        "KMDMotivationBonusSensor",
    } <= verdo_cool


def test_issue_124_detected_capabilities_and_sensors() -> None:
    from kmd_easy_energy.sensor import sensors_for

    empty_ef = {
        "latest_reading": {"date": "2026-11-01", "kwh": 20.0, "m3": 0.5, "expected_kwh": 0.0, "expected_m3": 0.0},
        "daily_expected_kwh_history": {"2026-11-01": 0.0},
        "daily_expected_m3_history": {"2026-11-01": 0.0},
        "forward_temp": 65.0,  # manual option fallback only — must NOT claim forward_temp capability
        "expected_return_temp": 37.0,
        "expected_return_auto": False,
    }
    caps_absent = data_capabilities(empty_ef)
    assert not caps_absent & {"forward_temp", "expected_return", "cooling", "expected_energy", "expected_volume"}

    full_ef = {
        "daily": {"days": {"1": 25}},
        "monthly": {"2026": {"Nov": 25}},
        "daily_m3": {"total": 0.6},
        "return_temp": {"annual": {"2026": 31.2}, "forward_annual": {"2026": 70.5}, "expected_annual": {"2026": 37.0}},
        "cooling": {"latest": 39.3, "annual": {"2026": 39.3}},
        "daily_expected_kwh_history": {"2026-11-01": 30.0},
        "daily_expected_m3_history": {"2026-11-01": 0.5},
        "latest_reading": {
            "date": "2026-11-01",
            "temp_return": 31.2,
            "temp_forward": 70.5,
            "temp_expected_return": 37.0,
            "cooling": 39.3,
            "kwh": 25.0,
            "m3": 0.6,
            "expected_kwh": 30.0,
            "expected_m3": 0.5,
        },
    }
    caps_present = set(effective_capabilities("eforsyning", full_ef))
    assert {"forward_temp", "expected_return", "cooling", "expected_energy", "expected_volume"} <= caps_present

    entry = SimpleNamespace(entry_id="e_ef_124", title="Solrød")
    created = {
        type(s).__name__
        for s in sensors_for(
            _coord("eforsyning", ["forward_temp", "expected_return", "cooling", "expected_energy", "expected_volume"]),
            entry,
        )
    }
    assert {
        "KMDForwardTempSensor",
        "KMDExpectedReturnTempSensor",
        "KMDCoolingSensor",
        "KMDLatestDayEnergySensor",
        "KMDLatestDayVolumeSensor",
        "KMDLatestDayExpectedEnergySensor",
        "KMDLatestDayExpectedVolumeSensor",
    } <= created


def test_binary_sensors_follow_capabilities() -> None:
    import asyncio

    from kmd_easy_energy import binary_sensor

    for backend, expected in (("kmd", 3), ("eforsyning", 3)):
        coord = _coord(backend)
        hass = MagicMock()
        hass.data = {"kmd_easy_energy": {"e1": coord}}
        added = []
        asyncio.run(
            binary_sensor.async_setup_entry(hass, SimpleNamespace(entry_id="e1", title="T"), added.extend)
        )
        assert len(added) == expected
    coord = MagicMock()
    coord.backend_capabilities = frozenset({"daily"})
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {"e1": coord}}
    added = []
    asyncio.run(binary_sensor.async_setup_entry(hass, SimpleNamespace(entry_id="e1", title="T"), added.extend))
    assert [type(b).__name__ for b in added] == ["KMDAbnormalConsumptionBinarySensor"]


def test_coordinator_publishes_capabilities_in_state(tmp_path) -> None:
    from test_coordinator import make_coordinator

    coord, _, _, _ = make_coordinator(tmp_path)
    state = dict(FULL_KMD_STATE)
    coord._enrich_derived(state)
    assert "settlement" not in state["capabilities"]
    assert "settlement" not in state["backend_capabilities"]

    coord.entry.options["aconto_dkk_per_year"] = 10000.0
    coord._enrich_derived(state)
    assert "settlement" not in state["capabilities"]
    assert "settlement" not in state["backend_capabilities"]
    assert state["settlement"]["source"] == "manual_aconto_blocked"
    assert state["settlement"]["blocked_reason"] == "missing_fixed_fees"

    coord.entry.options["heated_area_m2"] = 150.0
    coord.entry.options["fixed_fee_dkk_per_m2_year"] = 30.0
    coord.entry.options["fixed_fee_dkk_per_year"] = 1060.0
    coord._enrich_derived(state)
    assert set(state["capabilities"]) == BACKEND_CAPABILITIES["kmd"]
    assert state["backend_capabilities"] == sorted(BACKEND_CAPABILITIES["kmd"])


def test_tightened_capability_predicates() -> None:
    # Balance: None (without invoice totals) does NOT claim billing capability
    assert "billing" not in data_capabilities({"balance": {"Balance": None}, "billing": {}})
    # Forecast with 0 expected_kwh does NOT claim forecast capability
    assert "forecast" not in data_capabilities({"forecast": {"expected_kwh": 0, "budget_kwh": 0}})
    # Forward-only return_temp dict (no actual return temperature) does NOT claim temperatures
    assert "temperatures" not in data_capabilities(
        {"return_temp": {"forward_annual": {"2026": 65.0}, "forward_monthly_2026": {"Jan": 65.0}}}
    )
    # Cooling-derived daily_m3 total claims volume capability
    assert "volume" in data_capabilities(
        {"daily_m3": {"month": "November 2026", "total": 42.5, "source": "kmd_cooling"}}
    )
    # Dedicated Webtools cooling (ΔT) claims cooling, never temperatures
    cool_state = {
        "daily": {"days": {"1": 45}},
        "monthly": {"2026": {"Nov": 1400}},
        "hourly": {"kwh": [1.0] * 24},
        "forecast": {"expected_kwh": 21133},
        "cooling": {"latest": 20.1, "annual": {"2026": 20.1}, "low_limit": 26, "high_limit": 36},
    }
    assert "cooling" in data_capabilities(cool_state)
    assert "temperatures" not in data_capabilities(cool_state)
    assert "cooling" not in data_capabilities({"cooling": {"latest": 0, "annual": {}}})
    wt_caps = effective_capabilities(
        "webtools",
        cool_state,
        reminder_enabled=False,
        auto_sync_enabled=True,
    )
    assert {"cooling", "hourly", "forecast", "auto_sync", "daily", "monthly"} <= set(wt_caps)
    assert "temperatures" not in wt_caps and "mitid" not in wt_caps

    from kmd_easy_energy.sensor import sensors_for

    entry = SimpleNamespace(entry_id="e_wt", title="Frb")
    wt_no_cool = {type(s).__name__ for s in sensors_for(_coord("webtools", ["hourly", "forecast"]), entry)}
    assert "KMDCoolingSensor" not in wt_no_cool and "KMDReturnTempSensor" not in wt_no_cool
    wt_with_cool = {type(s).__name__ for s in sensors_for(_coord("webtools", ["cooling", "hourly", "forecast"]), entry)}
    assert "KMDCoolingSensor" in wt_with_cool and "KMDReturnTempSensor" not in wt_with_cool

    # Verdo effective_capabilities toggles mitid vs auto_sync cleanly and exposes KMDCoolingSensor without KMDReturnTempSensor
    vd_state = {
        "daily": {"days": {"1": 40}},
        "monthly": {"2026": {"Nov": 1200}},
        "hourly": {"kwh": [1.5] * 24},
        "daily_m3": {"total": 1.2, "days": {"1": 1.2}},
        "cooling": {"latest": 33.0, "annual": {"2026": 33.0}},
    }
    vd_mitid = effective_capabilities("verdo", vd_state, mitid_enabled=True, reminder_enabled=True, auto_sync_enabled=False)
    assert "mitid" in vd_mitid and "reminder" in vd_mitid and "auto_sync" not in vd_mitid
    assert {"cooling", "hourly", "volume", "daily", "monthly"} <= set(vd_mitid)
    assert "temperatures" not in vd_mitid

    vd_pw = effective_capabilities("verdo", vd_state, mitid_enabled=False, reminder_enabled=False, auto_sync_enabled=True)
    assert "auto_sync" in vd_pw and "mitid" not in vd_pw and "reminder" not in vd_pw

    vd_sensors = {type(s).__name__ for s in sensors_for(_coord("verdo", ["cooling", "hourly", "volume"]), entry)}
    assert {"KMDCoolingSensor", "KMDVolumeSensor", "KMDEnergySensor"} <= vd_sensors
    assert "KMDReturnTempSensor" not in vd_sensors

    # Forsyning Online static + detected capabilities and password vs MitID toggle
    from kmd_easy_energy.capabilities import DETECTED_CAPABILITIES

    fo = BACKEND_CAPABILITIES["forsyningonline"]
    assert {
        "hourly",
        "daily",
        "monthly",
        "temperatures",
        "cooling",
        "volume",
        "cost",
        "settlement",
        "mitid",
        "reminder",
        "auto_sync",
    } <= fo
    assert not fo & {"billing", "forecast"}
    assert DETECTED_CAPABILITIES["forsyningonline"] == {
        "hourly",
        "temperatures",
        "cooling",
        "volume",
        "settlement",
    }
    fo_pw = effective_capabilities(
        "forsyningonline", vd_state, mitid_enabled=False, reminder_enabled=False, auto_sync_enabled=True
    )
    assert "auto_sync" in fo_pw and "mitid" not in fo_pw and "reminder" not in fo_pw
    fo_mitid = effective_capabilities(
        "forsyningonline", vd_state, mitid_enabled=True, reminder_enabled=True, auto_sync_enabled=False
    )
    assert "mitid" in fo_mitid and "reminder" in fo_mitid and "auto_sync" not in fo_mitid
