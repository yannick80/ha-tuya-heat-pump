"""Home Assistant tests: config flow, entities, control, energy.

Needs pytest-homeassistant-custom-component (Python 3.13, runs in CI).
"""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

try:
    import pytest
    from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
except ImportError as err:  # local run with `python3 -m unittest`: no Home Assistant here
    raise unittest.SkipTest("needs pytest-homeassistant-custom-component") from err

from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from pathlib import Path
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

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

from .packets import DP101, DP101_WORDS, DP118, DP118_WORDS, DP140, DP140_WORDS, QUERY_DPS, pack

DEVICE_ID = "bf0000000000000000test"
KEY = "0123456789abcdef"
ENTRY_DATA = {CONF_HOST: "192.0.2.10", CONF_DEVICE_ID: DEVICE_ID, CONF_LOCAL_KEY: KEY, CONF_PROTOCOL: "3.4"}
FLOW = "custom_components.tuya_heat_pump.config_flow"


class FakeClient:
    """Stands in for TuyaHeatPumpClient; tests push DPs with ``push``."""

    instances: list[FakeClient] = []
    reachable = True
    key_rejected = False

    def __init__(self, host, local_key, on_dps, on_connection=None, *, port=6668, push_dps=(), on_auth_error=None):
        self.host = host
        self._on_dps = on_dps
        self._on_connection = on_connection
        self._on_auth_error = on_auth_error
        self.connected = False
        self.sent: list[dict] = []
        self.last_error = None
        self.auth_failed = False
        self.reconnects = 0
        self.connected_since = None
        self.reconnect_calls = 0
        FakeClient.instances.append(self)

    async def start(self):
        if FakeClient.key_rejected:
            self.auth_failed = True
            self.last_error = "key exchange failed"
            if self._on_auth_error:
                self._on_auth_error()
            return
        if FakeClient.reachable:
            self.connected = True
            self.connected_since = 1_800_000_000.0
            self._on_connection(True)

    async def reconnect(self):
        self.reconnect_calls += 1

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
def freezer(freezer):
    """Frozen time starts at noon (test time zone US/Pacific).

    With the real time of day, a run shortly before local midnight crossed it
    inside a test and the "today" counters started again.
    """
    freezer.move_to("2026-12-04 20:00:00+00:00")
    return freezer


@pytest.fixture
def client_class():
    FakeClient.instances.clear()
    FakeClient.reachable = True
    FakeClient.key_rejected = False
    with patch("custom_components.tuya_heat_pump.coordinator.TuyaHeatPumpClient", FakeClient):
        yield FakeClient


async def setup_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID, title="Heat pump")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


# --------------------------------------------------------------------------- entities


async def test_entities_from_pushes(hass: HomeAssistant, client_class, freezer) -> None:
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))
    client.push({"101": DP101})
    freezer.tick(130)  # the COP is shown 2 minutes after a start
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


async def test_settings_are_shown_and_kept_over_a_restart(hass: HomeAssistant, client_class) -> None:
    entry = await setup_entry(hass)
    restart = "sensor.heat_pump_restart_difference_p01"
    assert hass.states.get(restart).state == "unknown"  # not sent yet
    client_class.instances[0].push({"118": DP118})
    await hass.async_block_till_done()
    assert hass.states.get(restart).state == "3"
    assert hass.states.get("sensor.heat_pump_hot_water_restart_difference_p02").state == "5"
    assert hass.states.get("sensor.heat_pump_disinfection_interval_p17").state == "0"
    assert hass.states.get("sensor.heat_pump_lower_speed_at_target_temperature_p25").state == "on"
    assert hass.states.get("sensor.heat_pump_heating_curve_automatic_p22").state == "off"
    assert hass.states.get("sensor.heat_pump_heating_curve_curve_p23").state == "23"
    assert hass.states.get("sensor.heat_pump_heating_curve_shift_p24").state == "14"

    client_class.instances[0].push({"118": "!"})  # not a packet: the last values stay
    await hass.async_block_till_done()
    assert hass.states.get(restart).state == "3"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(restart).state == "3"  # the heat pump has not sent them again

    changed = list(DP118_WORDS)
    changed[0] = 5
    client_class.instances[-1].push({"118": pack(changed)})
    await hass.async_block_till_done()
    assert hass.states.get(restart).state == "5"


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



