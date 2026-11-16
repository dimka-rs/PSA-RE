#!/usr/bin/env python3
"""Send a periodic CAN frame on can0 (bench stimulus generator).

Usage:
  ./can_send.py [id] [period_ms] [secs] [data_hex] [iface]
    id         default 123 (hex ok, e.g. 0F6)
    period_ms  default 20
    secs       default 0 = forever (Ctrl-C)
    data_hex   default empty, e.g. 00FF10

Example:
  ./can_send.py 0F6 20 0 0000000000000000
"""
import socket
import struct
import sys
import time

CAN_EFF_FLAG = getattr(socket, "CAN_EFF_FLAG", 0x80000000)
CAN_RAW_LOOPBACK = getattr(socket, "CAN_RAW_LOOPBACK", 3)


def parse_hex(text, maxlen=8):
    if not text:
        return b""
    raw = bytes.fromhex(text)
    if len(raw) > maxlen:
        raise SystemExit(f"data too long ({len(raw)} > {maxlen})")
    return raw


def main():
    can_id = int(sys.argv[1], 16) if len(sys.argv) > 1 else 0x123
    period = (float(sys.argv[2]) if len(sys.argv) > 2 else 20.0) / 1000.0
    secs = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
    data = parse_hex(sys.argv[4] if len(sys.argv) > 4 else "")
    iface = sys.argv[5] if len(sys.argv) > 5 else "can0"

    s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
    s.bind((iface,))
    s.setsockopt(socket.SOL_CAN_RAW, CAN_RAW_LOOPBACK, 0)

    frame = struct.pack("=IB3x8s", can_id, len(data), data.ljust(8, b"\x00"))
    payload = " ".join(f"{b:02X}" for b in data) or "-"
    print(f"sending {can_id:03X} [{len(data)}] {payload} every {period*1000:.0f} ms on {iface}", flush=True)

    t0 = time.time()
    n = 0
    try:
        while secs <= 0 or time.time() - t0 < secs:
            s.send(frame)
            n += 1
            time.sleep(period)
    except KeyboardInterrupt:
        pass
    print(f"sent {n} frames")


if __name__ == "__main__":
    main()
