"""Binary sensors: motivation penalty, abnormal consumption and sync reminder."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .capabilities import CAP_COOLING, CAP_DAILY, CAP_REMINDER, CAP_TEMPERATURES
from .const import DOMAIN
from .coordinator import KMDEasyEnergyCoordinator
from .insights import STATUS_PENALTY
from .sensor import device_info_for, effective_motivation_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up KMD Easy Energy binary sensors."""
    coordinator: KMDEasyEnergyCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[BinarySensorEntity] = []
    caps = coordinator.backend_capabilities
    # Only create what the backend can fill (no permanently "unknown" entities).
    if CAP_TEMPERATURES in caps or CAP_COOLING in caps:
        entities.append(KMDMotivationPenaltyBinarySensor(coordinator, entry))
    if CAP_DAILY in caps:
        entities.append(KMDAbnormalConsumptionBinarySensor(coordinator, entry))
    if CAP_REMINDER in caps:
        entities.append(KMDSyncReminderBinarySensor(coordinator, entry))
    async_add_entities(entities)


class KMDBaseBinarySensor(
    CoordinatorEntity[KMDEasyEnergyCoordinator], BinarySensorEntity
):
    """Base binary sensor on the KMD Easy Energy device."""

    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset(
        {
            "message",
            "short",
            "days_since_sync",
            "last_sync",
            "target",
            "actual_kwh",
            "expected_kwh",
            "ratio",
            "samples",
            "reason",
        }
    )

    def __init__(self, coordinator: KMDEasyEnergyCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry
        self._attr_device_info = device_info_for(coordinator, entry)


class KMDMotivationPenaltyBinarySensor(KMDBaseBinarySensor):
    """On when return temperature or ΔT cooling is in the motivation-tariff penalty band."""

    _attr_translation_key = "motivation_penalty"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: KMDEasyEnergyCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_motivation_penalty"

    @property
    def is_on(self) -> bool | None:
        status = effective_motivation_info(self.coordinator.data)["status"]
        if status is None:
            return None
        return status == STATUS_PENALTY


class KMDAbnormalConsumptionBinarySensor(KMDBaseBinarySensor):
    """On when yesterday's kWh is high vs. the same weekday (HDD-adjusted).

    This is a local condition only — the integration does not send
    notifications; the user decides whether to automate on it.
    """

    _attr_translation_key = "abnormal_consumption"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: KMDEasyEnergyCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_abnormal_consumption"

    @property
    def is_on(self) -> bool | None:
        flag = (self.coordinator.data or {}).get("abnormal_consumption")
        if not isinstance(flag, dict) or not flag:
            return None
        if flag.get("reason") in ("no_data", "insufficient_history"):
            return None
        return bool(flag.get("abnormal"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        data = dict((self.coordinator.data or {}).get("abnormal_consumption") or {})
        return data


class KMDSyncReminderBinarySensor(KMDBaseBinarySensor):
    """Soft weekend reminder: on Sat/Sun if there was no sync Thu–Sat (or that Sunday).

    Visual/automation only — the integration never sends a notification for it.
    Can be turned off in the integration options (then always off).
    """

    _attr_translation_key = "sync_reminder"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:calendar-sync-outline"

    def __init__(self, coordinator: KMDEasyEnergyCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator, entry)
        self._attr_unique_id = f"{entry.entry_id}_sync_reminder"

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.sync_reminder()["sync_reminder"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        rem = self.coordinator.sync_reminder()
        return {
            "message": rem["sync_reminder_message"],
            "short": rem["sync_reminder_short"],
            "days_since_sync": rem["days_since_sync"],
            "last_sync": rem["last_sync"],
            "enabled": rem["sync_reminder_enabled"],
        }
