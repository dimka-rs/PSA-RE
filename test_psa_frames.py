#!/usr/bin/env python3
"""Unit tests for the shared frame builder and state-packet codec."""
import unittest

from psa_frames import (build, decode_state, encode_state, gear_nibble,
                        idle_from, parse_bit, roll_0b6, with_bits)


class TestBuild(unittest.TestCase):
    def test_default_speed_rpm(self):
        f = build(800, 0, 50, 80, 12, False, True)
        self.assertEqual(f[0x0B6][0:2], (6400).to_bytes(2, "big"))  # 800/0.125
        self.assertEqual(f[0x0B6][2:4], b"\x00\x00")
        self.assertEqual(f[0x0B6][7], 0xD0)

    def test_speed_encoding(self):
        f = build(0, 120, 50, 80, 12, False, True)
        self.assertEqual(int.from_bytes(f[0x0B6][2:4], "big"), 12000)

    def test_negative_speed_abs(self):
        f = build(0, -12.3, 50, 80, 12, False, True)
        self.assertEqual(int.from_bytes(f[0x0B6][2:4], "big"), 1230)

    def test_turn_bits(self):
        left = build(0, 0, 0, 0, 12, False, True, blink=2)[0x128][4]
        right = build(0, 0, 0, 0, 12, False, True, blink=1)[0x128][4]
        self.assertEqual(left, 0x02)
        self.assertEqual(right, 0x04)

    def test_alllamps(self):
        f = build(0, 0, 0, 0, 12, False, True, alllamps=True)
        self.assertEqual(f[0x128][0:5], b"\xff" * 5)
        self.assertEqual(f[0x168], b"\xff" * 8)


class TestGear(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(gear_nibble("P"), 0x00)
        self.assertEqual(gear_nibble("R"), 0x01)
        self.assertEqual(gear_nibble("N"), 0x02)
        self.assertEqual(gear_nibble("D"), 0x03)

    def test_numbers(self):
        self.assertEqual(gear_nibble(1), 0x09)
        self.assertEqual(gear_nibble(6), 0x04)
        self.assertEqual(gear_nibble(7), 0x0C)

    def test_frame_nibble(self):
        f = build(0, 0, 0, 0, 12, False, True, gear="R")
        self.assertEqual(f[0x128][6] >> 4, 0x01)
        self.assertEqual(f[0x128][6] & 0x0F, 0x00)


class TestBits(unittest.TestCase):
    def test_parse_bit(self):
        self.assertEqual(parse_bit("128.1.4"), (0x128, 0, 4))

    def test_with_bits(self):
        f = build(0, 0, 0, 0, 12, False, True)
        out = with_bits(f, [parse_bit("128.5.5")])
        self.assertEqual(out[0x128][4], 0x20)


class TestRoll(unittest.TestCase):
    def test_roll(self):
        f = build(0, 0, 0, 0, 12, False, True)
        out = roll_0b6(f[0x0B6], 0x1234, 0x56)
        self.assertEqual(out[4:7], b"\x12\x34\x56")


class TestIdle(unittest.TestCase):
    def test_idle_zeroes_dynamics(self):
        f = build(1500, 80, 60, 85, 12, False, True, blink=2)
        g = idle_from(f)
        self.assertEqual(g[0x0B6][0:4], b"\x00" * 4)
        self.assertEqual(g[0x0F6][0], 0x80)
        self.assertEqual(g[0x128][4], 0x00)
        self.assertEqual(g[0x161][3], 60)  # fuel kept


class TestPacket(unittest.TestCase):
    def test_roundtrip(self):
        f = build(1500, 80, 60, 85, 12, False, True)
        seq, g = decode_state(encode_state(f, seq=42))
        self.assertEqual(seq, 42)
        self.assertEqual(g, f)

    def test_bad_magic(self):
        with self.assertRaises(ValueError):
            decode_state(b"XXXX" + b"\x01\x00\x00")


if __name__ == "__main__":
    unittest.main()
