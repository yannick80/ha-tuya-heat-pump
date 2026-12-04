"""Connection to the heat pump, decoded values, energy, cycle and defrost counters."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import CONF_DEVICE_ID, CONF_LOCAL_KEY, CONF_PRICE, DOMAIN, SETUP_TIMEOUT, STORAGE_VERSION
from .cycles import CycleCounter
from .decode import DP_STATUS_1, DP_STATUS_23, PUSH_ONLY_DPS, decode_fields, is_dhw_run
from .defrost import DefrostDetector
from .energy import EnergyAccumulator
from .protocol import TuyaError, TuyaHeatPumpClient

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 60


class HeatPumpCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Push-driven: the client calls back on every DP change."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN)
        self.device_id: str = entry.data[CONF_DEVICE_ID]
        self.dps: dict[str, Any] = {}
        self.values: dict[str, Any] = {}
        self.connected = False
        self.energy = EnergyAccumulator()
        self.cycles = CycleCounter()
        self.defrost = DefrostDetector()
        self.dhw_active = False
        price = entry.options.get(CONF_PRICE)
        self.price: float | None = float(price) if isinstance(price, (int, float)) else None
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._unsub_midnight = None
        self.client = TuyaHeatPumpClient(
            entry.data[CONF_HOST],
            entry.data[CONF_LOCAL_KEY],
            self._on_dps,
            self._on_connection,
            push_dps=PUSH_ONLY_DPS,
        )

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        if "energy" not in stored and "electric_total" in stored:
            stored = {"energy": stored}  # store of 0.1.x: energy only
        self.energy = EnergyAccumulator.from_dict(stored.get("energy"))
        self.cycles = CycleCounter.from_dict(stored.get("cycles"))
        self.defrost = DefrostDetector.from_dict(stored.get("defrost"))
        now = dt_util.now()
        self.energy.roll_day(now)
        self.cycles.roll_day(now)
        self.defrost.roll_day(now)
        await self.client.start()
        if not await self.client.wait_connected(SETUP_TIMEOUT):
            error = self.client.last_error or "timeout"
            await self.client.stop()
            raise ConfigEntryNotReady(f"Heat pump at {self.client.host} not reachable: {error}")
        self._unsub_midnight = async_track_time_change(
            self.hass, self._midnight, hour=0, minute=0, second=0
        )

    async def async_stop(self) -> None:
        if self._unsub_midnight:
            self._unsub_midnight()
            self._unsub_midnight = None
        await self.client.stop()
        await self._store.async_save(self._stored())

    def _stored(self) -> dict[str, Any]:
        return {"energy": self.energy.to_dict(), "cycles": self.cycles.to_dict(), "defrost": self.defrost.to_dict()}

    async def _async_update_data(self) -> dict[str, Any]:
        # Only reached via homeassistant.update_entity; data arrives by push.
        return self.values

    async def async_set_dp(self, dp: int, value: Any) -> None:
        try:
            await self.client.set_dps({dp: value})
        except TuyaError as err:
            raise HomeAssistantError(f"Heat pump did not accept the command: {err}") from err

    @callback
    def _on_dps(self, dps: dict[str, Any]) -> None:
        self.dps.update(dps)
        self.values = decode_fields(self.dps)
        self.dhw_active = is_dhw_run(self.dps, self.values)  # on every push, not only with DP 140
        if str(DP_STATUS_23) in dps:
            power = self.values.get("power_consumption")
            heat = self.values.get("heating_power")
            if power is not None and heat is not None:
                self.energy.update(dt_util.now(), float(power), float(heat), self.dhw_active, self.price)
                self._store.async_delay_save(self._stored, SAVE_DELAY)
        if str(DP_STATUS_1) in dps:
            freq = self.values.get("compressor_frequency")
            if freq is not None:
                self.cycles.update(dt_util.now(), float(freq))
                self.defrost.update(dt_util.now(), self.values)
                self._store.async_delay_save(self._stored, SAVE_DELAY)
        self.async_set_updated_data(self.values)

    @callback
    def _on_connection(self, connected: bool) -> None:
        self.connected = connected
        if not connected:
            self.energy.mark_gap()
            self.cycles.mark_gap()
            self.defrost.mark_gap()
            _LOGGER.debug("Heat pump disconnected: %s", self.client.last_error)
        self.async_update_listeners()

    @callback
    def _midnight(self, now: datetime) -> None:
        rolled = self.energy.roll_day(now)
        rolled = self.cycles.roll_day(now) or rolled
        rolled = self.defrost.roll_day(now) or rolled
        if rolled:
            self._store.async_delay_save(self._stored, SAVE_DELAY)
            self.async_update_listeners()
