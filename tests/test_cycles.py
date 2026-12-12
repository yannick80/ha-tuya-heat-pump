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



class DhwRunContinuedTest(unittest.TestCase):
    def test_a_run_after_a_short_interruption_is_the_same_run(self):
        c = CycleCounter()
        c.count_dhw_run(T0 + timedelta(minutes=3), start=T0)
        c.dhw_seen(T0 + timedelta(minutes=10))
        c = CycleCounter.from_dict(c.to_dict())  # Home Assistant restarts during the run
        c.count_dhw_run(T0 + timedelta(minutes=15), start=T0 + timedelta(minutes=12))
        self.assertEqual((c.dhw_runs_total, c.dhw_runs_today), (1, 1))
        c.dhw_seen(T0 + timedelta(minutes=20))
        later = T0 + timedelta(hours=3)
        c.count_dhw_run(later + timedelta(minutes=3), start=later)
        self.assertEqual(c.dhw_runs_total, 2)
        self.assertIsNone(CycleCounter.from_dict({"dhw_last": "x"}).dhw_last)


if __name__ == "__main__":
    unittest.main()


class CycleMetricsTest(unittest.TestCase):
    def test_short_cycles_and_shortest_pause(self):
        c = CycleCounter()
        # 5 min run, 3 min pause, 20 min run, 2 min pause, 4 min run, stop
        feed(c, [(60, 0), (300, 30), (180, 0), (1200, 30), (120, 0), (240, 30), (120, 0)])
        self.assertEqual(c.cycles_today, 3)
        self.assertEqual(c.short_cycles_today, 2)
        self.assertAlmostEqual(c.shortest_pause_today, 120, delta=5)

    def test_short_run_threshold_is_configurable(self):
        c = CycleCounter(short_run_seconds=200)
        feed(c, [(60, 0), (300, 30), (120, 0)])
        self.assertEqual(c.short_cycles_today, 0)

    def test_starts_last_hour_and_suspicious(self):
        c = CycleCounter()
        t = feed(c, [(60, 0)] + [(240, 30), (120, 0)] * 5)  # 5 starts in 30 min
        self.assertEqual(c.starts_last_hour(t), 5)
        self.assertTrue(c.suspicious(t, 3))
        self.assertFalse(c.suspicious(t, 6) and c.short_cycles_today * 2 <= c.cycles_today)
        later = t + timedelta(hours=2)
        self.assertEqual(c.starts_last_hour(later), 0)
        self.assertTrue(c.suspicious(later, 3), "most of today's cycles were short")

    def test_calm_day_is_not_suspicious(self):
        c = CycleCounter()
        t = feed(c, [(60, 0), (3600, 30), (600, 0), (3600, 30), (600, 0)])
        self.assertFalse(c.suspicious(t, 3))

    def test_pause_across_a_gap_is_unknown(self):
        c = CycleCounter()
        t = feed(c, [(60, 0), (300, 30), (120, 0)])
        c.mark_gap()
        feed(c, [(300, 30)], start=t + timedelta(minutes=10))
        self.assertIsNone(c.shortest_pause_today)

    def test_new_fields_survive_a_restart(self):
        c = CycleCounter()
        feed(c, [(60, 0), (300, 30), (180, 0), (300, 30), (120, 0)])
        r = CycleCounter.from_dict(c.to_dict())
        self.assertEqual((r.short_cycles_today, r.shortest_pause_today), (c.short_cycles_today, c.shortest_pause_today))
        self.assertIsNone(CycleCounter.from_dict({"shortest_pause_today": "x"}).shortest_pause_today)


class DhwRunCountTest(unittest.TestCase):
    def test_counted_per_day_and_kept(self):
        c = CycleCounter()
        c.count_dhw_run(datetime(2026, 12, 5, 7, 0))
        c.count_dhw_run(datetime(2026, 12, 5, 19, 0))
        self.assertEqual((c.dhw_runs_today, c.dhw_runs_total), (2, 2))
        r = CycleCounter.from_dict(c.to_dict())
        self.assertEqual((r.dhw_runs_today, r.dhw_runs_total, r.day), (2, 2, "2026-12-05"))
        c.count_dhw_run(datetime(2026, 12, 6, 6, 30))  # first run of a new day
        self.assertEqual((c.dhw_runs_today, c.dhw_runs_total), (1, 3))
        c.roll_day(datetime(2026, 12, 7))
        self.assertEqual((c.dhw_runs_today, c.dhw_runs_total), (0, 3))
        self.assertEqual(CycleCounter.from_dict({"starts_total": 4}).dhw_runs_total, 0, "store of 0.3")
