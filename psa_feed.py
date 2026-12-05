#!/usr/bin/env python3
"""Play PSA CAN-Confort frames that a 207/308-T7 cluster listens to, and
report any reaction from the cluster.

Frame set reverse-engineered from the Peugeot 207 IPC (same generation).
Byte numbers are 1-based (PSA database convention):
  0x036  backlight / ignition          byte 4 = 0x30|brightness, byte 5 = 0x01
  0x0B6  engine speed + ground speed   bytes 1-2 = rpm, bytes 3-4 = km/h*100
  0x0F6  ignition, coolant, odometer   byte 1 bit3 = ignition, byte 2 = temp+40,
                                       bytes 3-5 = odometer (0.1 km)
  0x128  indicators / gear / lamps     byte 5 = telltales, 0xFF = idle
  0x161  fuel level + oil temp         byte 3 = oiltemp+40, byte 4 = fuel %
  0x168  lamp test (all warnings)      all 0xFF

Usage:
  ./psa_feed.py [secs] [--rpm N] [--speed N] [--fuel N] [--coolant N]
                [--bright N] [--period MS] [--lamps] [--all-lamps]
                [--no-ignition]
                [--blink left|right|hazard|off] [--blink-rate HZ]
                [--blink-ramp a,b,c] [--ramp a,b,c] [--speed-ramp a,b,c]
                [--ramp-step SECS] [--raw128-ramp 01,02,04,...]
                [--bits ID.bN.bit[+...],...] [--bits-ramp ...]

Default: 0 secs (run until Ctrl-C), 800 rpm, 0 km/h.
Prints only changes seen from the cluster (0x217 / 0x317 / 0x51F / 0x257).
"""
import select
import socket
import struct
import sys
import time

CAN_EFF_FLAG = getattr(socket, "CAN_EFF_FLAG", 0x80000000)
CAN_EFF_MASK = getattr(socket, "CAN_EFF_MASK", 0x1FFFFFFF)
CAN_SFF_MASK = getattr(socket, "CAN_SFF_MASK", 0x7FF)
CAN_RAW_LOOPBACK = getattr(socket, "CAN_RAW_LOOPBACK", 3)


def arg(name, default, typ=int):
    if name in sys.argv:
        i = sys.argv.index(name)
        return typ(sys.argv[i + 1])
    return default


def flag(name):
    return name in sys.argv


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
          dist=0, cons=0, blink=0, raw128=None, alllamps=False):
    f = {}

    b = bytearray(8)
    b[3] = 0x30 | (bright & 0x0F)
    b[4] = 0x01
    f[0x036] = bytes(b)

    # AEE2004.ev: RPM 16-bit big-endian, 0.125 rpm/bit
    b = bytearray(8)
    r = (int(rpm / 0.125)) & 0xFFFF
    b[0] = r >> 8
    b[1] = r & 0xFF
    s = int(speed * 100) & 0xFFFF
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
    b[1] = (coolant + 40) & 0xFF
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
    b[6] = 0b00000000    # gear P
    f[0x128] = bytes(b)

    b = bytearray(8)
    b[2] = (40 + 40) & 0xFF  # oil temp 40 C
    b[3] = fuel & 0xFF
    f[0x161] = bytes(b)

    if alllamps:
        f[0x168] = b"\xff" * 8
    else:
        f[0x168] = b"\xff" * 8 if lamps else bytes(8)

    return f


def fmt(cid, data):
    return f"{cid:03X}  [{len(data)}]  " + " ".join(f"{b:02X}" for b in data)


