# Peugeot 308 T7 cluster — CAN bench notes

Bench reverse-engineering of a Magneti Marelli gauge cluster, driven over a
candleLight USB-CAN adapter.

* Cluster: Magneti Marelli **9665107480**, PN **550416420009 01.A**
* Connector pinout: [pinout.md](pinout.md) · measured voltages: [voltages.md](voltages.md)
* Bus: PSA **CAN Confort (LS.CONF)**, low-speed fault-tolerant, **125 kbit/s**, TJA1054AT in the cluster
* Architecture: **AEE2004.ev** (T7 = 308 I, 2007-2013; cluster node `CMB`)

## Bench hardware rules

* Adapter's **120 Ω HS termination must stay disabled** — the low-speed bus is
  terminated in the cluster. Leaving it on was the cause of every early failure.
* **Common ground** between adapter and cluster is required.
* The three CANH pins (6/19/20) and three CANL pins (4/16/17) are tied together
  on the PCB; one pair is enough.
* Never tie unknown pins to +12 V without current limiting.

Link setup (see `can_up.sh`):

```bash
sudo ./can_up.sh            # can0 up, 125 kbit/s
./can_up.sh status          # without sudo: read-only
```

`can state ERROR-ACTIVE` = our TX is being ACKed. `BUS-OFF` = nobody ACKs.
The adapter rejects the `restart-ms` option.

## Frames the cluster transmits

Everything received on the bus is the cluster's own traffic. Disconnecting the
cluster silences the bus completely (verified A/B).

| ID | Name | Period | Notes |
|---|---|---|---|
| `0x217` | ODOMETER_STATUS | 100 ms | status/oracle frame |
| `0x257` | CMB_ODOMETER | trigger, 3× burst | 6 bytes, saved mileage |
| `0x317` | CMB_CONFIG | 1 s | indicator presence config |
| `0x49F` | INSTRUMENT_CLUSTER_FAULT_EVENT | trigger | appears only while being fed |
| `0x51F` | CMB_SUPERVISION | 1 s | supervision / fault state |

Typical capture:

```
217  C2 40 00 00 80 FF FF FF
317  F7 99 82 CC D8 10 01 FA
51F  01 00 00 00 01 00 00 00
257  32 B6 8F CD 49 70
49F  50 71 50 FF FF FF FF FF
```

### `0x217` — useful bytes

Bit numbering below is 1-based, as in the PSA-RE YAML database.

| Signal | Position | Meaning |
|---|---|---|
| `LUMINOSITY` | byte 1, bits 7-4 | display brightness, 0-15 (`0xC2` → 12) |
| `AIRBAG_FAULT_STATUS` | byte 2, bits 7-6 | flips `0x40` ↔ `0x80` across boots |
| `CHECK_REQUESTED` / `AUTO_CHECK` / `STOP_CHECK` | byte 3, bits 5/4/3 | cluster self-test phase |
| **`SPEED_DISPLAYED_ON_CMB`** | **byte 6** | `0xFF` = nothing displayed; **speed oracle** |

### `0x51F` — supervision

* byte 1: bit5 `COM_LOSS_FAULT`, bit4 `NERR`, bit3 `SUPERVISION_TASK_STATE`,
  bit2 `FUNCTIONAL_DEGRADED_MODE`, bit1 `UNDER_DIAGNOSIS_SESSION`,
  bit0 `DIAGNOSTIC_SESSION_ACTIVE`
* bytes 2-5: `HDC_*` counters (NERR, N_AS, BUS_OFF, COM_LOSS)
* bytes 6-8: `ABSENT_CMB_1/2/3` — absent node codes, `0` when nothing is missing
* low bits of byte 1 roll `01` ↔ `05` as a counter (not a command echo)

`0x257` first 3 bytes are the saved odometer: `0x32B68F` × 0.1 = **332 251.1 km**;
last 3 bytes are a security field.

## Input frames the cluster listens to (AEE2004.ev, LS.CONF)

Byte numbers below are **1-based**, exactly as in the PSA database
(`bits: '5.2'` = byte 5, bit 2). In `psa_feed.py` that is `b[4] & 0x04`.

