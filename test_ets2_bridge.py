#!/usr/bin/env python3
"""Unit tests for the ETS2 telemetry mapping."""
import json
import unittest

from ets2_bridge import map_gear, map_state

SAMPLE = "examples/ets2_telemetry_sample.json"


class TestMapState(unittest.TestCase):
    def setUp(self):
        with open(SAMPLE, "r", encoding="utf-8") as fh:
            self.frames, self.summary = map_state(json.load(fh))

    def test_handbrake_bit(self):
        self.assertEqual(self.frames[0x128][0] & 0x20, 0x20)

    def test_beam_and_sidelight_bits(self):
        self.assertEqual(self.frames[0x128][4] & 0x40, 0x40)  # low beam
        self.assertEqual(self.frames[0x128][4] & 0x80, 0x80)  # sidelights

    def test_high_beam_off(self):
        self.assertEqual(self.frames[0x128][4] & 0x20, 0)

    def test_left_blinker(self):
        self.assertEqual(self.frames[0x128][4] & 0x02, 0x02)
        self.assertEqual(self.frames[0x0F6][7] & 0x03, 0x02)

    def test_gear_drive(self):
        self.assertEqual(self.frames[0x128][6] >> 4, 0x03)  # D


class TestGear(unittest.TestCase):
    def test_park(self):
        self.assertEqual(map_gear({"parkBrakeOn": True, "speed": 0,
                                   "displayedGear": 1}, True), "P")

    def test_reverse(self):
        self.assertEqual(map_gear({"parkBrakeOn": False, "speed": -5,
                                   "displayedGear": -1}, True), "R")

    def test_neutral(self):
        self.assertEqual(map_gear({"parkBrakeOn": False, "speed": 0,
                                   "displayedGear": 0}, True), "N")

    def test_manual_number(self):
        self.assertEqual(map_gear({"parkBrakeOn": False, "speed": 40,
                                   "displayedGear": 3,
                                   "shifterType": "manual"}, True), 3)


if __name__ == "__main__":
    unittest.main()
