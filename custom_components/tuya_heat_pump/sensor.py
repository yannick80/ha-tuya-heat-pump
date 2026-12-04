"""Sensors: measured values from the raw packets and the integrated energy."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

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


def _value(key: str, **kwargs) -> HeatPumpSensorDescription:
    kwargs.setdefault("state_class", MEASUREMENT)
    return HeatPumpSensorDescription(key=key, **kwargs)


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
    _value("cop", suggested_display_precision=1, icon="mdi:gauge"),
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
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        HeatPumpSensor(coordinator, description)
        for description in SENSORS
        if not description.needs_price or coordinator.price is not None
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
        return super().available and self.native_value is not None
