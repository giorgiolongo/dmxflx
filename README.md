# dmxflx

[![CI](https://github.com/giorgiolongo/dmxflx/actions/workflows/ci.yml/badge.svg)](https://github.com/giorgiolongo/dmxflx/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Art-Net (UDP 6454) → AlphaTheta DDJ-FLX10 USB HID DMX512 Bridge**

Drive the built-in 3-pin XLR **DMX OUT** port on the **AlphaTheta / Pioneer DJ DDJ-FLX10** directly from **QLC+**, **TouchDesigner**, **Resolume**, or any Art-Net lighting controller — **without opening rekordbox**.

> **Zero external dependencies on macOS** (uses native IOKit via `ctypes`, works with SIP enabled, no `sudo` required). Cross-platform Linux/Windows support via optional `hidapi` backend.

---

## Architecture

```
QLC+ / TouchDesigner / Resolume
        │  Art-Net (UDP 6454: OpDmx 0x5000 + OpPoll 0x2000)
        ▼
  dmxflx Art-Net Bridge
        │  5 × 128-byte USB HID Output Reports (40 Hz)
        ▼
AlphaTheta DDJ-FLX10 (VID 0x2B73, PID 0x0041, HID IF 5 / EP 0x05 OUT)
        │  DMX512 (3-pin XLR DMX OUT)
        ▼
  Lights / Lasers / Moving Heads
```

---

## Features

- **Zero dependencies on macOS** — communicates directly with macOS IOKit (`IOHIDManager` / `IOHIDDeviceSetReport`).
- **Art-Net auto-discovery** — answers `OpPoll` (`0x2000`) with a valid 239-byte `ArtPollReply` (`0x2100`) advertising `DDJ-FLX10 DMX`.
- **Full 512-channel DMX512 universe** — steady refresh loop (default `40 Hz`, configurable `1–44 Hz`).
- **Auto-reconnect** — recovers cleanly if the DDJ-FLX10 is unplugged and reconnected.
- **Safety blackout on exit** — sends an all-zero DMX frame on `Ctrl+C` / `SIGTERM` (configurable).
- **Standalone CLI tester** — set individual DMX channels from the terminal for quick hardware checks.
- **Cross-platform backend** — automatic fallback to `hidapi` on Linux/Windows (`pip install '.[hidapi]'`).

---

## Quick Start

Make sure **rekordbox is completely closed** (so it doesn't compete for DMX output on the HID interface).

### Run directly from source (no install required on macOS)

```bash
git clone https://github.com/giorgiolongo/dmxflx.git
cd dmxflx
python3 -m dmxflx --monitor
```

### Or install as CLI commands

```bash
# macOS (zero dependencies)
pip install .

# Linux / Windows (includes hidapi)
pip install '.[hidapi]'
```

Installed commands:
- `dmxflx-bridge` — start the Art-Net (UDP 6454) → FLX10 DMX bridge
- `dmxflx-send` — send manual DMX channel values for quick testing
- `dmxflx-inspect` — inspect DDJ-FLX10 USB descriptors via `libusb`

---

## Usage

### 1. Art-Net Bridge

```bash
# Default: listen on 0.0.0.0:6454, Art-Net Universe 0, 40 Hz, live terminal monitor
python3 -m dmxflx --monitor

# Forward a specific 15-bit Art-Net Port-Address (Net << 8 | SubNet << 4 | Universe)
python3 -m dmxflx --universe 1 --monitor

# Accept any incoming Art-Net universe
python3 -m dmxflx --any-universe --monitor

# Dry-run without hardware connected
python3 -m dmxflx --dry-run --monitor
```

<details>
<summary>All CLI options for <code>dmxflx-bridge</code> / <code>python3 -m dmxflx</code></summary>

| Flag | Default | Description |
|---|---|---|
| `--bind IP` | `0.0.0.0` | UDP bind address |
| `--port PORT` | `6454` | Art-Net UDP port |
| `--universe N` | `0` | 15-bit Art-Net Port-Address to forward |
| `--any-universe` | off | Forward `OpDmx` packets from any universe |
| `--fps RATE` | `40.0` | DMX refresh rate in Hz (`1`–`44`) |
| `--no-blackout-on-exit` | off | Skip sending all-zero DMX frame on exit |
| `--backend {auto,iokit,hidapi}` | `auto` | USB HID transport backend |
| `--dry-run` | off | Run Art-Net listener without opening USB HID |
| `-m`, `--monitor` | off | Live single-line status (RX/TX rates & active channels) |

</details>

### 2. Standalone Channel Tester

```bash
# Hold Ch 1 = 255, Ch 2 = 128 until Ctrl+C, then send blackout
python3 -m dmxflx.driver --set 1=255 2=128 --hold --blackout-on-exit

# Inspect the 5 raw 128-byte HID reports offline (no hardware required)
python3 -m dmxflx.driver --set 1=0xAA 2=0x55 3=0xFF --dump
```

### 3. Software Configuration

#### QLC+
1. Open **Inputs/Outputs** → select **Universe 1**.
2. Enable **Output** on **ArtNet** (`127.0.0.1` for local use, or your LAN interface).
3. Click the wrench icon to configure ArtNet: **`DDJ-FLX10 DMX`** appears automatically on **Art-Net Universe 0** (or set destination IP `127.0.0.1`, Universe `0` manually).

#### TouchDesigner
1. Drop a **DMX Out CHOP**.
2. Set **Interface** = `Art-Net`, **Network Address** = `127.0.0.1`, **Local Address** = `127.0.0.1`, **Net / Subnet / Universe** = `0 / 0 / 0`.
3. Feed up to 512 channels (`0`–`255`).

---

## Protocol Summary

The DDJ-FLX10 (`VID=0x2B73`, `PID=0x0041`) accepts DMX512 frames over **USB Interface 5** (Vendor-Defined HID, Usage Page `0xFFA0`, `EP 0x05 OUT`, 128-byte Output Report, 1 ms polling interval).

Each 513-byte DMX512 frame (`[0x00 Start Code, ch1..ch512]`) is split across **5 × 128-byte HID Output Reports**:

| Wire Byte | Value | Meaning |
|---:|---|---|
| `0` | `0x00` | Fixed |
| `1` | `0x3D` | DMX command ID (`61`) |
| `2` | `0x01`–`0x05` | 1-based chunk index |
| `3` | `0x00` | Fixed |
| `4` | `0x05` | Total chunk count (`5`) |
| `5` | `0x00` | Fixed |
| `6..127` | `122 bytes` | Slice of `[0x00, ch1..ch512]` (chunk 5 zero-padded) |

See [docs/PROTOCOL.md](docs/PROTOCOL.md) for the complete USB descriptor map, HID Report Descriptor breakdown, and chunk boundary table.

---

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## Safety & Disclaimer

- **Laser / Fixture Safety:** DMX fixtures and especially class 3B/4 show lasers can cause eye injury or hardware damage if driven with unexpected channel values. Always verify your fixture channel map and keep an emergency stop / interlock accessible.
- **Independent Project:** This project is an independent open-source interoperability driver and is not affiliated with, endorsed by, or supported by AlphaTheta Corporation or Pioneer DJ.

---

## License

[MIT](LICENSE)
