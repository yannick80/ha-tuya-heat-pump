"""Reconnect button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .entity import HeatPumpEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HeatPumpReconnect(entry.runtime_data, "reconnect")])


class HeatPumpReconnect(HeatPumpEntity, ButtonEntity):
    """Drop the connection and connect again right away."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:lan-pending"

    @property
    def available(self) -> bool:
        return True  # most useful exactly when the connection is gone

    async def async_press(self) -> None:
        await self.coordinator.async_reconnect()
