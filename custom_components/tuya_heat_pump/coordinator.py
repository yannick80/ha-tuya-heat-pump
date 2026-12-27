"""Connection to the heat pump, decoded values, energy, cycle and defrost counters, events, repairs."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    COP_MAX,
    COP_MIN_HEAT_KW,
    COP_WARMUP_SECONDS,
    CONF_DEVICE_ID,
    CONF_LIMITS,
    CONF_LOCAL_KEY,
    CONF_PRICE,
    CONF_PRICE_ENTITY,
    CONF_SHORT_RUN,
    CONF_STARTS_PER_HOUR,
    DEFAULT_SHORT_RUN,
    DEFAULT_STARTS_PER_HOUR,
    DOMAIN,
    EVENT_DEFROST,
    EVENT_DHW_CHARGE,
    MIN_DHW_RUN_SECONDS,
    OFFLINE_REPAIR_MINUTES,
    PLAUSIBLE_TEMPERATURE,
    SETUP_TIMEOUT,
    STORAGE_VERSION,
)
from .cycles import CycleCounter
from .decode import (
    DP_SETTINGS_1,
    DP_STATUS_1,
    DP_STATUS_23,
    DP_WORK_MODE,
    PUSH_ONLY_DPS,
    CorruptFilter,
    FlowReference,
    decode_fields,
    decode_settings,
    effective_heat_kw,
    is_dhw_run,
)
from .defrost import DefrostDetector
from .energy import EnergyAccumulator, price_per_kwh
from .protocol import TuyaError, TuyaHeatPumpClient

_LOGGER = logging.getLogger(__name__)
SAVE_DELAY = 60

TEMPERATURE_KEYS = (
    "flow_temperature", "return_temperature", "outdoor_temperature", "dhw_temperature",
    "evaporator_temperature", "heatsink_temperature",
)

EventListener = Callable[[str, dict[str, Any]], None]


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
        self.flow_ref = FlowReference()  # usual water flow in heating position
        self.corrupt = CorruptFilter()
        #: last DP 118 packet (settings); kept over restarts, the device sends it only now and then
        self.settings_raw: str | None = None
        self.settings: dict[str, int] = {}
        self.dhw_active = False
        self.compressor_on = False
        self.compressor_on_since: datetime | None = None
        options = entry.options
        price = options.get(CONF_PRICE)
        self._fixed_price: float | None = float(price) if isinstance(price, (int, float)) else None
        self.price_entity: str | None = options.get(CONF_PRICE_ENTITY) or None
        self.short_run_minutes = float(options.get(CONF_SHORT_RUN, DEFAULT_SHORT_RUN))
        self.starts_per_hour = float(options.get(CONF_STARTS_PER_HOUR, DEFAULT_STARTS_PER_HOUR))
        self.limits = {
            key: (float(options.get(lo, dlo)), float(options.get(hi, dhi)))
            for key, (lo, hi, dlo, dhi) in CONF_LIMITS.items()
        }
        self._listeners_events: list[EventListener] = []
        self._dhw_run: dict[str, Any] | None = None
        self._defrost_run: dict[str, Any] | None = None
        self._unsubs: list[Callable[[], None]] = []
        self._offline_timer: Callable[[], None] | None = None
        self._stopping = False
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self.client = TuyaHeatPumpClient(
            entry.data[CONF_HOST],
            entry.data[CONF_LOCAL_KEY],
            self._on_dps,
            self._on_connection,
            push_dps=PUSH_ONLY_DPS,
            on_auth_error=self._on_auth_error,
        )

    # ------------------------------------------------------------------ lifecycle

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        if "energy" not in stored and "electric_total" in stored:
            stored = {"energy": stored}  # store of 0.1.x: energy only
        self.energy = EnergyAccumulator.from_dict(stored.get("energy"))
        self.cycles = CycleCounter.from_dict(stored.get("cycles"))
        self.cycles.short_run_seconds = self.short_run_minutes * 60
        self.defrost = DefrostDetector.from_dict(stored.get("defrost"))
        self.flow_ref = FlowReference.from_dict(stored.get("flow_ref"))
        self._set_settings(stored.get("settings"))
        now = dt_util.now()
        self.energy.roll_day(now)
        self.cycles.roll_day(now)
        self.defrost.roll_day(now)
        await self.client.start()
        if not await self.client.wait_connected(SETUP_TIMEOUT):
            error = self.client.last_error or "timeout"
            auth = self.client.auth_failed
            await self.client.stop()
            if auth:
                raise ConfigEntryAuthFailed(f"The heat pump rejected the local key: {error}")
            raise ConfigEntryNotReady(f"Heat pump at {self.client.host} not reachable: {error}")
        self._unsubs.append(async_track_time_change(self.hass, self._midnight, hour=0, minute=0, second=0))
        if self.price_entity:
            self._unsubs.append(async_track_state_change_event(self.hass, [self.price_entity], self._price_changed))

    async def async_stop(self) -> None:
        # Stopping closes the connection on purpose: that must not start the offline
        # timer (it outlived the entry and raised a stale "not reachable" repair).
        self._stopping = True
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self.client.stop()
        self._cancel_offline_timer()
        await self._store.async_save(self._stored())

    def _stored(self) -> dict[str, Any]:
        return {"energy": self.energy.to_dict(), "cycles": self.cycles.to_dict(), "defrost": self.defrost.to_dict(),
                "flow_ref": self.flow_ref.to_dict(), "settings": self.settings_raw}

    def _set_settings(self, raw: Any) -> bool:
        """Take a DP 118 packet if it is one and differs from the last."""
        settings = decode_settings(raw)
        if not settings or raw == self.settings_raw:
            return False
        self.settings_raw, self.settings = raw, settings
        return True

    async def _async_update_data(self) -> dict[str, Any]:
        # Only reached via homeassistant.update_entity; data arrives by push.
        return self.values

    # ------------------------------------------------------------------ commands

    async def async_set_dp(self, dp: int, value: Any) -> None:
        try:
            await self.client.set_dps({dp: value})
        except TuyaError as err:
            raise HomeAssistantError(f"Heat pump did not accept the command: {err}") from err

    async def async_reconnect(self) -> None:
        await self.client.reconnect()

    # ------------------------------------------------------------------ derived values

    @property
    def price(self) -> float | None:
        """Current price per kWh: from the price sensor if set, else the fixed price."""
        if self.price_entity:
            state = self.hass.states.get(self.price_entity)
            if state is None:
                return None
            return price_per_kwh(state.state, state.attributes.get("unit_of_measurement"))
        return self._fixed_price

    @property
    def has_price(self) -> bool:
        return self.price_entity is not None or self._fixed_price is not None

    def _heat_kw(self) -> float | None:
        return effective_heat_kw(self.values, self.dps.get(str(DP_WORK_MODE)))

    def cop_state(self) -> tuple[float | None, str]:
        """Instantaneous COP only while the compressor runs steadily, with the reason otherwise."""
        cop = self.values.get("cop")
        if not self.compressor_on:
            return None, "compressor_off"
        if self.defrost.active:
            return None, "defrosting"
        if self.compressor_on_since and (dt_util.now() - self.compressor_on_since).total_seconds() < COP_WARMUP_SECONDS:
            return None, "starting"
        heat = self._heat_kw()  # negative while the flow is colder than the return
        if heat is None or heat < COP_MIN_HEAT_KW or cop is None or cop <= 0:
            return None, "low_output"
        if cop > COP_MAX:
            return None, "implausible"
        return cop, "ok"

    @property
    def cycling(self) -> bool:
        return self.cycles.suspicious(dt_util.now(), self.starts_per_hour)

    # ------------------------------------------------------------------ events

    @callback
    def async_add_event_listener(self, listener: EventListener) -> Callable[[], None]:
        self._listeners_events.append(listener)
        return lambda: self._listeners_events.remove(listener)

    def _fire(self, event_type: str, data: dict[str, Any]) -> None:
        for listener in list(self._listeners_events):
            listener(event_type, data)

    def _count_dhw_run(self, now: datetime) -> None:
        run = self._dhw_run
        if not run:
            return
        if run["counted"]:
            self.cycles.dhw_seen(now)
        elif (now - run["start"]).total_seconds() >= MIN_DHW_RUN_SECONDS:
            run["counted"] = True
            self.cycles.count_dhw_run(now, run["start"])

    def _track_runs(self, now: datetime) -> None:
        # hot water charge
        if self.dhw_active and self._dhw_run is None:
            self._dhw_run = {"start": now, "electric": self.energy.electric_dhw_total,
                             "heat": self.energy.heat_dhw_total, "tank": self.values.get("dhw_temperature"),
                             "counted": False}
        elif self.dhw_active:
            # counted once it lasted MIN_DHW_RUN_SECONDS, so the number shows during the run
            self._count_dhw_run(now)
        elif self._dhw_run is not None:
            self._count_dhw_run(now)
            run, self._dhw_run = self._dhw_run, None
            seconds = (now - run["start"]).total_seconds()
            if seconds >= MIN_DHW_RUN_SECONDS:
                electric = self.energy.electric_dhw_total - run["electric"]
                heat = self.energy.heat_dhw_total - run["heat"]
                self._fire(EVENT_DHW_CHARGE, {
                    "duration_min": round(seconds / 60, 1),
                    "electric_kwh": round(electric, 3),
                    "heat_kwh": round(heat, 3),
                    "cop": round(heat / electric, 2) if electric > 0.01 else None,
                    "tank_start": run["tank"],
                    "tank_end": self.values.get("dhw_temperature"),
                })
        # defrost
        if self.defrost.active and self._defrost_run is None:
            self._defrost_run = {"start": now, "electric": self.energy.electric_total,
                                 "outdoor": self.values.get("outdoor_temperature")}
        elif not self.defrost.active and self._defrost_run is not None:
            run, self._defrost_run = self._defrost_run, None
            self._fire(EVENT_DEFROST, {
                "duration_min": round((now - run["start"]).total_seconds() / 60, 1),
                "electric_kwh": round(self.energy.electric_total - run["electric"], 3),
                "outdoor_temperature": run["outdoor"],
            })

    # ------------------------------------------------------------------ callbacks

    @callback
    def _on_dps(self, dps: dict[str, Any]) -> None:
        now = dt_util.now()
        dropped = self.corrupt.dropped
        dps = self.corrupt.clean(dps)
        if self.corrupt.dropped > dropped:
            _LOGGER.debug("Dropped a corrupt packet from the heat pump (%s so far)", self.corrupt.dropped)
        self.dps.update(dps)
        self.values = decode_fields(self.dps)
        if self._set_settings(dps.get(str(DP_SETTINGS_1))):
            self._store.async_delay_save(self._stored, SAVE_DELAY)
        self.flow_ref.update(now, self.values.get("water_flow"))
        # on every push, not only with DP 140
        self.dhw_active = is_dhw_run(self.dps, self.values, heating_flow=self.flow_ref.value)
        freq = self.values.get("compressor_frequency")
        if freq is not None:
            on = freq > 0
            if on and not self.compressor_on:
                self.compressor_on_since = now
            self.compressor_on = on
        if str(DP_STATUS_23) in dps:
            power = self.values.get("power_consumption")
            heat = self._heat_kw()  # negative while defrosting
            if power is not None and heat is not None:
                self.energy.update(now, float(power), float(heat), self.dhw_active, self.price, self.compressor_on)
                self._store.async_delay_save(self._stored, SAVE_DELAY)
        if str(DP_STATUS_1) in dps and freq is not None:
            self.cycles.update(now, float(freq))
            self.defrost.update(now, self.values)
            self._store.async_delay_save(self._stored, SAVE_DELAY)
            self._check_plausible()
        self._track_runs(now)
        self.async_set_updated_data(self.values)

    @callback
    def _on_connection(self, connected: bool) -> None:
        self.connected = connected
        if self._stopping:
            return
        if connected:
            self._cancel_offline_timer()
            ir.async_delete_issue(self.hass, DOMAIN, self._issue("offline"))
        else:
            self.energy.mark_gap()
            self.cycles.mark_gap()
            self.defrost.mark_gap()
            self.compressor_on = False
            self._dhw_run = self._defrost_run = None
            _LOGGER.debug("Heat pump disconnected: %s", self.client.last_error)
            if self._offline_timer is None:
                self._offline_timer = async_call_later(
                    self.hass, timedelta(minutes=OFFLINE_REPAIR_MINUTES), self._offline_too_long
                )
        self.async_update_listeners()

    @callback
    def _on_auth_error(self) -> None:
        if self.config_entry.state.recoverable:
            self.config_entry.async_start_reauth(self.hass)

    @callback
    def _offline_too_long(self, _now: datetime) -> None:
        self._offline_timer = None
        if self.connected or self._stopping:
            return
        ir.async_create_issue(
            self.hass, DOMAIN, self._issue("offline"),
            is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key="offline",
            translation_placeholders={"host": self.client.host, "minutes": str(OFFLINE_REPAIR_MINUTES),
                                      "error": self.client.last_error or "–"},
        )

    def _cancel_offline_timer(self) -> None:
        if self._offline_timer is not None:
            self._offline_timer()
            self._offline_timer = None

    def _check_plausible(self) -> None:
        lo, hi = PLAUSIBLE_TEMPERATURE
        odd = [k for k in TEMPERATURE_KEYS if k in self.values and not lo <= self.values[k] <= hi]
        if odd:
            ir.async_create_issue(
                self.hass, DOMAIN, self._issue("implausible"),
                is_fixable=False, severity=ir.IssueSeverity.WARNING, translation_key="implausible",
                translation_placeholders={"values": ", ".join(f"{k} = {self.values[k]}" for k in odd)},
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, self._issue("implausible"))

    def _issue(self, kind: str) -> str:
        return f"{kind}_{self.config_entry.entry_id}"

    @callback
    def _price_changed(self, _event: Event) -> None:
        self.async_update_listeners()

    @callback
    def _midnight(self, now: datetime) -> None:
        rolled = self.energy.roll_day(now)
        rolled = self.cycles.roll_day(now) or rolled
        rolled = self.defrost.roll_day(now) or rolled
        if rolled:
            self._store.async_delay_save(self._stored, SAVE_DELAY)
            self.async_update_listeners()
