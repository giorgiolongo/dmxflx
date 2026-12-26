#!/usr/bin/env python3
"""Art-Net (UDP 6454) -> AlphaTheta DDJ-FLX10 USB HID DMX512 Bridge.

Receives Art-Net OpDmx (0x5000) packets and responds to OpPoll (0x2000) with
ArtPollReply (0x2100) for auto-discovery in QLC+, TouchDesigner, Resolume, etc.,
then streams DMX512 frames directly to the DDJ-FLX10 DMX OUT port over USB HID
without rekordbox running.
"""

from __future__ import annotations

import argparse
import signal
import socket
import struct
import sys
import threading
import time

from .driver import FLX10DMX, build_dmx_reports

ARTNET_HEADER = b"Art-Net\x00"
ARTNET_PORT = 6454
OP_POLL = 0x2000
OP_POLL_REPLY = 0x2100
OP_DMX = 0x5000


def _local_ipv4_for(dest_ip: str) -> bytes:
    """Return the local IPv4 address (4 bytes) used to reach dest_ip."""
    if dest_ip in ("127.0.0.1", "0.0.0.0"):
        return socket.inet_aton("127.0.0.1")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((dest_ip, ARTNET_PORT))
            ip = s.getsockname()[0]
        return socket.inet_aton(ip)
    except OSError:
        return socket.inet_aton("127.0.0.1")


def build_art_poll_reply(
    local_ip: bytes,
    port: int,
    port_address: int,
    short_name: str = "DDJ-FLX10 DMX",
    long_name: str = "AlphaTheta DDJ-FLX10 USB-HID Art-Net Bridge",
) -> bytes:
    """Build a standard 239-byte Art-Net 4 ArtPollReply (OpCode 0x2100)."""
    net = (port_address >> 8) & 0x7F
    sub_switch = (port_address >> 4) & 0x0F
    uni_low = port_address & 0x0F

    buf = bytearray(239)
    buf[0:8] = ARTNET_HEADER
    struct.pack_into("<H", buf, 8, OP_POLL_REPLY)
    buf[10:14] = local_ip
    struct.pack_into("<H", buf, 14, port)
    struct.pack_into(">H", buf, 16, 0x0100)  # Firmware version 1.0
    buf[18] = net                            # NetSwitch
    buf[19] = sub_switch                     # SubSwitch
    struct.pack_into(">H", buf, 20, 0x00FF)  # Oem (generic)
    buf[22] = 0                              # UbeaVersion
    buf[23] = 0xD0                           # Status1
    struct.pack_into("<H", buf, 24, 0x0000)  # EstaMan

    short_b = short_name.encode("ascii", "replace")[:17]
    buf[26 : 26 + len(short_b)] = short_b

    long_b = long_name.encode("ascii", "replace")[:63]
    buf[44 : 44 + len(long_b)] = long_b

    report_b = b"#0001 [0000] FLX10 USB-HID DMX OK"
    buf[108 : 108 + len(report_b)] = report_b

    struct.pack_into(">H", buf, 172, 1)      # NumPorts = 1
    buf[174] = 0x80                          # PortTypes[0]: Output Art-Net -> DMX512
    buf[178] = 0x00                          # GoodInput[0]
    buf[182] = 0x80                          # GoodOutputA[0]: Data being transmitted
    buf[186] = 0x00                          # SwIn[0]
    buf[190] = uni_low                       # SwOut[0]
    buf[200] = 0x00                          # Style: StNode
    buf[212] = 0x08                          # Status2: 15-bit Port-Address (Art-Net 3/4)
    return bytes(buf)


def parse_artnet_packet(data: bytes) -> tuple[int, dict] | None:
    """Parse an incoming Art-Net UDP payload. Returns (opcode, info) or None."""
    if len(data) < 10 or data[:8] != ARTNET_HEADER:
        return None
    opcode = struct.unpack_from("<H", data, 8)[0]

    if opcode == OP_POLL:
        return (OP_POLL, {})

    if opcode == OP_DMX:
        if len(data) < 18:
            return None
        seq = data[12]
        sub_uni = data[14]
        net = data[15] & 0x7F
        port_address = (net << 8) | sub_uni
        length = struct.unpack_from(">H", data, 16)[0]
        if length < 2 or length > 512 or len(data) < 18 + length:
            return None
        return (
            OP_DMX,
            {
                "seq": seq,
                "port_address": port_address,
                "net": net,
                "subnet": (sub_uni >> 4) & 0x0F,
                "universe": sub_uni & 0x0F,
                "dmx": data[18 : 18 + length],
            },
        )

    return None


