"""Data points of the heat pump and decoding of its raw packets.

Pure module: no Home Assistant imports, Python 3.9 compatible.

DP 101 (``status_parameter_group_1``) and DP 140 (``parameter_group_23``) are
base64 strings of 20 signed 32-bit big-endian integers. The meaning of each
index was matched against the status page of the Smart Life app.

DP 118 (``parameter_group_1``) has the same form and holds settings. The device
sends it on its own now and then (seen when the heating setpoint changes), never
on request. Its order is the one of the manual's parameter list.
"""

from __future__ import annotations

import base64
import math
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
DP_SETTINGS_1 = 118
DP_STATUS_23 = 140
DP_PRODUCT_CODE = 180
DP_FAULT_2 = 198

#: DPs the device only sends on its own (not in a DP query); asked for with UPDATEDPS.
PUSH_ONLY_DPS = (DP_STATUS_1, DP_STATUS_2, DP_STATUS_23)

MODES = ("smart", "strong", "mute")
WORK_MODES = ("wth", "heat", "cool", "wth_heat", "wth_cool")
COOL_MODES = ("cool", "wth_cool")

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


@dataclass(frozen=True)
class Setting:
    """One setting inside DP 118, with the range the manual allows (outside: not shown)."""

    key: str
    index: int
    low: int
    high: int


#: Matched with the manual's parameter list (P01 … P27, F01 … F03 in this order) by the
#: values of a real device: P03/P05 are the hot water and heating setpoints, P20/P21/P26/P27
#: the factory values, and the compressor restarts where P01 and P02 say. P22 … P24 were
#: read at the control panel, and a change of P23 there arrived in the next packet.
SETTINGS = (
    Setting("setting_restart_difference", 0, 1, 18),  # P01, K below the target (return water)
    Setting("setting_dhw_restart_difference", 1, 1, 18),  # P02, K below the hot water setpoint
    Setting("setting_disinfection_interval", 6, 0, 30),  # P17, days; 0 = never
    Setting("setting_curve_enabled", 11, 0, 1),  # P22, automatic heating target; off: P23/P24 do nothing
    Setting("setting_curve", 12, 0, 40),  # P23, "curve" on the panel, °C
    Setting("setting_curve_shift", 13, 1, 30),  # P24, "shift" on the panel
    Setting("setting_frequency_reduction", 14, 0, 1),  # P25, lower speed once the target is reached
)


def decode_settings(value: Any) -> Dict[str, int]:
    """The known settings from a raw DP 118 packet ({} if it is not one)."""
    words = decode_words(value)
    if words is None or len(words) != 20:
        return {}
    return {s.key: words[s.index] for s in SETTINGS if s.low <= words[s.index] <= s.high}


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


#: Raw limits per word, far outside what the device can measure. A value beyond them
#: means the packet itself is broken (seen once in a week: several words overwritten,
#: evaporator at 50 million °C), not that a sensor reads a bit odd.
_CORRUPT_LIMITS = {
    DP_STATUS_1: {
        **{i: (-100, 200) for i in (0, 1, 2, 3, 4, 5, 6, 7, 11, 17)},  # °C
        10: (0, 200),  # A
        12: (0, 1500),  # V
        13: (0, 400),  # Hz
        14: (0, 5000),  # rpm
        15: (0, 5000),
    },
    DP_STATUS_23: {0: (0, 1000), 1: (0, 2000), 4: (0, 30000)},  # 0.1 kW, 0.01 m³/h, W
}


def is_corrupt(dp: int, value: Any) -> bool:
    """Does the raw packet hold values the device cannot measure?"""
    limits = _CORRUPT_LIMITS.get(dp)
    words = decode_words(value) if limits else None
    if not limits or not words:
        return False
    return any(i < len(words) and not lo <= words[i] <= hi for i, (lo, hi) in limits.items())


class CorruptFilter:
    """Drops corrupt packets, so the last good values stay.

    After ``MAX_IN_A_ROW`` of them in a row they pass: a sensor that lasts in
    reading nonsense must not freeze all other values (the repair issue tells).
    """

    MAX_IN_A_ROW = 5

    def __init__(self) -> None:
        self.dropped = 0
        self._in_a_row: Dict[int, int] = {}

    def clean(self, dps: Dict[str, Any]) -> Dict[str, Any]:
        good = dict(dps)
        for dp in _CORRUPT_LIMITS:
            if str(dp) not in dps:
                continue
            if not is_corrupt(dp, dps[str(dp)]):
                self._in_a_row[dp] = 0
                continue
            self._in_a_row[dp] = self._in_a_row.get(dp, 0) + 1
            if self._in_a_row[dp] <= self.MAX_IN_A_ROW:
                del good[str(dp)]
                self.dropped += 1
        return good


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


