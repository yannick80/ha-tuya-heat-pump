#!/usr/bin/env python3
"""Check the pure modules against a real heat pump (no Home Assistant needed).

  TUYA_DEVICE_ID=… TUYA_LOCAL_KEY=… python3 tools/live_check.py [--host IP] [--seconds 30]

Without --host the device is looked up by its UDP broadcast. Prints the
decoded values of every push and the energy integrated over the run. Never
prints the local key. Writes nothing to the device unless --write-same is
given: then the cooling setpoint (DP 112) is written with its current value.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import types
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "custom_components"
for name, path in (("custom_components", ROOT), ("custom_components.tuya_heat_pump", ROOT / "tuya_heat_pump")):
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules.setdefault(name, module)

from custom_components.tuya_heat_pump.decode import (  # noqa: E402
    DP_COOLING_SETPOINT,
    PUSH_ONLY_DPS,
    active_faults,
    decode_fields,
    measurement_time,
)
from custom_components.tuya_heat_pump.discovery import discover  # noqa: E402
from custom_components.tuya_heat_pump.energy import EnergyAccumulator  # noqa: E402
from custom_components.tuya_heat_pump.protocol import TuyaHeatPumpClient, probe  # noqa: E402


async def main(args: argparse.Namespace) -> None:
    device_id = os.environ["TUYA_DEVICE_ID"]
    key = os.environ["TUYA_LOCAL_KEY"]
    host = args.host
    if not host:
        found = await discover(device_id, timeout=15)
        info = found.get(device_id)
        print(f"Discovery: {len(found)} Tuya device(s); heat pump: "
              f"{info.get('ip') if info else 'not found'} (version {info.get('version') if info else '?'})")
        if not info:
            sys.exit(1)
        host = info["ip"]

    dps0 = await probe(host, key)
    print(f"Probe: {len(dps0)} DPs, switch={dps0.get('1')}, work_mode={dps0.get('5')}")

    state: dict = {}
    acc = EnergyAccumulator()
    pushes = {"count": 0}

    def on_dps(dps: dict) -> None:
        pushes["count"] += 1
        state.update(dps)
        values = decode_fields(state)
        if "140" in dps and "power_consumption" in values:
            acc.update(datetime.now(), values["power_consumption"], values["heating_power"])
        if any(str(d) in dps for d in PUSH_ONLY_DPS):
            print(f"  {datetime.now():%H:%M:%S} push {sorted(dps)}: "
                  f"{values.get('power_consumption')} W, {values.get('heating_power')} kW, "
                  f"COP {values.get('cop')}, flow {values.get('flow_temperature')} °C, "
                  f"device time {measurement_time(state)}")

    client = TuyaHeatPumpClient(host, key, on_dps, lambda c: print(f"  connected={c}"), push_dps=PUSH_ONLY_DPS)
    await client.start()
    if not await client.wait_connected(15):
        sys.exit(f"no connection: {client.last_error}")
    if args.write_same:
        await asyncio.sleep(3)
        current = state.get(str(DP_COOLING_SETPOINT))
        print(f"  writing DP {DP_COOLING_SETPOINT} = {current} (unchanged value)")
        await client.set_dps({DP_COOLING_SETPOINT: current})
    await asyncio.sleep(args.seconds)
    await client.stop()
    print(f"\n{pushes['count']} pushes in {args.seconds}s; faults: {active_faults(state) or 'none'}")
    print(f"Energy in this run: {acc.electric_total * 1000:.2f} Wh electric, "
          f"{acc.heat_total * 1000:.2f} Wh heat")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host")
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--write-same", action="store_true")
    asyncio.run(main(parser.parse_args()))
