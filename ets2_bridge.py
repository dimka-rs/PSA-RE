#!/usr/bin/env python3
"""Bridge Euro Truck Simulator 2 telemetry to PSA cluster UDP state packets.

Reads Funbit's ets2-telemetry-server JSON and emits the packets understood by
psa_frames / udp_to_can / the ESP32 firmware.

Run on the Windows PC (or anywhere that can reach the telemetry server):
  python3 ets2_bridge.py --dest 192.168.1.50:5555
  python3 ets2_bridge.py --telemetry-url http://127.0.0.1:25555/api/ets2/telemetry
  python3 ets2_bridge.py --file examples/ets2_telemetry_sample.json   # offline
  python3 ets2_bridge.py --dump                                        # inspect JSON

Funbit's exact field set varies a little between ETS2 versions; --dump prints
the raw truck object so the mapping below can be checked against the real one.
"""
import argparse
import json
import socket
import sys
import time
import urllib.request

from psa_frames import (STATE_PORT, STATE_VERSION, build, encode_state,
                        with_bits)

DEFAULT_URL = "http://127.0.0.1:25555/api/ets2/telemetry"


def get(truck, *keys, default=False):
    for k in keys:
        if k in truck:
            return truck[k]
    return default


def map_gear(truck, connected):
    """Approximate the PRND selector position from ETS2 telemetry.

    ETS2 has no P/R/N/D field: park brake + standstill is P, negative gear is
    R, gear 0 is N, and forward is D (manual boxes show the gear number).
    """
    if not connected:
        return "P"
    speed = abs(float(truck.get("speed", 0)))
    try:
        gear = int(truck.get("displayedGear", truck.get("gear", 0)) or 0)
    except (TypeError, ValueError):
        gear = 0
    if truck.get("parkBrakeOn") and speed < 0.5:
        return "P"
    if gear < 0:
        return "R"
    if gear == 0:
        return "N"
    shifter = str(truck.get("shifterType", "automatic")).lower()
    if shifter in ("manual", "hshifter") and 1 <= gear <= 7:
        return gear
    return "D"


def map_state(telemetry):
    """Map a Funbit telemetry dict to ({can_id: payload}, summary)."""
    game = telemetry.get("game") or {}
    truck = telemetry.get("truck") or {}

    connected = bool(game.get("connected", True))
    rpm = float(truck.get("engineRpm", 0)) if connected else 0.0
    speed = float(truck.get("speed", 0)) if connected else 0.0  # km/h
    coolant = float(truck.get("waterTemperature", 0)) if connected else 20.0
    odometer = float(truck.get("odometer", 0)) if connected else 0.0
    ignition = connected and (bool(truck.get("engineOn")) or
                              bool(truck.get("electricOn")))

    fuel_cap = float(truck.get("fuelCapacity", 0)) or 0.0
    fuel = float(truck.get("fuel", 0)) if connected else 0.0
    fuel_pct = int(round(fuel / fuel_cap * 100)) if fuel_cap > 0 else 0
    fuel_pct = max(0, min(100, fuel_pct))

    blink = 0
    if connected and truck.get("blinkerLeftOn"):
        blink |= 2
    if connected and truck.get("blinkerRightOn"):
        blink |= 1

    gear = map_gear(truck if connected else {}, connected)
    frames = build(rpm, speed, fuel_pct, coolant, 12, False, ignition,
                   odo_km=odometer, blink=blink, gear=gear)

    bits = []

    def lamp(cid, byte, bit, on):
        if on:
            bits.append((cid, byte, bit))

    t = truck if connected else {}
    # 0x128 byte 1: low fuel, parking brake
    lamp(0x128, 0, 4, get(t, "fuelWarningOn"))
    lamp(0x128, 0, 5, get(t, "parkBrakeOn", "parkingBrakeOn"))
    # 0x128 byte 2 bit 6: STOP (air pressure)
    lamp(0x128, 1, 6, get(t, "airPressureEmergencyOn") or
         get(t, "airPressureWarningOn"))
    # 0x128 byte 5: exterior lights / fog
    lamp(0x128, 4, 7, get(t, "lightsParkingOn", "lightParkingOn", "lightsOn"))
    lamp(0x128, 4, 6, get(t, "lightsBeamLowOn", "lightBeamLowOn"))
    lamp(0x128, 4, 5, get(t, "lightsBeamHighOn", "lightBeamHighOn"))
    lamp(0x128, 4, 4, get(t, "lightsAuxFrontOn", "lightBeamAuxFrontOn"))
    lamp(0x128, 4, 3, get(t, "lightsAuxRoofOn", "lightBeamAuxRoofOn"))
    # 0x168 byte 1: oil pressure, high coolant temperature
    lamp(0x168, 0, 3, get(t, "oilPressureWarningOn"))
    lamp(0x168, 0, 7, get(t, "waterTemperatureWarningOn"))
    # 0x168 byte 4: MIL, "drops" (mapped from AdBlue warning, best effort)
    lamp(0x168, 3, 1, get(t, "engineWarningOn"))
    lamp(0x168, 3, 0, get(t, "adblueWarningOn"))
    # 0x168 byte 5: battery
    lamp(0x168, 4, 2, get(t, "batteryVoltageWarningOn"))

    summary = {"rpm": rpm, "speed": speed, "fuel": fuel_pct,
               "coolant": coolant, "blink": blink, "connected": connected,
               "gear": gear}
    return with_bits(frames, bits), summary


def load_telemetry(args):
    if args.file:
        with open(args.file, "r", encoding="utf-8") as fh:
            return json.load(fh)
    with urllib.request.urlopen(args.telemetry_url, timeout=1.0) as resp:
        return json.load(resp)


def parse_dest(text):
    host, _, port = text.rpartition(":")
    if not host:
        return text, STATE_PORT
    return host, int(port)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--telemetry-url", default=DEFAULT_URL)
    ap.add_argument("--file", help="read a saved telemetry JSON instead of HTTP")
    ap.add_argument("--dest", default="127.0.0.1:5555", help="receiver host:port")
    ap.add_argument("--rate", type=float, default=30.0, help="packets per second")
    ap.add_argument("--dump", action="store_true", help="print telemetry JSON and exit")
    args = ap.parse_args()

    if args.dump:
        print(json.dumps(load_telemetry(args), indent=2, sort_keys=True))
        return

    host, port = parse_dest(args.dest)
    try:
        info = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0]
    except socket.gaierror as exc:
        raise SystemExit(f"cannot resolve {host}: {exc}")
    dest = info[4]

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    period = 1.0 / args.rate
    seq = 0
    last_err = 0.0
    print(f"ETS2 -> {host}:{port} at {args.rate:.0f} Hz (state v{STATE_VERSION})",
          flush=True)

    try:
        while True:
            t0 = time.time()
            try:
                telemetry = load_telemetry(args)
                frames, s = map_state(telemetry)
                sock.sendto(encode_state(frames, seq), dest)
                seq = (seq + 1) & 0xFFFF
                if seq % max(1, int(args.rate)) == 0:
                    print(f"rpm={s['rpm']:.0f} speed={s['speed']:.0f} "
                          f"fuel={s['fuel']}% coolant={s['coolant']:.0f}C "
                          f"gear={s['gear']} blink={s['blink']} "
                          f"connected={s['connected']}", flush=True)
            except Exception as exc:  # keep the bridge alive on transient errors
                now = time.time()
                if now - last_err > 2.0:
                    print(f"telemetry error: {exc}", file=sys.stderr, flush=True)
                    last_err = now
            time.sleep(max(0.0, period - (time.time() - t0)))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
