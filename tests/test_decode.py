from __future__ import annotations

import unittest
from datetime import datetime

from custom_components.tuya_heat_pump.decode import (
    FIELDS,
    CorruptFilter,
    active_faults,
    decode_fields,
    decode_settings,
    decode_words,
    is_corrupt,
    measurement_time,
)

from .packets import APP_VALUES, DP101, DP101_WORDS, DP118, DP118_WORDS, DP140, DP140_WORDS, SETTINGS_VALUES, pack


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

    def test_corrupt_packets(self):
        self.assertFalse(is_corrupt(101, DP101))
        self.assertFalse(is_corrupt(140, DP140))
        for index, value in ((5, 50790484), (6, -1946156976), (4, 1609913770), (11, 3699), (7, 250)):
            words = list(DP101_WORDS)
            words[index] = value
            self.assertTrue(is_corrupt(101, pack(words)), f"word {index} = {value}")
        for index, value in ((0, 5000), (1, -3), (4, 900000)):
            words = list(DP140_WORDS)
            words[index] = value
            self.assertTrue(is_corrupt(140, pack(words)), f"word {index} = {value}")
        words = list(DP101_WORDS)
        words[2] = -60  # odd, but possible for a broken sensor: reported as a repair, not dropped
        self.assertFalse(is_corrupt(101, pack(words)))
        self.assertFalse(is_corrupt(101, "!"), "undecodable packets are handled by decode_fields")
        self.assertFalse(is_corrupt(5, "wth_heat"))

    def test_filter_drops_single_corrupt_packets_only(self):
        words = list(DP101_WORDS)
        words[5] = 50790484
        bad = pack(words)
        f = CorruptFilter()
        self.assertEqual(f.clean({"101": bad, "140": DP140, "1": True}), {"140": DP140, "1": True})
        self.assertEqual(f.dropped, 1)
        self.assertEqual(f.clean({"101": DP101}), {"101": DP101})
        for _ in range(CorruptFilter.MAX_IN_A_ROW):
            self.assertEqual(f.clean({"101": bad}), {})
        self.assertEqual(f.clean({"101": bad}), {"101": bad}, "lasting: a broken sensor must not freeze all values")

    def test_measurement_time(self):
        self.assertEqual(measurement_time({"140": DP140}), datetime(2026, 12, 4, 9, 10, 51))
        self.assertIsNone(measurement_time({"140": pack([0] * 20)}))
        self.assertIsNone(measurement_time({}))

    def test_faults(self):
        self.assertEqual(active_faults({"15": 0, "198": 0}), [])
        self.assertEqual(active_faults({"15": 0b101, "198": 0b10}), ["Er03", "Er05", "Er80"])
        self.assertEqual(active_faults({"15": True}), [])  # booleans are not bitmaps
        self.assertEqual(active_faults({"198": 0b10000}), ["DP198:0x10"])

    def test_settings(self):
        self.assertEqual(decode_settings(DP118), SETTINGS_VALUES)
        for broken in (None, 50, "", "!", DP118[:-4], pack(DP118_WORDS + [0])):
            self.assertEqual(decode_settings(broken), {}, broken)

    def test_settings_outside_the_manuals_range_are_left_out(self):
        words = list(DP118_WORDS)
        words[0], words[14] = 99, 2  # P01 is 2–18 K, P25 is 0 or 1
        expected = dict(SETTINGS_VALUES)
        del expected["setting_restart_difference"], expected["setting_frequency_reduction"]
        self.assertEqual(decode_settings(pack(words)), expected)


if __name__ == "__main__":
    unittest.main()
