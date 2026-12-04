"""Fault indicator with the active error codes as attribute."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HeatPumpConfigEntry
from .decode import DP_FAULT, DP_FAULT_2, active_faults
from .entity import HeatPumpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([
        HeatPumpFault(coordinator, "fault"),
        HeatPumpDhwRun(coordinator, "dhw_run"),
        HeatPumpDefrosting(coordinator, "defrosting"),
        HeatPumpCompressor(coordinator, "compressor_running"),
        HeatPumpCycling(coordinator, "cycling"),
    ])


class HeatPumpFault(HeatPumpEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        dps = self.coordinator.dps
        if str(DP_FAULT) not in dps and str(DP_FAULT_2) not in dps:
            return None
        return bool(active_faults(dps))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"error_codes": active_faults(self.coordinator.dps)}


class HeatPumpDhwRun(HeatPumpEntity, BinarySensorEntity):
    """On while the compressor heats the hot water tank (estimated)."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:water-boiler"

    @property
    def is_on(self) -> bool:
        return self.coordinator.dhw_active


class HeatPumpDefrosting(HeatPumpEntity, BinarySensorEntity):
    """On while the evaporator is being defrosted (estimated)."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:snowflake-melt"

    @property
    def is_on(self) -> bool:
        return self.coordinator.defrost.active


class HeatPumpCompressor(HeatPumpEntity, BinarySensorEntity):
    """On while the compressor runs (frequency above 0)."""

    _attr_device_class = BinarySensorDeviceClass.RUNNING
    _attr_icon = "mdi:heat-pump"

    @property
    def is_on(self) -> bool | None:
        if "compressor_frequency" not in self.coordinator.values:
            return None
        return self.coordinator.compressor_on


class HeatPumpCycling(HeatPumpEntity, BinarySensorEntity):
    """Conspicuous cycling: too many starts in the last hour, or most of today's cycles short."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_icon = "mdi:sync-alert"

    @property
    def available(self) -> bool:
        return True  # judged from the counters, also while offline

    @property
    def is_on(self) -> bool:
        return self.coordinator.cycling

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.coordinator
        return {
            "starts_last_hour": c.cycles.starts_last_hour(dt_util.now()),
            "starts_per_hour_limit": c.starts_per_hour,
            "short_cycles_today": c.cycles.short_cycles_today,
            "cycles_today": c.cycles.cycles_today,
            "short_run_minutes": c.short_run_minutes,
        }
