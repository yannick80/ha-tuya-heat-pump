from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from custom_components.tuya_heat_pump.energy import EnergyAccumulator

T0 = datetime(2026, 12, 4, 22, 0, 0)


class EnergyTest(unittest.TestCase):
    def feed(self, acc, start, seconds, step, power_w, heat_kw):
        for s in range(0, seconds + 1, step):
            acc.update(start + timedelta(seconds=s), power_w, heat_kw)

    def test_constant_power_for_one_hour(self):
        acc = EnergyAccumulator()
        self.feed(acc, T0, 3600, 4, 1300, 4.3)  # 900 intervals of 4 s
        self.assertAlmostEqual(acc.electric_total, 1.3, places=6)
        self.assertAlmostEqual(acc.heat_total, 4.3, places=6)
        self.assertAlmostEqual(acc.cop_total, 3.31)
        self.assertAlmostEqual(acc.electric_today, acc.electric_total)

    def test_left_riemann_uses_previous_value(self):
        acc = EnergyAccumulator()
        acc.update(T0, 1000, 3.0)
        acc.update(T0 + timedelta(seconds=36), 0, 0)  # 1000 W for 36 s = 10 Wh
        self.assertAlmostEqual(acc.electric_total, 0.01)
        self.assertAlmostEqual(acc.heat_total, 0.03)

    def test_gap_is_not_filled(self):
        acc = EnergyAccumulator()
        acc.update(T0, 1000, 3.0)
        acc.update(T0 + timedelta(minutes=10), 1000, 3.0)  # > 5 min
        self.assertEqual(acc.electric_total, 0)
        acc.mark_gap()
        acc.update(T0 + timedelta(minutes=11), 1000, 3.0)
        self.assertEqual(acc.electric_total, 0)

    def test_day_change_resets_today_only(self):
        acc = EnergyAccumulator()
        self.feed(acc, datetime(2026, 12, 4, 23, 59, 0), 120, 4, 1800, 6.0)
        self.assertEqual(acc.day, "2026-12-05")
        self.assertAlmostEqual(acc.electric_total, 0.06, places=6)
        # An interval counts for the day it ends on: 23:59:56–00:00:00 belongs to the
        # new day, so "today" holds 64 s at 1.8 kW.
        self.assertAlmostEqual(acc.electric_today, 0.032, places=6)
        acc.roll_day(datetime(2026, 12, 6, 0, 0, 0))
        self.assertEqual((acc.electric_today, acc.heat_today), (0, 0))
        self.assertAlmostEqual(acc.electric_total, 0.06, places=6)

    def test_cop_needs_enough_energy(self):
        acc = EnergyAccumulator(electric_today=0.05, heat_today=0.2)
        self.assertIsNone(acc.cop_today)

    def test_negative_values_count_as_zero(self):
        acc = EnergyAccumulator()
        acc.update(T0, -5, -1)
        acc.update(T0 + timedelta(seconds=60), 0, 0)
        self.assertEqual((acc.electric_total, acc.heat_total), (0, 0))

    def test_round_trip(self):
        acc = EnergyAccumulator(electric_total=12.5, heat_total=40.1, electric_today=1, heat_today=3, day="2026-12-04")
        acc.update(T0, 1000, 3)
        restored = EnergyAccumulator.from_dict(acc.to_dict())
        self.assertEqual(restored.electric_total, 12.5)
        self.assertEqual(restored.day, "2026-12-04")
        self.assertIsNone(restored.last_time)
        self.assertEqual(EnergyAccumulator.from_dict(None).electric_total, 0)
        self.assertEqual(EnergyAccumulator.from_dict({"electric_total": "x"}).electric_total, 0)


if __name__ == "__main__":
    unittest.main()
