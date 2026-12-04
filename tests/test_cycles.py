from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from custom_components.tuya_heat_pump.cycles import CycleCounter

T0 = datetime(2026, 12, 4, 10, 0, 0)


def feed(c: CycleCounter, pattern: list[tuple[int, float]], start: datetime = T0, step: int = 5) -> datetime:
    """pattern: [(seconds, frequency), ...] sampled every `step` seconds."""
    t = start
    for seconds, freq in pattern:
        for _ in range(0, seconds, step):
            c.update(t, freq)
            t += timedelta(seconds=step)
    return t


class CycleTest(unittest.TestCase):
    def test_counts_starts_runtime_and_cycle_length(self):
        c = CycleCounter()
        feed(c, [(60, 0), (600, 30), (300, 0), (1200, 45), (300, 0)])
        self.assertEqual(c.starts_total, 2)
        self.assertEqual(c.starts_today, 2)
        # runtime: 600 s + 1200 s (the interval into the first zero still counts)
        self.assertAlmostEqual(c.runtime_total, 1800, delta=5)
        self.assertEqual(c.cycles_today, 2)
        self.assertAlmostEqual(c.mean_cycle_minutes_today, 15.0, delta=0.1)

    def test_short_dip_is_not_a_new_start(self):
        c = CycleCounter()
        feed(c, [(60, 0), (300, 30), (10, 0), (300, 30), (120, 0)])
        self.assertEqual(c.starts_total, 1)
        self.assertEqual(c.cycles_today, 1)
        self.assertAlmostEqual(c.mean_cycle_minutes_today, 10.2, delta=0.1)
        self.assertAlmostEqual(c.runtime_total, 600, delta=5)

    def test_running_at_startup_is_no_start(self):
        c = CycleCounter()
        feed(c, [(300, 30), (120, 0), (300, 30)])
        self.assertEqual(c.starts_total, 1, "only the start after the pause")
        self.assertEqual(c.cycles_today, 0, "first cycle had no known start")
        self.assertAlmostEqual(c.runtime_total, 600, delta=10)

    def test_gap_while_running_adds_no_runtime_and_no_start(self):
        c = CycleCounter()
        t = feed(c, [(60, 0), (300, 30)])
        c.mark_gap()
        t = feed(c, [(300, 30)], start=t + timedelta(minutes=30))
        self.assertEqual(c.starts_total, 1)
        self.assertAlmostEqual(c.runtime_total, 600, delta=10)
        # the compressor stopped during a long gap: the cycle ends at the last sample
        t = feed(c, [(5, 30)], start=t)
        feed(c, [(120, 0)], start=t + timedelta(minutes=20))
        self.assertEqual(c.cycles_today, 1)
        self.assertFalse(c.running)

    def test_off_during_gap_then_on_is_a_start(self):
        c = CycleCounter()
        t = feed(c, [(60, 0)])
        c.mark_gap()
        feed(c, [(300, 30)], start=t + timedelta(minutes=10))
        self.assertEqual(c.starts_total, 1)

    def test_day_roll(self):
        c = CycleCounter()
        feed(c, [(60, 0), (300, 30), (120, 0)], start=datetime(2026, 12, 4, 23, 50))
        feed(c, [(300, 30), (120, 0)], start=datetime(2026, 12, 5, 0, 10))
        self.assertEqual(c.starts_total, 2)
        self.assertEqual(c.starts_today, 1)
        self.assertEqual(c.day, "2026-12-05")
        c.roll_day(datetime(2026, 12, 6, 0, 0))
        self.assertEqual((c.starts_today, c.runtime_today, c.cycles_today), (0, 0.0, 0))
        self.assertIsNone(c.mean_cycle_minutes_today)
        self.assertEqual(c.starts_total, 2)

    def test_round_trip(self):
        c = CycleCounter()
        feed(c, [(60, 0), (300, 30), (120, 0)])
        r = CycleCounter.from_dict(c.to_dict())
        self.assertEqual((r.starts_total, r.cycles_today, r.day), (c.starts_total, c.cycles_today, c.day))
        self.assertAlmostEqual(r.runtime_total, c.runtime_total)
        self.assertFalse(r.running)
        self.assertEqual(CycleCounter.from_dict({"starts_total": "x"}).starts_total, 0)
        self.assertEqual(CycleCounter.from_dict(None).starts_total, 0)


if __name__ == "__main__":
    unittest.main()
