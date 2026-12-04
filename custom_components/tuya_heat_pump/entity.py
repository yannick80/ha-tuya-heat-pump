"""Base entity."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import HeatPumpCoordinator
from .decode import DP_PRODUCT_CODE


class HeatPumpEntity(CoordinatorEntity[HeatPumpCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: HeatPumpCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_translation_key = key
        self._attr_unique_id = f"{coordinator.device_id}_{key}"
        product = str(coordinator.dps.get(str(DP_PRODUCT_CODE), "")).strip(", ") or None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.device_id)},
            name=coordinator.config_entry.title,
            manufacturer="Tuya",
            model="Heat pump",
            model_id=product,
        )

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.connected
