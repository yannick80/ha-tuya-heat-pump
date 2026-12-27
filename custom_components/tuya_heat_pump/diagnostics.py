"""Diagnostics download (local key and device id redacted)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import HeatPumpConfigEntry
from .const import CONF_DEVICE_ID, CONF_LOCAL_KEY

TO_REDACT = {CONF_LOCAL_KEY, CONF_DEVICE_ID}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: HeatPumpConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "connected": coordinator.connected,
        "last_error": coordinator.client.last_error,
        "reconnects": coordinator.client.reconnects,
        "corrupt_packets": coordinator.corrupt.dropped,
        "dps": coordinator.dps,
        "values": coordinator.values,
        "settings": coordinator.settings,
        "energy": coordinator.energy.to_dict(),
        "cycles": coordinator.cycles.to_dict(),
        "defrost": coordinator.defrost.to_dict(),
        "dhw_active": coordinator.dhw_active,
        "price": coordinator.price,
    }
