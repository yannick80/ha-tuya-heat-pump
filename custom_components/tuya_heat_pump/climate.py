"""Heating circuit as a native climate entity.

The heat pump has one work mode for heating/cooling and hot water together.
Turning the heating off keeps hot water running ("wth"); only without hot
water the heat pump itself is switched off.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .decode import DP_COOLING_SETPOINT, DP_HEATING_SETPOINT, DP_MODE, DP_SWITCH, DP_WORK_MODE, MODES
from .entity import HeatPumpEntity

COOL_MODES = ("cool", "wth_cool")
HEAT_MODES = ("heat", "wth_heat")


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([HeatPumpClimate(entry.runtime_data, "heating_circuit")])


class HeatPumpClimate(HeatPumpEntity, ClimateEntity):
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 1
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT, HVACMode.COOL]
    _attr_preset_modes = list(MODES)
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    @property
    def _mode(self) -> str | None:
        mode = self.coordinator.dps.get(str(DP_WORK_MODE))
        return mode if isinstance(mode, str) else None

    @property
    def _on(self) -> bool:
        return self.coordinator.dps.get(str(DP_SWITCH)) is not False

    @property
    def hvac_mode(self) -> HVACMode | None:
        if self._mode is None:
            return None
        if not self._on:
            return HVACMode.OFF
        if self._mode in HEAT_MODES:
            return HVACMode.HEAT
        if self._mode in COOL_MODES:
            return HVACMode.COOL
        return HVACMode.OFF  # hot water only

    @property
    def hvac_action(self) -> HVACAction | None:
        c = self.coordinator
        if self.hvac_mode in (None, HVACMode.OFF):
            return HVACAction.OFF
        if c.defrost.active:
            return HVACAction.DEFROSTING
        if c.compressor_on and not c.dhw_active:
            return HVACAction.COOLING if self.hvac_mode == HVACMode.COOL else HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def current_temperature(self) -> float | None:
        return self.coordinator.values.get("flow_temperature")

    @property
    def _setpoint_dp(self) -> int:
        return DP_COOLING_SETPOINT if self._mode in COOL_MODES else DP_HEATING_SETPOINT

    @property
    def _limit_key(self) -> str:
        return "cooling_setpoint" if self._mode in COOL_MODES else "heating_setpoint"

    @property
    def target_temperature(self) -> float | None:
        value = self.coordinator.dps.get(str(self._setpoint_dp))
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    @property
    def min_temp(self) -> float:
        return self.coordinator.limits[self._limit_key][0]

    @property
    def max_temp(self) -> float:
        return self.coordinator.limits[self._limit_key][1]

    @property
    def preset_mode(self) -> str | None:
        mode = self.coordinator.dps.get(str(DP_MODE))
        return mode if mode in MODES else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"current_temperature_is": "flow_temperature"}

    async def async_set_temperature(self, **kwargs: Any) -> None:
        value = kwargs.get(ATTR_TEMPERATURE)
        if value is None:
            return
        if not self.min_temp <= value <= self.max_temp:
            raise HomeAssistantError(f"Setpoint must be between {self.min_temp:.0f} and {self.max_temp:.0f} °C")
        await self.coordinator.async_set_dp(self._setpoint_dp, int(round(value)))

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        await self.coordinator.async_set_dp(DP_MODE, preset_mode)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        mode = self._mode or ""
        with_dhw = mode.startswith("wth")
        if hvac_mode == HVACMode.OFF:
            if with_dhw:
                if mode != "wth":
                    await self.coordinator.async_set_dp(DP_WORK_MODE, "wth")  # hot water keeps running
            elif self._on:
                await self.coordinator.async_set_dp(DP_SWITCH, False)
            return
        target = {HVACMode.HEAT: "wth_heat" if with_dhw else "heat", HVACMode.COOL: "wth_cool" if with_dhw else "cool"}.get(hvac_mode)
        if target is None:
            raise HomeAssistantError(f"Unsupported mode {hvac_mode}")
        if not self._on:
            await self.coordinator.async_set_dp(DP_SWITCH, True)
        if target != mode:
            await self.coordinator.async_set_dp(DP_WORK_MODE, target)

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.COOL if self._mode in COOL_MODES else HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