def effective_heat_kw(values: Dict[str, float], work_mode: Any = None) -> Optional[float]:
    """Heat given to the water (kW), signed; in the cooling modes the cooling output.

    The device reports |ΔT| × flow. While the flow is colder than the return
    (defrost: the unit takes heat back from the water) that heat counts
    negative; without the compressor there is no heat (the reported value is
    the noise of a small ΔT while the pump runs). When cooling, the flow is
    colder than the return on purpose: no sign there.
    """
    heat = values.get("heating_power")
    if heat is None:
        return None
    freq = values.get("compressor_frequency")
    if freq is not None and freq <= 0:
        return 0.0
    flow, ret = values.get("flow_temperature"), values.get("return_temperature")
    if work_mode not in COOL_MODES and flow is not None and ret is not None and flow < ret:
        return -abs(heat)
    return heat


def is_dhw_run(dps: Dict[str, Any], values: Dict[str, float], heating_flow: Optional[float] = None) -> bool:
    """Is the compressor heating the hot water tank right now? (estimate)

    The device does not say which circuit it serves. In a hot water mode a run
    counts as hot water when
    - the water flow is below ``VALVE_RATIO`` × the usual heating flow
      (``heating_flow``, see ``FlowReference``): the 3-way valve to the tank
      adds resistance, the flow drops at once (measured 1.05 vs 1.7 m³/h), or
    - the flow temperature is at least the tank temperature − 2 K and more
      than ``DHW_MARGIN`` above the heating setpoint (late with a cold tank).
      With the water flow in heating position the flow must be 2 K *above* the
      tank: heating water at 43 °C does not heat a tank at 45 °C;
    in the pure hot water mode every run is one.
    """
    mode = dps.get(str(DP_WORK_MODE))
    freq = values.get("compressor_frequency")
    if not isinstance(mode, str) or not mode.startswith("wth") or not freq or freq <= 0:
        return False
    if mode == "wth":
        return True
    water = values.get("water_flow")
    if heating_flow and water is not None and MIN_PUMP_FLOW < water < VALVE_RATIO * heating_flow:
        return True
    flow, tank = values.get("flow_temperature"), values.get("dhw_temperature")
    setpoint = dps.get(str(DP_HEATING_SETPOINT))
    if flow is None or tank is None or not isinstance(setpoint, (int, float)):
        return False
    heating_position = bool(heating_flow) and water is not None and water > MIN_PUMP_FLOW
    return flow >= tank + (2 if heating_position else -2) and flow > setpoint + DHW_MARGIN


VALVE_RATIO = 0.8  # below this share of the heating flow the valve is on the tank
MIN_PUMP_FLOW = 0.3  # m³/h; below it the pump stands
FLOW_REF_MINUTES = 30.0  # time constant of the moving average
FLOW_REF_RESET_HOURS = 6.0  # no flow in heating position for this long: start anew


@dataclass
class FlowReference:
    """The usual water flow in heating position: a moving average of the flows
    that are at least ``VALVE_RATIO`` of it.

    Hot water runs (lower flow), pump stops and single outliers do not move it;
    a pump turned up or down a little is followed within an hour or two. If no
    flow has been in heating position for ``FLOW_REF_RESET_HOURS`` (pump turned
    down a lot) it starts anew from the current flow.
    """

    value: Optional[float] = None
    last: Optional[datetime] = None  # last flow taken into the average

    def update(self, now: datetime, flow: Optional[float]) -> None:
        if flow is None or flow <= MIN_PUMP_FLOW:
            return
        if self.value is None or self.last is None:
            self.value, self.last = flow, now
            return
        seconds = (now - self.last).total_seconds()
        if flow >= VALVE_RATIO * self.value:
            step = min(max(seconds, 0.0), 10.0)  # one sample counts at most 10 s (pushes every 3–8 s)
            self.value += (1 - math.exp(-step / (FLOW_REF_MINUTES * 60))) * (flow - self.value)
            self.last = now
        elif seconds > FLOW_REF_RESET_HOURS * 3600:
            self.value, self.last = flow, now

    def to_dict(self) -> Dict[str, Any]:
        return {"value": self.value, "last": self.last.isoformat() if self.last else None}

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "FlowReference":
        ref = cls()
        if not data:
            return ref
        value, last = data.get("value"), data.get("last")
        if isinstance(value, (int, float)) and value > MIN_PUMP_FLOW:
            ref.value = float(value)
            try:
                ref.last = datetime.fromisoformat(last) if isinstance(last, str) else None
            except ValueError:
                ref.value = None
        return ref
