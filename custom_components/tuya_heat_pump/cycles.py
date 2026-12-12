"""Compressor starts, runtime and cycle length – to see whether the heat pump cycles.

Pure module: no Home Assistant imports, Python 3.9 compatible.

Fed with the compressor frequency of every push (DP 101, every few seconds):
- a start is counted when the frequency goes from 0 to above 0;
- a stop shorter than ``MIN_OFF_SECONDS`` does not end the cycle (one zero
  between two running values is no new start);
- runtime adds up the time between two samples while the compressor runs;
- a cycle that ended (stop lasting ``MIN_OFF_SECONDS``) adds its length to
  today's cycle statistics; it counts for the day it ends.
After a gap (connection lost, restart, more than ``MAX_GAP_SECONDS`` between
samples) no runtime is added for the gap, and a compressor that is already
running is not counted as a new start.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

MIN_OFF_SECONDS = 60.0
MAX_GAP_SECONDS = 300.0
DHW_RESUME_SECONDS = 900.0  # a hot water run this soon after the last one is the same run
SHORT_RUN_SECONDS = 600.0  # default: cycles under 10 minutes are short


@dataclass
class CycleCounter:
    starts_total: int = 0
    runtime_total: float = 0.0  # seconds
    starts_today: int = 0
    runtime_today: float = 0.0  # seconds
    cycles_today: int = 0  # cycles that ended today
    cycle_seconds_today: float = 0.0  # their summed length
    short_cycles_today: int = 0  # cycles shorter than short_run_seconds
    shortest_pause_today: Optional[float] = None  # seconds between a stop and the next start
    dhw_runs_total: int = 0  # hot water runs (estimate), counted by the coordinator
    dhw_runs_today: int = 0
    dhw_last: Optional[datetime] = None  # a counted hot water run was last active
    day: Optional[str] = None
    short_run_seconds: float = SHORT_RUN_SECONDS
    # live state, not persisted
    running: bool = False  # inside a cycle (including a short dip)
    off_since: Optional[datetime] = None  # frequency 0 since, while still inside the cycle
    cycle_start: Optional[datetime] = None  # None: start not seen (running at startup)
    last_seen: Optional[datetime] = None
    gap: bool = False
    last_stop: Optional[datetime] = None  # end of the last finished cycle (None after a gap)
    recent_starts: List[datetime] = field(default_factory=list)

    def roll_day(self, now: datetime) -> bool:
        today = now.date().isoformat()
        if self.day == today:
            return False
        self.day = today
        self.starts_today = 0
        self.runtime_today = 0.0
        self.cycles_today = 0
        self.cycle_seconds_today = 0.0
        self.short_cycles_today = 0
        self.shortest_pause_today = None
        self.dhw_runs_today = 0
        return True

    def update(self, now: datetime, frequency: float) -> None:
        on = frequency > 0
        first = self.last_seen is None
        seconds = 0.0 if first else (now - self.last_seen).total_seconds()
        gap = first or self.gap or not 0 <= seconds <= MAX_GAP_SECONDS
        self.gap = False
        if gap:
            self.last_stop = None  # a pause across a gap is unknown
        self.roll_day(now)

        if first:
            # state at startup: running compressor is no start we have seen
            self.running = on
        elif self.running:
            if not gap and self.off_since is None:
                self.runtime_total += seconds
                self.runtime_today += seconds
            if self.off_since is None and not on:
                # stopped; after a gap we only know it ran until the last sample
                self.off_since = self.last_seen if gap else now
            if self.off_since is not None and (now - self.off_since).total_seconds() >= MIN_OFF_SECONDS:
                self._finish(self.off_since)
                self.running = False
                self.off_since = None
                if on:
                    self._start(now)
            elif on:
                self.off_since = None  # short dip: same cycle
        elif on:
            self._start(now)
        self.last_seen = now

    def mark_gap(self) -> None:
        """Connection lost: the next sample starts a new interval."""
        self.gap = True

    def _start(self, now: datetime) -> None:
        self.starts_total += 1
        self.starts_today += 1
        self.running = True
        self.cycle_start = now
        if self.last_stop is not None:
            pause = (now - self.last_stop).total_seconds()
            if self.shortest_pause_today is None or pause < self.shortest_pause_today:
                self.shortest_pause_today = pause
        self.recent_starts = [t for t in self.recent_starts if (now - t).total_seconds() < 3600] + [now]

    def _finish(self, end: datetime) -> None:
        if self.cycle_start is not None and end > self.cycle_start:
            length = (end - self.cycle_start).total_seconds()
            self.cycles_today += 1
            self.cycle_seconds_today += length
            if length < self.short_run_seconds:
                self.short_cycles_today += 1
        self.cycle_start = None
        self.last_stop = end

    def count_dhw_run(self, now: datetime, start: Optional[datetime] = None) -> None:
        """A hot water run was confirmed (it may start without a new compressor start).

        Not counted again when it began within ``DHW_RESUME_SECONDS`` of the last
        one: the same charge after a lost connection or a restart.
        """
        self.roll_day(now)
        resumed = self.dhw_last is not None and ((start or now) - self.dhw_last).total_seconds() <= DHW_RESUME_SECONDS
        self.dhw_last = now
        if resumed:
            return
        self.dhw_runs_total += 1
        self.dhw_runs_today += 1

    def dhw_seen(self, now: datetime) -> None:
        """The counted hot water run is still active."""
        self.dhw_last = now

    def starts_last_hour(self, now: datetime) -> int:
        return sum(1 for t in self.recent_starts if 0 <= (now - t).total_seconds() < 3600)

    def suspicious(self, now: datetime, starts_per_hour: float) -> bool:
        """Cycling? More starts in the last hour than allowed, or most of today's cycles short."""
        if self.starts_last_hour(now) > starts_per_hour:
            return True
        return self.cycles_today >= 4 and self.short_cycles_today * 2 > self.cycles_today

    @property
    def mean_cycle_minutes_today(self) -> Optional[float]:
        if not self.cycles_today:
            return None
        return round(self.cycle_seconds_today / self.cycles_today / 60, 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "starts_total": self.starts_total,
            "runtime_total": self.runtime_total,
            "starts_today": self.starts_today,
            "runtime_today": self.runtime_today,
            "cycles_today": self.cycles_today,
            "cycle_seconds_today": self.cycle_seconds_today,
            "short_cycles_today": self.short_cycles_today,
            "shortest_pause_today": self.shortest_pause_today,
            "dhw_runs_total": self.dhw_runs_total,
            "dhw_runs_today": self.dhw_runs_today,
            "dhw_last": self.dhw_last.isoformat() if self.dhw_last else None,
            "day": self.day,
        }

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]]) -> "CycleCounter":
        c = cls()
        if not data:
            return c
        for name, kind in (("starts_total", int), ("runtime_total", float), ("starts_today", int),
                           ("runtime_today", float), ("cycles_today", int), ("cycle_seconds_today", float),
                           ("short_cycles_today", int), ("dhw_runs_total", int), ("dhw_runs_today", int)):
            try:
                setattr(c, name, kind(data.get(name, 0)))
            except (TypeError, ValueError):
                pass
        pause = data.get("shortest_pause_today")
        c.shortest_pause_today = float(pause) if isinstance(pause, (int, float)) else None
        try:
            c.dhw_last = datetime.fromisoformat(data["dhw_last"]) if data.get("dhw_last") else None
        except (TypeError, ValueError):
            c.dhw_last = None
        day = data.get("day")
        c.day = day if isinstance(day, str) else None
        return c
