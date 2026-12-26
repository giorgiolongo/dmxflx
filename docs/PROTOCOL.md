# AlphaTheta DDJ-FLX10 USB HID DMX512 Protocol

This document describes the USB topology and HID wire protocol used by the **AlphaTheta DDJ-FLX10** (`VID=0x2B73`, `PID=0x0041`) to drive its integrated 3-pin XLR **DMX OUT** port.

---

## 1. USB Device Overview

- **Vendor:** AlphaTheta Corporation (`0x2B73`)
- **Product:** DDJ-FLX10 (`0x0041`)
- **USB Speed:** USB 2.0 High-Speed (`480 Mb/s`, `bcdUSB=0x0200`)
- **Configurations:** 1 (`6` interfaces total; no CDC or `0xFF` Vendor-Specific interfaces)

| Interface | Class / SubClass / Protocol | Role | Endpoints |
|---:|---|---|---|
| 0 | `0x01 / 0x01 / 0x20` | UAC 2.0 Audio Control | — |
| 1 | `0x01 / 0x02 / 0x20` | UAC 2.0 Audio Streaming OUT | `EP 0x01 OUT` Isochronous, 84 B |
| 2 | `0x01 / 0x02 / 0x20` | UAC 2.0 Audio Streaming IN | `EP 0x81 IN` Isochronous, 210 B |
| 3 | `0x01 / 0x01 / 0x00` | UAC 1.0 Audio Control (MIDI header) | — |
| 4 | `0x01 / 0x03 / 0x00` | USB MIDI Streaming | `EP 0x82 IN` Bulk 512 B, `EP 0x03 OUT` Bulk 512 B |
| **5** | **`0x03 / 0x00 / 0x00`** | **USB HID Vendor-Defined (Jog displays & DMX)** | **`EP 0x05 OUT` Interrupt 128 B (`bInterval=4`, 1 ms)**<br>`EP 0x84 IN` Interrupt 64 B (`bInterval=4`, 1 ms) |

---

## 2. Interface 5 HID Report Descriptor (52 bytes)

Raw bytes:
```
06 a0 ff 09 01 a1 01 09 02 a1 00 06 a1 ff 09 03 09 04
15 80 25 7f 35 ff 45 00 75 08 95 40 81 02 09 05 09 06
15 80 25 7f 35 ff 45 00 75 08 95 80 91 02 c0 c0
```

Decoded structure:
- **Usage Page:** `0xFFA0` (Vendor Defined), Usage `0x01` (Application) → Usage `0x02` (Physical)
- **Usage Page:** `0xFFA1` (Vendor Defined)
  - **Input Report** (unnumbered, Report ID `0`): **64 bytes** (`Report Size = 8`, `Report Count = 64`)
  - **Output Report** (unnumbered, Report ID `0`): **128 bytes** (`Report Size = 8`, `Report Count = 128`)
  - **Feature Reports:** none (`MaxFeatureReportSize = 0`)

### Platform Transport Note
- **macOS (`IOKit`):** call `IOHIDDeviceSetReport(dev, kIOHIDReportTypeOutput=1, reportID=0, buf, 128)` with the exact 128 wire bytes.
- **Cross-platform (`hidapi` / Windows `WriteFile`):** prepend a leading Report ID byte `0x00`, passing `129` bytes (`b"\x00" + report_128b`).

---

## 3. DMX512 Output Report Format

A full DMX512 frame consists of **513 bytes**:
```
dmx_stream = [0x00 (DMX Start Code), ch1, ch2, ..., ch512]
```

Because each HID Output Report holds **6 header bytes + 122 payload bytes = 128 bytes**, one complete DMX512 universe is sent as **5 consecutive HID Output Reports** (no checksum, no encryption, no keepalive handshake required):

### Header Layout (Wire Bytes `0..5`)

| Offset | Value | Field |
|---:|---|---|
| `0` | `0x00` | Reserved / fixed `0x00` |
| `1` | `0x3D` | Command ID (`61` = DMX universe chunk) |
| `2` | `0x01`..`0x05` | Chunk number (1-based) |
| `3` | `0x00` | Reserved / fixed `0x00` |
| `4` | `0x05` | Total chunks (`5`) |
| `5` | `0x00` | Reserved / fixed `0x00` |

### Payload Chunk Map (Wire Bytes `6..127`, 122 bytes each)

| Chunk (`byte[2]`) | Stream Offset | Wire Byte `6` | Remaining Payload (`bytes 7..127`) |
|---:|---|---|---|
| `1` (`0x01`) | `0..121` | `0x00` (DMX Start Code) | DMX channels `1..121` (121 bytes) |
| `2` (`0x02`) | `122..243` | DMX channel `122` | DMX channels `123..243` (121 bytes) |
| `3` (`0x03`) | `244..365` | DMX channel `244` | DMX channels `245..365` (121 bytes) |
| `4` (`0x04`) | `366..487` | DMX channel `366` | DMX channels `367..487` (121 bytes) |
| `5` (`0x05`) | `488..512` | DMX channel `488` | DMX channels `489..512` (24 bytes) + `97` zero-padding bytes |

### Timing Budget
At `bInterval = 4` (1 ms on USB 2.0 High-Speed), sending 5 Output Reports takes ~5 ms, comfortably supporting standard DMX512 refresh rates up to the physical 44 Hz DMX512 limit (`~22.7 ms` per universe).
