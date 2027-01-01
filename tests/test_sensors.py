"""Sensor device_class / state_class and attribute privacy."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfVolume

from kmd_easy_energy.sensor import (
    KMDBalanceSensor,
    KMDEnergySensor,
    KMDOverviewSensor,
    KMDReturnTempSensor,
    KMDVolumeSensor,
)


def _coord(data: dict | None = None, last_sync=None):
    from datetime import datetime, timezone

    from kmd_easy_energy.sync_reminder import compute_sync_reminder

    coord = MagicMock()
    coord.last_sync = last_sync
    now = datetime(2026, 11, 21, 12, tzinfo=timezone.utc)  # Saturday
    coord.sync_reminder = lambda: compute_sync_reminder(coord.last_sync, now, True)
    coord.data = data or {
        "annual": {"2026": 1234.0},
        "daily": {"total": 210.5, "days": {"1": 10}},
        "hourly_m3": [{"Value": 1.2, "IsComplete": True}],
        "mitid_otp_code": "1234",  # must never leak even if present in coordinator data
        "mitid_qr_svg": "<svg />",
        "sync_state": "otp_ready",
        "entry_id": "test-entry",
    }
    return coord


def _entry():
    return SimpleNamespace(entry_id="test-entry", title="Kredsløb")


def test_energy_and_overview_classes() -> None:
    from datetime import date
    from unittest.mock import patch

    entry = _entry()
    coord = _coord()
    energy = KMDEnergySensor(coord, entry)
    overview = KMDOverviewSensor(coord, entry)
    assert energy.device_class == SensorDeviceClass.ENERGY
    assert energy.state_class == SensorStateClass.TOTAL_INCREASING
    assert energy.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
    assert energy.native_value == 210.5
    assert overview.device_class == SensorDeviceClass.ENERGY
    assert overview.state_class == SensorStateClass.TOTAL
    with patch("kmd_easy_energy.sensor.copenhagen_today", return_value=date(2026, 11, 21)):
        assert overview.native_value == 1234.0
    assert overview.unique_id == "test-entry_overview"
    assert energy.unique_id == "test-entry_energy"
    assert energy.translation_key == "energy"
    assert overview.translation_key == "overview"


def test_volume_uses_water_device_class() -> None:
    sensor = KMDVolumeSensor(_coord(), _entry())
    assert sensor.device_class == SensorDeviceClass.WATER
    assert sensor.state_class == SensorStateClass.TOTAL_INCREASING
    assert sensor.native_unit_of_measurement == UnitOfVolume.CUBIC_METERS
    assert sensor.native_value == 1.2
    assert sensor.translation_key == "volume"


def test_return_temp_and_balance_classes() -> None:
    temp = KMDReturnTempSensor(_coord(), _entry())
    bal = KMDBalanceSensor(_coord({"billing": {"saldo_kr": 42.5}}), _entry())
    assert temp.device_class == SensorDeviceClass.TEMPERATURE
    assert temp.state_class == SensorStateClass.MEASUREMENT
    assert bal.device_class == SensorDeviceClass.MONETARY
    assert bal.state_class is None
    assert bal.native_value == 42.5


def test_overview_attributes_exclude_otp_and_qr() -> None:
    attrs = KMDOverviewSensor(_coord(), _entry()).extra_state_attributes
    assert "mitid_otp_code" not in attrs
    assert "mitid_qr_svg" not in attrs
    assert attrs["entry_id"] == "test-entry"
    assert attrs["annual"]["2026"] == 1234.0
    assert "mitid_otp_code" in KMDOverviewSensor._unrecorded_attributes
    assert "mitid_qr_svg" in KMDOverviewSensor._unrecorded_attributes


def test_entity_translation_keys_match_strings() -> None:
    import json
    from pathlib import Path

    strings = json.loads(
        (Path(__file__).resolve().parents[1] / "custom_components/kmd_easy_energy/strings.json").read_text()
    )
    da = json.loads(
        (Path(__file__).resolve().parents[1] / "custom_components/kmd_easy_energy/translations/da.json").read_text()
    )
    assert set(strings["entity"]["sensor"]) == set(da["entity"]["sensor"])
    assert set(strings["entity"]["button"]) == set(da["entity"]["button"])
    assert "fjernvarmevand" in da["entity"]["sensor"]["volume"]["name"]
    from kmd_easy_energy.button import KMDSyncButton
    from kmd_easy_energy.sensor import KMDHDDSensor

    assert KMDSyncButton(_coord(), _entry()).translation_key == "sync"
    assert KMDHDDSensor(_coord(), _entry()).translation_key == "heating_degree_days"
    assert "hourly_kwh" in KMDOverviewSensor._unrecorded_attributes
    assert "meters" in KMDOverviewSensor._unrecorded_attributes



def test_price_motivation_and_forecast_sensors() -> None:
    from kmd_easy_energy.sensor import (
        KMDEnergyPriceSensor,
        KMDForecastAnnualSensor,
        KMDKwhPerHddSensor,
        KMDMotivationAdjustmentSensor,
        KMDMotivationStatusSensor,
        KMDNormalizedAnnualSensor,
    )

    coord = _coord(
        {
            "energy_price_dkk_per_kwh": 0.668,
            "motivation_status": "bonus",
            "motivation_dkk_per_kwh": -0.05,
            "tariff": {"tariff_year": 2026, "source": "https://www.kredslob.dk/privat/fjernvarme/fjernvarmepriser"},
            "degree_day": {
                "kwh_per_hdd": 2.0,
                "normalized_annual_kwh": 6200.0,
                "forecast_annual_kwh": 5400.0,
            },
        }
    )
    entry = _entry()
    price = KMDEnergyPriceSensor(coord, entry)
    assert price.native_value == 0.668
    assert price.translation_key == "energy_price"
    assert price.native_unit_of_measurement == "DKK/kWh"
    assert "kredslob.dk" in (price.extra_state_attributes["source"] or "")
    status = KMDMotivationStatusSensor(coord, entry)
    assert status.native_value == "bonus"
    assert status.options == ["bonus", "neutral", "penalty"]
    adj = KMDMotivationAdjustmentSensor(coord, entry)
    assert adj.native_value == -0.05
    assert KMDKwhPerHddSensor(coord, entry).native_value == 2.0
    assert KMDNormalizedAnnualSensor(coord, entry).native_value == 6200.0
    assert KMDForecastAnnualSensor(coord, entry).native_value == 5400.0


def test_overview_has_last_sync_and_reminder_no_token_flag() -> None:
    from datetime import datetime, timezone

    coord = _coord(last_sync=datetime(2026, 11, 17, 8, tzinfo=timezone.utc))
    attrs = KMDOverviewSensor(coord, _entry()).extra_state_attributes
    assert "token_expired" not in attrs
    assert attrs["last_sync"].startswith("2026-11-17T08:00:00")
    assert attrs["sync_reminder"] is True
    assert attrs["sync_reminder_message"] == "Det er 4 dage siden sidste synkronisering — tryk Synkroniser, når du har et øjeblik."
    energy_attrs = KMDEnergySensor(coord, _entry()).extra_state_attributes
    assert "token_expired" not in energy_attrs


def test_last_sync_timestamp_sensor() -> None:
    from datetime import datetime, timezone

    from kmd_easy_energy.sensor import KMDLastSyncSensor

    ts = datetime(2026, 11, 20, 18, tzinfo=timezone.utc)
    sensor = KMDLastSyncSensor(_coord(last_sync=ts), _entry())
    assert sensor.device_class == SensorDeviceClass.TIMESTAMP
    assert sensor.native_value == ts
    assert sensor.unique_id == "test-entry_last_sync"
    assert sensor.translation_key == "last_sync"
    assert sensor.extra_state_attributes["days_since_sync"] == 1
    assert KMDLastSyncSensor(_coord(), _entry()).native_value is None


def test_settlement_sensor_and_translations() -> None:
    import json
    from pathlib import Path
    from kmd_easy_energy.sensor import KMDSettlementSensor

    root = Path(__file__).resolve().parents[1] / "custom_components/kmd_easy_energy"
    strings = json.loads((root / "strings.json").read_text())
    da = json.loads((root / "translations/da.json").read_text())
    en = json.loads((root / "translations/en.json").read_text())
    assert set(strings["entity"]["sensor"]) == set(da["entity"]["sensor"]) == set(en["entity"]["sensor"])
    assert "aconto_dkk_per_year" in strings["options"]["step"]["init"]["data"]
    assert "aconto_dkk_per_year" in da["options"]["step"]["init"]["data"]
    assert "aconto_dkk_per_year" in en["options"]["step"]["init"]["data"]

    stl_payload = {
        "remaining_dkk": -420.25,
        "status": "credit",
        "expected_total_dkk": 9579.75,
        "aconto_total_dkk": 10000.0,
        "aconto_paid_dkk": 7500.0,
        "aconto_upcoming_dkk": 2500.0,
        "ytd_cost_dkk": 6800.0,
        "ytd_vs_paid_dkk": -700.0,
        "energy_ytd_kwh": 7200.0,
        "energy_forecast_kwh": 9500.0,
        "excludes_fixed_fees": False,
        "source": "eforsyning",
    }
    sensor = KMDSettlementSensor(_coord({"settlement": stl_payload}), _entry())
    assert sensor.unique_id == "test-entry_settlement"
    assert sensor.translation_key == "settlement"
    assert sensor.device_class == SensorDeviceClass.MONETARY
    assert sensor.state_class is None
    assert sensor.native_unit_of_measurement == "DKK"
    assert sensor.native_value == -420.25
    assert sensor.extra_state_attributes["status"] == "credit"
    assert sensor.extra_state_attributes["aconto_total_dkk"] == 10000.0
    assert sensor.extra_state_attributes["source"] == "eforsyning"
    assert "settlement" in KMDOverviewSensor._unrecorded_attributes
    assert KMDOverviewSensor(_coord({"settlement": stl_payload}), _entry()).extra_state_attributes["settlement"] == stl_payload

    pos = KMDSettlementSensor(_coord({"settlement": {"remaining_dkk": 650.0, "status": "debit"}}), _entry())
    assert pos.native_value == 650.0
    assert sensor.extra_state_attributes["excludes_m3_cost"] is False
    assert "period" in sensor.extra_state_attributes
    assert "blocked_reason" in sensor.extra_state_attributes


def test_async_setup_entry_prunes_stale_settlement_entity() -> None:
    import asyncio
    from unittest.mock import patch
    from kmd_easy_energy.sensor import async_setup_entry

    coord = _coord()
    coord.backend_capabilities = frozenset({"daily", "monthly", "cost"})
    entry = _entry()
    hass = MagicMock()
    hass.data = {"kmd_easy_energy": {entry.entry_id: coord}}

    fake_reg = MagicMock()
    fake_reg.async_get_entity_id.return_value = "sensor.kredslob_restbelob_til_fakturering"
    added = []
    with patch("homeassistant.helpers.entity_registry.async_get", return_value=fake_reg):
        asyncio.run(async_setup_entry(hass, entry, added.extend))
    fake_reg.async_remove.assert_called_once_with("sensor.kredslob_restbelob_til_fakturering")


def test_issue_124_daily_eforsyning_sensors_and_ha_state_classes() -> None:
    import json
    from pathlib import Path
    from homeassistant.components.sensor.const import DEVICE_CLASS_STATE_CLASSES
    from kmd_easy_energy.sensor import (
        KMDCoolingSensor,
        KMDExpectedReturnTempSensor,
        KMDForwardTempSensor,
        KMDLatestDayEnergySensor,
        KMDLatestDayExpectedEnergySensor,
        KMDLatestDayExpectedVolumeSensor,
        KMDLatestDayVolumeSensor,
    )

    root = Path(__file__).resolve().parents[1] / "custom_components/kmd_easy_energy"
    strings = json.loads((root / "strings.json").read_text())
    da = json.loads((root / "translations/da.json").read_text())
    en = json.loads((root / "translations/en.json").read_text())
    assert set(strings["entity"]["sensor"]) == set(da["entity"]["sensor"]) == set(en["entity"]["sensor"])

    coord = _coord(
        {
            "latest_reading": {
                "date": "2026-11-03",
                "temp_return": 33.0,
                "temp_forward": 69.5,
                "temp_expected_return": 37.0,
                "cooling": 36.5,
                "kwh": 20.0,
                "m3": 0.4,
                "expected_kwh": 25.0,
                "expected_m3": 0.5,
            },
            "return_temp": {
                "annual": {"2026": 31.2},
                "forward_annual": {"2026": 70.1},
                "expected_annual": {"2026": 36.8},
            },
            "cooling": {"latest": 36.5, "latest_date": "2026-11-03", "annual": {"2026": 38.9}},
            "forward_temp_source": "meter",
            "expected_return_auto": True,
            "expected_return_temp": 36.8,
            "weather": {"daily_temp": {"2026-11-03": 4.5}},
            "daily_hdd": {"2026-11-03": 12.5},
            "daily_m3": {"total": 1.8, "days": {"1": 0.6, "2": 0.8, "3": 0.4}},
        }
    )
    entry = SimpleNamespace(entry_id="ef1", title="Solrød")

    fwd = KMDForwardTempSensor(coord, entry)
    assert fwd.unique_id == "ef1_forward_temp"
    assert fwd.translation_key == "forward_temperature"
    assert fwd.device_class == SensorDeviceClass.TEMPERATURE
    assert fwd.state_class == SensorStateClass.MEASUREMENT
    assert fwd.native_value == 69.5
    assert fwd.extra_state_attributes == {"latest_date": "2026-11-03", "annual": {"2026": 70.1}, "source": "meter"}

    exp_ret = KMDExpectedReturnTempSensor(coord, entry)
    assert exp_ret.unique_id == "ef1_expected_return_temp"
    assert exp_ret.translation_key == "expected_return_temperature"
    assert exp_ret.device_class == SensorDeviceClass.TEMPERATURE
    assert exp_ret.state_class == SensorStateClass.MEASUREMENT
    assert exp_ret.native_value == 37.0
    assert exp_ret.extra_state_attributes["auto"] is True

    cool = KMDCoolingSensor(coord, entry)
    assert cool.native_value == 36.5
    assert cool.device_class == getattr(
        SensorDeviceClass, "TEMPERATURE_DELTA", SensorDeviceClass.TEMPERATURE
    )
    assert cool.state_class == SensorStateClass.MEASUREMENT

    day_e = KMDLatestDayEnergySensor(coord, entry)
    assert day_e.unique_id == "ef1_latest_day_energy"
    assert day_e.translation_key == "latest_day_energy"
    assert day_e.device_class is None
    assert day_e.state_class == SensorStateClass.MEASUREMENT
    assert day_e.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
    assert day_e.native_value == 20.0
    assert day_e.extra_state_attributes == {
        "date": "2026-11-03",
        "outdoor_temp_c": 4.5,
        "hdd": 12.5,
        "expected_kwh": 25.0,
    }

    day_v = KMDLatestDayVolumeSensor(coord, entry)
    assert day_v.unique_id == "ef1_latest_day_volume"
    assert day_v.translation_key == "latest_day_volume"
    assert day_v.device_class is None
    assert day_v.state_class == SensorStateClass.MEASUREMENT
    assert day_v.native_unit_of_measurement == UnitOfVolume.CUBIC_METERS
    assert day_v.native_value == 0.4
    assert day_v.extra_state_attributes == {"date": "2026-11-03", "expected_m3": 0.5}

    exp_e = KMDLatestDayExpectedEnergySensor(coord, entry)
    assert exp_e.unique_id == "ef1_latest_day_expected_energy"
    assert exp_e.translation_key == "latest_day_expected_energy"
    assert exp_e.device_class is None
    assert exp_e.state_class == SensorStateClass.MEASUREMENT
    assert exp_e.native_value == 25.0
    assert exp_e.extra_state_attributes == {
        "date": "2026-11-03",
        "actual_kwh": 20.0,
        "diff_kwh": -5.0,
        "diff_pct": -20.0,
    }

    exp_v = KMDLatestDayExpectedVolumeSensor(coord, entry)
    assert exp_v.unique_id == "ef1_latest_day_expected_volume"
    assert exp_v.translation_key == "latest_day_expected_volume"
    assert exp_v.device_class is None
    assert exp_v.state_class == SensorStateClass.MEASUREMENT
    assert exp_v.native_value == 0.5
    assert exp_v.extra_state_attributes == {
        "date": "2026-11-03",
        "actual_m3": 0.4,
        "diff_m3": -0.1,
        "diff_pct": -20.0,
    }

    # Verify HA device_class/state_class validity and overview attributes/unrecorded keys
    for s in (fwd, exp_ret, cool, day_e, day_v, exp_e, exp_v):
        if s.device_class is not None:
            assert s.state_class in DEVICE_CLASS_STATE_CLASSES[s.device_class]
    ov = KMDOverviewSensor(coord, entry)
    assert ov.extra_state_attributes["latest_reading"]["temp_forward"] == 69.5
    assert ov.extra_state_attributes["daily_m3"]["total"] == 1.8
    assert {"daily_m3", "daily_expected_kwh_history", "daily_expected_m3_history"} <= KMDOverviewSensor._unrecorded_attributes


def test_tier0_energy_no_spike_and_overview_last_reset() -> None:
    from datetime import date, datetime
    from unittest.mock import patch
    from kmd_easy_energy.insights import DK_TZ

    entry = _entry()
    # 1st of month / Jan 1: daily has no "total" (or None) while hourly_kwh holds 12-month 10,000 kWh backfill.
    coord = _coord(
        {
            "annual": {"2026": 12500.0},
            "daily": {"month": "Januar 2027", "days": {}},
            "hourly_kwh": [{"DateFrom": "2026-11-01T00:00:00Z", "Value": 10500.0, "IsComplete": True}],
            "entry_id": "test-entry",
        }
    )
    with patch("kmd_easy_energy.sensor.copenhagen_today", return_value=date(2027, 1, 1)):
        energy = KMDEnergySensor(coord, entry)
        overview = KMDOverviewSensor(coord, entry)
        # Never falls back to 12-month hourly_kwh (+10,500 kWh spike eliminated!)
        assert energy.native_value is None
        # Jan 1 with no 2027 annual key yet -> returns None (never falls back to MTD daily["total"])
        assert overview.native_value is None
        assert overview.last_reset is None

    # Once 2027 annual arrives -> last_reset is 2027-01-01 00:00 Europe/Copenhagen
    coord.data["annual"]["2027"] = 42.0
    with patch("kmd_easy_energy.sensor.copenhagen_today", return_value=date(2027, 1, 2)):
        overview = KMDOverviewSensor(coord, entry)
        assert overview.native_value == 42.0
        assert overview.last_reset == datetime(2027, 1, 1, 0, 0, 0, tzinfo=DK_TZ)


def test_tier1_2_hygiene_unrecorded_metadata_diagnostic_and_device_info() -> None:
    from homeassistant.const import EntityCategory
    from kmd_easy_energy.binary_sensor import KMDSyncReminderBinarySensor
    from kmd_easy_energy.button import KMDSyncButton
    from kmd_easy_energy.sensor import (
        KMDBaseSensor,
        KMDBenchmarkSensor,
        KMDForecastAnnualSensor,
        KMDHDDSensor,
        KMDLastSyncSensor,
        KMDNormalizedAnnualSensor,
    )

    coord = _coord({"portal_url": "https://eforsyning.dk/test/", "integration_version": "1.9.0"})
    coord.data_source = "E|Forsyning"
    coord.uses_mitid = False
    entry = _entry()

    # Forecast/normalized sensors must NOT pollute HA Energy Dashboard consumption picker
    norm = KMDNormalizedAnnualSensor(coord, entry)
    fc = KMDForecastAnnualSensor(coord, entry)
    assert norm.device_class is None
    assert norm.state_class == SensorStateClass.MEASUREMENT
    assert norm.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR
    assert fc.device_class is None
    assert fc.state_class == SensorStateClass.MEASUREMENT
    assert fc.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR

    # Expanded _unrecorded_attributes
    required_unrecorded = {
        "sync_message",
        "mitid_username_masked",
        "notify_service",
        "capabilities",
        "benchmark",
        "portal_url",
        "location",
        "days_since_sync",
        "entry_id",
    }
    assert required_unrecorded <= KMDBaseSensor._unrecorded_attributes

    # Diagnostic category on sync entities
    assert KMDLastSyncSensor(coord, entry).entity_category == EntityCategory.DIAGNOSTIC
    assert KMDSyncReminderBinarySensor(coord, entry).entity_category == EntityCategory.DIAGNOSTIC

    # Suggested display precision
    assert KMDOverviewSensor(coord, entry).suggested_display_precision == 0
    assert KMDEnergySensor(coord, entry).suggested_display_precision == 1
    assert KMDVolumeSensor(coord, entry).suggested_display_precision == 2
    assert KMDBalanceSensor(coord, entry).suggested_display_precision == 0
    assert KMDHDDSensor(coord, entry).suggested_display_precision == 1

    # Unified DeviceInfo across sensor, binary_sensor, and button
    s_info = KMDEnergySensor(coord, entry).device_info
    b_info = KMDSyncReminderBinarySensor(coord, entry).device_info
    btn_info = KMDSyncButton(coord, entry).device_info
    assert s_info == b_info == btn_info
    assert s_info["manufacturer"] == "E|Forsyning"
    assert s_info["configuration_url"] == "https://eforsyning.dk/test/"
    assert s_info["sw_version"] == "1.9.0"

    # Empty benchmark returns None unit (avoids recorder unit-mismatch repair)
    assert KMDBenchmarkSensor(_coord({"benchmark": {}}), entry).native_unit_of_measurement is None


def test_tier3_motivation_bonus_annual_rt_and_energisignatur_sensors() -> None:
    from kmd_easy_energy.sensor import (
        KMDAnnualReturnTempSensor,
        KMDHeatLossSlopeSensor,
        KMDMarginalColdCostSensor,
        KMDMotivationAdjustmentSensor,
        KMDMotivationBonusSensor,
        KMDMotivationStatusSensor,
        KMDSummerBaseloadSensor,
    )

    entry = _entry()
    # 1. Return-temp bonus projection + opt-in annual return temp + Energisignatur
    coord = _coord(
        {
            "return_temp": {"annual": {"2026": 27.5}},
            "motivation_status": "bonus",
            "motivation_dkk_per_kwh": -0.025,
            "motivation_return_temp": 27.5,
            "motivation_return_temp_basis": "annual",
            "tariff": {"bonus_temp": 30.0, "penalty_temp": 40.0, "temp_weighting": "volume"},
            "cost_estimate": {
                "adjustment_dkk_per_kwh": -0.025,
                "adjustment_pct": -3.7,
                "est_annual_bonus_penalty_kr": -300,
                "margin_to_threshold_c": 12.5,
                "forecast_annual_kwh": 12000.0,
            },
            "insights": {
                "daily_temp_corr": {
                    "reliable": True,
                    "r2_pct": 91.2,
                    "days": 45,
                    "heating_days": 38,
                    "slope_kwh_per_c": 2.4,
                    "heat_loss_w_per_k": 100.0,
                    "dkk_per_deg_c": 1.68,
                    "intercept_at_0c": 58.0,
                    "warm_baseload_kwh_day": 5.2,
                }
            },
        }
    )
    bonus = KMDMotivationBonusSensor(coord, entry)
    assert bonus.native_value == -300.0
    assert bonus.native_unit_of_measurement == "DKK"
    assert bonus.device_class == SensorDeviceClass.MONETARY
    assert bonus.extra_state_attributes["margin_to_threshold_c"] == 12.5
    assert KMDOverviewSensor(coord, entry).extra_state_attributes["est_annual_bonus_penalty_kr"] == -300
    assert KMDOverviewSensor(coord, entry).extra_state_attributes["margin_to_threshold_c"] == 12.5

    ann_rt = KMDAnnualReturnTempSensor(coord, entry)
    assert ann_rt.entity_registry_enabled_default is False
    assert ann_rt.native_value == 27.5

    hl = KMDHeatLossSlopeSensor(coord, entry)
    mc = KMDMarginalColdCostSensor(coord, entry)
    sb = KMDSummerBaseloadSensor(coord, entry)
    assert hl.entity_registry_enabled_default is False
    assert mc.entity_registry_enabled_default is False
    assert sb.entity_registry_enabled_default is False
    assert hl.native_value == 100.0 and hl.native_unit_of_measurement == "W/K"
    assert mc.native_value == 1.68 and mc.native_unit_of_measurement == "DKK/°C/d"
    assert sb.native_value == 5.2 and sb.native_unit_of_measurement == "kWh/d"

    # 2. ΔT cooling motivation across status, adjustment, and annual bonus/penalty sensors
    cool_coord = _coord(
        {
            "tariff": {
                "motivation_mode": "cooling",
                "cooling_min_temp": 25.0,
                "motivation_dkk_per_kwh_per_k": 0.01,
                "motivation_bonus": False,
                "price_dkk_per_kwh": 0.60,
            },
            "cooling": {"latest": 21.0, "annual": {"2026": 21.0}, "penalty_type": "cooling"},
            "degree_day": {"forecast_annual_kwh": 10000.0},
        }
    )
    assert KMDMotivationStatusSensor(cool_coord, entry).native_value == "penalty"
    assert KMDMotivationAdjustmentSensor(cool_coord, entry).native_value == 0.04
    cool_bonus = KMDMotivationBonusSensor(cool_coord, entry)
    assert cool_bonus.native_value == 400.0  # +400 kr penalty
    assert cool_bonus.extra_state_attributes["margin_to_threshold_c"] == -4.0


def test_fixed_fee_sensors_and_energy_statistic_ids() -> None:
    from kmd_easy_energy.sensor import (
        KMDAnnualFixedFeeSensor,
        KMDMonthlyFixedFeeSensor,
        KMDOverviewSensor,
    )

    entry = _entry()
    coord = _coord(
        {
            "tariff": {
                "annual_fixed_fee_dkk": 1060.0,
                "fixed_fee_dkk_per_year": 1060.0,
                "fixed_fee_dkk_per_m2_year": 23.75,
                "heated_area_m2": None,
                "fixed_fee_source": "manual",
                "fixed_fees_complete": False,
            }
        }
    )
    annual = KMDAnnualFixedFeeSensor(coord, entry)
    monthly = KMDMonthlyFixedFeeSensor(coord, entry)
    assert annual.native_value == 1060.0
    assert annual.native_unit_of_measurement == "DKK/year"
    assert annual.device_class is None
    assert annual.state_class == SensorStateClass.MEASUREMENT
    assert annual.extra_state_attributes["monthly_equivalent_dkk"] == 88.33
    assert annual.extra_state_attributes["fixed_fee_dkk_per_m2_year"] == 23.75
    assert annual.extra_state_attributes["fixed_fees_complete"] is False

    assert monthly.native_value == 88.33
    assert monthly.native_unit_of_measurement == "DKK/month"
    assert monthly.device_class is None
    assert monthly.state_class == SensorStateClass.MEASUREMENT
    assert monthly.extra_state_attributes["annual_fixed_fee_dkk"] == 1060.0
    assert monthly.extra_state_attributes["fixed_fee_source"] == "manual"

    zero_coord = _coord({"tariff": {"annual_fixed_fee_dkk": 0.0}})
    assert KMDAnnualFixedFeeSensor(zero_coord, entry).native_value == 0.0
    assert KMDMonthlyFixedFeeSensor(zero_coord, entry).native_value == 0.0

    missing_coord = _coord({})
    assert KMDAnnualFixedFeeSensor(missing_coord, entry).native_value is None
    assert KMDMonthlyFixedFeeSensor(missing_coord, entry).native_value is None

    nan_coord = _coord({"tariff": {"annual_fixed_fee_dkk": float("nan")}})
    assert KMDAnnualFixedFeeSensor(nan_coord, entry).native_value is None
    assert KMDMonthlyFixedFeeSensor(nan_coord, entry).native_value is None

    neg_coord = _coord({"tariff": {"annual_fixed_fee_dkk": -10.0}})
    assert KMDAnnualFixedFeeSensor(neg_coord, entry).native_value is None
    assert KMDMonthlyFixedFeeSensor(neg_coord, entry).native_value is None

    bad_tariff_coord = _coord({"tariff": "invalid"})
    bad_annual = KMDAnnualFixedFeeSensor(bad_tariff_coord, entry)
    bad_monthly = KMDMonthlyFixedFeeSensor(bad_tariff_coord, entry)
    assert bad_annual.native_value is None
    assert bad_monthly.native_value is None
    assert bad_annual.extra_state_attributes["monthly_equivalent_dkk"] is None
    assert bad_monthly.extra_state_attributes["annual_fixed_fee_dkk"] is None

    ov_attrs = KMDOverviewSensor(coord, entry).extra_state_attributes
    assert ov_attrs["energy_statistic_id"] == "kmd_easy_energy:energy_test_entry"
    assert ov_attrs["cost_statistic_id"] == "kmd_easy_energy:cost_test_entry"
    assert ov_attrs["volume_statistic_id"] == "kmd_easy_energy:volume_test_entry"
    assert "energy_statistic_id" in KMDOverviewSensor._unrecorded_attributes
    assert "cost_statistic_id" in KMDOverviewSensor._unrecorded_attributes
    assert "volume_statistic_id" in KMDOverviewSensor._unrecorded_attributes


def test_disable_motivation_derived_and_effective_motivation_info() -> None:
    import datetime as dt_mod
    from types import SimpleNamespace

    from kmd_easy_energy.const import CONF_DISABLE_MOTIVATION, CONF_UTILITY_ID
    from kmd_easy_energy.derived import enrich_derived
    from kmd_easy_energy.sensor import effective_motivation_info
    from kmd_easy_energy.tariff import load_utilities

    entry = SimpleNamespace(
        entry_id="egedal_a",
        data={CONF_UTILITY_ID: "egedal-fjernvarme"},
        options={CONF_DISABLE_MOTIVATION: True},
    )
    state: dict = {
        "annual": {"2026": 12000.0},
        "monthly": {"2026": {"Jan": 2000.0, "Feb": 1800.0}},
        "return_temp": {
            "annual": {"2026": 45.0},
            "monthly_2026": {"Jan": 45.0, "Feb": 44.0},
            "expected_monthly_2026": {"Jan": 37.0, "Feb": 37.0},
            "thresholds": {"bonus": 30.0, "penalty": 37.0},
        },
        "cooling": {"low_limit": 25.0, "high_limit": 30.0, "penalty_type": "cooling"},
        "daily_kwh_history": {},
    }
    enrich_derived(
        state,
        entry=entry,
        backend="eforsyning",
        today=dt_mod.date(2026, 12, 30),
        opt_fn=lambda k, d=None: entry.options.get(k, entry.data.get(k, d)),
        outdoor_temp_summary_fn=lambda _s: {},
        entity_capabilities_fn=lambda _s: frozenset(),
        effective_capabilities_fn=lambda _s: ["cost", "monthly", "temperatures"],
        utilities=load_utilities(),
    )
    assert state["tariff"]["disable_motivation"] is True
    assert state["tariff"]["motivation_mode"] is None
    assert state["bonus_temp"] is None
    assert state["penalty_temp"] is None
    assert state["expected_return_temp"] is None
    assert state["expected_return_auto"] is False
    assert "expected_monthly_2026" not in state["return_temp"]
    assert "thresholds" not in state["return_temp"]
    assert "low_limit" not in state["cooling"]
    assert "high_limit" not in state["cooling"]
    assert "penalty_type" not in state["cooling"]
    assert state["motivation_status"] is None
    assert state["motivation_dkk_per_kwh"] is None
    assert state["cost_estimate"]["adjustment_pct"] == 0.0
    assert state["cost_estimate"]["est_annual_bonus_penalty_kr"] is None

    info = effective_motivation_info(state)
    assert info["mode"] is None
    assert info["status"] is None
    assert info["adjustment_dkk_per_kwh"] is None
    assert info["margin_to_threshold_c"] is None
    assert info["est_annual_bonus_penalty_kr"] is None
