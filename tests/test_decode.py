from __future__ import annotations

import unittest
from datetime import datetime

from custom_components.tuya_heat_pump.decode import (
    FIELDS,
    active_faults,
    decode_fields,
    decode_words,
    measurement_time,
)

from .packets import APP_VALUES, DP101, DP140, pack


class DecodeTest(unittest.TestCase):
    def test_all_values_match_the_app(self):
        values = decode_fields({"101": DP101, "140": DP140})
        self.assertEqual(set(values), set(APP_VALUES))
        for key, expected in APP_VALUES.items():
            self.assertAlmostEqual(values[key], expected, places=9, msg=key)

    def test_every_field_has_an_app_value(self):
        self.assertEqual({f.key for f in FIELDS}, set(APP_VALUES))

    def test_negative_values(self):
        words = [0] * 20
        words[2] = -15
        self.assertEqual(decode_fields({"101": pack(words)})["outdoor_temperature"], -15)

    def test_partial_and_broken_data(self):
        self.assertEqual(decode_fields({}), {})
        self.assertEqual(decode_fields({"101": "not base64!"}), {})
        self.assertEqual(decode_fields({"101": pack([1, 2, 3])}), {
            "return_temperature": 1, "flow_temperature": 2, "outdoor_temperature": 3,
        })
        self.assertIsNone(decode_words(12))
        self.assertIsNone(decode_words("AAE="))  # 2 bytes, not a multiple of 4

    def test_measurement_time(self):
        self.assertEqual(measurement_time({"140": DP140}), datetime(2026, 12, 4, 9, 10, 51))
        self.assertIsNone(measurement_time({"140": pack([0] * 20)}))
        self.assertIsNone(measurement_time({}))

    def test_faults(self):
        self.assertEqual(active_faults({"15": 0, "198": 0}), [])
        self.assertEqual(active_faults({"15": 0b101, "198": 0b10}), ["Er03", "Er05", "Er80"])
        self.assertEqual(active_faults({"15": True}), [])  # booleans are not bitmaps
        self.assertEqual(active_faults({"198": 0b10000}), ["DP198:0x10"])


if __name__ == "__main__":
    unittest.main()
