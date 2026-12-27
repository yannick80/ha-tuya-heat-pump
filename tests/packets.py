"""Real packets of the heat pump (2026-12-04 09:11, app status page at the same time)."""

from __future__ import annotations

import base64
import struct

DP101_WORDS = [36, 38, 6, 61, 7, 0, 35, 48, 98, 0, 7, 40, 547, 29, 476, 0, 3, -1, 1, 1]
DP140_WORDS = [43, 171, 14, 380, 1296, 33, 100, 285, 0, 0, 13, 2026, 12, 4, 9, 10, 51, 0, 0, 0]


def pack(words: list[int]) -> str:
    return base64.b64encode(struct.pack(f">{len(words)}i", *words)).decode()


#: DP 118 of the same device (2026-12-27). Control panel: P01 = 3, P02 = 5, P17 = 0, P25 = 1,
#: heating curve page: automatic off, curve 23, shift 14;
#: index 2 and 4 are the hot water and heating setpoints (P03, P05).
DP118_WORDS = [3, 5, 50, 12, 35, 1, 0, 23, 30, 70, 65, 0, 23, 14, 1, -15, 30, 4, 1, 15]
SETTINGS_VALUES = {
    "setting_restart_difference": 3,
    "setting_dhw_restart_difference": 5,
    "setting_disinfection_interval": 0,
    "setting_curve_enabled": 0,
    "setting_curve": 23,
    "setting_curve_shift": 14,
    "setting_frequency_reduction": 1,
}

DP101 = pack(DP101_WORDS)
DP140 = pack(DP140_WORDS)
DP118 = pack(DP118_WORDS)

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