| ID | Name | Period | Layout used |
|---|---|---|---|
| `0x036` | RADIO_COMMANDS | 100 ms | **supervised** — byte 4 `0x30\|bright`, byte 5 `0x01` |
| `0x0B6` | FAST_BSI_DATA | 50 ms | see below |
| `0x0F6` | BSI_SLOW_DATA | 500 ms | see below |
| `0x128` | COMBINE_SIGNALS_INDICATORS | 200 ms | **supervised** — byte 3 bit0 `IGNITION_READY`, byte 5 telltales |
| `0x161` | (fuel/oil) | 200 ms | byte 3 oil temp +40, byte 4 fuel % — not in the DB, but works |
| `0x168` | COMBINE_ALERTS_INDICATORS | 200 ms | warning lamp tests |

### `0x0B6`

| Signal | Position | Factor |
|---|---|---|
| `RPM` | bytes 1-2, 16-bit BE | 0.125 rpm/bit, invalid `0xFFFF` |
| `SPEED` | bytes 3-4, 16-bit BE | 0.01 km/h, invalid `0xFFFF` |
| `DISTANCE_TRAVELLED` | bytes 5-6 | 0.1 m/bit, must keep rolling |
| `FUEL_CONSUMPTION` | byte 7 | 80 mm³/bit, must keep rolling |
| `SECURISATION` | byte 8 bit7 | 1 = speed info valid |
| `SECU_VITESSE` | byte 8 bits 6-3 | `0xA` = speed info valid |

So a valid frame ends in `0xD0`. The 16-bit ×0.125 encoding is bit-identical to
the 13-bit `rpm << 3` encoding used by the 207/T9 example code.

### `0x0F6`

| Signal | Position | Value sent |
|---|---|---|
| `CONFIG_MODE` / `MAIN_STATUS` / `GEN_STATUS` / `POWERTRAIN_STATUS` | byte 1 | `0x8E` = customer, ignition on, generator GO, engine running |
| `COOLANT_TEMPERATURE` | byte 2 | °C + 40 |
| `TOTAL_MILEAGE` | bytes 3-5 | 0.1 km/bit |
| `EXTERNAL_FILTERED_TEMPERATURE` | byte 7 | T = N/2 − 40 (`0x78` = 20 °C) |
| `WHEEL_POSITION` | byte 8 bits 5-4 | `2` = LHD |
| `CLUSTER_INDICATORS_TEST` | byte 8 bit3 | telltale/lamp test |
| `BLINKERS_STATUS` | byte 8 bits 1-0 | `1` = right, `2` = left, `3` = hazard |

### `0x128` byte 5 — telltale bitmap

One bit per lamp; `0xFF` when idle (the cluster ignores it then). Verified by
lighting each bit individually.

| bit | mask | Lamp |
|---|---|---|
| 0 | `0x01` | daytime running lights (not observed lit) |
| 1 | `0x02` | **left turn** |
| 2 | `0x04` | **right turn** |
| 3 | `0x08` | rear fog |
| 4 | `0x10` | front fog |
| 5 | `0x20` | high beam |
| 6 | `0x40` | low beam |
| 7 | `0x80` | sidelights (not observed lit) |

The cluster **mirrors** the state; it does not blink by itself. A real BSI
toggles the bit at ~1.5 Hz (and `BLINKERS_STATUS` in `0x0F6`).
`psa_feed.py --blink left|right|hazard` does this toggling (`--blink-rate HZ`,
`0` = steady on).

The direct LED actuator tests `30 09` / `30 0A` (LH/RH indicator LED) are
X250-only and are rejected on T7 with `7F 30 12`.

### `0x128` byte 7 — gear display

The high nibble is `GEAR_POSITION_TO_DISPLAY`: `0` P, `1` R, `2` N, `3` D,
then specific gears (`0x09` 1st, `0x08` 2nd … `0x04` 6th, `0x0C` 7th),
`0x0B` blank. The low nibble holds `DRIVE_GEAR` (bits 3-1) and
`CURRENT_GEAR_BLINK` (bit 0). Byte 8 carries `GEARBOX_TYPE` (bits 1-0) and
`GEARBOX_MODE` (bits 6-4).

`psa_feed.py --gear P|R|N|D|1..7` sets it directly. `ets2_bridge.py` derives
P (park brake at standstill), R (negative gear), N (gear 0) and D (forward);
manual gearboxes show the gear number instead.

