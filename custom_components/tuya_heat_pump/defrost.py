"""Defrost detection (estimate) – how often the evaporator has to be defrosted.

Pure module: no Home Assistant imports, Python 3.9 compatible.

An air-to-water heat pump defrosts its outdoor evaporator by reversing the
refrigerant circuit: the compressor keeps running, the outdoor fan stops and
heat is taken from the heating water, so the flow gets colder than the return
or the heat output drops to zero. The device reports no defrost flag, so this
is inferred from the measured values:

    compressor running AND fan 1 stopped AND (flow < return OR heat output ≤ 0.1 kW)

held for ``MIN_SECONDS`` starts a defrost; the condition being false for
``MIN_SECONDS`` ends it. Not verified against the manufacturer's data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional

MIN_SECONDS = 30.0
MAX_GAP_SECONDS = 300.0


def looks_like_defrost(values: Dict[str, float]) -> bool:
    freq = values.get("compressor_frequency")
    fan = values.get("fan_1_speed")
    flow, ret = values.get("flow_temperature"), values.get("return_temperature")
    heat = values.get("heating_power")
    if freq is None or fan is None or freq <= 0 or fan > 0:
        return False
    colder = flow is not None and ret is not None and flow < ret
    no_heat = heat is not None and heat <= 0.1
    return colder or no_heat


@dataclass
class DefrostDetector:
    defrosts_total: int = 0
    defrosts_today: int = 0
    seconds_today: float = 0.0  # defrost time today
    day: Optional[str] = None
    # live state, not persisted
    active: bool = False
    candidate_since: Optional[datetime] = None  # condition true since (not yet active)
    clear_since: Optional[datetime] = None  # condition false since (still active)
    started: Optional[datetime] = None
    last_seen: Optional[datetime] = None

    def roll_day(self, now: datetime) -> bool:
        today = now.date().isoformat()
        if self.day == today:
            return False
        self.day = today
        self.defrosts_today = 0
        self.seconds_today = 0.0
        return True

    def update(self, now: datetime, values: Dict[str, float]) -> None:
        if self.last_seen is not None and not 0 <= (now - self.last_seen).total_seconds() <= MAX_GAP_SECONDS:
            self.mark_gap()
        self.roll_day(now)
        cond = looks_like_defrost(values)
        if not self.active:
            if cond:
                if self.candidate_since is None:
                    self.candidate_since = now
                if (now - self.candidate_since).total_seconds() >= MIN_SECONDS:
                    self.active = True
                    self.started = self.candidate_since
                    self.clear_since = None
                    self.defrosts_total += 1
                    self.defrosts_today += 1
            else:
                self.candidate_since = None
        else:
            if cond:
                self.clear_since = None
            else:
                if self.clear_since is None:
                    self.clear_since = now
                if (now - self.clear_since).total_seconds() >= MIN_SECONDS:
                    self._end(self.clear_since)
        self.last_seen = now

    def mark_gap(self) -> None:
        """Connection lost: an ongoing defrost ends at the last sample, nothing is carried over."""
        if self.active and self.last_seen is not None:
            self._end(self.last_seen)
        self.candidate_since = None
        self.last_seen = None

    def _end(self, end: datetime) -> None:
        if self.started is not None and end > self.started:
            self.seconds_today += (end - self.started).total_seconds()
        self.active = False
        self.started = None
        self.clear_since = None
        self.candidate_since = None

    def to_dict(self) -> Dict[str, Any]:
        return {"defrosts_total": self.defrosts_total, "defrosts_today": self.defrosts_today,
                "seconds_today": self.seconds_today, "day": self.day}

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "DefrostDetector":
        d = cls()
        if not data:
            return d
        for name, kind in (("defrosts_total", int), ("defrosts_today", int), ("seconds_today", float)):
            try:
                setattr(d, name, kind(data.get(name, 0)))
            except (TypeError, ValueError):
                pass
        day = data.get("day")
        d.day = day if isinstance(day, str) else None
        return d
