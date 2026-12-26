#!/usr/bin/env python3
"""Standalone USB HID DMX512 driver for the AlphaTheta DDJ-FLX10.

Transport backends:
  - ``iokit`` (default on macOS): calls IOKit's ``IOHIDManager`` /
    ``IOHIDDeviceSetReport`` directly via ``ctypes`` (zero external dependencies).
  - ``hidapi`` (default on Linux/Windows, optional on macOS): uses ``hidapi``
    (``pip install dmxflx[hidapi]``).
"""

from __future__ import annotations

import argparse
import ctypes
import platform
import signal
import sys
import time
from typing import Iterable

VID_ALPHATHETA = 0x2B73
PID_DDJ_FLX10 = 0x0041
HID_USAGE_PAGE = 0xFFA0

REPORT_SIZE = 128          # EP 0x05 OUT MaxOutputReportSize (no Report ID on wire)
HEADER_SIZE = 6            # Wire bytes 0..5: 00 3D <chunk 1..5> 00 05 00
CHUNK_PAYLOAD_SIZE = 122   # Wire bytes 6..127 (128 - 6)
DMX_CMD_ID = 0x3D          # 61
NUM_CHUNKS = 5             # ceil((1 start code + 512 channels) / 122) = 5

# macOS CoreFoundation / IOKit constants
_kCFStringEncodingUTF8 = 0x08000100
_kCFNumberSInt32Type = 3
_kIOHIDOptionsTypeNone = 0
_kIOHIDReportTypeOutput = 1
_kIOReturnSuccess = 0


def build_dmx_reports(universe: bytes | bytearray) -> list[bytes]:
    """Encode a 512-channel DMX universe into 5 x 128-byte DDJ-FLX10 HID reports.

    Wire format (per 128-byte Output Report, Report ID 0):
      - Bytes 0..5 (header): ``[0x00, 0x3D, chunk_num (1..5), 0x00, 0x05, 0x00]``
      - Bytes 6..127 (122-byte payload): consecutive slices of the 513-byte
        DMX512 frame ``[0x00 (Start Code), ch1, ch2, ..., ch512]``, zero-padded
        to 122 bytes in chunk 5.
    """
    if len(universe) != 512:
        raise ValueError(f"DMX universe must be 512 bytes, got {len(universe)}")

    dmx_stream = b"\x00" + bytes(universe)
    reports: list[bytes] = []

    for chunk_idx in range(NUM_CHUNKS):
        start = chunk_idx * CHUNK_PAYLOAD_SIZE
        payload = dmx_stream[start : start + CHUNK_PAYLOAD_SIZE]
        if len(payload) < CHUNK_PAYLOAD_SIZE:
            payload = payload + bytes(CHUNK_PAYLOAD_SIZE - len(payload))
        header = bytes([0x00, DMX_CMD_ID, chunk_idx + 1, 0x00, NUM_CHUNKS, 0x00])
        pkt = header + payload
        assert len(pkt) == REPORT_SIZE
        reports.append(pkt)

    return reports