class ArtNetFLX10Bridge:
    """Thread-safe Art-Net receiver + FLX10 USB HID DMX transmitter."""

    def __init__(
        self,
        bind_host: str = "0.0.0.0",
        port: int = ARTNET_PORT,
        port_address: int = 0,
        any_universe: bool = False,
        fps: float = 40.0,
        blackout_on_exit: bool = True,
        dry_run: bool = False,
        monitor: bool = False,
        backend: str = "auto",
    ) -> None:
        self.bind_host = bind_host
        self.port = port
        self.port_address = port_address
        self.any_universe = any_universe
        self.fps = max(1.0, min(fps, 44.0))
        self.blackout_on_exit = blackout_on_exit
        self.dry_run = dry_run
        self.monitor = monitor
        self.backend = backend

        self._lock = threading.Lock()
        self._universe = bytearray(512)
        self._dirty = threading.Event()
        self._stop = threading.Event()

        self._rx_packets = 0
        self._tx_frames = 0
        self._poll_replies = 0
        self._last_rx_time = 0.0
        self._last_source = ""
        self._connected = False

        self._sock: socket.socket | None = None
        self._dmx: FLX10DMX | None = None

    def _open_socket(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        sock.bind((self.bind_host, self.port))
        sock.settimeout(0.2)
        return sock

    def _tx_loop(self) -> None:
        """Continuously refresh DMX output to FLX10 at target FPS with auto-reconnect."""
        frame_interval = 1.0 / self.fps
        dmx = None if self.dry_run else FLX10DMX(backend=self.backend)
        self._dmx = dmx
        last_err_log = 0.0

        while not self._stop.is_set():
            if dmx is not None and not self._connected:
                try:
                    dmx.open()
                    self._connected = True
                    print(
                        f"[FLX10] Connected to DDJ-FLX10 USB HID ({dmx.backend_name}, DMX OUT ready).",
                        flush=True,
                    )
                except Exception as exc:
                    now = time.monotonic()
                    if now - last_err_log >= 5.0:
                        print(f"[FLX10] Waiting for DDJ-FLX10 ({exc})...", file=sys.stderr, flush=True)
                        last_err_log = now
                    self._stop.wait(1.0)
                    continue

            t0 = time.monotonic()
            with self._lock:
                frame = bytes(self._universe)
                self._dirty.clear()

            try:
                if dmx is not None:
                    dmx.send_universe(frame)
                else:
                    build_dmx_reports(frame)
                self._tx_frames += 1
            except Exception as exc:
                print(f"[FLX10] HID write error ({exc}); reconnecting...", file=sys.stderr, flush=True)
                self._connected = False
                if dmx is not None:
                    try:
                        dmx.close()
                    except Exception:
                        pass
                self._stop.wait(0.5)
                continue

            elapsed = time.monotonic() - t0
            remaining = frame_interval - elapsed
            if remaining > 0:
                self._stop.wait(remaining)

        if dmx is not None and self._connected:
            if self.blackout_on_exit:
                try:
                    dmx.blackout()
                    print("\n[FLX10] Blackout sent.", flush=True)
                except Exception:
                    pass
            try:
                dmx.close()
            except Exception:
                pass
            self._connected = False

    def _monitor_loop(self) -> None:
        prev_rx = 0
        prev_tx = 0
        while not self._stop.is_set():
            self._stop.wait(1.0)
            if self._stop.is_set():
                break
            rx = self._rx_packets
            tx = self._tx_frames
            rx_rate = rx - prev_rx
            tx_rate = tx - prev_tx
            prev_rx, prev_tx = rx, tx
            with self._lock:
                nz = [(i + 1, v) for i, v in enumerate(self._universe) if v != 0]
            preview = " ".join(f"{ch}:{val}" for ch, val in nz[:12])
            if len(nz) > 12:
                preview += f" (+{len(nz) - 12})"
            if not preview:
                preview = "all-zero"
            status = "DRY-RUN" if self.dry_run else ("OK" if self._connected else "DISCONNECTED")
            sys.stdout.write(
                f"\r[Bridge {status}] ArtNet RX: {rx_rate:3d} pkt/s | "
                f"FLX10 TX: {tx_rate:2d} fps | Polls: {self._poll_replies} | Ch: {preview:<48s}"
            )
            sys.stdout.flush()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        self._sock = self._open_socket()
        net = (self.port_address >> 8) & 0x7F
        subnet = (self.port_address >> 4) & 0x0F
        uni = self.port_address & 0x0F
        uni_desc = "ANY" if self.any_universe else f"{self.port_address} (Net={net}, SubNet={subnet}, Uni={uni})"

        print("AlphaTheta DDJ-FLX10 Art-Net Bridge", flush=True)
        print(f"  Listening : udp://{self.bind_host}:{self.port}", flush=True)
        print(f"  Universe  : {uni_desc}", flush=True)
        print(f"  DMX Rate  : {self.fps:.1f} Hz (5 x 128B HID reports/frame)", flush=True)
        print(f"  Mode      : {'DRY-RUN (no USB writes)' if self.dry_run else f'LIVE USB HID ({self.backend})'}", flush=True)
        print("  Press Ctrl+C to stop.\n", flush=True)

        tx_thread = threading.Thread(target=self._tx_loop, name="flx10-tx", daemon=True)
        tx_thread.start()

        mon_thread = None
        if self.monitor:
            mon_thread = threading.Thread(target=self._monitor_loop, name="monitor", daemon=True)
            mon_thread.start()

        try:
            while not self._stop.is_set():
                try:
                    data, addr = self._sock.recvfrom(2048)
                except socket.timeout:
                    continue
                except OSError:
                    if self._stop.is_set():
                        break
                    raise

                parsed = parse_artnet_packet(data)
                if parsed is None:
                    continue

                opcode, info = parsed
                if opcode == OP_POLL:
                    reply = build_art_poll_reply(
                        local_ip=_local_ipv4_for(addr[0]),
                        port=self.port,
                        port_address=self.port_address,
                    )
                    try:
                        self._sock.sendto(reply, addr)
                        self._poll_replies += 1
                    except OSError:
                        pass
                elif opcode == OP_DMX:
                    if not self.any_universe and info["port_address"] != self.port_address:
                        continue
                    dmx_payload = info["dmx"]
                    with self._lock:
                        self._universe[: len(dmx_payload)] = dmx_payload
                        if len(dmx_payload) < 512:
                            self._universe[len(dmx_payload) :] = bytes(512 - len(dmx_payload))
                        self._dirty.set()
                    self._rx_packets += 1
                    self._last_rx_time = time.monotonic()
                    self._last_source = f"{addr[0]}:{addr[1]}"
        finally:
            self._stop.set()
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
            tx_thread.join(timeout=2.0)
            if mon_thread is not None:
                mon_thread.join(timeout=1.5)
                print("", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Art-Net (UDP 6454) -> AlphaTheta DDJ-FLX10 USB HID DMX512 Bridge"
    )
    parser.add_argument("--bind", default="0.0.0.0", help="UDP bind IP (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=ARTNET_PORT, help="Art-Net UDP port (default: 6454)")
    parser.add_argument(
        "--universe",
        type=int,
        default=0,
        help="15-bit Art-Net Port-Address to forward (default: 0 = Net 0, SubNet 0, Uni 0)",
    )
    parser.add_argument(
        "--any-universe",
        action="store_true",
        help="Forward incoming Art-Net OpDmx packets from any universe",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=40.0,
        help="DMX refresh rate in Hz (1..44, default: 40)",
    )
    parser.add_argument(
        "--no-blackout-on-exit",
        action="store_true",
        help="Do not send an all-zero DMX blackout on exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Listen to Art-Net without opening the FLX10 USB HID device",
    )
    parser.add_argument(
        "--backend",
        choices=("auto", "iokit", "win32", "hidapi"),
        default="auto",
        help="USB HID backend (default: auto -> iokit on macOS, win32 on Windows, hidapi on Linux)",
    )
    parser.add_argument(
        "-m",
        "--monitor",
        action="store_true",
        help="Show live packet rate and active DMX channels in terminal",
    )
    args = parser.parse_args(argv)

    bridge = ArtNetFLX10Bridge(
        bind_host=args.bind,
        port=args.port,
        port_address=args.universe,
        any_universe=args.any_universe,
        fps=args.fps,
        blackout_on_exit=not args.no_blackout_on_exit,
        dry_run=args.dry_run,
        monitor=args.monitor,
        backend=args.backend,
    )

    def _handle_signal(signum, frame):
        bridge.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    bridge.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