### `0x1A8` — cruise control, speed limiter, partial trip (verified)

`0x1A8` controls the trip and speed regulator display on the cluster's LCD:
* Byte 1 bits 7-6 (`FONCT_ACT_LVV_RVV`): `0b00` Off, `0b01` Cruise control (RVV), `0b10` Speed limiter (LVV).
* Byte 1 bits 5-3 (`ETAT_FONCT_LVV_RVV`): `0b001` Active.
* Bytes 2-3: Speed setpoint in `0.01 km/h` big-endian (e.g. `90 km/h` = `9000` = `0x2328`).
* Bytes 6-8: Partial trip odometer (`ODOMETER_PARTIAL`), `0.001 km` / bit (e.g. `123.4 km` = `123400` = `0x01E208`).

Sending `0x1A8` wakes the LCD controller: the top-left labels ("CRUISE", "LIMIT") and the top-right trip mileage appear. Without `0x1A8`, the trip and cruise segments remain completely blank or dashed out (`---.-`).

### Gear and shift arrow indicator status (tested, unsupported by hardware/firmware)

The 308 T7 segment LCD glass has dedicated physical segment silhouettes for:
```
Top row: [cruise/limit indicator] [gear digit with up/down arrows] [trip mileage]
Bot row: [cruise/limit speed]     [spanner icon]                   [odometer]
```
However, the gear digit and shift arrows remained unlit across all tested combinations:
* **Diagnostic actuator test `30 8B` (`GEARBOX_DISPLAY`):** explicitly rejected with `7F 30 12` (*subfunctionNotSupported / invalidLinkId*), whereas speedometer (`0x80`), tachometer (`0x81`), lamps (`0x93`), and general LCD screen (`0x8A`) all succeed (`70 xx 00`).
* **Telecoding block `21 A0`:** returns `0C 19 00 00 00` (manual petrol spec). In this cluster variant's firmware (`T7_V22`, part `9665107480`), there is no gearbox configuration bit in `0xA0` or `0xB2`.
* **CAN framing tests:**
  * `0x128` bytes 7 & 8 (AEE2004 format): tested all combinations of `GEAR_POSITION_TO_DISPLAY` (P, R, N, D, gears 1–6), `GEARBOX_TYPE` (BVA `0x00`, BVM `0x01`, BVMP `0x02`), and `GEAR_SHIFT_ARROW` (up `0x04`, down `0x08`, both `0x0C`).
  * `0x128` bytes 2 & 3 (AEE2010 format): tested; triggered warning telltales (ESP, Doors, STOP) confirming AEE2004 telltale layout.
  * `0x126` byte 2 (`PARKING_AID_COMMAND` gear nibble): tested, cluster does not listen to `0x126`.
  * `0x168` byte 5 (`CURRENT_GEAR_DRIVE`): tested, did not trigger any LCD change.
  * `0x1A8` bytes 4 & 5 (unused gap between cruise speed and trip): tested values `0x00`–`0xFF` with gear digits and arrow flags; no effect on gear segments.

**Conclusion:** On cluster `9665107480` (manual transmission factory fit), the gear/GSI segment driver is disabled in the cluster microcontroller firmware (or lacks drive traces on the board). In factory AEE2004 308 models, automatic gearbox indication was primarily delegated to the dot-matrix cluster (`MATT`) or specific automatic-coded clusters.

### `0x128` bytes 1-2 — warning telltales (verified)

| Signal | Position | Icon |
|---|---|---|
| `LOW_FUEL` | byte 1 bit 4 | low fuel (steady; the `0x168` blink request did not change it) |
| `PARKING_BRAKES` | byte 1 bit 5 | handbrake |
| `PREHEAT` | byte 1 bit 2 | glow plug |
| `DOORS_1` / `DOORS_2` | byte 2 bits 4 / 3 | door open (both bits light it) |
| `STOP` | byte 2 bit 6 | STOP |
| `ESP_DESACTIVED` | byte 3 bit 4 | ESP off (lamp on) |
| `ESP_BLINK` | byte 3 bit 3 | ESP active (blinking) |
| `FRONT_LEFT_SEATBELT` | byte 1 bit 6 | seatbelt reminder |

