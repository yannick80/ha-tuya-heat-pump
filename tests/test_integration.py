"""Home Assistant tests: config flow, entities, control, energy.

Needs pytest-homeassistant-custom-component (Python 3.13, runs in CI).
"""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

try:
    import pytest
    from pytest_homeassistant_custom_component.common import MockConfigEntry
except ImportError as err:  # local run with `python3 -m unittest`: no Home Assistant here
    raise unittest.SkipTest("needs pytest-homeassistant-custom-component") from err

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from pathlib import Path
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.tuya_heat_pump.cloud import CloudAuthError
from custom_components.tuya_heat_pump.const import (
    CONF_ACCESS_ID,
    CONF_ACCESS_SECRET,
    CONF_DEVICE_ID,
    CONF_LOCAL_KEY,
    CONF_PRICE,
    CONF_PROTOCOL,
    CONF_REGION,
    DOMAIN,
)
from custom_components.tuya_heat_pump.protocol import TuyaAuthError

from .packets import DP101, DP101_WORDS, DP140, QUERY_DPS, pack

DEVICE_ID = "bf0000000000000000test"
KEY = "0123456789abcdef"
ENTRY_DATA = {CONF_HOST: "192.0.2.10", CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: KEY, CONF_PROTOCOL: "3.4"}
FLOW = "custom_components.tuya_heat_pump.config_flow"


class FakeClient:
    """Stands in for TuyaHeatPumpClient; tests push DPs with ``push``."""

    instances: list[FakeClient] = []
    reachable = True

    def __init__(self, host, local_key, on_dps, on_connection=None, *, port=6668, push_dps=()):
        self.host = host
        self._on_dps = on_dps
        self._on_connection = on_connection
        self.connected = False
        self.sent: list[dict] = []
        self.last_error = None
        FakeClient.instances.append(self)

    async def start(self):
        if FakeClient.reachable:
            self.connected = True
            self._on_connection(True)

    async def wait_connected(self, timeout):
        return self.connected

    async def stop(self):
        if self.connected:
            self.connected = False
            self._on_connection(False)

    async def set_dps(self, dps):
        self.sent.append(dps)
        self._on_dps({str(k): v for k, v in dps.items()})

    def push(self, dps):
        self._on_dps(dps)


@pytest.fixture
def client_class():
    FakeClient.instances.clear()
    FakeClient.reachable = True
    with patch("custom_components.tuya_heat_pump.coordinator.TuyaHeatPumpClient", FakeClient):
        yield FakeClient


async def setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID, title="Heat pump")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


# --------------------------------------------------------------------------- entities


async def test_entities_from_pushes(hass: HomeAssistant, client_class) -> None:
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))
    client.push({"101": DP101})
    client.push({"140": DP140})
    await hass.async_block_till_done()

    assert hass.states.get("sensor.heat_pump_flow_temperature").state == "38"
    assert hass.states.get("sensor.heat_pump_outdoor_temperature").state == "6"
    assert float(hass.states.get("sensor.heat_pump_heating_power").state) == 4.3
    assert hass.states.get("sensor.heat_pump_power_consumption").state == "1296"
    assert float(hass.states.get("sensor.heat_pump_cop").state) == 3.3
    assert hass.states.get("sensor.heat_pump_temperature_spread").state == "2"
    assert hass.states.get("switch.heat_pump").state == "on"
    assert hass.states.get("select.heat_pump_operating_mode").state == "wth_heat"
    assert float(hass.states.get("number.heat_pump_heating_setpoint").state) == 36
    fault = hass.states.get("binary_sensor.heat_pump_fault")
    assert fault.state == "off"
    assert fault.attributes["error_codes"] == []


async def test_control(hass: HomeAssistant, client_class) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))
    await hass.async_block_till_done()

    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.heat_pump"}, blocking=True)
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.heat_pump_operating_mode", "option": "heat"}, blocking=True
    )
    await hass.services.async_call(
        "number", "set_value", {"entity_id": "number.heat_pump_hot_water_setpoint", "value": 48}, blocking=True
    )
    assert client.sent == [{1: False}, {5: "heat"}, {110: 48}]
    assert hass.states.get("switch.heat_pump").state == "off"
    assert hass.states.get("number.heat_pump_hot_water_setpoint").state in ("48", "48.0")


