# dmxflx

[![CI](https://github.com/giorgiolongo/dmxflx/actions/workflows/ci.yml/badge.svg)](https://github.com/giorgiolongo/dmxflx/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Platform: macOS | Windows | Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey.svg)](#platform-support)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Art-Net (UDP 6454) → AlphaTheta DDJ-FLX10 USB HID DMX512 Bridge**

Drive the built-in 3-pin XLR **DMX OUT** port on the **AlphaTheta / Pioneer DJ DDJ-FLX10** directly from **QLC+ 5**, **QLC+ 4**, **TouchDesigner**, **Resolume**, or any Art-Net lighting controller — **without opening rekordbox** and **without keeping a terminal open**.

> **Zero external dependencies on both macOS and Windows** (native macOS Menu Bar app + native Windows System Tray app, both using OS APIs via `ctypes` — no `sudo`, no SIP changes, no third-party USB drivers required).

---

## Architecture

```
QLC+ 5 / TouchDesigner / Resolume
        │  Art-Net (UDP 6454: OpDmx 0x5000 + OpPoll 0x2000)
        ▼
  dmxflx Menu Bar / System Tray Bridge
        │  5 × 128-byte USB HID Output Reports (40 Hz)
        ▼
AlphaTheta DDJ-FLX10 (VID 0x2B73, PID 0x0041, HID IF 5 / EP 0x05 OUT)
        │  DMX512 (3-pin XLR DMX OUT)
        ▼
  Lights / Lasers / Moving Heads
```

---

## Menu Bar (macOS) & System Tray (Windows)

Run `dmxflx` completely in the background with **no Terminal / Console window** and an instant live status indicator:

- **🟢 Green (`🟢 DMX` on macOS / green dot in Windows tray):** DDJ-FLX10 connected **and** receiving Art-Net DMX traffic.
- **🟡 Yellow (`🟡 DMX` on macOS / amber dot in Windows tray):** DDJ-FLX10 connected and ready, waiting for QLC+ / TouchDesigner.
- **🔴 Red (`🔴 DMX` on macOS / red dot in Windows tray):** DDJ-FLX10 not detected (auto-reconnecting in the background).

Click the icon to see live **FPS**, **Art-Net pkt/s**, **active DMX channels**, switch between **Local (`127.0.0.1`)** and **Network (`0.0.0.0`)**, toggle **Any Universe / Universe 0**, trigger an instant **Blackout**, or **Quit**. Preferences are saved automatically.

---

## One-Step Setup (No Terminal Needed Afterwards)

Make sure **rekordbox is completely closed** before using DMX.

### macOS (Menu Bar App + Optional Auto-Start at Login)

Install `~/Applications/DMXFLX.app` (native `LSUIElement` menu bar app — no Dock icon, no Terminal window) and launch it immediately:

```bash
git clone https://github.com/giorgiolongo/dmxflx.git
cd dmxflx
python3 -m dmxflx.install --autostart --launch
```

Or simply double-click `scripts/install_macos.command`.
- Afterwards, launch **`DMXFLX`** anytime from **Spotlight** or `~/Applications/DMXFLX.app` (or let it start automatically at login).
- To uninstall app + auto-start: `python3 -m dmxflx.install --uninstall`.

### Windows (System Tray App + Optional Auto-Start at Login)

Runs console-less via Windows' built-in `pythonw.exe` / `pyw.exe` — zero terminal window, zero external packages:

```powershell
git clone https://github.com/giorgiolongo/dmxflx.git
cd dmxflx
.\scripts\install_windows.ps1 -Autostart -Desktop -Launch
```

Or double-click **`dmxflx_tray.pyw`** directly to launch in the bottom-right system tray immediately.
- Installs a **Start Menu** shortcut (`DMXFLX`), optional **Desktop** shortcut, and optional **Startup** auto-launch.
- If you install via `pip install .`, you also get a native console-less **`dmxflx-tray.exe`** command.
- To uninstall shortcuts + auto-start: `.\scripts\install_windows.ps1 -Uninstall`.

---

## Platform Support

| OS | Default HID Backend | Tray / Menu Bar | External Dependencies |
|---|---|---|---|
| **macOS** (Apple Silicon & Intel) | `iokit` | Native top Menu Bar (`NSStatusBar`) | **None** |
| **Windows** (10 / 11, x64 & x86) | `win32` | Native bottom-right Tray (`Shell_NotifyIconW`) | **None** |
| **Linux** | `hidapi` | CLI mode | `pip install '.[hidapi]'` |

---

## CLI Usage (Optional)

You can also run everything directly from the terminal:

```bash
# Menu bar / tray mode directly
python3 -m dmxflx.tray

# CLI bridge with live terminal monitor (same-machine loopback)
python3 -m dmxflx --bind 127.0.0.1 --any-universe --monitor

# CLI bridge listening on all LAN interfaces
python3 -m dmxflx --bind 0.0.0.0 --universe 0 --monitor

# Standalone channel tester (hold Ch 1=255, Ch 2=128 until Ctrl+C, then blackout)
python3 -m dmxflx.driver --set 1=255 2=128 --hold --blackout-on-exit
```

Or install all commands (`dmxflx-tray`, `dmxflx-bridge`, `dmxflx-send`, `dmxflx-install`, `dmxflx-inspect`):
```bash
pip install .
```

<details>
<summary>All CLI options for <code>dmxflx-bridge</code> / <code>python3 -m dmxflx</code></summary>

| Flag | Default | Description |
|---|---|---|
| `--bind IP` | `0.0.0.0` | UDP bind address (`127.0.0.1` recommended for local same-machine routing; default in tray mode) |
| `--port PORT` | `6454` | Art-Net UDP port |
| `--universe N` | `0` | 15-bit Art-Net Port-Address to forward (`Net << 8 \| SubNet << 4 \| Uni`) |
| `--any-universe` | off | Forward `OpDmx` packets from any universe (default in tray mode) |
| `--fps RATE` | `40.0` | DMX refresh rate in Hz (`1`–`44`) |
| `--no-blackout-on-exit` | off | Skip sending all-zero DMX frame on exit |
| `--backend {auto,iokit,win32,hidapi}` | `auto` | USB HID transport backend |
| `--dry-run` | off | Run Art-Net listener without opening USB HID |
| `-m`, `--monitor` | off | Live single-line status (RX/TX rates & active channels) |

</details>

---

## Software Setup Guides

### QLC+ 5 (macOS & Windows — same machine)

> **Why `127.0.0.1` matters:** QLC+ 5 also binds wildcard `*:6454`. Binding `dmxflx` explicitly to `127.0.0.1` (the default in tray mode) ensures the OS delivers local unicast Art-Net packets to `dmxflx` instead of looping them back into QLC+ 5.

1. Make sure **DMXFLX** is running in your menu bar / system tray (showing **🟡** or **🟢**).
2. In **QLC+ 5**, open the **Inputs / Outputs** view (connector/cable icon in the top bar).
3. In the right-hand plugin panel, expand **ArtNet** and locate the **`127.0.0.1`** interface.
4. **Drag** the **ArtNet `127.0.0.1`** line onto the right (**Output**) side of the **Universe 1** block so a connection wire appears.
5. Click the **gear icon** on the connected ArtNet output line and set:
   - **Output IP address:** `127.0.0.1` *(avoid `127.255.255.255` broadcast on loopback, especially on macOS)*
   - **ArtNet Universe:** `0`
   - **Transmission Mode:** `Full`
6. Open **Simple Desk** (or **Fixtures**) and move a fader — the menu bar / tray icon immediately turns **🟢 Green** and your DMX fixture responds.

*(Tip: if your firewall blocks loopback Art-Net, switch `dmxflx` to **Network (`0.0.0.0`)** from the tray menu and use your machine's LAN IP in QLC+ 5.)*

### QLC+ 4
1. Open **Inputs/Outputs** → select **Universe 1**.
2. Check **Output** on **ArtNet (`127.0.0.1`)**.
3. Open ArtNet plugin settings (wrench icon): set **Output IP** to `127.0.0.1`, **ArtNet Universe** to `0`, and **Transmission Mode** to `Full`.

### TouchDesigner
1. Drop a **DMX Out CHOP**.
2. Set **Interface** = `Art-Net`, **Network Address** = `127.0.0.1`, **Local Address** = `127.0.0.1`, **Net / Subnet / Universe** = `0 / 0 / 0`.
3. Feed up to 512 channels (`0`–`255`).

### Linux udev Rule (optional, for non-root access)
Create `/etc/udev/rules.d/99-ddj-flx10.rules`:
```udev
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="2b73", ATTRS{idProduct}=="0041", MODE="0666"
```
Then reload with `sudo udevadm control --reload-rules && sudo udevadm trigger`.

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
python3 -W error -m unittest discover -s tests -v
```

---

## Safety & Disclaimer

- **Laser / Fixture Safety:** DMX fixtures and especially class 3B/4 show lasers can cause eye injury or hardware damage if driven with unexpected channel values. Always verify your fixture channel map and keep an emergency stop / interlock accessible.
- **Independent Project:** This project is an independent open-source interoperability driver and is not affiliated with, endorsed by, or supported by AlphaTheta Corporation or Pioneer DJ.

---

## License

[MIT](LICENSE)