# --------------------------------------------------------------------------- 0.3: package A + B


async def test_cop_only_while_running_steadily(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push({"101": status(freq=0), "140": DP140})
    await hass.async_block_till_done()
    cop = hass.states.get("sensor.heat_pump_cop")
    assert cop.state == "unknown"
    assert cop.attributes["reason"] == "compressor_off"
    client.push({"101": status(freq=30)})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.heat_pump_cop").attributes["reason"] == "starting"
    freezer.tick(130)
    client.push({"140": DP140})
    await hass.async_block_till_done()
    cop = hass.states.get("sensor.heat_pump_cop")
    assert float(cop.state) == 3.3
    assert cop.attributes["reason"] == "ok"
    # the power falls before the heat when the compressor stops: COP 79 for a few seconds
    client.push({"140": dp140(cop=793)})
    await hass.async_block_till_done()
    cop = hass.states.get("sensor.heat_pump_cop")
    assert (cop.state, cop.attributes["reason"]) == ("unknown", "implausible")
    # flow colder than return before the defrost is recognised: no heat, no COP
    client.push({"101": status(freq=50, flow=34), "140": dp140(cop=70)})
    await hass.async_block_till_done()
    cop = hass.states.get("sensor.heat_pump_cop")
    assert (cop.state, cop.attributes["reason"]) == ("unknown", "low_output")


async def test_compressor_cycling_and_standby(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push({"101": status(freq=0)})
    # five 4-minute runs with 2-minute pauses: too many starts per hour
    for _ in range(5):
        for freq, seconds in ((30, 240), (0, 120)):
            for _ in range(0, seconds, 10):
                client.push({"101": status(freq=freq), "140": DP140})
                freezer.tick(10)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.heat_pump_compressor_running").state == "off"
    cycling = hass.states.get("binary_sensor.heat_pump_cycling")
    assert cycling.state == "on"
    assert cycling.attributes["starts_last_hour"] == 5
    assert hass.states.get("sensor.heat_pump_short_cycles_today").state == "5"
    assert float(hass.states.get("sensor.heat_pump_shortest_pause_today").state) == 2.0
    assert hass.states.get("sensor.heat_pump_starts_in_the_last_hour").state == "5"
    # power during the pauses is standby, not heating
    assert float(hass.states.get("sensor.heat_pump_electric_energy_standby").state) > 0
    standby = hass.states.get("sensor.heat_pump_electric_energy_standby")
    assert standby.attributes["derived_from"].endswith("while the compressor is off")
    assert hass.states.get("sensor.heat_pump_electric_energy_hot_water").attributes["estimated"] is True


async def test_connection_sensor_and_reconnect_button(hass: HomeAssistant, client_class) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    conn = hass.states.get("sensor.heat_pump_connection")
    assert conn.state == "connected"
    assert conn.attributes["host"] == "192.0.2.10"
    await hass.services.async_call("button", "press", {"entity_id": "button.heat_pump_reconnect"}, blocking=True)
    assert client.reconnect_calls == 1
    await client.stop()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.heat_pump_connection").state == "disconnected"
    assert hass.states.get("button.heat_pump_reconnect").state != "unavailable"


async def test_offline_and_implausible_repairs(hass: HomeAssistant, client_class, freezer) -> None:
    from homeassistant.helpers import issue_registry as ir

    entry = await setup_entry(hass)
    client = client_class.instances[0]
    registry = ir.async_get(hass)
    await client.stop()
    freezer.tick(31 * 60)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, f"offline_{entry.entry_id}") is not None
    await client.start()
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, f"offline_{entry.entry_id}") is None

    words = list(DP101_WORDS)
    words[2] = -60  # outdoor temperature
    client.push({"101": pack(words)})
    await hass.async_block_till_done()
    issue = registry.async_get_issue(DOMAIN, f"implausible_{entry.entry_id}")
    assert issue is not None
    assert "outdoor_temperature = -60" in issue.translation_placeholders["values"]
    client.push({"101": DP101})
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, f"implausible_{entry.entry_id}") is None


