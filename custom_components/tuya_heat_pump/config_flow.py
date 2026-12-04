"""Setup in the UI.

Two ways:
- **Tuya cloud project:** access ID + secret are used once to list the devices
  of the linked Smart Life account and to fetch the local key. They are not
  stored.
- **Manual:** device ID and local key.

In both cases the IP address is found by the device's UDP broadcast (or
entered), and the connection is tested before the entry is created.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .cloud import REGIONS, CloudAuthError, CloudError, TuyaCloud
from .const import (
    CONF_ACCESS_ID,
    CONF_ACCESS_SECRET,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_PRICE,
    CONF_PROTOCOL,
    CONF_REGION,
    DOMAIN,
    PROTOCOL_VERSION,
)
from .discovery import discover
from .protocol import TuyaAuthError, TuyaError, probe

_LOGGER = logging.getLogger(__name__)

CONF_DEVICE = "device"
PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


async def _find_host(device_id: str) -> tuple[str | None, str | None]:
    """IP and protocol version from the device's broadcast (None, None if not heard)."""
    info = (await discover(device_id, timeout=12)).get(device_id)
    if not info:
        return None, None
    return info.get("ip"), str(info.get("version", ""))


async def _check(host: str, local_key: str) -> str | None:
    """Error key for the form, or None if the heat pump answered."""
    try:
        await probe(host, local_key, timeout=10)
    except TuyaAuthError:
        return "invalid_local_key"
    except (OSError, TimeoutError, TuyaError) as err:
        _LOGGER.debug("Heat pump at %s not reachable: %s", host, err)
        return "cannot_connect"
    return None


class HeatPumpConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HeatPumpOptionsFlow()

    def __init__(self) -> None:
        self._cloud: TuyaCloud | None = None
        self._devices: list[dict[str, Any]] = []
        self._device_id: str | None = None
        self._local_key: str | None = None

    def _title(self) -> str:
        return "Wärmepumpe" if self.hass.config.language.startswith("de") else "Heat pump"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=["cloud", "manual"])

    # -- via cloud project

    async def async_step_cloud(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._cloud = TuyaCloud(
                async_get_clientsession(self.hass),
                user_input[CONF_ACCESS_ID],
                user_input[CONF_ACCESS_SECRET],
                user_input[CONF_REGION],
            )
            try:
                self._devices = await self._cloud.devices()
            except CloudAuthError:
                errors["base"] = "invalid_auth"
            except CloudError as err:
                _LOGGER.debug("Tuya cloud request failed: %s", err)
                errors["base"] = "cloud_error"
            else:
                if self._devices:
                    return await self.async_step_pick()
                errors["base"] = "no_devices"
        schema = vol.Schema(
            {
                vol.Required(CONF_ACCESS_ID): str,
                vol.Required(CONF_ACCESS_SECRET): PASSWORD,
                vol.Required(CONF_REGION, default="eu"): SelectSelector(
                    SelectSelectorConfig(
                        options=list(REGIONS),
                        translation_key=CONF_REGION,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="cloud", data_schema=schema, errors=errors)

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None and self._cloud is not None:
            device_id = user_input[CONF_DEVICE]
            try:
                self._local_key = await self._cloud.local_key(device_id)
            except CloudError as err:
                _LOGGER.debug("Fetching the local key failed: %s", err)
                errors["base"] = "cloud_error"
            else:
                self._device_id = device_id
                return await self._locate_and_create()
        options = [
            SelectOptionDict(
                value=str(d["id"]),
                label=f"{d.get('name') or d['id']} ({d.get('product_name') or d.get('category') or '?'})",
            )
            for d in self._devices
        ]
        schema = vol.Schema({vol.Required(CONF_DEVICE): SelectSelector(SelectSelectorConfig(options=options))})
        return self.async_show_form(step_id="pick", data_schema=schema, errors=errors)

    # -- manual

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_LOCAL_KEY].strip()
            if len(key) != 16:
                errors[CONF_LOCAL_KEY] = "invalid_local_key"
            else:
                self._device_id = user_input[CONF_DEVICE_ID].strip()
                self._local_key = key
                host = (user_input.get(CONF_HOST) or "").strip()
                if host:
                    return await self._create(host, errors, step_id="manual")
                return await self._locate_and_create()
        schema = vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): str,
                vol.Required(CONF_LOCAL_KEY): PASSWORD,
                vol.Optional(CONF_HOST): str,
            }
        )
        return self.async_show_form(step_id="manual", data_schema=schema, errors=errors)

    # -- shared

    async def _locate_and_create(self) -> ConfigFlowResult:
        assert self._device_id is not None
        host, version = await _find_host(self._device_id)
        if host is None:
            return await self.async_step_host()
        if version and version != PROTOCOL_VERSION:
            return self.async_abort(reason="unsupported_protocol", description_placeholders={"version": version})
        return await self._create(host, {}, step_id="host")

    async def async_step_host(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Asked only when the heat pump was not found on the network."""
        errors: dict[str, str] = {}
        if user_input is not None:
            return await self._create(user_input[CONF_HOST].strip(), errors, step_id="host")
        return self.async_show_form(
            step_id="host", data_schema=vol.Schema({vol.Required(CONF_HOST): str}), errors=errors
        )

    async def _create(self, host: str, errors: dict[str, str], step_id: str) -> ConfigFlowResult:
        assert self._device_id is not None and self._local_key is not None
        await self.async_set_unique_id(self._device_id)
        self._abort_if_unique_id_configured(updates={CONF_HOST: host, CONF_LOCAL_KEY: self._local_key})
        error = await _check(host, self._local_key)
        if error is None:
            return self.async_create_entry(
                title=self._title(),
                data={
                    CONF_HOST: host,
                    CONF_DEVICE_ID: self._device_id,
                    CONF_LOCAL_KEY: self._local_key,
                    CONF_PROTOCOL: PROTOCOL_VERSION,
                },
            )
        errors["base"] = error
        if step_id == "manual":
            schema = vol.Schema(
                {
                    vol.Required(CONF_DEVICE_ID, default=self._device_id): str,
                    vol.Required(CONF_LOCAL_KEY): PASSWORD,
                    vol.Optional(CONF_HOST, default=host): str,
                }
            )
        else:
            schema = vol.Schema({vol.Required(CONF_HOST, default=host): str})
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)

    # -- reconfigure (new IP address or new local key after re-pairing)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST].strip()
            key = (user_input.get(CONF_LOCAL_KEY) or "").strip() or entry.data[CONF_LOCAL_KEY]
            error = "invalid_local_key" if len(key) != 16 else await _check(host, key)
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_HOST: host, CONF_LOCAL_KEY: key}
                )
            errors["base"] = error
        schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=entry.data[CONF_HOST]): str,
                vol.Optional(CONF_LOCAL_KEY): PASSWORD,
            }
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)


class HeatPumpOptionsFlow(OptionsFlow):
    """Electricity price for the cost sensors (empty = no costs)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            options = dict(self.config_entry.options)
            price = user_input.get(CONF_PRICE)
            if price is None:
                options.pop(CONF_PRICE, None)
            else:
                options[CONF_PRICE] = float(price)
            return self.async_create_entry(data=options)
        current = self.config_entry.options.get(CONF_PRICE)
        currency = self.hass.config.currency
        schema = vol.Schema(
            {
                vol.Optional(CONF_PRICE, description={"suggested_value": current}): NumberSelector(
                    NumberSelectorConfig(
                        min=0, max=5, step=0.0001, mode=NumberSelectorMode.BOX,
                        unit_of_measurement=f"{currency}/kWh",
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
