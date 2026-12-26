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
from dataclasses import dataclass

from .driver import FLX10DMX, build_dmx_reports

ARTNET_HEADER = b"Art-Net\x00"
ARTNET_PORT = 6454
OP_POLL = 0x2000
OP_POLL_REPLY = 0x2100
OP_DMX = 0x5000


@dataclass(frozen=True)
class BridgeStatus:
    """Thread-safe snapshot of live bridge telemetry."""

    connected: bool
    artnet_active: bool
    rx_packets: int
    tx_frames: int
    poll_replies: int
    bind_host: str
    port: int
    any_universe: bool
    port_address: int
    active_channels: tuple[tuple[int, int], ...]
    last_source: str
    last_error: str
    backend: str
    dry_run: bool

    @property
    def state(self) -> str:
        """High-level health state: 'streaming', 'ready', or 'disconnected'."""
        if not self.connected and not self.dry_run:
            return "disconnected"
        if self.artnet_active:
            return "streaming"
        return "ready"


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
        quiet: bool = False,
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
        self.quiet = quiet

        self._lock = threading.Lock()
        self._universe = bytearray(512)
        self._dirty = threading.Event()
        self._stop = threading.Event()

        self._rx_packets = 0
        self._tx_frames = 0
        self._poll_replies = 0
        self._last_rx_time = 0.0
        self._last_source = ""
        self._last_error = ""
        self._connected = False
        self._active_backend = backend

        self._sock: socket.socket | None = None
        self._dmx: FLX10DMX | None = None
        self._bg_thread: threading.Thread | None = None

    def _log(self, msg: str, *, err: bool = False) -> None:
        if self.quiet:
            return
        stream = sys.stderr if err else sys.stdout
        print(msg, file=stream, flush=True)

    def blackout_now(self) -> None:
        """Immediately clear all 512 DMX channels to zero."""
        with self._lock:
            self._universe[:] = bytes(512)
            self._dirty.set()

    def get_status(self) -> BridgeStatus:
        """Return a thread-safe snapshot of current bridge status."""
        now = time.monotonic()
        with self._lock:
            nz = tuple((i + 1, v) for i, v in enumerate(self._universe) if v != 0)
            rx = self._rx_packets
            tx = self._tx_frames
            polls = self._poll_replies
            last_rx = self._last_rx_time
            last_src = self._last_source
            last_err = self._last_error
            connected = self._connected
            active_backend = self._active_backend
        artnet_active = (last_rx > 0.0) and ((now - last_rx) < 2.0)
        return BridgeStatus(
            connected=connected,
            artnet_active=artnet_active,
            rx_packets=rx,
            tx_frames=tx,
            poll_replies=polls,
            bind_host=self.bind_host,
            port=self.port,
            any_universe=self.any_universe,
            port_address=self.port_address,
            active_channels=nz,
            last_source=last_src,
            last_error=last_err,
            backend=active_backend,
            dry_run=self.dry_run,
        )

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
        if dmx is not None:
            self._active_backend = dmx.backend_name
        last_err_log = 0.0

        while not self._stop.is_set():
            if dmx is not None and not self._connected:
                try:
                    dmx.open()
                    with self._lock:
                        self._connected = True
                        self._last_error = ""
                    self._log(
                        f"[FLX10] Connected to DDJ-FLX10 USB HID ({dmx.backend_name}, DMX OUT ready)."
                    )
                except Exception as exc:
                    with self._lock:
                        self._last_error = str(exc)
                    now = time.monotonic()
                    if now - last_err_log >= 5.0:
                        self._log(f"[FLX10] Waiting for DDJ-FLX10 ({exc})...", err=True)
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
                self._log(f"[FLX10] HID write error ({exc}); reconnecting...", err=True)
                with self._lock:
                    self._connected = False
                    self._last_error = str(exc)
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
                    self._log("\n[FLX10] Blackout sent.")
                except Exception:
                    pass
            try:
                dmx.close()
            except Exception:
                pass
            with self._lock:
                self._connected = False

    def _monitor_loop(self) -> None:
        prev_rx = 0
        prev_tx = 0
        while not self._stop.is_set():
            self._stop.wait(1.0)
            if self._stop.is_set():
                break
            st = self.get_status()
            rx_rate = st.rx_packets - prev_rx
            tx_rate = st.tx_frames - prev_tx
            prev_rx, prev_tx = st.rx_packets, st.tx_frames
            preview = " ".join(f"{ch}:{val}" for ch, val in st.active_channels[:12])
            if len(st.active_channels) > 12:
                preview += f" (+{len(st.active_channels) - 12})"
            if not preview:
                preview = "all-zero"
            status = "DRY-RUN" if st.dry_run else ("OK" if st.connected else "DISCONNECTED")
            sys.stdout.write(
                f"\r[Bridge {status}] ArtNet RX: {rx_rate:3d} pkt/s | "
                f"FLX10 TX: {tx_rate:2d} fps | Polls: {st.poll_replies} | Ch: {preview:<48s}"
            )
            sys.stdout.flush()

    def start_background(self) -> None:
        """Start the bridge in a background thread (for GUI/tray hosts)."""
        if self._bg_thread is not None and self._bg_thread.is_alive():
            return
        self._stop.clear()
        self._bg_thread = threading.Thread(target=self.run, name="dmxflx-bridge", daemon=True)
        self._bg_thread.start()

    def stop(self, join_timeout: float = 2.5) -> None:
        """Request shutdown and optionally wait for the background thread."""
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._bg_thread is not None and self._bg_thread is not threading.current_thread():
            self._bg_thread.join(timeout=join_timeout)
            self._bg_thread = None

    def run(self) -> None:
        try:
            self._sock = self._open_socket()
        except OSError as exc:
            with self._lock:
                self._last_error = f"UDP bind {self.bind_host}:{self.port} failed: {exc}"
            self._log(f"[ArtNet] {self._last_error}", err=True)
            return

        net = (self.port_address >> 8) & 0x7F
        subnet = (self.port_address >> 4) & 0x0F
        uni = self.port_address & 0x0F
        uni_desc = "ANY" if self.any_universe else f"{self.port_address} (Net={net}, SubNet={subnet}, Uni={uni})"

        self._log("AlphaTheta DDJ-FLX10 Art-Net Bridge")
        self._log(f"  Listening : udp://{self.bind_host}:{self.port}")
        self._log(f"  Universe  : {uni_desc}")
        self._log(f"  DMX Rate  : {self.fps:.1f} Hz (5 x 128B HID reports/frame)")
        self._log(f"  Mode      : {'DRY-RUN (no USB writes)' if self.dry_run else f'LIVE USB HID ({self.backend})'}")
        self._log("  Press Ctrl+C to stop.\n")

        tx_thread = threading.Thread(target=self._tx_loop, name="flx10-tx", daemon=True)
        tx_thread.start()

        mon_thread = None
        if self.monitor and not self.quiet:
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
                        with self._lock:
                            self._poll_replies += 1
                    except OSError:
                        pass
                elif opcode == OP_DMX:
                    if not self.any_universe and info["port_address"] != self.port_address:
                        continue
                    dmx_payload = info["dmx"]
                    now = time.monotonic()
                    with self._lock:
                        self._universe[: len(dmx_payload)] = dmx_payload
                        if len(dmx_payload) < 512:
                            self._universe[len(dmx_payload) :] = bytes(512 - len(dmx_payload))
                        self._dirty.set()
                        self._rx_packets += 1
                        self._last_rx_time = now
                        self._last_source = f"{addr[0]}:{addr[1]}"
        finally:
            self._stop.set()
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
            tx_thread.join(timeout=2.0)
            if mon_thread is not None:
                mon_thread.join(timeout=1.5)
                if not self.quiet:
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
