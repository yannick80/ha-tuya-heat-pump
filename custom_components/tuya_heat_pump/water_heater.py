"""Hot water as a native water heater entity."""

from __future__ import annotations

from typing import Any

from homeassistant.components.water_heater import (
    STATE_HEAT_PUMP,
    WaterHeaterEntity,
    WaterHeaterEntityFeature,
)
from homeassistant.const import ATTR_TEMPERATURE, STATE_OFF, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .decode import DP_DHW_SETPOINT, DP_WORK_MODE
from .entity import HeatPumpEntity

#: work mode with hot water → without, and back
WITHOUT_DHW = {"wth_heat": "heat", "wth_cool": "cool"}
WITH_DHW = {"heat": "wth_heat", "cool": "wth_cool"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HeatPumpWaterHeater(entry.runtime_data, "hot_water")])


class HeatPumpWaterHeater(HeatPumpEntity, WaterHeaterEntity):
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_precision = 1.0
    _attr_target_temperature_step = 1
    _attr_operation_list = [STATE_HEAT_PUMP, STATE_OFF]
    _attr_supported_features = WaterHeaterEntityFeature.TARGET_TEMPERATURE | WaterHeaterEntityFeature.OPERATION_MODE

    @property
    def _mode(self) -> str | None:
        mode = self.coordinator.dps.get(str(DP_WORK_MODE))
        return mode if isinstance(mode, str) else None

    @property
    def current_operation(self) -> str | None:
        if self._mode is None:
            return None
        on = self.coordinator.dps.get("1") is not False and self._mode.startswith("wth")
        return STATE_HEAT_PUMP if on else STATE_OFF

    @property
    def current_temperature(self) -> float | None:
        return self.coordinator.values.get("dhw_temperature")

    @property
    def target_temperature(self) -> float | None:
        value = self.coordinator.dps.get(str(DP_DHW_SETPOINT))
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    @property
    def min_temp(self) -> float:
        return self.coordinator.limits["dhw_setpoint"][0]

    @property
    def max_temp(self) -> float:
        return self.coordinator.limits["dhw_setpoint"][1]

    async def async_set_temperature(self, **kwargs: Any) -> None:
        value = kwargs.get(ATTR_TEMPERATURE)
        if value is None:
            return
        if not self.min_temp <= value <= self.max_temp:
            raise HomeAssistantError(f"Hot water setpoint must be between {self.min_temp:.0f} and {self.max_temp:.0f} °C")
        await self.coordinator.async_set_dp(DP_DHW_SETPOINT, int(round(value)))

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        mode = self._mode
        if operation_mode == STATE_OFF:
            if mode == "wth":
                raise HomeAssistantError("Hot water is the only mode; switch the heat pump off instead")
            if mode in WITHOUT_DHW:
                await self.coordinator.async_set_dp(DP_WORK_MODE, WITHOUT_DHW[mode])
        elif operation_mode == STATE_HEAT_PUMP and mode in WITH_DHW:
            await self.coordinator.async_set_dp(DP_WORK_MODE, WITH_DHW[mode])
