"""Hot water / heating split, costs and defrost detection."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from custom_components.tuya_heat_pump.decode import is_dhw_run
from custom_components.tuya_heat_pump.defrost import DefrostDetector, looks_like_defrost
from custom_components.tuya_heat_pump.energy import EnergyAccumulator, price_per_kwh

T0 = datetime(2026, 12, 4, 10, 0, 0)
HEATING = {"compressor_frequency": 29, "flow_temperature": 38, "return_temperature": 36,
           "dhw_temperature": 48, "fan_1_speed": 476, "heating_power": 5.0}


class DhwRunTest(unittest.TestCase):
    def test_estimate(self):
        dps = {"5": "wth_heat", "111": 36}
        self.assertFalse(is_dhw_run(dps, HEATING))
        self.assertTrue(is_dhw_run(dps, {**HEATING, "flow_temperature": 52, "dhw_temperature": 47}))
        self.assertTrue(is_dhw_run({"5": "wth", "111": 36}, HEATING), "hot water only mode")
        self.assertFalse(is_dhw_run({"5": "heat", "111": 36}, {**HEATING, "flow_temperature": 55}))
        self.assertFalse(is_dhw_run(dps, {**HEATING, "flow_temperature": 52, "compressor_frequency": 0}))
        self.assertFalse(is_dhw_run({"5": "wth_heat"}, {**HEATING, "flow_temperature": 52}), "setpoint unknown")


class SplitCostTest(unittest.TestCase):
    def test_hot_water_share_and_costs(self):
        acc = EnergyAccumulator()
        t = T0
        # 1 h heating at 1.2 kW / 4.8 kW, then 30 min hot water at 2 kW / 5 kW; 0.30 €/kWh
        for _ in range(0, 3600, 10):
            acc.update(t, 1200, 4.8, dhw=False, price=0.30)
            t += timedelta(seconds=10)
        for _ in range(0, 1801, 10):
            acc.update(t, 2000, 5.0, dhw=True, price=0.30)
            t += timedelta(seconds=10)
        self.assertAlmostEqual(acc.electric_total, 1.2 + 1.0, places=6)
        self.assertAlmostEqual(acc.electric_dhw_total, 1.0, places=6)
        self.assertAlmostEqual(acc.electric_heating_total, 1.2, places=6)
        self.assertAlmostEqual(acc.heat_dhw_total, 2.5, places=6)
        self.assertAlmostEqual(acc.heat_heating_total, 4.8, places=6)
        self.assertEqual(acc.cop_heating_total, 4.0)
        self.assertEqual(acc.cop_dhw_total, 2.5)
        self.assertAlmostEqual(acc.cost_total, 2.2 * 0.30, places=6)
        self.assertAlmostEqual(acc.cost_today, acc.cost_total, places=9)

    def test_interval_counts_with_its_first_sample(self):
        acc = EnergyAccumulator()
        acc.update(T0, 1000, 3.0, dhw=True, price=0.40)
        acc.update(T0 + timedelta(seconds=36), 0, 0, dhw=False, price=0.10)  # 10 Wh
        self.assertAlmostEqual(acc.electric_dhw_total, 0.01)
        self.assertAlmostEqual(acc.cost_total, 0.004)

    def test_no_price_no_cost_and_midnight(self):
        acc = EnergyAccumulator()
        acc.update(datetime(2026, 12, 4, 23, 59, 0), 1000, 3, dhw=True)
        acc.update(datetime(2026, 12, 5, 0, 1, 0), 1000, 3, dhw=True)
        self.assertEqual(acc.cost_total, 0)
        self.assertAlmostEqual(acc.electric_dhw_today, 2 / 60, places=6)
        acc.roll_day(datetime(2026, 12, 6))
        self.assertEqual((acc.electric_dhw_today, acc.cost_today), (0, 0))
        self.assertAlmostEqual(acc.electric_dhw_total, 2 / 60, places=6)

    def test_round_trip_and_old_store(self):
        acc = EnergyAccumulator(electric_dhw_total=3.5, cost_total=12.0, day="2026-12-04")
        r = EnergyAccumulator.from_dict(acc.to_dict())
        self.assertEqual((r.electric_dhw_total, r.cost_total, r.day), (3.5, 12.0, "2026-12-04"))
        old = EnergyAccumulator.from_dict({"electric_total": 10.0, "heat_total": 30.0, "day": "2026-12-04"})
        self.assertEqual((old.electric_total, old.electric_dhw_total, old.electric_heating_total), (10.0, 0.0, 10.0))


class StandbyPriceTest(unittest.TestCase):
    def test_standby_is_counted_apart_and_not_as_heating(self):
        acc = EnergyAccumulator()
        t = T0
        for _ in range(0, 3600, 10):  # 1 h heating at 1.2 kW
            acc.update(t, 1200, 4.8, running=True)
            t += timedelta(seconds=10)
        for _ in range(0, 3601, 10):  # 1 h standby at 18 W
            acc.update(t, 18, 0, running=False)
            t += timedelta(seconds=10)
        self.assertAlmostEqual(acc.electric_standby_total, 0.018, places=6)
        self.assertAlmostEqual(acc.electric_heating_total, 1.2, places=6)
        self.assertAlmostEqual(acc.electric_total, 1.218, places=6)
        self.assertEqual(acc.cop_heating_total, 4.0)
        acc.roll_day(datetime(2026, 12, 5))
        self.assertEqual(acc.electric_standby_today, 0)
        self.assertAlmostEqual(EnergyAccumulator.from_dict(acc.to_dict()).electric_standby_total, 0.018, places=6)

    def test_price_units(self):
        self.assertEqual(price_per_kwh("0.31", "EUR/kWh"), 0.31)
        self.assertAlmostEqual(price_per_kwh("31.5", "ct/kWh"), 0.315)
        self.assertAlmostEqual(price_per_kwh(120, "EUR/MWh"), 0.12)
        self.assertEqual(price_per_kwh("0.28", None), 0.28)
        self.assertIsNone(price_per_kwh("unavailable", "EUR/kWh"))
        self.assertEqual(price_per_kwh(-0.05, "EUR/kWh"), -0.05, "dynamic tariffs can be negative")

    def test_negative_price_lowers_the_cost(self):
        acc = EnergyAccumulator()
        acc.update(T0, 1000, 3, price=-0.10)
        acc.update(T0 + timedelta(minutes=3), 1000, 3, price=0.30)  # 0.05 kWh at −0.10
        self.assertAlmostEqual(acc.cost_total, -0.005)


class DefrostTest(unittest.TestCase):
    DEFROST = {**HEATING, "fan_1_speed": 0, "flow_temperature": 33, "return_temperature": 36, "heating_power": 0}

    def test_condition(self):
        self.assertFalse(looks_like_defrost(HEATING))
        self.assertTrue(looks_like_defrost(self.DEFROST))
        self.assertTrue(looks_like_defrost({**self.DEFROST, "flow_temperature": 37}), "no heat output is enough")
        self.assertFalse(looks_like_defrost({**self.DEFROST, "compressor_frequency": 0}), "standby is no defrost")
        self.assertFalse(looks_like_defrost({**self.DEFROST, "fan_1_speed": 200}))
        self.assertFalse(looks_like_defrost({}))

    def run_pattern(self, d, pattern, start=T0):
        t = start
        for seconds, values in pattern:
            for _ in range(0, seconds, 5):
                d.update(t, values)
                t += timedelta(seconds=5)
        return t

    def test_counts_defrosts_with_minimum_duration(self):
        d = DefrostDetector()
        self.run_pattern(d, [(600, HEATING), (240, self.DEFROST), (600, HEATING), (20, self.DEFROST), (600, HEATING)])
        self.assertEqual(d.defrosts_total, 1, "a 20 s blip is no defrost")
        self.assertEqual(d.defrosts_today, 1)
        self.assertAlmostEqual(d.seconds_today, 240, delta=5)
        self.assertFalse(d.active)

    def test_short_interruption_does_not_split_a_defrost(self):
        d = DefrostDetector()
        self.run_pattern(d, [(300, HEATING), (120, self.DEFROST), (10, HEATING), (120, self.DEFROST), (300, HEATING)])
        self.assertEqual(d.defrosts_total, 1)
        self.assertAlmostEqual(d.seconds_today, 250, delta=5)

    def test_gap_ends_an_ongoing_defrost(self):
        d = DefrostDetector()
        t = self.run_pattern(d, [(300, HEATING), (120, self.DEFROST)])
        self.assertTrue(d.active)
        self.run_pattern(d, [(60, HEATING)], start=t + timedelta(minutes=30))
        self.assertFalse(d.active)
        self.assertEqual(d.defrosts_total, 1)

    def test_day_roll_and_round_trip(self):
        d = DefrostDetector()
        self.run_pattern(d, [(60, HEATING), (120, self.DEFROST), (60, HEATING)], start=datetime(2026, 12, 4, 23, 50))
        d.roll_day(datetime(2026, 12, 5, 0, 0))
        self.assertEqual((d.defrosts_today, d.seconds_today, d.defrosts_total), (0, 0.0, 1))
        r = DefrostDetector.from_dict(d.to_dict())
        self.assertEqual((r.defrosts_total, r.day), (1, "2026-12-05"))
        self.assertEqual(DefrostDetector.from_dict({"defrosts_total": "x"}).defrosts_total, 0)


if __name__ == "__main__":
    unittest.main()