async def test_energy_is_integrated(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push({"140": DP140})  # 1296 W, 4.3 kW
    freezer.tick(36)
    client.push({"140": DP140})
    await hass.async_block_till_done()
    # 1296 W × 36 s = 12.96 Wh, 4.3 kW × 36 s = 43 Wh
    assert float(hass.states.get("sensor.heat_pump_electric_energy").state) == 0.013
    assert float(hass.states.get("sensor.heat_pump_heat_energy").state) == 0.043
    assert float(hass.states.get("sensor.heat_pump_electric_energy_today").state) == 0.013


def status_with_frequency(freq: int) -> str:
    words = list(DP101_WORDS)
    words[13] = freq
    return pack(words)


async def test_compressor_cycles(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    # off 1 min, on 10 min, off 2 min, on 5 min, off 2 min – a push every 10 s
    for freq, seconds in ((0, 60), (30, 600), (0, 120), (45, 300), (0, 120)):
        for _ in range(0, seconds, 10):
            client.push({"101": status_with_frequency(freq)})
            freezer.tick(10)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.heat_pump_compressor_starts").state == "2"
    assert hass.states.get("sensor.heat_pump_compressor_starts_today").state == "2"
    assert float(hass.states.get("sensor.heat_pump_compressor_runtime").state) == 0.25
    assert float(hass.states.get("sensor.heat_pump_average_cycle_length_today").state) == 7.5


async def test_counters_of_version_0_1_are_kept(hass: HomeAssistant, client_class, hass_storage) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID, title="Heat pump")
    entry.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1, "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"electric_total": 12.5, "heat_total": 40.0, "electric_today": 0, "heat_today": 0, "day": None},
    }
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.heat_pump_electric_energy").state) == 12.5
    assert hass.states.get("sensor.heat_pump_compressor_starts").state == "0"


async def test_offline_and_unload(hass: HomeAssistant, client_class) -> None:
    entry = await setup_entry(hass)
    client = client_class.instances[0]
    client.push({"101": DP101})
    await hass.async_block_till_done()
    await client.stop()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.heat_pump_flow_temperature").state == "unavailable"
    assert hass.states.get("sensor.heat_pump_electric_energy").state != "unavailable"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_not_reachable_retries(hass: HomeAssistant, client_class) -> None:
    client_class.reachable = False
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_RETRY


# --------------------------------------------------------------------------- config flow


@pytest.fixture
def no_setup():
    with patch("custom_components.tuya_heat_pump.async_setup_entry", return_value=True) as mock:
        yield mock


def discovered(ip="192.0.2.10", version="3.4"):
    return AsyncMock(return_value={DEVICE_ID: {"ip": ip, "version": version, "gwId": DEVICE_ID}})


async def start_flow(hass: HomeAssistant, step: str):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": step})


async def test_manual_flow_finds_the_ip(hass: HomeAssistant, no_setup) -> None:
    with patch(f"{FLOW}.discover", discovered()), patch(f"{FLOW}.probe", AsyncMock(return_value=QUERY_DPS)):
        result = await start_flow(hass, "manual")
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: KEY}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == DEVICE_ID


async def test_manual_flow_asks_for_ip_and_reports_wrong_key(hass: HomeAssistant, no_setup) -> None:
    probe = AsyncMock(side_effect=[TuyaAuthError("reset"), QUERY_DPS])
    with patch(f"{FLOW}.discover", AsyncMock(return_value={})), patch(f"{FLOW}.probe", probe):
        result = await start_flow(hass, "manual")
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: KEY}
        )
        assert result["step_id"] == "host"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "10.0.0.9"})
        assert result["errors"] == {"base": "invalid_local_key"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "10.0.0.9"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == "10.0.0.9"


async def test_manual_flow_rejects_short_key(hass: HomeAssistant, no_setup) -> None:
    result = await start_flow(hass, "manual")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: "short"}
    )
    assert result["errors"] == {CONF_LOCAL_KEY: "invalid_local_key"}


async def test_unsupported_protocol(hass: HomeAssistant, no_setup) -> None:
    with patch(f"{FLOW}.discover", discovered(version="3.3")):
        result = await start_flow(hass, "manual")
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: KEY}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unsupported_protocol"


class FakeCloud:
    fail = False

    def __init__(self, session, access_id, secret, region):
        assert (access_id, secret, region) == ("id", "secret", "eu")

    async def devices(self):
        if FakeCloud.fail:
            raise CloudAuthError("1004")
        return [{"id": DEVICE_ID, "name": "WP", "category": "znrb", "product_name": "My house heat pump"}]

    async def local_key(self, device_id):
        return KEY


async def test_cloud_flow(hass: HomeAssistant, no_setup) -> None:
    FakeCloud.fail = True
    cloud_input = {CONF_ACCESS_ID: "id", CONF_ACCESS_SECRET: "secret", CONF_REGION: "eu"}
    with (
        patch(f"{FLOW}.TuyaCloud", FakeCloud),
        patch(f"{FLOW}.discover", discovered()),
        patch(f"{FLOW}.probe", AsyncMock(return_value=QUERY_DPS)),
    ):
        result = await start_flow(hass, "cloud")
        result = await hass.config_entries.flow.async_configure(result["flow_id"], cloud_input)
        assert result["errors"] == {"base": "invalid_auth"}
        FakeCloud.fail = False
        result = await hass.config_entries.flow.async_configure(result["flow_id"], cloud_input)
        assert result["step_id"] == "pick"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"device": DEVICE_ID})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == ENTRY_DATA