class _IOKitBackend:
    """Zero-dependency macOS IOKit HID backend via ctypes."""

    def __init__(self, vid: int, pid: int) -> None:
        self.vid = vid
        self.pid = pid
        self.cf = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
        )
        self.iokit = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/IOKit.framework/IOKit"
        )
        self._bind_signatures()
        self._mgr: ctypes.c_void_p | None = None
        self._dev: ctypes.c_void_p | None = None

    def _bind_signatures(self) -> None:
        self.cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self.cf.CFStringCreateWithCString.restype = ctypes.c_void_p

        self.cf.CFNumberCreate.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
        self.cf.CFNumberCreate.restype = ctypes.c_void_p

        self.cf.CFDictionaryCreateMutable.argtypes = [
            ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p
        ]
        self.cf.CFDictionaryCreateMutable.restype = ctypes.c_void_p

        self.cf.CFDictionarySetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        self.cf.CFDictionarySetValue.restype = None

        self.cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
        self.cf.CFSetGetCount.restype = ctypes.c_long

        self.cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        self.cf.CFSetGetValues.restype = None

        self.cf.CFRelease.argtypes = [ctypes.c_void_p]
        self.cf.CFRelease.restype = None

        self.iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.iokit.IOHIDManagerCreate.restype = ctypes.c_void_p

        self.iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.iokit.IOHIDManagerSetDeviceMatching.restype = None

        self.iokit.IOHIDManagerOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.iokit.IOHIDManagerOpen.restype = ctypes.c_int32

        self.iokit.IOHIDManagerClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.iokit.IOHIDManagerClose.restype = ctypes.c_int32

        self.iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
        self.iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p

        self.iokit.IOHIDDeviceOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.iokit.IOHIDDeviceOpen.restype = ctypes.c_int32

        self.iokit.IOHIDDeviceClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.iokit.IOHIDDeviceClose.restype = ctypes.c_int32

        self.iokit.IOHIDDeviceSetReport.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_long,
            ctypes.c_char_p,
            ctypes.c_long,
        ]
        self.iokit.IOHIDDeviceSetReport.restype = ctypes.c_int32

        self._kCFTypeDictKeyCB = ctypes.c_void_p.in_dll(self.cf, "kCFTypeDictionaryKeyCallBacks")
        self._kCFTypeDictValCB = ctypes.c_void_p.in_dll(self.cf, "kCFTypeDictionaryValueCallBacks")

    def _cfstr(self, text: str) -> ctypes.c_void_p:
        return self.cf.CFStringCreateWithCString(None, text.encode("utf-8"), _kCFStringEncodingUTF8)

    def _cfint32(self, value: int) -> ctypes.c_void_p:
        v = ctypes.c_int32(value)
        return self.cf.CFNumberCreate(None, _kCFNumberSInt32Type, ctypes.byref(v))

    def open(self) -> None:
        mgr = self.iokit.IOHIDManagerCreate(None, _kIOHIDOptionsTypeNone)
        if not mgr:
            raise RuntimeError("IOHIDManagerCreate failed")
        self._mgr = mgr

        matching = self.cf.CFDictionaryCreateMutable(
            None,
            0,
            ctypes.byref(self._kCFTypeDictKeyCB),
            ctypes.byref(self._kCFTypeDictValCB),
        )
        k_vid, v_vid = self._cfstr("VendorID"), self._cfint32(self.vid)
        k_pid, v_pid = self._cfstr("ProductID"), self._cfint32(self.pid)
        k_up, v_up = self._cfstr("PrimaryUsagePage"), self._cfint32(HID_USAGE_PAGE)

        self.cf.CFDictionarySetValue(matching, k_vid, v_vid)
        self.cf.CFDictionarySetValue(matching, k_pid, v_pid)
        self.cf.CFDictionarySetValue(matching, k_up, v_up)
        self.iokit.IOHIDManagerSetDeviceMatching(mgr, matching)

        for obj in (matching, k_vid, v_vid, k_pid, v_pid, k_up, v_up):
            self.cf.CFRelease(obj)

        rc = self.iokit.IOHIDManagerOpen(mgr, _kIOHIDOptionsTypeNone)
        if rc != _kIOReturnSuccess:
            self.close()
            raise RuntimeError(f"IOHIDManagerOpen failed: 0x{rc & 0xFFFFFFFF:08x}")

        dev_set = self.iokit.IOHIDManagerCopyDevices(mgr)
        if not dev_set:
            self.close()
            raise RuntimeError(
                f"DDJ-FLX10 HID device (VID=0x{self.vid:04x}, PID=0x{self.pid:04x}) not found"
            )

        count = self.cf.CFSetGetCount(dev_set)
        if count <= 0:
            self.cf.CFRelease(dev_set)
            self.close()
            raise RuntimeError("No matching DDJ-FLX10 HID devices found")

        arr = (ctypes.c_void_p * count)()
        self.cf.CFSetGetValues(dev_set, arr)
        dev = arr[0]
        self.cf.CFRelease(dev_set)

        rc = self.iokit.IOHIDDeviceOpen(dev, _kIOHIDOptionsTypeNone)
        if rc != _kIOReturnSuccess:
            self.close()
            raise RuntimeError(f"IOHIDDeviceOpen failed: 0x{rc & 0xFFFFFFFF:08x}")

        self._dev = dev

    def close(self) -> None:
        if self._dev:
            self.iokit.IOHIDDeviceClose(self._dev, _kIOHIDOptionsTypeNone)
            self._dev = None
        if self._mgr:
            self.iokit.IOHIDManagerClose(self._mgr, _kIOHIDOptionsTypeNone)
            self.cf.CFRelease(self._mgr)
            self._mgr = None

    def write_report(self, report: bytes) -> None:
        if not self._dev:
            raise RuntimeError("Device is not open")
        rc = self.iokit.IOHIDDeviceSetReport(
            self._dev,
            _kIOHIDReportTypeOutput,
            0,
            report,
            len(report),
        )
        if rc != _kIOReturnSuccess:
            raise OSError(f"IOHIDDeviceSetReport failed: 0x{rc & 0xFFFFFFFF:08x}")


class _HidApiBackend:
    """Cross-platform hidapi backend (Linux/Windows/macOS, requires `pip install hidapi`)."""

    def __init__(self, vid: int, pid: int) -> None:
        self.vid = vid
        self.pid = pid
        self._dev = None

    def open(self) -> None:
        try:
            import hid  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "The 'hidapi' backend requires the hidapi package: pip install 'dmxflx[hidapi]'"
            ) from exc

        dev = hid.device()
        matches = [
            info
            for info in hid.enumerate(self.vid, self.pid)
            if info.get("usage_page") in (HID_USAGE_PAGE, 0)
        ]
        if matches and matches[0].get("path"):
            dev.open_path(matches[0]["path"])
        else:
            dev.open(self.vid, self.pid)
        self._dev = dev

    def close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            finally:
                self._dev = None

    def write_report(self, report: bytes) -> None:
        if self._dev is None:
            raise RuntimeError("Device is not open")
        # hidapi expects a leading Report ID byte (0x00 for unnumbered reports)
        written = self._dev.write(b"\x00" + report)
        if written < 0:
            raise OSError("hidapi write failed")


