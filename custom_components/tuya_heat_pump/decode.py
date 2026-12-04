"""Data points of the heat pump and decoding of its raw packets.

Pure module: no Home Assistant imports, Python 3.9 compatible.

DP 101 (``status_parameter_group_1``) and DP 140 (``parameter_group_23``) are
base64 strings of 20 signed 32-bit big-endian integers. The meaning of each
index was matched against the status page of the Smart Life app.
"""

from __future__ import annotations

import base64
import binascii
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

DP_SWITCH = 1
DP_MODE = 2
DP_WORK_MODE = 5
DP_FAULT = 15
DP_STATUS_1 = 101
DP_STATUS_2 = 102
DP_DHW_SETPOINT = 110
DP_HEATING_SETPOINT = 111
DP_COOLING_SETPOINT = 112
DP_STATUS_23 = 140
DP_PRODUCT_CODE = 180
DP_FAULT_2 = 198

#: DPs the device only sends on its own (not in a DP query); asked for with UPDATEDPS.
PUSH_ONLY_DPS = (DP_STATUS_1, DP_STATUS_2, DP_STATUS_23)

MODES = ("smart", "strong", "mute")
WORK_MODES = ("wth", "heat", "cool", "wth_heat", "wth_cool")

FAULT_LABELS = (
    "Er03", "Er73", "Er05", "Er06", "Er09", "Er10", "Er12", "Er14", "Er15", "Er16",
    "Er18", "Er20", "Er21", "ER23", "Er72", "Er27", "Er29", "Er32", "Er33", "Er74",
    "Er42", "Er75", "Er76", "Er64", "Er66", "Er67", "Er68", "Er69", "Er70", "Er01",
)
FAULT_2_LABELS = ("Er79", "Er80", "Er81", "Er82")


@dataclass(frozen=True)
class Field:
    """One value inside a raw packet."""

    key: str
    dp: int
    index: int
    divisor: int = 1


FIELDS = (
    Field("return_temperature", DP_STATUS_1, 0),
    Field("flow_temperature", DP_STATUS_1, 1),
    Field("outdoor_temperature", DP_STATUS_1, 2),
    Field("discharge_temperature", DP_STATUS_1, 3),
    Field("suction_temperature", DP_STATUS_1, 4),
    Field("evaporator_temperature", DP_STATUS_1, 5),
    Field("cooling_temperature", DP_STATUS_1, 6),
    Field("dhw_temperature", DP_STATUS_1, 7),
    Field("main_eev_opening", DP_STATUS_1, 8),
    Field("aux_eev_opening", DP_STATUS_1, 9),
    Field("compressor_current", DP_STATUS_1, 10),
    Field("heatsink_temperature", DP_STATUS_1, 11),
    Field("dc_bus_voltage", DP_STATUS_1, 12),
    Field("compressor_frequency", DP_STATUS_1, 13),
    Field("fan_1_speed", DP_STATUS_1, 14),
    Field("fan_2_speed", DP_STATUS_1, 15),
    Field("low_pressure", DP_STATUS_1, 16),
    Field("low_pressure_temperature", DP_STATUS_1, 17),
    Field("evu_signal", DP_STATUS_1, 18),
    Field("sg_ready_signal", DP_STATUS_1, 19),
    Field("heating_power", DP_STATUS_23, 0, 10),
    Field("water_flow", DP_STATUS_23, 1, 100),
    Field("total_outlet_temperature", DP_STATUS_23, 2),
    Field("power_consumption", DP_STATUS_23, 4),
    Field("cop", DP_STATUS_23, 5, 10),
)


def decode_words(value: Any) -> Optional[List[int]]:
    """Base64 string → list of signed 32-bit big-endian integers (None if not a packet)."""
    if not isinstance(value, str):
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) % 4:
        return None
    return list(struct.unpack(f">{len(raw) // 4}i", raw))


def decode_fields(dps: Dict[str, Any]) -> Dict[str, float]:
    """All known values from the raw packets in ``dps`` (keys are DP ids as strings)."""
    values: Dict[str, float] = {}
    words_by_dp: Dict[int, Optional[List[int]]] = {}
    for field in FIELDS:
        if field.dp not in words_by_dp:
            words_by_dp[field.dp] = decode_words(dps.get(str(field.dp)))
        words = words_by_dp[field.dp]
        if words is None or field.index >= len(words):
            continue
        raw = words[field.index]
        values[field.key] = raw / field.divisor if field.divisor != 1 else raw
    return values


def measurement_time(dps: Dict[str, Any]) -> Optional[datetime]:
    """Device clock from DP 140 (indices 11–16: year, month, day, hour, minute, second)."""
    words = decode_words(dps.get(str(DP_STATUS_23)))
    if not words or len(words) < 17:
        return None
    try:
        return datetime(*words[11:17])
    except ValueError:
        return None


def active_faults(dps: Dict[str, Any]) -> List[str]:
    """Labels of the set bits in the two fault bitmaps."""
    faults: List[str] = []
    for dp, labels in ((DP_FAULT, FAULT_LABELS), (DP_FAULT_2, FAULT_2_LABELS)):
        bits = dps.get(str(dp))
        if not isinstance(bits, int) or isinstance(bits, bool):
            continue
        for i, label in enumerate(labels):
            if bits & (1 << i):
                faults.append(label)
        unknown = bits >> len(labels)
        if unknown:
            faults.append(f"DP{dp}:0x{bits:x}")
    return faults


#: K the flow must be above the heating setpoint to count as a hot water run
DHW_MARGIN = 4


def is_dhw_run(dps: Dict[str, Any], values: Dict[str, float]) -> bool:
    """Is the compressor heating the hot water tank right now? (estimate)

    The device does not say which circuit it serves. In a hot water mode a run
    counts as hot water when the flow is at least the tank temperature − 2 K
    and more than ``DHW_MARGIN`` above the heating setpoint; in the pure hot
    water mode every run is one.
    """
    mode = dps.get(str(DP_WORK_MODE))
    freq = values.get("compressor_frequency")
    if not isinstance(mode, str) or not mode.startswith("wth") or not freq or freq <= 0:
        return False
    if mode == "wth":
        return True
    flow, tank = values.get("flow_temperature"), values.get("dhw_temperature")
    setpoint = dps.get(str(DP_HEATING_SETPOINT))
    if flow is None or tank is None or not isinstance(setpoint, (int, float)):
        return False
    return flow >= tank - 2 and flow > setpoint + DHW_MARGIN
