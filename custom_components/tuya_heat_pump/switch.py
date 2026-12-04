"""Main power switch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .decode import DP_SWITCH
from .entity import HeatPumpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HeatPumpSwitch(entry.runtime_data, "power")])


class HeatPumpSwitch(HeatPumpEntity, SwitchEntity):
    _attr_name = None  # the device's main entity carries the device name

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.dps.get(str(DP_SWITCH))
        return value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_dp(DP_SWITCH, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_dp(DP_SWITCH, False)
