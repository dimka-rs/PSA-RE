#!/usr/bin/env bash
# Bring the candleLight USB-CAN adapter up on the PSA CAN Confort bus.
#
#   sudo ./can_up.sh                 # can0 @ 125 kbit/s
#   sudo ./can_up.sh status          # show link state / counters
#   sudo ./can_up.sh down            # link down
#   sudo ./can_up.sh up can1 125000  # other iface / bitrate
#
# Notes
#   * CAN Confort is low-speed fault-tolerant (TJA1054). The cluster terminates
#     the bus itself, so keep the adapter's 120 ohm HS termination DISABLED.
#   * Common ground between adapter and cluster is required.
#   * This adapter firmware rejects the restart-ms option, so it is not passed.
#   * After `up`, `can state` should read ERROR-ACTIVE once the cluster ACKs.
set -euo pipefail

ACTION=${1:-up}
IFACE=${2:-can0}
BITRATE=${3:-125000}

if [[ ${EUID} -ne 0 ]]; then
  echo "needs root: sudo $0 $*" >&2
  exit 1
fi

case "${ACTION}" in
  up)
    ip link set "${IFACE}" down 2>/dev/null || true
    ip link set "${IFACE}" up type can bitrate "${BITRATE}"
    ip link set "${IFACE}" txqueuelen 1000
    exec ip -details -statistics link show "${IFACE}"
    ;;
  down)
    exec ip link set "${IFACE}" down
    ;;
  status)
    exec ip -details -statistics link show "${IFACE}"
    ;;
  *)
    echo "usage: sudo $0 [up|down|status] [iface] [bitrate]" >&2
    exit 2
    ;;
esac