`PASSENGER_AIRBAG` (byte 1 bit 7) and `FRONT_PASSENGER_PROTECTION` (byte 3 bit 2)
did not light anything, and combining them with `0x2E1` `PASSENGER_AIRBAG_STATUS`
(`1` / `3` / `0`) did not either — the cluster's own `0x217`
`AIRBAG_INHIBITION_STATUS` never changed. It also does not light during the full
lamp test, so **this cluster has no passenger-airbag-off LED** (it lives in the
roof/centre console on T7).

### `0x168` — warning lamps

| Signal | Position | Icon |
|---|---|---|
| `OIL_TEMPERATURE_ALERT` | byte 1 bit 6 | oil (blinks) |
| `COOLANT_TEMPERATURE_ALERT` | byte 1 bit 7 | high coolant temperature |
| `OIL_PRESSURE_ALERT` | byte 1 bit 3 | oil pressure |
| `EOBD_FAULT` | byte 4 bit 1 | check engine (MIL) |
| `DIESEL_WATER_FAULT` | byte 4 bit 0 | "drops" (water in diesel) |
| `ABS_FAULT` | byte 4 bit 5 | ABS |
| `ASR_FAULT` | byte 4 bit 4 | ESP (fault) |
| `BATTERY_FAULT` | byte 5 bit 2 | battery |
| `SAFETY_FAULT` | byte 5 bit 5 | airbag |

Bits that lit nothing on this cluster: `ALTERNATOR_FAULT` (byte 5 bit 1 — no
alternator icon), `ENGINE_FAULT` (byte 6 bit 0) and `ENGINE_FAULT_BLINK`
(byte 7 bit 2), plus the coolant / oil / brake level alerts (byte 1 bits 5 / 4 / 2).

Windscreen washer level exists only on LS.CAR (`0x099` byte 1 bit 5), which this
cluster does not listen to, so it cannot be driven from LS.CONF.

## Verified behaviour

* **Fuel gauge** follows `0x161` byte 4 (percent).
* **Coolant gauge** follows `0x0F6` byte 2 (+40).
* **Tachometer** follows `0x0B6` bytes 1-2 (verified with a 0-6000 rpm ramp).
* **Speedometer** follows `0x0B6` bytes 3-4 (verified with a 0-120 km/h ramp).
* **Turn arrows** follow `0x128` byte 5: bit1 = left, bit2 = right, both = hazard
  (verified by alternating `0x02`/`0x04` across 5 consecutive windows, then by
  blinking left / right / hazard / off at 1.5 Hz).
* **Low fuel** icon: `0x128` byte 1 bit 4 (steady).
* **Handbrake** icon: `0x128` byte 1 bit 5.
* **STOP** icon: `0x128` byte 2 bit 6.
* **"Drops"** icon: `0x168` byte 4 bit 0 (`DIESEL_WATER_FAULT`).
* **Battery** icon: `0x168` byte 5 bit 2 (`BATTERY_FAULT`).
* **Oil pressure** icon: `0x168` byte 1 bit 3.
* **Oil** icon (blinks): `0x168` byte 1 bit 6 (`OIL_TEMPERATURE_ALERT`).
* **High coolant temperature** lamp: `0x168` byte 1 bit 7 (`COOLANT_TEMPERATURE_ALERT`).
* **Check engine** (MIL): `0x168` byte 4 bit 1 (`EOBD_FAULT`).
* **Door open** icon: `0x128` byte 2 bit 4 or bit 3 (`DOORS_1`/`DOORS_2`).
* **Glow plug** icon: `0x128` byte 1 bit 2 (`PREHEAT`).
* **Seatbelt** icon: `0x128` byte 1 bit 6 (`FRONT_LEFT_SEATBELT`); the passenger
  bit (bit 1) and the blink bits lit nothing.
* **ABS** icon: `0x168` byte 4 bit 5 (`ABS_FAULT`).
* **ESP** icon: `0x168` byte 4 bit 4 (fault), `0x128` byte 3 bit 4 (off),
  `0x128` byte 3 bit 3 (active/blinking).
