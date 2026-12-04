"""Setpoints for hot water, heating and cooling."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .coordinator import HeatPumpCoordinator
from .decode import DP_COOLING_SETPOINT, DP_DHW_SETPOINT, DP_HEATING_SETPOINT
from .entity import HeatPumpEntity


@dataclass(frozen=True, kw_only=True)
class HeatPumpNumberDescription(NumberEntityDescription):
    dp: int


def _setpoint(key: str, dp: int, icon: str) -> HeatPumpNumberDescription:
    # Range: the limits from the options (device allows 0–99).
    return HeatPumpNumberDescription(
        key=key,
        dp=dp,
        icon=icon,
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=0,
        native_max_value=99,
        native_step=1,
        mode=NumberMode.BOX,
    )


NUMBERS = (
    _setpoint("dhw_setpoint", DP_DHW_SETPOINT, "mdi:water-thermometer"),
    _setpoint("heating_setpoint", DP_HEATING_SETPOINT, "mdi:radiator"),
    _setpoint("cooling_setpoint", DP_COOLING_SETPOINT, "mdi:snowflake-thermometer"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(HeatPumpNumber(entry.runtime_data, d) for d in NUMBERS)


class HeatPumpNumber(HeatPumpEntity, NumberEntity):
    entity_description: HeatPumpNumberDescription

    def __init__(self, coordinator: HeatPumpCoordinator, description: HeatPumpNumberDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_min_value(self) -> float:
        return self.coordinator.limits[self.entity_description.key][0]

    @property
    def native_max_value(self) -> float:
        return self.coordinator.limits[self.entity_description.key][1]

    @property
    def native_value(self) -> float | None:
        value = self.coordinator.dps.get(str(self.entity_description.dp))
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_dp(self.entity_description.dp, int(round(value)))
