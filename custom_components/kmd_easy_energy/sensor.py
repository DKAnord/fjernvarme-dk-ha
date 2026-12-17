"""Sensors for KMD Easy Energy."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfTemperature, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .capabilities import (
    CAP_BENCHMARK,
    CAP_BILLING,
    CAP_COOLING,
    CAP_COST,
    CAP_DAILY,
    CAP_EXPECTED_ENERGY,
    CAP_EXPECTED_RETURN,
    CAP_EXPECTED_VOLUME,
    CAP_FORWARD_TEMP,
    CAP_SETTLEMENT,
    CAP_TEMPERATURES,
    CAP_VOLUME,
)
from .coordinator import KMDEasyEnergyCoordinator
from .insights import DK_TZ


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up KMD Easy Energy sensors."""
    coordinator: KMDEasyEnergyCoordinator = hass.data[DOMAIN][entry.entry_id]
    if CAP_SETTLEMENT not in coordinator.backend_capabilities:
        try:
            from homeassistant.helpers import entity_registry as er

            ent_reg = er.async_get(hass)
            ent_id = ent_reg.async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}_settlement"
            )
            if ent_id:
                ent_reg.async_remove(ent_id)
        except Exception:  # noqa: BLE001
            pass
    async_add_entities(sensors_for(coordinator, entry))


# Sensors that need a specific backend capability (others are always created).
SENSOR_CAPABILITY: dict[str, str] = {
    "KMDLatestDayEnergySensor": CAP_DAILY,
    "KMDVolumeSensor": CAP_VOLUME,
    "KMDLatestDayVolumeSensor": CAP_VOLUME,
    "KMDLatestDayExpectedEnergySensor": CAP_EXPECTED_ENERGY,
    "KMDLatestDayExpectedVolumeSensor": CAP_EXPECTED_VOLUME,
    "KMDReturnTempSensor": CAP_TEMPERATURES,
    "KMDForwardTempSensor": CAP_FORWARD_TEMP,
    "KMDExpectedReturnTempSensor": CAP_EXPECTED_RETURN,
    "KMDCoolingSensor": CAP_COOLING,
    "KMDBalanceSensor": CAP_BILLING,
    "KMDSettlementSensor": CAP_SETTLEMENT,
    "KMDMotivationStatusSensor": CAP_TEMPERATURES,
    "KMDMotivationAdjustmentSensor": CAP_TEMPERATURES,
    "KMDEnergyPriceSensor": CAP_COST,
    "KMDEffectivePriceSensor": CAP_COST,
    "KMDLatestDayCostSensor": CAP_COST,
    "KMDMonthCostSensor": CAP_COST,
    "KMDYearCostSensor": CAP_COST,
    "KMDBenchmarkSensor": CAP_BENCHMARK,
}


def sensors_for(coordinator: KMDEasyEnergyCoordinator, entry: ConfigEntry) -> list[SensorEntity]:
    """Only create sensors the backend can fill (no permanently 'unknown' entities)."""
    caps = coordinator.backend_capabilities
    coordinator.registered_entity_capabilities = frozenset(caps)
    classes = [
        KMDOverviewSensor,
        KMDEnergySensor,
        KMDLatestDayEnergySensor,
        KMDLatestDayExpectedEnergySensor,
        KMDVolumeSensor,
        KMDLatestDayVolumeSensor,
        KMDLatestDayExpectedVolumeSensor,
        KMDReturnTempSensor,
        KMDForwardTempSensor,
        KMDExpectedReturnTempSensor,
        KMDCoolingSensor,
        KMDBalanceSensor,
        KMDSettlementSensor,
        KMDHDDSensor,
        KMDEnergyPriceSensor,
        KMDEffectivePriceSensor,
        KMDLatestDayCostSensor,
        KMDMonthCostSensor,
        KMDYearCostSensor,
        KMDMotivationStatusSensor,
        KMDMotivationAdjustmentSensor,
        KMDKwhPerHddSensor,
        KMDNormalizedAnnualSensor,
        KMDForecastAnnualSensor,
        KMDBenchmarkSensor,
        KMDLastSyncSensor,
    ]
    return [
        cls(coordinator, entry)
        for cls in classes
        if SENSOR_CAPABILITY.get(cls.__name__) in (None, *caps)
    ]


