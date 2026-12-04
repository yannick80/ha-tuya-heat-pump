"""Real packets of the heat pump (2026-12-04 09:11, app status page at the same time)."""

from __future__ import annotations

import base64
import struct

DP101_WORDS = [36, 38, 6, 61, 7, 0, 35, 48, 98, 0, 7, 40, 547, 29, 476, 0, 3, -1, 1, 1]
DP140_WORDS = [43, 171, 14, 380, 1296, 33, 100, 285, 0, 0, 13, 2026, 12, 4, 9, 10, 51, 0, 0, 0]


def pack(words: list[int]) -> str:
    return base64.b64encode(struct.pack(f">{len(words)}i", *words)).decode()


DP101 = pack(DP101_WORDS)
DP140 = pack(DP140_WORDS)

#: What the app showed at that moment.
APP_VALUES = {
    "return_temperature": 36,
    "flow_temperature": 38,
    "outdoor_temperature": 6,
    "discharge_temperature": 61,
    "suction_temperature": 7,
    "evaporator_temperature": 0,
    "cooling_temperature": 35,
    "dhw_temperature": 48,
    "main_eev_opening": 98,
    "aux_eev_opening": 0,
    "compressor_current": 7,
    "heatsink_temperature": 40,
    "dc_bus_voltage": 547,
    "compressor_frequency": 29,
    "fan_1_speed": 476,
    "fan_2_speed": 0,
    "low_pressure": 3,
    "low_pressure_temperature": -1,
    "evu_signal": 1,
    "sg_ready_signal": 1,
    "heating_power": 4.3,
    "water_flow": 1.71,
    "total_outlet_temperature": 14,
    "power_consumption": 1296,
    "cop": 3.3,
}

#: Answer to a DP query (no raw packets in it).
QUERY_DPS = {
    "1": True, "2": "smart", "5": "wth_heat", "6": "c", "15": 0,
    "110": 50, "111": 36, "112": 12, "180": "PW58384-1,", "198": 0, "199": 0,
}
