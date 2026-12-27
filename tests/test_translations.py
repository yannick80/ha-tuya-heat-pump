"""strings.json, en.json and de.json have the same keys; every value has a name."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from custom_components.tuya_heat_pump.decode import FIELDS, MODES, SETTINGS, WORK_MODES

BASE = Path(__file__).resolve().parent.parent / "custom_components" / "tuya_heat_pump"
EXTRA_SENSORS = {
    "temperature_spread", "electric_energy", "heat_energy",
    "electric_energy_today", "heat_energy_today", "cop_today", "cop_total",
    "compressor_starts", "compressor_starts_today", "dhw_runs", "dhw_runs_today", "compressor_runtime", "mean_cycle_today",
    "electric_energy_heating", "heat_energy_heating", "electric_energy_dhw", "heat_energy_dhw",
    "cop_heating_total", "cop_dhw_total", "energy_cost", "energy_cost_today",
    "defrosts", "defrosts_today", "defrost_time_today",
    "short_cycles_today", "shortest_pause_today", "starts_last_hour", "electric_energy_standby", "connection",
}


def load(name: str) -> dict:
    return json.loads((BASE / name).read_text(encoding="utf-8"))


def keys(data: dict, prefix: str = "") -> set[str]:
    out = set()
    for k, v in data.items():
        path = f"{prefix}.{k}" if prefix else k
        out |= keys(v, path) if isinstance(v, dict) else {path}
    return out


class TranslationTest(unittest.TestCase):
    def test_parity(self):
        strings = load("strings.json")
        self.assertEqual(strings, load("translations/en.json"))
        self.assertEqual(keys(strings), keys(load("translations/de.json")))

    def test_entities_are_named(self):
        for lang in ("strings.json", "translations/de.json"):
            entity = load(lang)["entity"]
            self.assertEqual(set(entity["sensor"]), {f.key for f in FIELDS} | {s.key for s in SETTINGS} | EXTRA_SENSORS, lang)
            self.assertEqual(set(entity["select"]["work_mode"]["state"]), set(WORK_MODES))
            self.assertEqual(set(entity["select"]["performance_mode"]["state"]), set(MODES))

    def test_sensor_module_uses_the_same_keys(self):
        source = (BASE / "sensor.py").read_text(encoding="utf-8")
        used = set(re.findall(r'_(?:value|setting|on_off_setting)\(\s*"([a-z0-9_]+)"', source))
        used |= set(re.findall(r'key="([a-z0-9_]+)"', source))
        self.assertEqual(used, set(load("strings.json")["entity"]["sensor"]))

    def test_placeholders(self):
        for lang in ("strings.json", "translations/de.json"):
            for path in keys(load(lang)):
                value = load(lang)
                for part in path.split("."):
                    value = value[part]
                for placeholder in re.findall(r"{(\w+)}", value):
                    self.assertIn(placeholder, {"version", "host", "minutes", "error", "values"}, f"{lang}: {path}")


if __name__ == "__main__":
    unittest.main()
