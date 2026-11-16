#!/usr/bin/env python3
"""Minimal UDS/KWP-over-ISO-TP client for the PSA cluster (CMB).

Transport: ISO 15765-2 on the LS.CONF bus.
  request  0x75F
  response 0x65F

Session handling (PSA KWP-PSA2000):
  10 C0   open PSA diagnostic session
  3E      tester present (keepalive, ~1 Hz)
  10 81   close session

Actuator tests (KWP service 0x30, "input/output control by local id"):
  30 90 ...        reset all stepper motors / re-home the needles
  30 80 07 V V     speedometer to position
  30 81 07 V V     tachometer to position

Usage:
  ./cmb_diag.py raw 10 C0                 # send one request, print answer
  ./cmb_diag.py dtc                       # 17 FF 00  read fault codes
  ./cmb_diag.py reset                     # 30 90 ... re-home needles
  ./cmb_diag.py needle <lid> <value>      # 30 <lid> 07 <value16>
  ./cmb_diag.py sweep <lid>               # step a needle 0..0xFFFF
"""
import select
import socket
import struct
import sys
import time

REQ = 0x75F
RSP = 0x65F
CAN_SFF_MASK = 0x7FF
CAN_EFF_FLAG = 0x80000000
CAN_EFF_MASK = 0x1FFFFFFF

PAD = 0x00


def unpack(frame):
    can_id, dlc = struct.unpack("=IB3x", frame[:8])
    can_id &= CAN_EFF_MASK if can_id & CAN_EFF_FLAG else CAN_SFF_MASK
    return can_id, frame[8:8 + dlc]


class Tp:
    def __init__(self, bus="can0", verbose=False):
        self.s = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        self.s.bind((bus,))
        self.s.setsockopt(socket.SOL_CAN_RAW, getattr(socket, "CAN_RAW_LOOPBACK", 3), 0)
        self.verbose = verbose

    def send_frame(self, can_id, data):
        self.s.send(struct.pack("=IB3x8s", can_id, len(data), bytes(data).ljust(8, b"\x00")))

    def recv_frame(self, timeout):
        r, _, _ = select.select([self.s], [], [], timeout)
        if not r:
            return None
        try:
            return unpack(self.s.recv(16))
        except OSError:
            return None

    def request(self, payload, timeout=1.0):
        payload = bytes(payload)
        if len(payload) <= 7:
            self.send_frame(REQ, bytes([len(payload)]) + payload)
        else:  # ISO-TP first frame + consecutive frames, no flow-control wait
            n = len(payload)
            self.send_frame(REQ, bytes([0x10 | (n >> 8), n & 0xFF]) + payload[:6])
            off = 6
            seq = 1
            while off < n:
                self.send_frame(REQ, bytes([0x20 | (seq & 0x0F)]) + payload[off:off + 7])
                off += 7
                seq += 1
        return self.wait_response(timeout)

    def wait_response(self, timeout):
        buf = b""
        deadline = time.time() + timeout
        need = None
        while time.time() < deadline:
            f = self.recv_frame(max(0.0, deadline - time.time()))
            if not f:
                continue
            can_id, d = f
            if can_id != RSP:
                if self.verbose:
                    print(f"  (ignored {can_id:03X}: {d.hex(' ')})")
                continue
            if not d:
                continue
            pci = d[0]
            kind = pci >> 4
            if kind == 0:  # single frame
                return d[1:1 + (pci & 0x0F)]
            if kind == 1:  # first frame
                need = ((pci & 0x0F) << 8) | d[1]
                buf = d[2:]
                self.send_frame(REQ, bytes([0x30, 0x00, 0x00]))
                continue
            if kind == 2:  # consecutive frame
                buf += d[1:]
                if need is not None and len(buf) >= need:
                    return buf[:need]
                continue
        return None


def hexs(b):
    return "-- no answer --" if b is None else b.hex(" ").upper()


def main():
    tp = Tp(verbose="-v" in sys.argv)
    args = [a for a in sys.argv[1:] if a != "-v"]
    cmd = args[0] if args else "raw"

    print("session: 10 C0 ->", hexs(tp.request([0x10, 0xC0])))
    time.sleep(0.1)

    if cmd == "raw":
        req = bytes(int(x, 16) for x in args[1:])
        print(f"raw: {req.hex(' ').upper()} ->", hexs(tp.request(req)))
    elif cmd == "dtc":
        print("dtc: 17 FF 00 ->", hexs(tp.request([0x17, 0xFF, 0x00])))
    elif cmd == "reset":
        for params in (b"", b"\x00", b"\x07\x00\x00\x00\x00\x00"):
            print(f"reset 30 90 {params.hex(' ').upper()} ->",
                  hexs(tp.request([0x30, 0x90] + list(params))))
    elif cmd == "needle":
        lid = int(args[1], 16)
        val = int(args[2], 0) & 0xFFFF
        req = [0x30, lid, 0x07, val >> 8, val & 0xFF]
        print(f"needle {lid:02X} {val} ->", hexs(tp.request(req)))
    elif cmd == "sweep":
        lid = int(args[1], 16)
        for val in (0, 0x4000, 0x8000, 0xC000, 0xFFFF, 0x0000):
            print(f"  {lid:02X} <- {val:5d}", hexs(tp.request([0x30, lid, 0x07,
                                                             val >> 8, val & 0xFF])))
            time.sleep(1.0)
    elif cmd == "setval":
        # keep one session, walk the 16-bit value at a fixed control byte
        lid = int(args[1], 16)
        ctrl = int(args[2], 16) if len(args) > 2 else 0x00
        for val in (0x0000, 0x2000, 0x4000, 0x8000, 0xC000, 0xFFFF, 0x0000):
            print(f"  {lid:02X} ctrl {ctrl:02X} <- {val:5d}",
                  hexs(tp.request([0x30, lid, ctrl, val >> 8, val & 0xFF])), flush=True)
            for _ in range(3):
                time.sleep(0.5)
                tp.request([0x3E])
    elif cmd == "setctl":
        # keep one session, walk the control byte at a fixed mid value
        lid = int(args[1], 16)
        for ctrl in (0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06):
            print(f"  {lid:02X} ctrl {ctrl:02X} <- 0x4000",
                  hexs(tp.request([0x30, lid, ctrl, 0x40, 0x00])), flush=True)
            for _ in range(2):
                time.sleep(0.5)
                tp.request([0x3E])
    elif cmd == "trig":
        lid = int(args[1], 16)
        for c in (0x00, 0x01, 0x02, 0x03, 0x04, 0x07):
            print(f"  {lid:02X} ctrl {c:02X}", hexs(tp.request([0x30, lid, c, 0x00, 0x00])))
            time.sleep(0.4)
    elif cmd == "run":
        # start the built-in actuator test for each LID, one session each
        for lid in [int(x, 16) for x in args[1:]]:
            tp.request([0x10, 0x81])          # tests are one-at-a-time
            time.sleep(0.2)
            tp.request([0x10, 0xC0])
            time.sleep(0.1)
            print(f"  start {lid:02X}", hexs(tp.request([0x30, lid, 0x00, 0x00, 0x00])), flush=True)
            for _ in range(14):         # ~7 s of test, keep session alive
                time.sleep(0.5)
                tp.request([0x3E])
            tp.request([0x30, lid, 0x00, 0x00, 0x00])
            time.sleep(0.3)

    print("session: 10 81 ->", hexs(tp.request([0x10, 0x81])))


if __name__ == "__main__":
    main()