async def test_reload_leaves_no_offline_issue(hass: HomeAssistant, client_class, freezer) -> None:
    """Regression: stopping the coordinator (reload after an options change) started an
    offline timer that nobody cancelled; 30 min later the old instance raised the
    "not reachable" repair although the new one was connected (last error "–")."""
    from homeassistant.helpers import issue_registry as ir

    entry = await setup_entry(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert client_class.instances[-1].connected
    freezer.tick(31 * 60)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"offline_{entry.entry_id}") is None


async def test_stale_offline_issue_is_removed_on_start(hass: HomeAssistant, client_class) -> None:
    """A repair left over from an older version disappears once the heat pump is connected."""
    from homeassistant.helpers import issue_registry as ir

    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID, title="Heat pump")
    entry.add_to_hass(hass)
    ir.async_create_issue(hass, DOMAIN, f"offline_{entry.entry_id}", is_fixable=False,
                          severity=ir.IssueSeverity.WARNING, translation_key="offline",
                          translation_placeholders={"host": "x", "minutes": "30", "error": "–"})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"offline_{entry.entry_id}") is None


async def test_rejected_key_starts_reauth(hass: HomeAssistant, client_class) -> None:
    client_class.key_rejected = True
    entry = await setup_entry(hass)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(f["context"]["source"] == SOURCE_REAUTH for f in flows)


async def test_reauth_flow_with_new_key(hass: HomeAssistant, no_setup) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    new_key = "fedcba9876543210"
    probe = AsyncMock(side_effect=[TuyaAuthError("reset"), QUERY_DPS])
    with patch(f"{FLOW}.probe", probe):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id}, data=entry.data
        )
        assert result["step_id"] == "reauth_confirm"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LOCAL_KEY: "short"})
        assert result["errors"] == {"base": "invalid_local_key"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LOCAL_KEY: new_key})
        assert result["errors"] == {"base": "invalid_local_key"}, "probe rejected it"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LOCAL_KEY: new_key})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_LOCAL_KEY] == new_key


async def test_reauth_flow_fetches_key_from_cloud(hass: HomeAssistant, no_setup) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID)
    entry.add_to_hass(hass)
    FakeCloud.fail = False
    with patch(f"{FLOW}.TuyaCloud", FakeCloud), patch(f"{FLOW}.probe", AsyncMock(return_value=QUERY_DPS)):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id}, data=entry.data
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ACCESS_ID: "id", CONF_ACCESS_SECRET: "secret", CONF_REGION: "eu"}
        )
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_LOCAL_KEY] == KEY


