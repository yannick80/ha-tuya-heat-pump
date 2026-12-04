"""Electric and heat energy from the instantaneous power values.

Pure module: no Home Assistant imports, Python 3.9 compatible.

The device reports power (W) and heating power (kW) every few seconds but no
energy counters, so energy is integrated here (left Riemann sum: the previous
value counts until the next one arrives). Gaps longer than ``MAX_GAP`` (lost
connection, restart) are not filled in.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Dict, Optional

MAX_GAP_SECONDS = 300.0
MIN_ELECTRIC_FOR_COP = 0.1  # kWh; below this a quotient is noise


@dataclass
class EnergyAccumulator:
    electric_total: float = 0.0  # kWh
    heat_total: float = 0.0  # kWh
    electric_today: float = 0.0  # kWh
    heat_today: float = 0.0  # kWh
    day: Optional[str] = None  # ISO date the "today" values belong to
    last_time: Optional[datetime] = None
    last_power_w: float = 0.0
    last_heat_kw: float = 0.0

    def roll_day(self, now: datetime) -> bool:
        """Start a new day if ``now`` is on another date; True if it did."""
        today = now.date().isoformat()
        if self.day == today:
            return False
        self.day = today
        self.electric_today = 0.0
        self.heat_today = 0.0
        return True

    def update(self, now: datetime, power_w: float, heat_kw: float) -> None:
        """Add the energy since the last sample, then remember this one."""
        if self.last_time is not None:
            seconds = (now - self.last_time).total_seconds()
            if 0 < seconds <= MAX_GAP_SECONDS:
                hours = seconds / 3600
                self._add(now, max(self.last_power_w, 0) / 1000 * hours, max(self.last_heat_kw, 0) * hours)
        self.roll_day(now)
        self.last_time = now
        self.last_power_w = power_w
        self.last_heat_kw = heat_kw

    def mark_gap(self) -> None:
        """The next sample starts a new interval (connection lost, restart)."""
        self.last_time = None

    def _add(self, now: datetime, electric: float, heat: float) -> None:
        self.roll_day(now)
        self.electric_total += electric
        self.heat_total += heat
        self.electric_today += electric
        self.heat_today += heat

    @property
    def cop_today(self) -> Optional[float]:
        return _ratio(self.heat_today, self.electric_today)

    @property
    def cop_total(self) -> Optional[float]:
        return _ratio(self.heat_total, self.electric_total)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("last_time")
        data.pop("last_power_w")
        data.pop("last_heat_kw")
        return data

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "EnergyAccumulator":
        acc = cls()
        if not data:
            return acc
        for name in ("electric_total", "heat_total", "electric_today", "heat_today"):
            try:
                setattr(acc, name, float(data.get(name, 0.0)))
            except (TypeError, ValueError):
                pass
        day = data.get("day")
        acc.day = day if isinstance(day, str) else None
        return acc


def _ratio(heat: float, electric: float) -> Optional[float]:
    if electric < MIN_ELECTRIC_FOR_COP:
        return None
    return round(heat / electric, 2)
