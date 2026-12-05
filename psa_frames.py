#!/usr/bin/env python3
"""Shared PSA CAN-Confort frame builder and UDP state-packet codec.

Single source of truth for the frame layout, used by:
  psa_feed.py    - direct SocketCAN feeder (bench)
  udp_to_can.py  - UDP state -> SocketCAN (PC-side test receiver)
  ets2_bridge.py - ETS2/Funbit telemetry -> UDP state

Frame set reverse-engineered from the Peugeot 207 IPC (same generation).
Byte numbers are 1-based (PSA database convention) unless noted.

UDP state packet (little-endian):

  header  <4sBBH   magic "PSC1", version, frame count, sequence
  record  <IB8s    can_id, dlc, 8 data bytes  (one per frame)

The sender encodes the same payloads psa_feed.py transmits. The receiver only
has to play them at PERIODS and bump the 0x0B6 rolling counters, so the CAN
encoding exists exactly once.
"""
import struct

# Real BSI cadences; sending out of cadence makes the cluster distrust data.
PERIODS = {0x036: 0.100, 0x0B6: 0.050, 0x0F6: 0.500,
           0x128: 0.200, 0x161: 0.200, 0x168: 0.200}

STATE_IDS = (0x036, 0x0B6, 0x0F6, 0x128, 0x161, 0x168)
STATE_MAGIC = b"PSC1"
STATE_VERSION = 1
STATE_PORT = 5555
MDNS_SERVICE = "_psacmb._udp.local."

_HEADER = struct.Struct("<4sBBH")
_RECORD = struct.Struct("<IB8s")

# 0x128 byte 7 high nibble: GEAR_POSITION_TO_DISPLAY (PSA-RE AEE2004.ev).
GEAR_POSITIONS = {"P": 0x00, "R": 0x01, "N": 0x02, "D": 0x03}
GEAR_NUMBERS = {1: 0x09, 2: 0x08, 3: 0x07, 4: 0x06, 5: 0x05,
                6: 0x04, 7: 0x0C}
GEAR_BLANK = 0x0B


def gear_nibble(gear):
    """Normalise P/R/N/D or a 1..7 gear number to the display nibble."""
    if gear is None:
        return GEAR_POSITIONS["P"]
    if isinstance(gear, str):
        key = gear.strip().upper()
        if key in GEAR_POSITIONS:
            return GEAR_POSITIONS[key]
        if not key.isdigit():
            return GEAR_BLANK
        gear = int(key)
    gear = int(gear)
    if 1 <= gear <= 7:
        return GEAR_NUMBERS[gear]
    return gear & 0x0F


def parse_bit(spec):
    """'128.1.4' -> (0x128, byte index (0-based), bit). Byte number is 1-based."""
    fid, by, bt = spec.split(".")
    return int(fid, 16), int(by) - 1, int(bt)


def with_bits(frames, bits):
    if not bits:
        return frames
    out = dict(frames)
    for cid, bi, bt in bits:
        b = bytearray(out[cid])
        b[bi] |= 1 << bt
        out[cid] = bytes(b)
    return out