async def test_water_heater_and_climate(hass: HomeAssistant, client_class) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))  # wth_heat, smart, dhw 50, heating 36
    client.push({"101": DP101})
    await hass.async_block_till_done()
    wh = hass.states.get("water_heater.heat_pump_hot_water")
    assert wh.state == "heat_pump"
    assert wh.attributes["temperature"] == 50
    assert wh.attributes["current_temperature"] == 48
    assert (wh.attributes["min_temp"], wh.attributes["max_temp"]) == (30, 60)
    clim = hass.states.get("climate.heat_pump_heating_circuit")
    assert clim.state == "heat"
    assert clim.attributes["temperature"] == 36
    assert clim.attributes["preset_mode"] == "smart"
    assert clim.attributes["hvac_action"] == "heating"

    await hass.services.async_call("water_heater", "set_temperature",
                                   {"entity_id": "water_heater.heat_pump_hot_water", "temperature": 52}, blocking=True)
    await hass.services.async_call("climate", "set_temperature",
                                   {"entity_id": "climate.heat_pump_heating_circuit", "temperature": 34}, blocking=True)
    await hass.services.async_call("climate", "set_preset_mode",
                                   {"entity_id": "climate.heat_pump_heating_circuit", "preset_mode": "mute"}, blocking=True)
    # heating off keeps hot water running
    await hass.services.async_call("climate", "set_hvac_mode",
                                   {"entity_id": "climate.heat_pump_heating_circuit", "hvac_mode": "off"}, blocking=True)
    assert client.sent == [{110: 52}, {111: 34}, {2: "mute"}, {5: "wth"}]
    assert hass.states.get("climate.heat_pump_heating_circuit").state == "off"
    assert hass.states.get("water_heater.heat_pump_hot_water").state == "heat_pump"
    # hot water off is refused while it is the only mode
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("water_heater", "set_operation_mode",
                                       {"entity_id": "water_heater.heat_pump_hot_water", "operation_mode": "off"}, blocking=True)
    await hass.services.async_call("climate", "set_hvac_mode",
                                   {"entity_id": "climate.heat_pump_heating_circuit", "hvac_mode": "heat"}, blocking=True)
    assert client.sent[-1] == {5: "wth_heat"}
    await hass.services.async_call("water_heater", "set_operation_mode",
                                   {"entity_id": "water_heater.heat_pump_hot_water", "operation_mode": "off"}, blocking=True)
    assert client.sent[-1] == {5: "heat"}
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("water_heater", "set_temperature",
                                       {"entity_id": "water_heater.heat_pump_hot_water", "temperature": 70}, blocking=True)


async def test_hot_water_and_defrost_events(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))
    client.push({"101": status(flow=52, tank=46)})  # hot water run starts
    for _ in range(24):
        client.push({"140": DP140})
        freezer.tick(10)
    client.push({"101": status(flow=38, tank=50)})  # back to heating
    await hass.async_block_till_done()
    event = hass.states.get("event.heat_pump_hot_water_charge")
    assert event.attributes["event_type"] == "finished"
    assert event.attributes["duration_min"] == 4.0
    assert event.attributes["electric_kwh"] > 0
    assert (event.attributes["tank_start"], event.attributes["tank_end"]) == (46, 50)

    for changes, seconds in (({"fan": 0, "flow": 33, "return": 36}, 120), ({}, 60)):
        for _ in range(0, seconds, 10):
            client.push({"101": status(**changes)})
            freezer.tick(10)
    await hass.async_block_till_done()
    defrost = hass.states.get("event.heat_pump_defrost")
    assert defrost.attributes["event_type"] == "finished"
    assert defrost.attributes["duration_min"] >= 1.5


async def test_hot_water_runs_are_counted(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))

    def runs() -> str:
        return hass.states.get("sensor.heat_pump_hot_water_runs_today").state

    for _ in range(7):  # the valve swings to the tank for a minute before a compressor stop: no run
        client.push({"101": status(flow=52, tank=46)})
        freezer.tick(10)
    client.push({"101": status(flow=38, tank=46)})
    freezer.tick(10)
    await hass.async_block_till_done()
    assert runs() == "0"
    for _ in range(20):  # a real run: counted once it lasted three minutes, while it still runs
        client.push({"101": status(flow=52, tank=47)})
        freezer.tick(10)
    await hass.async_block_till_done()
    assert runs() == "1"
    client.push({"101": status(flow=38, tank=50)})
    await hass.async_block_till_done()
    assert runs() == "1", "not counted again when it ends"
    assert hass.states.get("sensor.heat_pump_hot_water_runs").state == "1"


