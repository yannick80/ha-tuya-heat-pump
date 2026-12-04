"""Fault indicator with the active error codes as attribute."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .decode import DP_FAULT, DP_FAULT_2, active_faults
from .entity import HeatPumpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HeatPumpFault(entry.runtime_data, "fault")])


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