* **Airbag** icon: `0x168` byte 5 bit 5 (`SAFETY_FAULT`).
* **Passenger airbag off**: not found yet — `0x128` byte 1 bit 7 and byte 3 bit 2,
  with and without `0x2E1`, all lit nothing.
* Feeding frames clears `COM_LOSS_FAULT` (`0x21/0x25` → `0x01/0x05`).
* With every input frame present: no COM_LOSS, no degraded mode, no `ABSENT_CMB`.
* Cluster ACKs our frames; `can0` stays `ERROR-ACTIVE`.

### Root cause of the "needles don't move" episode

Not CAN at all: both needles were **mechanically binding**. Once freed (and the
cluster power-cycled), the tach and speedo followed `0x0B6` exactly as specified.
Everything else (encoding, security bits, cadence) was already correct.

Note: `SPEED_DISPLAYED_ON_CMB` (`0x217` byte 6) stays `0xFF` even while the
speedometer works correctly, so it is **not** a usable speed oracle.

The diagnostic actuator tests (`30 80` / `30 81`) were the tool that proved the
mechanism was the problem, not the data path.

### Supervision probe result

| Frame removed | Effect on the cluster |
|---|---|
| `0x036` | `COM_LOSS_FAULT` set |
| `0x128` | `FUNCTIONAL_DEGRADED_MODE` set |
| `0x0B6`, `0x0F6`, `0x161`, `0x168` | no observable change |

### Normal boot behaviour

For ~5.45 s after power-on the cluster sends `0x257` in a 3× burst and flips
`0x217` byte 2 between `0x40`/`0x80`. This is startup, not a wake input.

## Diagnostics (CMB)

ISO-TP on LS.CONF, **request `0x75F` / response `0x65F`** (cabin rule:
`0x740 + code` / `0x640 + code`, CMB code `0x1F`).

```text
10 C0        open PSA diagnostic session   -> 50 C0
3E           tester present, ~1 Hz
10 81        close session                 -> 50 81
17 FF 00     read fault codes              -> 57 <count> [code status]...
14 FF 00     clear fault codes
21 <LID>     read data by local identifier -> 61 <LID> data...
30 <LID> <ctrl> <value16>   input/output control (actuator test)
31 <RID>     start routine
3B <LID> ... write data by local identifier
```

Measured: `10 C0` → `50 C0`, `17 FF 00` → `57 00` (**no stored faults**).

### Actuator tests

Requests must be exactly 5 bytes: `30 <LID> <ctrl> 00 00`. Shorter requests are
rejected with `7F 30 12` (invalid format).

| LID | Actuator | Result |
|---|---|---|
| `0x80` | SPEEDOMETER | `70 80 01` control in progress |
| `0x81` | TACHOMETER | `70 81 01` control in progress |
| `0x83` | COOLANT_TEMPERATURE_GAUGE | rejected `7F 30 12` so far |
| `0x72` | FUEL_GAUGE | rejected (variant-gated: I3/J3/X250 only) |
| `0x90` | RESETTING_ALL_STEPPER_MOTORS | rejected so far (needs longer params) |

Gotchas found the hard way:

* **One actuator test at a time.** Starting a second LID in the same session
  returns `7F 30 22` (conditionsNotCorrect). Reopen `10 C0` between tests.
* Control byte `0x07` is rejected on T7 LIDs `0x80`/`0x81`; only `0x00` was accepted.
* `0x49F` fault event seen while feeding decodes to fault code `0x7150`.

## Tools

| File | Purpose |
|---|---|
| `can_up.sh` | link configuration (run with sudo) |
| `psa_feed.py` | plays realistic BSI/vehicle frames, prints cluster reactions |
| `cmb_diag.py` | UDS/KWP over raw ISO-TP diagnostics + actuator tests |
| `can_send.py` | single periodic frame sender |
| `psa_frames.py` | shared frame builder + UDP state-packet codec |
| `ets2_bridge.py` | ETS2/Funbit telemetry → UDP state packets |
| `udp_to_can.py` | UDP state packets → SocketCAN (bench stand-in for ESP32) |