async def test_reconnect_during_a_hot_water_run_counts_once(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))
    for _ in range(2):
        for _ in range(25):
            client.push({"101": status(flow=52, tank=47)})
            freezer.tick(10)
        await client.stop()
        freezer.tick(15)
        await client.start()
    await hass.async_block_till_done()
    assert hass.states.get("sensor.heat_pump_hot_water_runs").state == "1"


async def test_corrupt_packet_is_dropped(hass: HomeAssistant, client_class) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push({"101": status(tank=47), "140": DP140})
    words = list(DP101_WORDS)
    words[4], words[5], words[7] = 1609913770, 50790484, 89  # measured 2026-12-08
    client.push({"101": pack(words)})
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.heat_pump_hot_water_tank").state) == 47


def dp140(flow: int = 171, heat: int = 43, cop: int = 33) -> str:
    words = list(DP140_WORDS)
    words[0], words[1], words[5] = heat, flow, cop
    return pack(words)


async def test_hot_water_run_from_the_water_flow(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))  # wth_heat, heating setpoint 36
    for _ in range(6):  # heating: the usual flow is learned
        client.push({"101": status(flow=38), "140": dp140(171)})
        freezer.tick(10)
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.heat_pump_hot_water_run").state == "off"
    # after a long shower: cold tank, flow temperature still low, but the valve is on the tank
    client.push({"101": status(flow=39, tank=34), "140": dp140(105)})
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.heat_pump_hot_water_run").state == "on"


async def test_defrost_heat_is_subtracted(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push(dict(QUERY_DPS))
    for flow, ret, heat, seconds in ((38, 36, 50, 360), (30, 36, 120, 60), (38, 36, 50, 360)):
        for _ in range(0, seconds, 10):  # 6 min at 5 kW, 1 min defrost (12 kW back), 6 min at 5 kW
            client.push({"101": status(flow=flow, **{"return": ret}), "140": dp140(heat=heat)})
            freezer.tick(10)
    client.push({"101": status(freq=0), "140": dp140(heat=0)})
    await hass.async_block_till_done()
    assert abs(float(hass.states.get("sensor.heat_pump_heat_energy").state) - (1.0 - 0.2)) < 0.01


async def test_cooling_output_counts_and_has_a_cop(hass: HomeAssistant, client_class, freezer) -> None:
    await setup_entry(hass)
    client = client_class.instances[0]
    client.push({**QUERY_DPS, "5": "cool"})
    for _ in range(37):  # 6 min at 5 kW, flow colder than return on purpose
        client.push({"101": status(flow=12, **{"return": 17}), "140": dp140(heat=50)})
        freezer.tick(10)
    await hass.async_block_till_done()
    assert abs(float(hass.states.get("sensor.heat_pump_heat_energy").state) - 0.5) < 0.01
    assert float(hass.states.get("sensor.heat_pump_cop").state) == 3.3


async def test_options_limits_and_price_sensor(hass: HomeAssistant, client_class, freezer) -> None:
    hass.states.async_set("sensor.tariff", "30", {"unit_of_measurement": "ct/kWh"})
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, unique_id=DEVICE_ID, title="Heat pump",
                            options={"price_entity": "sensor.tariff", "dhw_max": 55})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = client_class.instances[0]
    assert hass.states.get("number.heat_pump_hot_water_setpoint").attributes["max"] == 55
    client.push({"101": DP101})
    for _ in range(11):
        client.push({"140": DP140})  # 1296 W
        freezer.tick(36)
    await hass.async_block_till_done()
    electric = float(hass.states.get("sensor.heat_pump_electric_energy").state)
    cost = float(hass.states.get("sensor.heat_pump_electricity_cost").state)
    assert abs(cost - electric * 0.30) < 0.001

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"dhw_min": 60, "dhw_max": 50})
    assert result["errors"] == {"dhw_max": "min_above_max"}
