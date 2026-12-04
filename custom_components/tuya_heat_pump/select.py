"""Operating mode and performance mode."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import HeatPumpConfigEntry
from .coordinator import HeatPumpCoordinator
from .decode import DP_MODE, DP_WORK_MODE, MODES, WORK_MODES
from .entity import HeatPumpEntity


@dataclass(frozen=True, kw_only=True)
class HeatPumpSelectDescription(SelectEntityDescription):
    dp: int


SELECTS = (
    HeatPumpSelectDescription(key="work_mode", dp=DP_WORK_MODE, options=list(WORK_MODES), icon="mdi:thermostat"),
    HeatPumpSelectDescription(key="performance_mode", dp=DP_MODE, options=list(MODES), icon="mdi:speedometer"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HeatPumpConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities(HeatPumpSelect(entry.runtime_data, d) for d in SELECTS)


class HeatPumpSelect(HeatPumpEntity, SelectEntity):
    entity_description: HeatPumpSelectDescription

    def __init__(self, coordinator: HeatPumpCoordinator, description: HeatPumpSelectDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def current_option(self) -> str | None:
        value = self.coordinator.dps.get(str(self.entity_description.dp))
        return value if value in self.options else None

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_dp(self.entity_description.dp, option)