```bash
# feed the cluster and watch its reactions
python3 psa_feed.py 30 --rpm 3000 --speed 100 --fuel 60 --coolant 85
python3 psa_feed.py 46 --ramp 0,1500,3000,4500,6000,0 --ramp-step 8   # sweep tach
python3 psa_feed.py 46 --rpm 3000 --speed-ramp 0,30,60,90,120,0      # sweep speedo
python3 psa_feed.py 30 --blink left   # left arrow, 1.5 Hz
python3 psa_feed.py 30 --blink hazard --blink-rate 2
python3 psa_feed.py 24 --blink-ramp left,right,hazard,off --ramp-step 6
python3 psa_feed.py 30 --bits 128.1.4         # low fuel icon
python3 psa_feed.py 30 --bits 128.1.5,168.4.0 # handbrake + drops
python3 psa_feed.py 15 --gear R       # gear display: R
python3 psa_feed.py --lamps          # force telltale/lamp test
python3 psa_feed.py 10 --all-lamps   # light every telltale (0x128) + warning lamp

# diagnostics
python3 cmb_diag.py dtc
python3 cmb_diag.py run 80           # speedometer actuator test, ~7 s
python3 cmb_diag.py run 81           # tachometer actuator test, ~7 s
python3 cmb_diag.py raw 10 C0
python3 cmb_diag.py needle 81 0x4000 # raw ioctl (ctrl 0x07 — rejected on T7)
```

## Remote feed (ETS2 over WiFi)

Two stages: a PC polls the game and sends a compact UDP state packet; the CAN
node owns the bus timing.

```text
ETS2 + Funbit telemetry plugin
  -> ets2_bridge.py (PC)      UDP :5555
  -> udp_to_can.py (bench) or ESP32 firmware
  -> can0 -> cluster
```

* State packet v1: magic `PSC1`, sequence, then one record per frame
  (`can_id`, `dlc`, 8 bytes); see `psa_frames.encode_state`.
* The receiver replays frames at `PERIODS`, bumps the `0x0B6` rolling counters,
  holds the last state when packets stop, and after 5 s falls back to idle
  (rpm/speed 0, ignition off, lights off). `0x036`/`0x128` keep flowing, so the
  cluster does not raise COM_LOSS or degraded mode.
* Planned ESP32 mDNS service: `_psacmb._udp.local.`, UDP port `5555`.

Bench test without CAN hardware:

```bash
python3 udp_to_can.py --dry-run
python3 ets2_bridge.py --file examples/ets2_telemetry_sample.json
```

With the cluster attached:

```bash
python3 udp_to_can.py --iface can0
python3 ets2_bridge.py --dest <receiver-ip>:5555
```

### Direct USB-CAN on Windows or Linux (`ets2_to_can.py`)

If the cluster is connected directly to the PC via a USB-CAN adapter (such as
candleLight / `gs_usb`), no UDP hop or second node is needed. `ets2_to_can.py`
reads Funbit's telemetry server and streams straight to the CAN bus via `python-can`:

1. On Windows, assign the **WinUSB** driver to your candleLight adapter using [Zadig](https://zadig.akeo.ie/).
2. Install Python dependencies:
   ```cmd
   pip install python-can libusb pyusb
   ```
3. Run directly:
   ```cmd
   # Windows (gs_usb):
   python ets2_to_can.py --interface gs_usb --channel 0 --bitrate 125000

   # Linux (SocketCAN):
   python3 ets2_to_can.py --interface socketcan --channel can0
   ```

Funbit field names vary between ETS2 versions; `ets2_bridge.py --dump` prints
the live JSON so the mapping can be checked.

## Open questions

* None blocking: all four gauges are driven correctly over CAN.
* The cluster's needle behaviour after a power cycle (self-test sweep) was not
  measured in detail; a binding needle gives a false "dead gauge".

## References

* `prototux/PSA-RE` — PSA frame + diagnostic database (authoritative).
  Clone on demand: `git clone --depth 1 https://github.com/prototux/PSA-RE`.
  Key paths: `buses/AEE2004.ev/LS.CONF/`, `diag/AEE2004.ev/CMB/CLUSTER/`,
  `cars/T7.yml`, `nodes/AEE2004.ev.yml`.
* `ufnalski/peugeot_207_ipc_barebone` — 207 IPC feed code (13-bit rpm layout).
* `ufnalski/peugeot_308_t9_cluster_g431kb` — T9 cluster feeds, same frame IDs.