def unpack(frame):
    can_id, dlc = struct.unpack("=IB3x", frame[:8])
    can_id &= CAN_EFF_MASK if can_id & CAN_EFF_FLAG else CAN_SFF_MASK
    return can_id, frame[8:8 + dlc]


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else 0.0
    rpm = arg("--rpm", 800)
    speed = arg("--speed", 0)
    fuel = arg("--fuel", 50)
    coolant = arg("--coolant", 80)
    bright = arg("--bright", 12)
    period = arg("--period", 20) / 1000.0
    ramp = None
    if "--ramp" in sys.argv:                  # e.g. --ramp 0,1500,3000,4500,6000
        ramp = [int(x) for x in sys.argv[sys.argv.index("--ramp") + 1].split(",")]
        rpm = ramp[0]
    speed_ramp = None
    if "--speed-ramp" in sys.argv:            # e.g. --speed-ramp 0,30,60,90,120
        speed_ramp = [int(x) for x in sys.argv[sys.argv.index("--speed-ramp") + 1].split(",")]
        speed = speed_ramp[0]
    ramp_step = arg("--ramp-step", 8)
    blink = 0
    blink_names = {"left": 2, "right": 1, "hazard": 3, "both": 3, "off": 0}
    if "--blink" in sys.argv:
        blink = blink_names.get(sys.argv[sys.argv.index("--blink") + 1], 0)
    blink_ramp = None
    if "--blink-ramp" in sys.argv:              # e.g. left,right,hazard,off
        blink_ramp = [blink_names.get(x, 0) for x in
                      sys.argv[sys.argv.index("--blink-ramp") + 1].split(",")]
        blink = blink_ramp[0]
    raw128_ramp = None
    if "--raw128-ramp" in sys.argv:             # e.g. 01,02,04,08,10,20,40,80
        raw128_ramp = [int(x, 16) for x in
                       sys.argv[sys.argv.index("--raw128-ramp") + 1].split(",")]
    raw128 = raw128_ramp[0] if raw128_ramp else None
    bits = []
    bits_ramp = None
    if "--bits" in sys.argv:                   # e.g. 128.1.4,168.1.2+128.2.6
        bits = [b for x in sys.argv[sys.argv.index("--bits") + 1].split(",")
                for b in (parse_bit(y) for y in x.split("+"))]
    if "--bits-ramp" in sys.argv:
        bits_ramp = [[parse_bit(y) for y in x.split("+")] if x != "none" else []
                     for x in sys.argv[sys.argv.index("--bits-ramp") + 1].split(",")]
        bits = bits_ramp[0]
    blink_rate = arg("--blink-rate", 1.5, float)   # Hz; 0 = steady on
    alllamps = flag("--all-lamps")
    frames = build(rpm, speed, fuel, coolant, bright, flag("--lamps"),
                   not flag("--no-ignition"), blink=blink, raw128=raw128,
                   alllamps=alllamps)

    s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    s.bind(("can0",))
    s.setsockopt(socket.SOL_CAN_RAW, CAN_RAW_LOOPBACK, 0)

    print("sending: " + ", ".join(f"{c:03X}" for c in sorted(frames)))
    print(f"rpm={rpm} speed={speed} fuel={fuel}% coolant={coolant}C every {period*1000:.0f} ms")
    if blink:
        print(f"blink={blink} " + (f"at {blink_rate} Hz" if blink_rate > 0 else "steady"))
    print("--- watching cluster ---", flush=True)

    tx = {cid: struct.pack("=IB3x8s", cid, len(d), d.ljust(8, b"\x00"))
          for cid, d in frames.items()}
    order = sorted(tx)

    known = {}
    t0 = time.time()
    tx_count = 0
    dist = 0
    cons = 0

    # real BSI cadences; sending out of cadence makes the cluster distrust data
    periods = {0x036: 0.100, 0x0B6: 0.050, 0x0F6: 0.500,
               0x128: 0.200, 0x161: 0.200, 0x168: 0.200}
    due = {cid: t0 for cid in frames}

    try:
        while secs <= 0 or time.time() - t0 < secs:
            now = time.time()
            if now >= min(due.values()):
                dist = (dist + 1) & 0xFFFF
                cons = (cons + 1) & 0xFF
                if ramp:
                    idx = int((now - t0) // ramp_step) % len(ramp)
                    if ramp[idx] != rpm:
                        rpm = ramp[idx]
                        print(f"{now - t0:7.2f}  rpm -> {rpm}", flush=True)
                if speed_ramp:
                    idx = int((now - t0) // ramp_step) % len(speed_ramp)
                    if speed_ramp[idx] != speed:
                        speed = speed_ramp[idx]
                        print(f"{now - t0:7.2f}  speed -> {speed}", flush=True)
                if blink_ramp:
                    idx = int((now - t0) // ramp_step) % len(blink_ramp)
                    if blink_ramp[idx] != blink:
                        blink = blink_ramp[idx]
                        print(f"{now - t0:7.2f}  blink -> {blink}", flush=True)
                if raw128_ramp:
                    idx = int((now - t0) // ramp_step) % len(raw128_ramp)
                    if raw128_ramp[idx] != raw128:
                        raw128 = raw128_ramp[idx]
                        print(f"{now - t0:7.2f}  128 b4 -> {raw128:02X}", flush=True)
                if bits_ramp:
                    idx = int((now - t0) // ramp_step) % len(bits_ramp)
                    if bits_ramp[idx] != bits:
                        bits = bits_ramp[idx]
                        print(f"{now - t0:7.2f}  bits -> " + (",".join(
                            f"{c:03X}.{bi+1}.{bt}" for c, bi, bt in bits) or "off"),
                            flush=True)
                if blink and raw128 is None and blink_rate > 0:
                    # 50 % duty square wave: cluster mirrors state, it does not blink
                    eb = blink if ((now - t0) * blink_rate * 2.0) % 2.0 < 1.0 else 0
                else:
                    eb = blink
                frames = build(rpm, speed, fuel, coolant, bright,
                               flag("--lamps"), not flag("--no-ignition"),
                               dist=dist, cons=cons, blink=eb, raw128=raw128,
                               alllamps=alllamps)
                frames = with_bits(frames, bits)
                for cid in list(due):
                    if now >= due[cid]:
                        d = frames[cid]
                        s.send(struct.pack("=IB3x8s", cid, len(d), d.ljust(8, b"\x00")))
                        tx_count += 1
                        due[cid] += periods.get(cid, period)
                        if due[cid] < now:
                            due[cid] = now + periods.get(cid, period)

            r, _, _ = select.select([s], [], [], max(0.0, min(0.005, min(due.values()) - time.time())))
            if not r:
                continue
            try:
                can_id, data = unpack(s.recv(16))
            except OSError:
                continue
            stamp = f"{now - t0:7.2f}"
            if can_id not in known:
                known[can_id] = data
                print(f"{stamp}  NEW  {fmt(can_id, data)}", flush=True)
            elif data != known[can_id]:
                old = known[can_id]
                known[can_id] = data
                diffs = []
                for i in range(8):
                    a = old[i] if i < len(old) else None
                    b = data[i] if i < len(data) else None
                    if a != b:
                        diffs.append(f"b{i}:{a:02X}->{b:02X}" if a is not None and b is not None
                                     else f"b{i}:{a}->{b}")
                print(f"{stamp}  CHG  {fmt(can_id, data)}   " + " ".join(diffs), flush=True)
    except KeyboardInterrupt:
        pass

    print(f"\n--- sent {tx_count} frames, cluster state ---")
    for cid in sorted(known):
        print("  " + fmt(cid, known[cid]))


if __name__ == "__main__":
    main()