class KMDBaseSensor(CoordinatorEntity[KMDEasyEnergyCoordinator], SensorEntity):
    """Base entity for KMD Easy Energy sensors."""

    _attr_has_entity_name = True
    # Belt-and-suspenders: these keys must never hit the recorder even if
    # a future change reintroduces them on attributes.
    _unrecorded_attributes = frozenset(
        {
            "mitid_otp_code",
            "mitid_qr_svg",
            "annual",
            "monthly",
            "monthly_m3",
            "daily",
            "hourly",
            "hourly_kwh",
            "hourly_m3",
            "hourly_temp",
            "return_temp",
            "weather",
            "insights",
            "forecast",
            "billing",
            "settlement",
            "meters",
            "available_units",
            "hourly_kwh_points",
            "hourly_m3_points",
            "hourly_temp_points",
            "settlement_period",
            "tariff",
            "abnormal_consumption",
            "degree_day",
            "daily_hdd",
            "daily_kwh_history",
            "daily_m3_history",
            "daily_expected_kwh_history",
            "daily_expected_m3_history",
            "daily_m3",
            "daily_return_temp",
            "daily_forward_temp",
            "daily_expected_return_temp",
            "expected_return_temp",
            "expected_return_auto",
            "forward_temp",
            "forward_temp_source",
            "integration_version",
            "energy_price_dkk_per_kwh",
            "daily_stat_kwh",
            "daily_stat_m3",
            "latest_reading",
            "eforsyning",
            "outdoor_temp",
            "temp_source",
            "wattson",
            "wattson_hours",
            "wattson_utilisations",
            "cooling",
            "daily_cooling",
            "webtools",
            "webtools_hours",
            "verdo",
            "verdo_hours",
            "cost_estimate",
            "monthly_dkk",
        }
    )

    def __init__(self, coordinator: KMDEasyEnergyCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_device_info = {
            "identifiers": {(DOMAIN, entry.entry_id)},
            "name": entry.title or "KMD Easy Energy",
            "manufacturer": "KMD",
        }


_OUTDOOR_ATTR_KEYS = (
    "source",
    "entity_id",
    "sensor_name",
    "sensor_status",
    "configured_location",
    "open_meteo_location",
    "sensor_since",
    "ha_sensor_days",
    "open_meteo_days",
    "pending",
)


def _outdoor_attr(value: Any) -> dict[str, Any]:
    """Outdoor temperature source for the card (location kind only, no coordinates)."""
    if not isinstance(value, dict):
        return {}
    return {k: value.get(k) for k in _OUTDOOR_ATTR_KEYS}


def _sync_attrs(coordinator: KMDEasyEnergyCoordinator) -> dict[str, Any]:
    """Last sync + soft weekend reminder (computed live, no KMD call)."""
    return coordinator.sync_reminder()


def _sum_complete(series: list[dict[str, Any]] | None) -> float | None:
    if not series:
        return None
    vals = [p.get("Value", 0) for p in series if p.get("IsComplete") and p.get("Value") is not None]
    return round(sum(vals), 2) if vals else None


class KMDOverviewSensor(KMDBaseSensor):
    """Full dashboard sensor exposing annual/monthly/daily/hourly/weather/insights/billing."""

    _attr_translation_key = "overview"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_overview"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        yr_s = str(dt_util.now().year)
        annual = data.get("annual") or {}
        if yr_s in annual:
            return annual[yr_s]
        daily = data.get("daily") or {}
        return daily.get("total")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        return {
            "updated": data.get("updated"),
            "utility": data.get("utility"),
            "utility_id": data.get("utility_id"),
            "utility_status": data.get("utility_status"),
            "portal_url": data.get("portal_url"),
            "location": data.get("location"),
            "initial_setup_complete": bool(data.get("initial_setup_complete", True)),
            "bonus_temp": data.get("bonus_temp", 30.0),
            "penalty_temp": data.get("penalty_temp", 40.0),
            "expected_return_temp": data.get("expected_return_temp"),
            "expected_return_auto": bool(data.get("expected_return_auto", False)),
            "forward_temp": data.get("forward_temp"),
            "forward_temp_source": data.get("forward_temp_source"),
            "energy_price_dkk_per_kwh": data.get("energy_price_dkk_per_kwh"),
            "tariff": data.get("tariff") or {},
            "has_mitid_username": bool(data.get("has_mitid_username", False)),
            "mitid_username_masked": data.get("mitid_username_masked", ""),
            "notify_service": data.get("notify_service", ""),
            "entry_id": data.get("entry_id") or self._entry.entry_id,
            "integration_version": data.get("integration_version"),
            "sync_state": data.get("sync_state", "idle"),
            "sync_message": data.get("sync_message", ""),
            "backend": data.get("backend", "kmd"),
            "data_source": data.get("data_source", "KMD Easy Energy"),
            "data_granularity": data.get("data_granularity", "hourly"),
            "auto_sync": bool(data.get("auto_sync", False)),
            "auto_sync_hour": data.get("auto_sync_hour"),
            "auto_sync_interval_hours": data.get("auto_sync_interval_hours"),
            "login_expires_at": data.get("login_expires_at"),
            "capabilities": data.get("capabilities")
            or sorted(self.coordinator.capabilities(data)),
            "backend_capabilities": data.get("backend_capabilities")
            or sorted(self.coordinator.backend_capabilities),
            "annual": data.get("annual") or {},
            "monthly": data.get("monthly") or {},
            "daily": data.get("daily") or {},
            "daily_m3": data.get("daily_m3") or {},
            "hourly": data.get("hourly") or {},
            "return_temp": data.get("return_temp") or {},
            "cooling": data.get("cooling") or {},
            "latest_reading": data.get("latest_reading") or {},
            "weather": data.get("weather") or {},
            "temp_source": data.get("temp_source"),
            "outdoor_temp": _outdoor_attr(data.get("outdoor_temp")),
            "insights": data.get("insights") or {},
            "forecast": data.get("forecast") or {},
            "billing": data.get("billing") or {},
            "settlement": data.get("settlement") or {},
            "cost_estimate": data.get("cost_estimate") or {},
            "benchmark": data.get("benchmark") or {},
            "available_units": data.get("available_units") or [],
            **_sync_attrs(self.coordinator),
        }


class KMDEnergySensor(KMDBaseSensor):
    _attr_translation_key = "energy"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_energy"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        daily = data.get("daily") or {}
        if daily.get("total") is not None:
            return daily["total"]
        return _sum_complete(data.get("hourly_kwh"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        sp = data.get("settlement_period") or {}
        ov = data.get("overview") or {}
        return {
            "updated": data.get("updated"),
            "available_units": data.get("available_units") or [],
            "meter_count": len(data.get("meters") or []),
            "hourly_kwh_points": data.get("hourly_kwh_points", 0),
            "hourly_m3_points": len(data.get("hourly_m3") or []),
            "hourly_temp_points": len(data.get("hourly_temp") or []),
            "last_sync": _sync_attrs(self.coordinator)["last_sync"],
            "settlement_period": (
                f"{sp.get('DateFrom', '')[:10]} - {sp.get('DateTo', '')[:10]}"
                if sp.get("DateFrom") and sp.get("DateTo")
                else None
            ),
            "forecast_expected_kwh": (ov.get("Actual") or {}).get("Value"),
            "forecast_budget_kwh": (ov.get("Expected") or {}).get("Value"),
        }


class KMDVolumeSensor(KMDBaseSensor):
    # Circulating district-heating water volume (m³), not drinking water.
    # WATER is used so the entity can be added on the Energy dashboard volume track.
    _attr_translation_key = "volume"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_device_class = SensorDeviceClass.WATER
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_volume"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        daily_m3 = data.get("daily_m3") or {}
        if "total" in daily_m3:
            return daily_m3["total"]
        return _sum_complete(data.get("hourly_m3"))


class KMDReturnTempSensor(KMDBaseSensor):
    _attr_translation_key = "return_temperature"
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_return_temp"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        # On Watts On, hourly_temp holds top-of-hour spot readings (which spike
        # during low/zero-flow night hours); prefer weighted / utilisations temp.
        if data.get("has_direct_temp") and data.get("backend") != "wattson":
            series = data.get("hourly_temp") or []
            complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
            if complete:
                return complete[-1].get("Value")
        latest = (data.get("latest_reading") or {}).get("temp_return")
        if isinstance(latest, (int, float)) and not isinstance(latest, bool) and latest > 0:
            return round(float(latest), 1)
        rt_ann = (data.get("return_temp") or {}).get("annual") or {}
        yr_s = str(dt_util.now().year)
        ann_val = rt_ann.get(yr_s)
        if isinstance(ann_val, (int, float)) and not isinstance(ann_val, bool) and ann_val > 0:
            return round(float(ann_val), 1)
        if data.get("has_direct_temp"):
            series = data.get("hourly_temp") or []
            complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
            if complete:
                return complete[-1].get("Value")
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        latest = data.get("latest_reading") or {}
        rt = data.get("return_temp") or {}
        attrs: dict[str, Any] = {
            "latest_date": latest.get("date"),
            "annual": rt.get("annual") or {},
        }
        series = data.get("hourly_temp") or []
        complete = [p for p in series if p.get("IsComplete") and p.get("Value") is not None]
        if complete:
            attrs["latest_hourly_temp"] = complete[-1].get("Value")
            attrs["latest_hourly_at"] = complete[-1].get("DateFrom")
        return attrs


class KMDCoolingSensor(KMDBaseSensor):
    """Cooling (ΔT) in °C for portals reporting ΔT or forward − return temperature."""

    _attr_translation_key = "cooling"
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_cooling"

    @property
    def native_value(self) -> float | None:
        cool = (self.coordinator.data or {}).get("cooling") or {}
        latest = cool.get("latest")
        if isinstance(latest, (int, float)) and not isinstance(latest, bool) and latest > 0:
            return round(float(latest), 1)
        ann = cool.get("annual") or {}
        yr_s = str(dt_util.now().year)
        val = ann.get(yr_s)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            return round(float(val), 1)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cool = (self.coordinator.data or {}).get("cooling") or {}
        return {
            "annual": cool.get("annual") or {},
            "latest_date": cool.get("latest_date"),
            "low_limit": cool.get("low_limit"),
            "high_limit": cool.get("high_limit"),
            "period": cool.get("period"),
            "penalty_type": cool.get("penalty_type"),
        }


def _is_sensor_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


class KMDForwardTempSensor(KMDBaseSensor):
    """Forward (supply) temperature in °C from latest reading or annual weighted average."""

    _attr_translation_key = "forward_temperature"
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:thermometer-chevron-up"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_forward_temp"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        latest = (data.get("latest_reading") or {}).get("temp_forward")
        if _is_sensor_num(latest) and float(latest) > 0:
            return round(float(latest), 1)
        rt_fwd_ann = (data.get("return_temp") or {}).get("forward_annual") or {}
        yr_s = str(dt_util.now().year)
        val = rt_fwd_ann.get(yr_s)
        if _is_sensor_num(val) and float(val) > 0:
            return round(float(val), 1)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        latest = data.get("latest_reading") or {}
        rt = data.get("return_temp") or {}
        return {
            "latest_date": latest.get("date"),
            "annual": rt.get("forward_annual") or {},
            "source": data.get("forward_temp_source"),
        }


class KMDExpectedReturnTempSensor(KMDBaseSensor):
    """Expected return temperature in °C from utility or dynamic supply curve."""

    _attr_translation_key = "expected_return_temperature"
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:thermometer-check"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_expected_return_temp"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        latest = (data.get("latest_reading") or {}).get("temp_expected_return")
        if _is_sensor_num(latest) and float(latest) > 0:
            return round(float(latest), 1)
        if data.get("expected_return_auto"):
            exp_t = data.get("expected_return_temp")
            if _is_sensor_num(exp_t) and float(exp_t) > 0:
                return round(float(exp_t), 1)
        rt_exp_ann = (data.get("return_temp") or {}).get("expected_annual") or {}
        yr_s = str(dt_util.now().year)
        val = rt_exp_ann.get(yr_s)
        if _is_sensor_num(val) and float(val) > 0:
            return round(float(val), 1)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        latest = data.get("latest_reading") or {}
        rt = data.get("return_temp") or {}
        return {
            "latest_date": latest.get("date"),
            "annual": rt.get("expected_annual") or {},
            "auto": bool(data.get("expected_return_auto", False)),
        }


class KMDLatestDayEnergySensor(KMDBaseSensor):
    """Latest complete day's energy consumption in kWh (measurement for LTS)."""

    _attr_translation_key = "latest_day_energy"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = None
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:fire"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_latest_day_energy"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        val = (data.get("latest_reading") or {}).get("kwh")
        if _is_sensor_num(val) and float(val) >= 0:
            return round(float(val), 2)
        est_val = (data.get("cost_estimate") or {}).get("latest_day_kwh")
        if _is_sensor_num(est_val) and float(est_val) >= 0:
            return round(float(est_val), 2)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        latest = data.get("latest_reading") or {}
        d_iso = latest.get("date")
        daily_temp = (data.get("weather") or {}).get("daily_temp") or {}
        daily_hdd = data.get("daily_hdd") or {}
        attrs: dict[str, Any] = {
            "date": d_iso,
            "outdoor_temp_c": daily_temp.get(d_iso) if d_iso else None,
            "hdd": daily_hdd.get(d_iso) if d_iso else None,
        }
        if latest.get("expected_kwh") is not None:
            attrs["expected_kwh"] = latest.get("expected_kwh")
        return attrs


class KMDLatestDayVolumeSensor(KMDBaseSensor):
    """Latest complete day's circulating water volume in m³ (measurement for LTS)."""

    _attr_translation_key = "latest_day_volume"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_device_class = None
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:water"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_latest_day_volume"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        val = (data.get("latest_reading") or {}).get("m3")
        if _is_sensor_num(val) and float(val) >= 0:
            return round(float(val), 3)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        latest = (self.coordinator.data or {}).get("latest_reading") or {}
        attrs: dict[str, Any] = {
            "date": latest.get("m3_date") or latest.get("date"),
        }
        if latest.get("expected_m3") is not None:
            attrs["expected_m3"] = latest.get("expected_m3")
        return attrs


class KMDLatestDayExpectedEnergySensor(KMDBaseSensor):
    """Latest complete day's utility-expected energy consumption in kWh."""

    _attr_translation_key = "latest_day_expected_energy"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = None
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:chart-line-variant"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_latest_day_expected_energy"

    @property
    def native_value(self) -> float | None:
        val = ((self.coordinator.data or {}).get("latest_reading") or {}).get("expected_kwh")
        if _is_sensor_num(val) and float(val) >= 0:
            return round(float(val), 2)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        latest = (self.coordinator.data or {}).get("latest_reading") or {}
        actual = latest.get("kwh")
        expected = latest.get("expected_kwh")
        diff_kwh: float | None = None
        diff_pct: float | None = None
        if (
            _is_sensor_num(actual)
            and _is_sensor_num(expected)
            and float(expected) > 0
        ):
            diff_kwh = round(float(actual) - float(expected), 2)
            diff_pct = round((float(actual) - float(expected)) / float(expected) * 100.0, 1)
        return {
            "date": latest.get("date"),
            "actual_kwh": actual,
            "diff_kwh": diff_kwh,
            "diff_pct": diff_pct,
        }


class KMDLatestDayExpectedVolumeSensor(KMDBaseSensor):
    """Latest complete day's utility-expected volume consumption in m³."""

    _attr_translation_key = "latest_day_expected_volume"
    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_device_class = None
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:water-percent"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_latest_day_expected_volume"

    @property
    def native_value(self) -> float | None:
        val = ((self.coordinator.data or {}).get("latest_reading") or {}).get("expected_m3")
        if _is_sensor_num(val) and float(val) >= 0:
            return round(float(val), 3)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        latest = (self.coordinator.data or {}).get("latest_reading") or {}
        actual = latest.get("m3")
        expected = latest.get("expected_m3")
        diff_m3: float | None = None
        diff_pct: float | None = None
        if (
            _is_sensor_num(actual)
            and _is_sensor_num(expected)
            and float(expected) > 0
        ):
            diff_m3 = round(float(actual) - float(expected), 3)
            diff_pct = round((float(actual) - float(expected)) / float(expected) * 100.0, 1)
        return {
            "date": latest.get("date"),
            "actual_m3": actual,
            "diff_m3": diff_m3,
            "diff_pct": diff_pct,
        }


class KMDBalanceSensor(KMDBaseSensor):
    _attr_translation_key = "balance"
    _attr_native_unit_of_measurement = "DKK"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = None

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_balance"

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data or {}
        bal = data.get("balance") or {}
        if bal.get("Balance") is not None:
            return bal["Balance"]
        return (data.get("billing") or {}).get("saldo_kr")


class KMDSettlementSensor(KMDBaseSensor):
    """Expected year-end settlement balance against aconto (negative = refund)."""

    _attr_translation_key = "settlement"
    _attr_native_unit_of_measurement = "DKK"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = None
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:scale-balance"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_settlement"

    @property
    def native_value(self) -> float | None:
        stl = (self.coordinator.data or {}).get("settlement") or {}
        val = stl.get("remaining_dkk")
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        stl = (self.coordinator.data or {}).get("settlement") or {}
        return {
            "status": stl.get("status"),
            "expected_total_dkk": stl.get("expected_total_dkk"),
            "aconto_total_dkk": stl.get("aconto_total_dkk"),
            "aconto_paid_dkk": stl.get("aconto_paid_dkk"),
            "aconto_upcoming_dkk": stl.get("aconto_upcoming_dkk"),
            "ytd_cost_dkk": stl.get("ytd_cost_dkk"),
            "ytd_vs_paid_dkk": stl.get("ytd_vs_paid_dkk"),
            "energy_ytd_kwh": stl.get("energy_ytd_kwh"),
            "energy_forecast_kwh": stl.get("energy_forecast_kwh"),
            "excludes_fixed_fees": stl.get("excludes_fixed_fees", False),
            "excludes_m3_cost": stl.get("excludes_m3_cost", False),
            "source": stl.get("source"),
            "blocked_reason": stl.get("blocked_reason"),
            "period": stl.get("period"),
            "period_basis": stl.get("period_basis"),
            "early_period": stl.get("early_period", False),
            "period_days_elapsed": stl.get("period_days_elapsed"),
            "subannual_billing_period": stl.get("subannual_billing_period"),
        }


class KMDHDDSensor(KMDBaseSensor):
    _attr_translation_key = "heating_degree_days"
    _attr_native_unit_of_measurement = "°C·d"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_hdd"

    @property
    def native_value(self) -> float | None:
        val = (self.coordinator.data or {}).get("hdd_7d")
        return round(float(val), 1) if val is not None else None



class KMDEnergyPriceSensor(KMDBaseSensor):
    """Variable heat price for the Energy dashboard (DKK/kWh, option or published default)."""

    _attr_translation_key = "energy_price"
    _attr_native_unit_of_measurement = "DKK/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_energy_price"

    @property
    def native_value(self) -> float | None:
        value = (self.coordinator.data or {}).get("energy_price_dkk_per_kwh")
        return float(value) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tariff = (self.coordinator.data or {}).get("tariff") or {}
        return {
            "tariff_year": tariff.get("tariff_year"),
            "source": tariff.get("source"),
            "source_note": tariff.get("source_note"),
            "volume_price_dkk_per_m3": tariff.get("price_dkk_per_m3"),
            "motivation_pct_per_k": tariff.get("motivation_pct_per_k"),
            "fixed_fee_dkk_per_m2_year": tariff.get("fixed_fee_dkk_per_m2_year"),
            "heated_area_m2": tariff.get("heated_area_m2"),
            "heated_area_source": tariff.get("heated_area_source"),
            "fixed_fee_dkk_per_year": tariff.get("fixed_fee_dkk_per_year"),
            "suggested_fixed_fee_dkk_per_year": tariff.get("suggested_fixed_fee_dkk_per_year"),
            "annual_fixed_fee_dkk": tariff.get("annual_fixed_fee_dkk", 0.0),
            "fixed_fee_source": tariff.get("fixed_fee_source"),
            "aconto_dkk_per_year": tariff.get("aconto_dkk_per_year"),
        }


class KMDEffectivePriceSensor(KMDBaseSensor):
    """Effective variable heat price in DKK/kWh after motivation adjustment."""

    _attr_translation_key = "effective_energy_price"
    _attr_native_unit_of_measurement = "DKK/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:cash"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_effective_energy_price"

    @property
    def native_value(self) -> float | None:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        val = est.get("effective_price_dkk_per_kwh")
        return float(val) if val is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        return {
            "base_price_dkk_per_kwh": est.get("base_price_dkk_per_kwh"),
            "adjustment_dkk_per_kwh": est.get("adjustment_dkk_per_kwh"),
            "adjustment_pct": est.get("adjustment_pct"),
            "current_return_temp": est.get("current_return_temp"),
            "annual_return_temp": est.get("annual_return_temp"),
            "return_temp_basis": est.get("return_temp_basis"),
        }


class KMDLatestDayCostSensor(KMDBaseSensor):
    """Estimated variable heating cost for the latest complete day (excl. fixed fees)."""

    _attr_translation_key = "latest_day_cost"
    _attr_native_unit_of_measurement = "DKK"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:radiator"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_latest_day_cost"

    @property
    def native_value(self) -> float | None:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        val = est.get("latest_day_dkk")
        return float(val) if val is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        return {
            "kwh": est.get("latest_day_kwh"),
            "day": est.get("latest_day_label"),
            "effective_price_dkk_per_kwh": est.get(
                "latest_day_effective_price_dkk_per_kwh",
                est.get("effective_price_dkk_per_kwh"),
            ),
            "return_temp": est.get("latest_day_return_temp"),
            "daily_fixed_fee_dkk": est.get("daily_fixed_fee_dkk", 0.0),
            "excludes_fixed_fees": est.get("excludes_fixed_fees", True),
        }


class KMDMonthCostSensor(KMDBaseSensor):
    """Estimated variable heating cost for the current month (excl. fixed fees)."""

    _attr_translation_key = "month_cost"
    _attr_native_unit_of_measurement = "DKK"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:radiator"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_month_cost"

    @property
    def native_value(self) -> float | None:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        val = est.get("current_month_dkk")
        return float(val) if val is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        return {
            "kwh": est.get("current_month_kwh"),
            "effective_price_dkk_per_kwh": est.get(
                "current_month_effective_price_dkk_per_kwh",
                est.get("effective_price_dkk_per_kwh"),
            ),
            "return_temp": est.get("current_month_return_temp"),
            "fixed_fee_dkk": est.get("current_month_fixed_dkk", 0),
            "excludes_fixed_fees": est.get("excludes_fixed_fees", True),
        }


class KMDYearCostSensor(KMDBaseSensor):
    """Estimated variable heating cost year-to-date (excl. fixed fees)."""

    _attr_translation_key = "year_cost"
    _attr_native_unit_of_measurement = "DKK"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:radiator"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_year_cost"

    @property
    def native_value(self) -> float | None:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        val = est.get("ytd_dkk")
        return float(val) if val is not None else None

    @property
    def last_reset(self) -> datetime | None:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        if est.get("ytd_dkk") is None:
            return None
        yr = est.get("year")
        if not isinstance(yr, int) or isinstance(yr, bool):
            return None
        return datetime(yr, 1, 1, 0, 0, 0, tzinfo=DK_TZ)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        est = (self.coordinator.data or {}).get("cost_estimate") or {}
        return {
            "year": est.get("year"),
            "monthly_dkk": est.get("monthly_dkk") or {},
            "ytd_variable_dkk": est.get("ytd_variable_dkk"),
            "ytd_fixed_dkk": est.get("ytd_fixed_dkk", 0),
            "annual_fixed_fee_dkk": est.get("annual_fixed_fee_dkk", 0.0),
            "forecast_annual_dkk": est.get("forecast_annual_dkk"),
            "forecast_annual_kwh": est.get("forecast_annual_kwh"),
            "effective_price_dkk_per_kwh": est.get("effective_price_dkk_per_kwh"),
            "annual_return_temp": est.get("annual_return_temp"),
            "adjustment_pct": est.get("adjustment_pct"),
            "excludes_fixed_fees": est.get("excludes_fixed_fees", True),
        }


class KMDMotivationStatusSensor(KMDBaseSensor):
    """Afkøling vs. the utility motivation tariff: bonus, neutral or penalty."""

    _attr_translation_key = "motivation_status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["bonus", "neutral", "penalty"]

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_motivation_status"

    @property
    def native_value(self) -> str | None:
        return (self.coordinator.data or {}).get("motivation_status")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = self.coordinator.data or {}
        tariff = data.get("tariff") or {}
        return {
            "bonus_temp": tariff.get("bonus_temp", data.get("bonus_temp")),
            "penalty_temp": tariff.get("penalty_temp", data.get("penalty_temp")),
            "motivation_bonus": tariff.get("motivation_bonus", True),
            "motivation_bonus_dkk_per_kwh_per_k": tariff.get("motivation_bonus_dkk_per_kwh_per_k"),
            "motivation_penalty_dkk_per_kwh_per_k": tariff.get("motivation_penalty_dkk_per_kwh_per_k"),
            "expected_return_temp": data.get("expected_return_temp"),
            "forward_temp": data.get("forward_temp"),
            "annual_return_temp": data.get("motivation_return_temp"),
            "return_temp_basis": data.get("motivation_return_temp_basis"),
            "adjustment_dkk_per_kwh": data.get("motivation_dkk_per_kwh"),
        }


class KMDMotivationAdjustmentSensor(KMDBaseSensor):
    """Motivation tariff adjustment in DKK/kWh (negative is a bonus)."""

    _attr_translation_key = "motivation_adjustment"
    _attr_native_unit_of_measurement = "DKK/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 5

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_motivation_adjustment"

    @property
    def native_value(self) -> float | None:
        value = (self.coordinator.data or {}).get("motivation_dkk_per_kwh")
        return float(value) if value is not None else None


class KMDKwhPerHddSensor(KMDBaseSensor):
    """Recent kWh per heating degree day (HDD17)."""

    _attr_translation_key = "kwh_per_hdd"
    _attr_native_unit_of_measurement = "kWh/HDD"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 3

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_kwh_per_hdd"

    @property
    def native_value(self) -> float | None:
        value = ((self.coordinator.data or {}).get("degree_day") or {}).get("kwh_per_hdd")
        return float(value) if value is not None else None


class KMDNormalizedAnnualSensor(KMDBaseSensor):
    """Degree-day-normalised annual consumption (kWh/HDD × normal-year HDD)."""

    _attr_translation_key = "normalized_annual_energy"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 0

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_normalized_annual_energy"

    @property
    def native_value(self) -> float | None:
        value = ((self.coordinator.data or {}).get("degree_day") or {}).get("normalized_annual_kwh")
        return float(value) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return dict((self.coordinator.data or {}).get("degree_day") or {})


class KMDForecastAnnualSensor(KMDBaseSensor):
    """Year forecast: year-to-date kWh plus remaining normal-year HDD × kWh/HDD."""

    _attr_translation_key = "forecast_annual_energy"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 0

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_forecast_annual_energy"

    @property
    def native_value(self) -> float | None:
        value = ((self.coordinator.data or {}).get("degree_day") or {}).get("forecast_annual_kwh")
        return float(value) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        dd = dict((self.coordinator.data or {}).get("degree_day") or {})
        return dd


class KMDBenchmarkSensor(KMDBaseSensor):
    """E|Forsyning normtal: last year's average kWh/m² or m³/m² for similar properties."""

    _attr_translation_key = "benchmark_normtal"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:home-analytics"

    def _is_m3(self) -> bool:
        bm = (self.coordinator.data or {}).get("benchmark") or {}
        return bool(bm.get("unit") == "m³/m²" or "normtal_m3_per_m2" in bm)

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_benchmark_normtal"

    @property
    def native_unit_of_measurement(self) -> str:
        return "m³/m²" if self._is_m3() else "kWh/m²"

    @property
    def suggested_display_precision(self) -> int:
        return 2 if self._is_m3() else 0

    @property
    def native_value(self) -> float | None:
        key = "normtal_m3_per_m2" if self._is_m3() else "normtal_kwh_per_m2"
        value = ((self.coordinator.data or {}).get("benchmark") or {}).get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        bm = (self.coordinator.data or {}).get("benchmark") or {}
        return {
            k: bm.get(k)
            for k in (
                "year",
                "realiseret_kwh_per_m2",
                "realiseret_m3_per_m2",
                "realiseret_partial_year",
                "area_m2",
                "insufficient_data",
            )
            if k in bm
        }


class KMDLastSyncSensor(KMDBaseSensor):
    """Timestamp of the last successful MitID sync ("Sidst synkroniseret")."""

    _attr_translation_key = "last_sync"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:cloud-check-outline"

    @property
    def unique_id(self) -> str:
        return f"{self._entry.entry_id}_last_sync"

    @property
    def native_value(self) -> Any:
        return self.coordinator.last_sync

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rem = _sync_attrs(self.coordinator)
        return {"days_since_sync": rem["days_since_sync"]}