def build(rpm, speed, fuel, coolant, bright, lamps, ignition, odo_km=332251.1,
          dist=0, cons=0, blink=0, raw128=None, alllamps=False, gear="P"):
    f = {}

    b = bytearray(8)
    b[3] = 0x30 | (int(bright) & 0x0F)
    b[4] = 0x01
    f[0x036] = bytes(b)

    # AEE2004.ev: RPM 16-bit big-endian, 0.125 rpm/bit
    b = bytearray(8)
    r = max(0, min(0xFFFF, int(abs(rpm) / 0.125)))
    b[0] = r >> 8
    b[1] = r & 0xFF
    # speed is unsigned on the bus; ETS2 reports reverse as negative
    s = max(0, min(0xFFFF, int(abs(speed) * 100)))
    b[2] = s >> 8
    b[3] = s & 0xFF
    b[4] = (dist >> 8) & 0xFF     # DISTANCE_TRAVELLED, 0.1 m/bit, must roll
    b[5] = dist & 0xFF
    b[6] = cons & 0xFF            # FUEL_CONSUMPTION, 80 mm3/bit, must roll
    b[7] = 0xD0                   # SECURISATION=1, SECU_VITESSE=0x0A (speed valid)
    f[0x0B6] = bytes(b)

    # AEE2004.ev: b0 = customer config | MAIN_STATUS=ignition on | GEN=GO | engine running
    b = bytearray(8)
    b[0] = 0x8E if ignition else 0x80
    b[1] = (int(coolant) + 40) & 0xFF
    odo = int(odo_km * 10) & 0xFFFFFF
    b[2] = (odo >> 16) & 0xFF
    b[3] = (odo >> 8) & 0xFF
    b[4] = odo & 0xFF
    b[6] = 0x78          # outside temp 20 C
    b[7] = 0x20 | (0x08 if lamps else 0x00) | (blink & 0x03)  # LHD | lamp test | BLINKERS_STATUS
    f[0x0F6] = bytes(b)

    b = bytearray(8)
    b[2] = 0x01          # IGNITION_READY (bits 3.0)
    if raw128 is not None:
        b[4] = raw128 & 0xFF
    elif alllamps:
        b[0] = b[1] = b[2] = b[3] = b[4] = 0xFF
        b[2] = 0xFF      # keep IGNITION_READY
    else:
        b[4] = ((blink & 0x01) << 2) | (blink & 0x02)  # bit1 LEFT_TURN, bit2 RIGHT_TURN
    b[5] = 0xFF          # "one of the bits activates the cluster"
    b[6] = (gear_nibble(gear) & 0x0F) << 4  # GEAR_POSITION_TO_DISPLAY
    f[0x128] = bytes(b)

    b = bytearray(8)
    b[2] = (40 + 40) & 0xFF  # oil temp 40 C
    b[3] = int(fuel) & 0xFF
    f[0x161] = bytes(b)

    if alllamps:
        f[0x168] = b"\xff" * 8
    else:
        f[0x168] = b"\xff" * 8 if lamps else bytes(8)

    return f


def idle_from(frames):
    """Derive an engine-off idle state from the last received frames.

    Keeps static data (fuel, coolant, odometer, warning lamps) but zeroes the
    dynamic values, switches ignition off and clears lights/indicators.
    """
    out = dict(frames)
    b = bytearray(out[0x0B6])
    b[0] = b[1] = b[2] = b[3] = 0
    out[0x0B6] = bytes(b)

    b = bytearray(out[0x0F6])
    b[0] = 0x80                               # MAIN_STATUS off
    b[7] &= ~0x0B                             # no lamp test, no blinkers
    out[0x0F6] = bytes(b)

    b = bytearray(out[0x128])
    b[4] = 0x00                               # turn arrows and exterior lights off
    out[0x128] = bytes(b)
    return out


def roll_0b6(data, dist, cons):
    """Return a copy of the 0x0B6 payload with the rolling counters advanced."""
    b = bytearray(data)
    b[4] = (dist >> 8) & 0xFF
    b[5] = dist & 0xFF
    b[6] = cons & 0xFF
    return bytes(b)


def encode_state(frames, seq=0):
    """Encode a {can_id: payload} dict into one UDP state packet."""
    ids = [cid for cid in STATE_IDS if cid in frames]
    ids += sorted(cid for cid in frames if cid not in STATE_IDS)
    out = bytearray(_HEADER.pack(STATE_MAGIC, STATE_VERSION, len(ids), seq & 0xFFFF))
    for cid in ids:
        d = frames[cid]
        out += _RECORD.pack(cid, len(d), d.ljust(8, b"\x00")[:8])
    return bytes(out)


def decode_state(data):
    """Decode a UDP state packet into (seq, {can_id: payload})."""
    if len(data) < _HEADER.size:
        raise ValueError("short state packet")
    magic, version, count, seq = _HEADER.unpack_from(data)
    if magic != STATE_MAGIC:
        raise ValueError(f"bad magic {magic!r}")
    if version != STATE_VERSION:
        raise ValueError(f"unsupported version {version}")
    frames = {}
    off = _HEADER.size
    for _ in range(count):
        cid, dlc, d = _RECORD.unpack_from(data, off)
        off += _RECORD.size
        frames[cid] = d[:dlc]
    return seq, frames
