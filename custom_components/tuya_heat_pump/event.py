"""Events: a hot water charge or a defrost has finished (with duration and energy)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .const import EVENT_DEFROST, EVENT_DHW_CHARGE
from .coordinator import HeatPumpCoordinator
from .entity import HeatPumpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    c = entry.runtime_data
    async_add_entities([HeatPumpEvent(c, EVENT_DHW_CHARGE, "mdi:water-boiler"), HeatPumpEvent(c, EVENT_DEFROST, "mdi:snowflake-melt")])


class HeatPumpEvent(HeatPumpEntity, EventEntity):
    _attr_event_types = ["finished"]

    def __init__(self, coordinator: HeatPumpCoordinator, kind: str, icon: str) -> None:
        super().__init__(coordinator, kind)
        self._kind = kind
        self._attr_icon = icon

    @property
    def available(self) -> bool:
        return True  # keeps the last event while offline

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.coordinator.async_add_event_listener(self._handle))

    @callback
    def _handle(self, kind: str, data: dict[str, Any]) -> None:
        if kind == self._kind:
            self._trigger_event("finished", data)
            self.async_write_ha_state()
