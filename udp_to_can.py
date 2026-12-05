#!/usr/bin/env python3
"""Receive PSA cluster state packets over UDP and play them on SocketCAN.

PC-side stand-in for the ESP32 firmware: it owns the CAN timing, bumps the
rolling 0x0B6 counters, holds the last state when packets stop and falls back
to an idle (engine-off) state after --idle-after seconds.

  python3 udp_to_can.py --iface can0
  python3 udp_to_can.py --dry-run          # no CAN hardware, print changes

Pair with:
  python3 ets2_bridge.py --file examples/ets2_telemetry_sample.json
"""
import argparse
import select
import socket
import struct
import sys
import time

from psa_frames import PERIODS, STATE_PORT, decode_state, idle_from, roll_0b6

CAN_RAW_LOOPBACK = getattr(socket, "CAN_RAW_LOOPBACK", 3)


def fmt(cid, data):
    return f"{cid:03X}  " + " ".join(f"{b:02X}" for b in data)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--iface", default="can0")
    ap.add_argument("--port", type=int, default=STATE_PORT)
    ap.add_argument("--idle-after", type=float, default=5.0,
                    help="seconds without packets before falling back to idle")
    ap.add_argument("--dry-run", action="store_true",
                    help="do not open SocketCAN; print frame changes")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    udp.bind(("", args.port))

    can = None
    if not args.dry_run:
        can = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        can.bind((args.iface,))
        can.setsockopt(socket.SOL_CAN_RAW, CAN_RAW_LOOPBACK, 0)

    print(f"listening on UDP :{args.port}, "
          f"{'dry-run' if args.dry_run else args.iface}, "
          f"idle after {args.idle_after:.1f}s", flush=True)

    frames = None
    due = {}
    last_rx = None
    is_idle = False
    seq_last = None
    dist = 0
    cons = 0
    shown = {}
    sent = 0
    t0 = time.time()

    try:
        while True:
            now = time.time()
            timeout = 0.1
            if frames:
                timeout = max(0.0, min(timeout, min(due.values()) - now))
            ready, _, _ = select.select([udp], [], [], timeout)

            if ready:
                data, _ = udp.recvfrom(2048)
                try:
                    seq, new_frames = decode_state(data)
                except ValueError as exc:
                    print(f"bad packet: {exc}", file=sys.stderr, flush=True)
                    new_frames = None
                if new_frames:
                    if frames is None:
                        due = {cid: now for cid in new_frames}
                    frames = new_frames
                    last_rx = now
                    is_idle = False
                    if seq_last is None or args.verbose:
                        print(f"rx seq={seq} frames={len(new_frames)}", flush=True)
                    seq_last = seq

            now = time.time()
            if frames and last_rx is not None and \
                    now - last_rx > args.idle_after and not is_idle:
                frames = idle_from(frames)
                is_idle = True
                print("no packets, falling back to idle", flush=True)

            if not frames:
                continue

            for cid in list(due):
                if now < due[cid]:
                    continue
                payload = frames[cid]
                if cid == 0x0B6:
                    dist = (dist + 1) & 0xFFFF
                    cons = (cons + 1) & 0xFF
                    payload = roll_0b6(payload, dist, cons)
                if args.dry_run:
                    # ignore the rolling counters when deciding whether to print
                    key = payload if cid != 0x0B6 else payload[:4] + payload[7:]
                    if shown.get(cid) != key:
                        print(f"{now - t0:7.2f}  {fmt(cid, payload)}", flush=True)
                        shown[cid] = key
                else:
                    can.send(struct.pack("=IB3x8s", cid, len(payload),
                                         payload.ljust(8, b"\x00")))
                    sent += 1
                due[cid] += PERIODS.get(cid, 0.2)
                if due[cid] < now:
                    due[cid] = now + PERIODS.get(cid, 0.2)
    except KeyboardInterrupt:
        pass

    print(f"sent {sent} CAN frames" if not args.dry_run else "stopped", flush=True)


if __name__ == "__main__":
    main()
