"""Sensors: measured values from the raw packets and the integrated energy."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfPressure,
    UnitOfTemperature,
    UnitOfTime,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from . import HeatPumpConfigEntry
from .coordinator import HeatPumpCoordinator
from .entity import HeatPumpEntity

MEASUREMENT = SensorStateClass.MEASUREMENT
DIAG = EntityCategory.DIAGNOSTIC
C = UnitOfTemperature.CELSIUS
TEMP = SensorDeviceClass.TEMPERATURE


@dataclass(frozen=True, kw_only=True)
class HeatPumpSensorDescription(SensorEntityDescription):
    value_fn: Callable[[HeatPumpCoordinator], StateType] | None = None
    #: Energy counters keep their last value while the device is offline.
    always_available: bool = False
    #: Only created when an electricity price is set in the options.
    needs_price: bool = False
    #: No value means "unknown" (state stays available), e.g. the COP while the compressor stands still.
    unknown_when_none: bool = False
    attrs_fn: Callable[[HeatPumpCoordinator], dict[str, Any]] | None = None


def _value(key: str, **kwargs) -> HeatPumpSensorDescription:
    kwargs.setdefault("state_class", MEASUREMENT)
    return HeatPumpSensorDescription(key=key, **kwargs)


def _setting(key: str, **kwargs) -> HeatPumpSensorDescription:
    """A setting of the heat pump (read only). Known over restarts and while offline."""
    return HeatPumpSensorDescription(
        key=key, entity_category=DIAG, always_available=True, value_fn=lambda c: c.settings.get(key), **kwargs
    )


def _on_off_setting(key: str, **kwargs) -> HeatPumpSensorDescription:
    return HeatPumpSensorDescription(
        key=key,
        device_class=SensorDeviceClass.ENUM,
        options=["off", "on"],
        entity_category=DIAG,
        always_available=True,
        value_fn=lambda c: {0: "off", 1: "on"}.get(c.settings.get(key)),
        **kwargs,
    )


def _spread(c: HeatPumpCoordinator) -> StateType:
    flow, ret = c.values.get("flow_temperature"), c.values.get("return_temperature")
    return None if flow is None or ret is None else round(flow - ret, 1)


SENSORS: tuple[HeatPumpSensorDescription, ...] = (
    _value("flow_temperature", device_class=TEMP, native_unit_of_measurement=C),
    _value("return_temperature", device_class=TEMP, native_unit_of_measurement=C),
    _value("outdoor_temperature", device_class=TEMP, native_unit_of_measurement=C),
    _value("dhw_temperature", device_class=TEMP, native_unit_of_measurement=C, icon="mdi:water-boiler"),
    _value(
        "temperature_spread",
        native_unit_of_measurement=UnitOfTemperature.KELVIN,
        icon="mdi:thermometer-lines",
        value_fn=_spread,
    ),
    _value(
        "heating_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        suggested_display_precision=1,
    ),
    _value(
        "power_consumption",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    _value(
        "cop",
        suggested_display_precision=1,
        icon="mdi:gauge",
        value_fn=lambda c: c.cop_state()[0],
        attrs_fn=lambda c: {"reason": c.cop_state()[1]},
        unknown_when_none=True,
    ),
    _value(
        "compressor_frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        icon="mdi:sine-wave",
    ),
    _value(
        "water_flow",
        device_class=SensorDeviceClass.VOLUME_FLOW_RATE,
        native_unit_of_measurement=UnitOfVolumeFlowRate.CUBIC_METERS_PER_HOUR,
        suggested_display_precision=2,
    ),
    # Energy, integrated from the power values
    HeatPumpSensorDescription(
        key="electric_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda c: round(c.energy.electric_total, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="heat_energy",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:fire",
        value_fn=lambda c: round(c.energy.heat_total, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="electric_energy_today",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value_fn=lambda c: round(c.energy.electric_today, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="heat_energy_today",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:fire",
        value_fn=lambda c: round(c.energy.heat_today, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="cop_today",
        state_class=MEASUREMENT,
        icon="mdi:gauge",
        value_fn=lambda c: c.energy.cop_today,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="cop_total",
        state_class=MEASUREMENT,
        icon="mdi:gauge",
        value_fn=lambda c: c.energy.cop_total,
        always_available=True,
    ),
    # Hot water and heating apart (hot water runs are estimated)
    HeatPumpSensorDescription(
        key="electric_energy_heating",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:radiator",
        value_fn=lambda c: round(c.energy.electric_heating_total, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="heat_energy_heating",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:radiator",
        value_fn=lambda c: round(c.energy.heat_heating_total, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="electric_energy_dhw",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:water-boiler",
        value_fn=lambda c: round(c.energy.electric_dhw_total, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="heat_energy_dhw",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        icon="mdi:water-boiler",
        value_fn=lambda c: round(c.energy.heat_dhw_total, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="cop_heating_total",
        state_class=MEASUREMENT,
        icon="mdi:radiator",
        value_fn=lambda c: c.energy.cop_heating_total,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="cop_dhw_total",
        state_class=MEASUREMENT,
        icon="mdi:water-boiler",
        value_fn=lambda c: c.energy.cop_dhw_total,
        always_available=True,
    ),
    # Costs (with an electricity price in the options)
    HeatPumpSensorDescription(
        key="energy_cost",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value_fn=lambda c: round(c.energy.cost_total, 4),
        always_available=True,
        needs_price=True,
    ),
    HeatPumpSensorDescription(
        key="energy_cost_today",
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
        value_fn=lambda c: round(c.energy.cost_today, 4),
        always_available=True,
        needs_price=True,
    ),
    # Defrosting (estimated)
    HeatPumpSensorDescription(
        key="defrosts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:snowflake-melt",
        value_fn=lambda c: c.defrost.defrosts_total,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="defrosts_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:snowflake-melt",
        value_fn=lambda c: c.defrost.defrosts_today,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="defrost_time_today",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        icon="mdi:snowflake-melt",
        value_fn=lambda c: round(c.defrost.seconds_today / 60, 1),
        always_available=True,
    ),
    # Compressor cycles: is the heat pump cycling?
    HeatPumpSensorDescription(
        key="compressor_starts",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
        value_fn=lambda c: c.cycles.starts_total,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="compressor_starts_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:counter",
        value_fn=lambda c: c.cycles.starts_today,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="dhw_runs",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:water-boiler",
        value_fn=lambda c: c.cycles.dhw_runs_total,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="dhw_runs_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:water-boiler",
        value_fn=lambda c: c.cycles.dhw_runs_today,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="compressor_runtime",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        icon="mdi:timer-outline",
        value_fn=lambda c: round(c.cycles.runtime_total / 3600, 3),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="mean_cycle_today",
        device_class=SensorDeviceClass.DURATION,
        state_class=MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        icon="mdi:timer-sync-outline",
        value_fn=lambda c: c.cycles.mean_cycle_minutes_today,
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="short_cycles_today",
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:timer-alert-outline",
        value_fn=lambda c: c.cycles.short_cycles_today,
        attrs_fn=lambda c: {"short_run_minutes": c.short_run_minutes},
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="shortest_pause_today",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        suggested_display_precision=0,
        icon="mdi:timer-pause-outline",
        value_fn=lambda c: None if c.cycles.shortest_pause_today is None else round(c.cycles.shortest_pause_today / 60, 1),
        always_available=True,
    ),
    HeatPumpSensorDescription(
        key="starts_last_hour",
        state_class=MEASUREMENT,
        icon="mdi:counter",
        value_fn=lambda c: c.cycles.starts_last_hour(dt_util.now()),
        attrs_fn=lambda c: {"limit": c.starts_per_hour},
        always_available=True,
    ),
    # Standby (compressor off)
    HeatPumpSensorDescription(
        key="electric_energy_standby",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        icon="mdi:power-sleep",
        value_fn=lambda c: round(c.energy.electric_standby_total, 4),
        always_available=True,
    ),
    # Connection
    HeatPumpSensorDescription(
        key="connection",
        device_class=SensorDeviceClass.ENUM,
        options=["connected", "disconnected", "key_rejected"],
        entity_category=DIAG,
        icon="mdi:lan-connect",
        value_fn=lambda c: "connected" if c.connected else "key_rejected" if c.client.auth_failed else "disconnected",
        attrs_fn=lambda c: {
            "host": c.client.host,
            "connected_since": dt_util.utc_from_timestamp(c.client.connected_since).isoformat()
            if c.client.connected_since else None,
            "last_error": c.client.last_error,
            "reconnects": c.client.reconnects,
        },
        always_available=True,
    ),
    # Technical values
    _value("discharge_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("suction_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("evaporator_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("cooling_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("heatsink_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("low_pressure_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("total_outlet_temperature", device_class=TEMP, native_unit_of_measurement=C, entity_category=DIAG),
    _value("main_eev_opening", native_unit_of_measurement="P", icon="mdi:valve", entity_category=DIAG),
    _value("aux_eev_opening", native_unit_of_measurement="P", icon="mdi:valve", entity_category=DIAG),
    _value(
        "compressor_current",
        device_class=SensorDeviceClass.CURRENT,
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        entity_category=DIAG,
    ),
    _value(
        "dc_bus_voltage",
        device_class=SensorDeviceClass.VOLTAGE,
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        entity_category=DIAG,
    ),
    _value("fan_1_speed", native_unit_of_measurement=REVOLUTIONS_PER_MINUTE, icon="mdi:fan", entity_category=DIAG),
    _value("fan_2_speed", native_unit_of_measurement=REVOLUTIONS_PER_MINUTE, icon="mdi:fan", entity_category=DIAG),
    _value(
        "low_pressure",
        device_class=SensorDeviceClass.PRESSURE,
        native_unit_of_measurement=UnitOfPressure.BAR,
        entity_category=DIAG,
    ),
    _value("evu_signal", icon="mdi:transmission-tower", entity_category=DIAG),
    _value("sg_ready_signal", icon="mdi:solar-power", entity_category=DIAG),
    # Settings (as set at the control panel; unknown until the heat pump has sent them)
    _setting("setting_restart_difference", native_unit_of_measurement=UnitOfTemperature.KELVIN, icon="mdi:restart"),
    _setting(
        "setting_dhw_restart_difference", native_unit_of_measurement=UnitOfTemperature.KELVIN, icon="mdi:water-sync"
    ),
    _setting("setting_disinfection_interval", native_unit_of_measurement=UnitOfTime.DAYS, icon="mdi:bacteria-outline"),
    _on_off_setting("setting_frequency_reduction", icon="mdi:speedometer-slow"),
    _on_off_setting("setting_curve_enabled", icon="mdi:chart-bell-curve-cumulative"),
    _setting("setting_curve", native_unit_of_measurement=C, icon="mdi:chart-line"),
    _setting("setting_curve_shift", icon="mdi:chart-line-variant"),
)


# Where calculated values come from (shown as attribute "derived_from")
_INTEGRATED = "power_consumption, integrated"
_HEAT = (
    "heating_power (calculated by the heat pump), integrated; negative while the flow is colder than the return"
    " (defrost), 0 with the compressor off"
)
_RATIO = "heat energy ÷ electric energy"
_CYCLES = "compressor_frequency"
_DHW_RUN = "hot water run (estimate) lasting at least 1 minute"
_DEFROST = "compressor_frequency, fan_1_speed, flow/return temperature, heating_power"
DERIVED_FROM: dict[str, str] = {
    "temperature_spread": "flow_temperature − return_temperature",
    "electric_energy": _INTEGRATED, "electric_energy_today": _INTEGRATED,
    "heat_energy": _HEAT, "heat_energy_today": _HEAT,
    "electric_energy_heating": _INTEGRATED + " − hot water − standby", "heat_energy_heating": _HEAT + " − hot water",
    "electric_energy_dhw": _INTEGRATED + " during hot water runs", "heat_energy_dhw": _HEAT + " during hot water runs",
    "electric_energy_standby": _INTEGRATED + " while the compressor is off",
    "cop_today": _RATIO, "cop_total": _RATIO, "cop_heating_total": _RATIO, "cop_dhw_total": _RATIO,
    "energy_cost": "electric_energy × price", "energy_cost_today": "electric_energy × price",
    "defrosts": _DEFROST, "defrosts_today": _DEFROST, "defrost_time_today": _DEFROST,
    "compressor_starts": _CYCLES, "compressor_starts_today": _CYCLES, "compressor_runtime": _CYCLES,
    "mean_cycle_today": _CYCLES, "short_cycles_today": _CYCLES, "shortest_pause_today": _CYCLES,
    "starts_last_hour": _CYCLES,
    "dhw_runs": _DHW_RUN, "dhw_runs_today": _DHW_RUN,
}
ESTIMATED = {
    "electric_energy_dhw", "heat_energy_dhw", "electric_energy_heating", "heat_energy_heating", "cop_heating_total",
    "cop_dhw_total", "defrosts", "defrosts_today", "defrost_time_today", "dhw_runs", "dhw_runs_today",
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        HeatPumpSensor(coordinator, description)
        for description in SENSORS
        if not description.needs_price or coordinator.has_price
    )


class HeatPumpSensor(HeatPumpEntity, SensorEntity):
    entity_description: HeatPumpSensorDescription

    def __init__(self, coordinator: HeatPumpCoordinator, description: HeatPumpSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_unit_of_measurement(self) -> str | None:
        if self.entity_description.device_class == SensorDeviceClass.MONETARY:
            return self.coordinator.hass.config.currency
        return super().native_unit_of_measurement

    @property
    def native_value(self) -> StateType:
        if self.entity_description.value_fn is not None:
            return self.entity_description.value_fn(self.coordinator)
        return self.coordinator.values.get(self.entity_description.key)

    @property
    def available(self) -> bool:
        if self.entity_description.always_available:
            return True
        if self.entity_description.unknown_when_none:
            return super().available
        return super().available and self.native_value is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        key = self.entity_description.key
        attrs: dict[str, Any] = {}
        if key in DERIVED_FROM:
            attrs["derived_from"] = DERIVED_FROM[key]
        if key in ESTIMATED:
            attrs["estimated"] = True
        if self.entity_description.attrs_fn is not None:
            attrs.update(self.entity_description.attrs_fn(self.coordinator))
        return attrs or None
