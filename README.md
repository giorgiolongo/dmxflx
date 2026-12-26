# dmxflx

[![CI](https://github.com/giorgiolongo/dmxflx/actions/workflows/ci.yml/badge.svg)](https://github.com/giorgiolongo/dmxflx/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Platform: macOS | Windows | Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey.svg)](#platform-support)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Art-Net (UDP 6454) → AlphaTheta DDJ-FLX10 USB HID DMX512 Bridge**

Drive the built-in 3-pin XLR **DMX OUT** port on the **AlphaTheta / Pioneer DJ DDJ-FLX10** directly from **QLC+ 5**, **QLC+ 4**, **TouchDesigner**, **Resolume**, or any Art-Net lighting controller — **without opening rekordbox**.

> **Zero external dependencies on both macOS and Windows** (uses native macOS IOKit and native Windows Win32 HID via `ctypes` — no `sudo`, no SIP changes, no third-party USB drivers required).

---

## Architecture

```
QLC+ 5 / TouchDesigner / Resolume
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

## Platform Support

| OS | Default Backend | External Dependencies | Notes |
|---|---|---|---|
| **macOS** (Apple Silicon & Intel) | `iokit` | **None** | Uses native `IOKit.framework`; works with SIP enabled, no `sudo`. |
| **Windows** (10 / 11, x64 & x86) | `win32` | **None** | Uses native `setupapi.dll` + `hid.dll` + `kernel32.dll` (`WriteFile`) over Windows' inbox `hidusb.sys` driver. |
| **Linux** | `hidapi` | `pip install '.[hidapi]'` | Add a udev rule for `2b73:0041` for non-root access (see below). |

You can override the backend on any OS with `--backend {auto,iokit,win32,hidapi}`.

---

## Features

- **Zero dependencies on macOS & Windows** — pure Python stdlib + `ctypes`.
- **Art-Net auto-discovery** — answers `OpPoll` (`0x2000`) with a valid 239-byte `ArtPollReply` (`0x2100`) advertising `DDJ-FLX10 DMX`.
- **Full 512-channel DMX512 universe** — steady refresh loop (default `40 Hz`, configurable `1–44 Hz`).
- **Auto-reconnect** — recovers cleanly if the DDJ-FLX10 is unplugged and reconnected.
- **Safety blackout on exit** — sends an all-zero DMX frame on `Ctrl+C` / `SIGTERM` (configurable).
- **Standalone CLI tester** — set individual DMX channels from the terminal for quick hardware checks.

---

## Quick Start

Make sure **rekordbox is completely closed** (so it doesn't compete for DMX output on the HID interface).

### Run directly from source (zero install on macOS & Windows)

**macOS:**
```bash
git clone https://github.com/giorgiolongo/dmxflx.git
cd dmxflx
python3 -m dmxflx --bind 127.0.0.1 --any-universe --monitor
```

**Windows (PowerShell / Command Prompt):**
```powershell
git clone https://github.com/giorgiolongo/dmxflx.git
cd dmxflx
py -m dmxflx --bind 127.0.0.1 --any-universe --monitor
```

### Or install as CLI commands

```bash
# macOS / Windows (zero dependencies)
pip install .

# Linux (includes hidapi)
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
# Recommended when QLC+ / TouchDesigner runs on the SAME machine (loopback):
python3 -m dmxflx --bind 127.0.0.1 --any-universe --monitor

# Listen on all interfaces (e.g. receiving Art-Net from another computer on LAN):
python3 -m dmxflx --bind 0.0.0.0 --universe 0 --monitor

# Dry-run without hardware connected:
python3 -m dmxflx --dry-run --monitor
```

<details>
<summary>All CLI options for <code>dmxflx-bridge</code> / <code>python3 -m dmxflx</code></summary>

| Flag | Default | Description |
|---|---|---|
| `--bind IP` | `0.0.0.0` | UDP bind address (use `127.0.0.1` for local same-machine routing) |
| `--port PORT` | `6454` | Art-Net UDP port |
| `--universe N` | `0` | 15-bit Art-Net Port-Address to forward (`Net << 8 \| SubNet << 4 \| Uni`) |
| `--any-universe` | off | Forward `OpDmx` packets from any universe |
| `--fps RATE` | `40.0` | DMX refresh rate in Hz (`1`–`44`) |
| `--no-blackout-on-exit` | off | Skip sending all-zero DMX frame on exit |
| `--backend {auto,iokit,win32,hidapi}` | `auto` | USB HID transport backend |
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

*(On Windows, replace `python3` with `py` or `python`.)*

---

## Software Setup Guides

### QLC+ 5 (macOS & Windows — same machine)

> **Why `--bind 127.0.0.1` matters:** QLC+ 5 also binds wildcard `*:6454`. Binding `dmxflx` explicitly to `127.0.0.1` ensures the OS delivers local unicast Art-Net packets to `dmxflx` instead of looping them back into QLC+ 5.

1. **Start the bridge first:**
   ```bash
   python3 -m dmxflx --bind 127.0.0.1 --any-universe --monitor
   ```
   *(On Windows: `py -m dmxflx --bind 127.0.0.1 --any-universe --monitor`)*
2. In **QLC+ 5**, open the **Inputs / Outputs** view (connector/cable icon in the top bar).
3. In the right-hand plugin panel, expand **ArtNet** and locate the **`127.0.0.1`** interface.
4. **Drag** the **ArtNet `127.0.0.1`** line onto the right (**Output**) side of the **Universe 1** block so a connection wire appears.
5. Click the **gear icon** on the connected ArtNet output line and set:
   - **Output IP address:** `127.0.0.1` *(important: avoid `127.255.255.255` broadcast on loopback, especially on macOS)*
   - **ArtNet Universe:** `0`
   - **Transmission Mode:** `Full`
6. Open **Simple Desk** (or **Fixtures**) and move a fader — the bridge terminal should immediately show `ArtNet RX: 40 pkt/s` and active channel values (`Ch: 1:255 ...`).

*(Tip: if your firewall or OS blocks loopback Art-Net, bind both QLC+ 5 and `dmxflx` to your machine's local LAN/Wi-Fi IP instead, e.g. `--bind 192.168.x.x` and Output IP `192.168.x.x`.)*

### QLC+ 4
1. Open **Inputs/Outputs** → select **Universe 1**.
2. Check **Output** on **ArtNet (`127.0.0.1`)**.
3. Open the ArtNet plugin settings (wrench icon), set **Output IP** to `127.0.0.1`, **ArtNet Universe** to `0`, and **Transmission Mode** to `Full`.

### TouchDesigner
1. Drop a **DMX Out CHOP**.
2. Set **Interface** = `Art-Net`, **Network Address** = `127.0.0.1`, **Local Address** = `127.0.0.1`, **Net / Subnet / Universe** = `0 / 0 / 0`.
3. Feed up to 512 channels (`0`–`255`).

### Linux udev Rule (optional, for non-root access)
Create `/etc/udev/rules.d/99-ddj-flx10.rules`:
```udev
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="2b73", ATTRS{idProduct}=="0041", MODE="0666"
```
Then reload rules with `sudo udevadm control --reload-rules && sudo udevadm trigger`.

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
