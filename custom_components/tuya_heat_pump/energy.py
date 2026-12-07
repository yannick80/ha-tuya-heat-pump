"""Electric and heat energy from the instantaneous power values.

Pure module: no Home Assistant imports, Python 3.9 compatible.

The device reports power (W) and heating power (kW) every few seconds but no
energy counters, so energy is integrated here (left Riemann sum: the previous
value counts until the next one arrives). Gaps longer than ``MAX_GAP`` (lost
connection, restart) are not filled in.

Heat comes in signed (see ``decode.effective_heat_kw``): heat taken back from
the water during a defrost is kept as ``heat_deficit`` and subtracted from the
following heat, so the counters never fall.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional

MAX_GAP_SECONDS = 300.0
MIN_ELECTRIC_FOR_COP = 0.1  # kWh; below this a quotient is noise


STORED = (
    "electric_total", "heat_total", "electric_today", "heat_today",
    "electric_dhw_total", "heat_dhw_total", "electric_dhw_today", "heat_dhw_today",
    "electric_standby_total", "electric_standby_today",
    "cost_total", "cost_today", "heat_deficit",
)


@dataclass
class EnergyAccumulator:
    """Energy (kWh) in total and today; the hot water share separately; costs.

    Each interval between two samples counts with the state of its first
    sample: its power, its heating power, whether it was a hot water run and
    the electricity price at that time. Electricity while the compressor stands
    still is standby. Heating = total − hot water − standby.
    """

    electric_total: float = 0.0  # kWh
    heat_total: float = 0.0  # kWh
    electric_today: float = 0.0  # kWh
    heat_today: float = 0.0  # kWh
    electric_dhw_total: float = 0.0  # kWh during hot water runs
    heat_dhw_total: float = 0.0
    electric_dhw_today: float = 0.0
    heat_dhw_today: float = 0.0
    electric_standby_total: float = 0.0  # kWh with the compressor off
    electric_standby_today: float = 0.0
    cost_total: float = 0.0  # in the configured currency
    cost_today: float = 0.0
    # heat taken back from the water (defrost), paid back from the next heat:
    # the counters only rise, as Home Assistant's total_increasing statistics need
    heat_deficit: float = 0.0
    day: Optional[str] = None  # ISO date the "today" values belong to
    last_time: Optional[datetime] = None
    last_power_w: float = 0.0
    last_heat_kw: float = 0.0
    last_dhw: bool = False
    last_price: Optional[float] = None
    last_running: bool = True

    def roll_day(self, now: datetime) -> bool:
        """Start a new day if ``now`` is on another date; True if it did."""
        today = now.date().isoformat()
        if self.day == today:
            return False
        self.day = today
        self.electric_today = 0.0
        self.heat_today = 0.0
        self.electric_dhw_today = 0.0
        self.heat_dhw_today = 0.0
        self.electric_standby_today = 0.0
        self.cost_today = 0.0
        return True

    def update(
        self,
        now: datetime,
        power_w: float,
        heat_kw: float,
        dhw: bool = False,
        price: Optional[float] = None,
        running: bool = True,
    ) -> None:
        """Add the energy since the last sample, then remember this one."""
        if self.last_time is not None:
            seconds = (now - self.last_time).total_seconds()
            if 0 < seconds <= MAX_GAP_SECONDS:
                hours = seconds / 3600
                self._add(now, max(self.last_power_w, 0) / 1000 * hours, self.last_heat_kw * hours)
        self.roll_day(now)
        self.last_time = now
        self.last_power_w = power_w
        self.last_heat_kw = heat_kw
        self.last_dhw = dhw
        self.last_price = price
        self.last_running = running

    def mark_gap(self) -> None:
        """The next sample starts a new interval (connection lost, restart)."""
        self.last_time = None

    def _add(self, now: datetime, electric: float, heat: float) -> None:
        self.roll_day(now)
        if heat < 0:
            self.heat_deficit += -heat
            heat = 0.0
        elif self.heat_deficit > 0:
            paid = min(heat, self.heat_deficit)
            self.heat_deficit -= paid
            heat -= paid
        self.electric_total += electric
        self.heat_total += heat
        self.electric_today += electric
        self.heat_today += heat
        if not self.last_running:
            self.electric_standby_total += electric
            self.electric_standby_today += electric
        elif self.last_dhw:
            self.electric_dhw_total += electric
            self.heat_dhw_total += heat
            self.electric_dhw_today += electric
            self.heat_dhw_today += heat
        if self.last_price is not None:  # negative prices (dynamic tariffs) lower the cost
            self.cost_total += electric * self.last_price
            self.cost_today += electric * self.last_price

    @property
    def electric_heating_total(self) -> float:
        return max(self.electric_total - self.electric_dhw_total - self.electric_standby_total, 0.0)

    @property
    def heat_heating_total(self) -> float:
        return max(self.heat_total - self.heat_dhw_total, 0.0)

    @property
    def cop_today(self) -> Optional[float]:
        return _ratio(self.heat_today, self.electric_today)

    @property
    def cop_total(self) -> Optional[float]:
        return _ratio(self.heat_total, self.electric_total)

    @property
    def cop_heating_total(self) -> Optional[float]:
        return _ratio(self.heat_heating_total, self.electric_heating_total)

    @property
    def cop_dhw_total(self) -> Optional[float]:
        return _ratio(self.heat_dhw_total, self.electric_dhw_total)

    def to_dict(self) -> Dict[str, Any]:
        data = {name: getattr(self, name) for name in STORED}
        data["day"] = self.day
        return data

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "EnergyAccumulator":
        acc = cls()
        if not data:
            return acc
        for name in STORED:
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


def price_per_kwh(state: Any, unit: Optional[str]) -> Optional[float]:
    """Price from a sensor state in currency/kWh (ct/kWh and currency/MWh are converted; may be negative)."""
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    if value != value:  # NaN
        return None
    u = (unit or "").lower().replace(" ", "")
    if u.startswith("ct") or u.startswith("cent") or u.startswith("¢"):
        value /= 100
    if u.endswith("/mwh"):
        value /= 1000
    return value