async def test_already_configured_updates_address(hass: HomeAssistant, no_setup) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    with patch(f"{FLOW}.discover", discovered(ip="192.0.2.20")):
        result = await start_flow(hass, "manual")
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: KEY}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.0.2.20"


async def test_reconfigure(hass: HomeAssistant, no_setup) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    with patch(f"{FLOW}.probe", AsyncMock(return_value=QUERY_DPS)):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
        )
        assert result["step_id"] == "reconfigure"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_HOST: "192.0.2.50"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_HOST] == "192.0.2.50"
    assert entry.data[CONF_LOCAL_KEY] == KEY



# --------------------------------------------------------------------------- hot water split, costs, defrost


def status(**changes: int) -> str:
    words = list(DP101_WORDS)
    index = {"flow": 1, "return": 0, "tank": 7, "freq": 13, "fan": 14}
    for key, value in changes.items():
        words[index[key]] = value
    return pack(words)


async def test_hot_water_share_and_costs(hass: HomeAssistant, client_class, freezer) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID, title="Heat pump",
                            options={CONF_PRICE: 0.30})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))  # wth_heat, heating setpoint 36
    client.push({"101": status(flow=52, tank=47)})  # hot water run
    for _ in range(10):
        client.push({"140": DP140})  # 1296 W, 4.3 kW
        freezer.tick(36)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.heat_pump_hot_water_run").state == "on"
    dhw = float(hass.states.get("sensor.heat_pump_electric_energy_hot_water").state)
    assert dhw == float(hass.states.get("sensor.heat_pump_electric_energy").state) > 0.1
    assert float(hass.states.get("sensor.heat_pump_electric_energy_heating").state) == 0
    cost = hass.states.get("sensor.heat_pump_electricity_cost")
    assert abs(float(cost.state) - dhw * 0.30) < 0.001
    assert cost.attributes["unit_of_measurement"] == hass.config.currency

    client.push({"101": status(flow=38, tank=47)})  # back to heating
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.heat_pump_hot_water_run").state == "off"


async def test_no_cost_sensors_without_price(hass: HomeAssistant, client_class) -> None:
    await setup_entry(hass)
    assert hass.states.get("sensor.heat_pump_electricity_cost") is None
    assert hass.states.get("sensor.heat_pump_electric_energy_hot_water") is not None


async def test_defrost_detection(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    for changes, seconds in (({}, 60), ({"fan": 0, "flow": 33, "return": 36}, 120), ({}, 120)):
        for _ in range(0, seconds, 10):
            client.push({"101": status(**changes)})
            freezer.tick(10)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.heat_pump_defrosts_today").state == "1"
    assert hass.states.get("binary_sensor.heat_pump_defrosting").state == "off"


async def test_options_flow_sets_and_clears_the_price(hass: HomeAssistant, client_class) -> None:
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_PRICE: 0.28})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == {CONF_PRICE: 0.28}
    assert hass.states.get("sensor.heat_pump_electricity_cost") is not None
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert entry.options == {}


# --------------------------------------------------------------------------- blueprints

BLUEPRINTS = sorted((Path(__file__).resolve().parent.parent / "blueprints" / "automation" / "tuya_heat_pump").glob("*.yaml"))


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda p: p.name)
def test_blueprint_is_valid(path: Path) -> None:
    from homeassistant.components.blueprint import models, schemas
    from homeassistant.util.yaml import Input, load_yaml

    data = load_yaml(str(path))
    try:
        blueprint = models.Blueprint(data, expected_domain="automation", schema=schemas.BLUEPRINT_SCHEMA)
    except TypeError:  # older signature without schema
        blueprint = models.Blueprint(data, expected_domain="automation")
    declared = set(blueprint.inputs)

    def used(node):
        if isinstance(node, Input):
            yield node.name
        elif isinstance(node, dict):
            for v in node.values():
                yield from used(v)
        elif isinstance(node, list):
            for v in node:
                yield from used(v)

    body = {k: v for k, v in data.items() if k != "blueprint"}
    assert set(used(body)) <= declared, f"undeclared inputs in {path.name}"
    assert declared <= set(used(body)), f"unused inputs in {path.name}"
    assert data["blueprint"]["source_url"].endswith(path.name)


def test_there_are_four_blueprints() -> None:
    assert [p.name for p in BLUEPRINTS] == [
        "fault_notification.yaml", "offline_notification.yaml", "pv_hot_water_boost.yaml", "starts_notification.yaml",
    ]