class FLX10DMX:
    """Direct USB HID DMX512 output driver for the AlphaTheta DDJ-FLX10."""

    def __init__(
        self,
        vid: int = VID_ALPHATHETA,
        pid: int = PID_DDJ_FLX10,
        backend: str = "auto",
    ) -> None:
        self.vid = vid
        self.pid = pid
        if backend == "auto":
            backend = "iokit" if platform.system() == "Darwin" else "hidapi"
        self.backend_name = backend
        if backend == "iokit":
            self._backend: _IOKitBackend | _HidApiBackend = _IOKitBackend(vid, pid)
        elif backend == "hidapi":
            self._backend = _HidApiBackend(vid, pid)
        else:
            raise ValueError(f"Unsupported backend: {backend!r} (use 'auto', 'iokit', or 'hidapi')")

    def open(self) -> None:
        self._backend.open()

    def close(self) -> None:
        self._backend.close()

    def __enter__(self) -> "FLX10DMX":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def send_raw_report(self, report: bytes) -> None:
        if len(report) != REPORT_SIZE:
            raise ValueError(f"Report must be {REPORT_SIZE} bytes, got {len(report)}")
        self._backend.write_report(report)

    def send_universe(self, universe: bytes | bytearray) -> None:
        for report in build_dmx_reports(universe):
            self.send_raw_report(report)

    def blackout(self) -> None:
        self.send_universe(bytes(512))


def parse_channel_assignments(items: Iterable[str]) -> bytearray:
    """Parse 1-based ``CH=VAL`` channel assignments into a 512-byte DMX universe."""
    universe = bytearray(512)
    for item in items:
        if "=" not in item:
            raise ValueError(f"Expected CH=VAL (1-based channel), got {item!r}")
        ch_s, val_s = item.split("=", 1)
        ch = int(ch_s, 0)
        val = int(val_s, 0)
        if not (1 <= ch <= 512):
            raise ValueError(f"Channel must be in 1..512, got {ch}")
        if not (0 <= val <= 255):
            raise ValueError(f"Value must be in 0..255, got {val}")
        universe[ch - 1] = val
    return universe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Standalone DDJ-FLX10 USB HID DMX512 CLI")
    parser.add_argument(
        "--set",
        nargs="*",
        default=[],
        metavar="CH=VAL",
        help="1-based DMX channel values, e.g. --set 1=170 2=85 3=255",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=30.0,
        help="Refresh rate in Hz when holding (default: 30)",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Seconds to transmit (0 = send once unless --hold is set)",
    )
    parser.add_argument(
        "--hold",
        action="store_true",
        help="Keep transmitting until Ctrl+C",
    )
    parser.add_argument(
        "--blackout-on-exit",
        action="store_true",
        help="Send an all-zero DMX frame on exit",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "iokit", "hidapi"),
        default="auto",
        help="USB HID backend (default: auto -> iokit on macOS, hidapi elsewhere)",
    )
    parser.add_argument(
        "--dump",
        action="store_true",
        help="Print hex dump of the 5 HID reports without opening hardware",
    )
    args = parser.parse_args(argv)

    universe = parse_channel_assignments(args.set)

    if args.dump:
        for idx, pkt in enumerate(build_dmx_reports(universe), 1):
            print(f"Chunk {idx}/5 ({len(pkt)}B): {pkt[:16].hex(' ')} ... {pkt[-8:].hex(' ')}")
        return 0

    stop = False

    def _on_signal(signum, frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    with FLX10DMX(backend=args.backend) as dmx:
        active = [(i + 1, v) for i, v in enumerate(universe) if v != 0]
        print(
            f"Opened DDJ-FLX10 HID interface ({dmx.backend_name}). "
            f"Active channels: {active or 'ALL ZERO'}"
        )

        if args.hold or args.duration > 0:
            interval = 1.0 / max(args.fps, 1.0)
            t_end = time.monotonic() + args.duration if args.duration > 0 else float("inf")
            frames = 0
            while not stop and time.monotonic() < t_end:
                dmx.send_universe(universe)
                frames += 1
                time.sleep(interval)
            print(f"Sent {frames} DMX frames.")
        else:
            dmx.send_universe(universe)
            print("Sent 1 DMX frame (5 x 128-byte HID Output Reports).")

        if args.blackout_on_exit:
            dmx.blackout()
            print("Blackout sent.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
