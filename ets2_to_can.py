#!/usr/bin/env python3
"""Direct ETS2 telemetry to CAN bridge for Windows / Linux.

Reads Euro Truck Simulator 2 telemetry from Funbit's telemetry server
and sends CAN frames directly to a USB-CAN adapter (such as candleLight /
gs_usb via python-can, or SocketCAN on Linux).

Requirements on Windows:
  pip install python-can libusb pyusb
  WinUSB driver assigned to candleLight/gs_usb via Zadig

Usage:
  # On Windows with candleLight / gs_usb adapter:
  python ets2_to_can.py --interface gs_usb --channel 0 --bitrate 125000

  # On Linux with SocketCAN:
  python3 ets2_to_can.py --interface socketcan --channel can0

  # Dry-run test (prints telemetry and CAN frame changes, no hardware required):
  python ets2_to_can.py --dry-run
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

from ets2_bridge import map_state
from psa_frames import PERIODS, idle_from, roll_0b6

DEFAULT_URL = "http://127.0.0.1:25555/api/ets2/telemetry"


def fetch_telemetry(url, timeout=0.5):
    """Fetch JSON telemetry from Funbit's server."""
    req = urllib.request.Request(url, headers={"User-Agent": "psa-can-bridge"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def open_can_bus(args):
    """Open a CAN bus using python-can or socketcan."""
    if args.dry_run:
        return None

    try:
        import can
    except ImportError:
        sys.exit(
            "ERROR: 'python-can' library not installed.\n"
            "Run: pip install python-can libusb pyusb"
        )

    # Configure interface options
    kwargs = {
        "interface": args.interface,
        "channel": int(args.channel) if args.channel.isdigit() else args.channel,
        "bitrate": args.bitrate,
    }

    try:
        bus = can.Bus(**kwargs)
        print(f"Opened CAN bus: interface={args.interface}, channel={args.channel}, bitrate={args.bitrate}")
        return bus
    except Exception as exc:
        sys.exit(
            f"ERROR: Failed to open CAN bus ({args.interface}:{args.channel}): {exc}\n"
            "Make sure the USB adapter is plugged in and has WinUSB drivers assigned via Zadig."
        )


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--interface",
        default="gs_usb" if sys.platform.startswith("win") else "socketcan",
        help="CAN interface type: gs_usb (Windows candleLight), socketcan (Linux), slcan, etc.",
    )
    parser.add_argument(
        "--channel",
        default="0" if sys.platform.startswith("win") else "can0",
        help="CAN channel (0 on Windows gs_usb, can0 on Linux SocketCAN)",
    )
    parser.add_argument(
        "--bitrate",
        type=int,
        default=125000,
        help="CAN bus speed in bps (PSA Comfort = 125000)",
    )
    parser.add_argument(
        "--telemetry-url",
        default=DEFAULT_URL,
        help=f"Funbit telemetry REST API endpoint (default: {DEFAULT_URL})",
    )
    parser.add_argument(
        "--poll-rate",
        type=float,
        default=0.05,
        help="Telemetry poll interval in seconds (default: 0.05 = 20 Hz)",
    )
    parser.add_argument(
        "--idle-after",
        type=float,
        default=3.0,
        help="Seconds without telemetry before falling back to engine-off idle",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not transmit to CAN; print live telemetry changes to console",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Print every CAN frame transmission",
    )
    args = parser.parse_args()

    bus = open_can_bus(args)
    can_msg_class = None
    if bus is not None:
        import can
        can_msg_class = can.Message

    print(f"Connecting to ETS2 telemetry at {args.telemetry_url}...")
    print("Press Ctrl+C to stop.\n")

    frames = None
    due = {}
    last_rx = 0.0
    is_idle = True
    dist = 0
    cons = 0
    last_summary = None
    next_poll = 0.0

    try:
        while True:
            now = time.time()

            # 1. Poll telemetry server
            if now >= next_poll:
                next_poll = now + args.poll_rate
                telemetry = fetch_telemetry(args.telemetry_url)
                if telemetry:
                    new_frames, summary = map_state(telemetry)
                    # Add 0x1A8 for trip odometer / cruise controller activation
                    trip_km = summary.get("odometer", 0.0) % 1000.0
                    trip_m = int(trip_km * 1000) & 0xFFFFFF
                    b1a8 = bytearray(8)
                    # Cruise off (0x00), trip meter active in bytes 5-7
                    b1a8[5] = (trip_m >> 16) & 0xFF
                    b1a8[6] = (trip_m >> 8) & 0xFF
                    b1a8[7] = trip_m & 0xFF
                    new_frames[0x1A8] = bytes(b1a8)

                    if frames is None:
                        due = {cid: now for cid in new_frames}
                    frames = new_frames
                    last_rx = now
                    is_idle = False

                    if summary != last_summary:
                        speed = summary.get("speed", 0.0)
                        rpm = summary.get("rpm", 0.0)
                        gear = summary.get("gear", "N")
                        fuel = summary.get("fuel", 0)
                        conn = summary.get("connected", False)
                        print(
                            f"[ETS2] {'CONNECTED' if conn else 'PAUSED'} | "
                            f"Speed: {speed:5.1f} km/h | RPM: {rpm:4.0f} | "
                            f"Gear: {gear!s:2} | Fuel: {fuel:3d}%",
                            flush=True,
                        )
                        last_summary = summary

            # 2. Handle telemetry timeout / idle fallback
            if frames and not is_idle and (now - last_rx > args.idle_after):
                frames = idle_from(frames)
                is_idle = True
                print("[ETS2] Telemetry stream lost -> Falling back to cluster idle (engine off)", flush=True)

            # 3. Transmit CAN frames according to PSA periodicity
            if frames:
                for cid in list(due):
                    if now >= due[cid]:
                        payload = frames[cid]
                        # Bump rolling counters for ground speed / distance
                        if cid == 0x0B6:
                            dist = (dist + 1) & 0xFFFF
                            cons = (cons + 1) & 0xFF
                            payload = roll_0b6(payload, dist, cons)

                        if args.dry_run:
                            if args.verbose:
                                print(f"  TX {cid:03X} [{len(payload)}] {payload.hex(' ').upper()}")
                        else:
                            msg = can_msg_class(
                                arbitration_id=cid,
                                data=payload,
                                is_extended_id=False,
                            )
                            try:
                                bus.send(msg)
                            except Exception as exc:
                                print(f"CAN send error on {cid:03X}: {exc}", file=sys.stderr)

                        due[cid] = now + PERIODS.get(cid, 0.2)

            time.sleep(0.002)

    except KeyboardInterrupt:
        print("\nStopping bridge...")
    finally:
        if bus is not None:
            bus.shutdown()
        print("Done.")


if __name__ == "__main__":
    main()
