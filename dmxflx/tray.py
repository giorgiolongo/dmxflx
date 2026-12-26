#!/usr/bin/env python3
"""Zero-dependency Menu Bar (macOS) and System Tray (Windows) app for dmxflx.

- macOS: native NSStatusBar menu bar icon (compact monochrome "DMX" badge,
  no Dock icon, no Terminal window, zero external packages); live status is
  revealed inside the dropdown menu when clicked.
- Windows: native Shell_NotifyIconW tray icon in the bottom-right notification
  area via Win32 ctypes (runs console-less with `pyw` / `dmxflx-tray.exe`,
  zero external packages).

Live status states (shown in the popup menu on macOS and tray icon/menu on Windows):
  - Green  (streaming): FLX10 connected + Art-Net DMX traffic active
  - Yellow (ready)    : FLX10 connected, waiting for Art-Net input
  - Red    (offline)  : FLX10 not detected (auto-reconnecting in background)
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import platform
import signal
import struct
import sys
import threading
import time
import zlib
from pathlib import Path
from typing import Any

from .bridge import ARTNET_PORT, ArtNetFLX10Bridge, BridgeStatus


def config_path() -> Path:
    """Return platform-standard path for persistent tray settings."""
    if platform.system() == "Windows":
        base = Path(os.environ.get("APPDATA", Path.home()))
        return base / "dmxflx" / "config.json"
    return Path.home() / ".config" / "dmxflx" / "config.json"


def load_config() -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "bind_host": "127.0.0.1",
        "port": ARTNET_PORT,
        "port_address": 0,
        "any_universe": True,
        "fps": 40.0,
    }
    p = config_path()
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                defaults.update({k: v for k, v in data.items() if k in defaults})
        except Exception:
            pass
    return defaults


def save_config(cfg: dict[str, Any]) -> None:
    p = config_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


class TrayController:
    """Manages the live ArtNetFLX10Bridge instance and rate calculations for the tray UI."""

    def __init__(self, cfg: dict[str, Any], *, dry_run: bool = False, backend: str = "auto") -> None:
        self.cfg = dict(cfg)
        self.dry_run = dry_run
        self.backend = backend
        self._lock = threading.Lock()
        self._bridge: ArtNetFLX10Bridge | None = None
        self._prev_rx = 0
        self._prev_tx = 0
        self._prev_ts = time.monotonic()
        self.rx_rate = 0
        self.tx_rate = 0

    def start(self) -> None:
        with self._lock:
            self._start_locked()

    def _start_locked(self) -> None:
        if self._bridge is not None:
            self._bridge.stop()
        self._prev_rx = 0
        self._prev_tx = 0
        self._prev_ts = time.monotonic()
        self.rx_rate = 0
        self.tx_rate = 0
        self._bridge = ArtNetFLX10Bridge(
            bind_host=str(self.cfg["bind_host"]),
            port=int(self.cfg["port"]),
            port_address=int(self.cfg["port_address"]),
            any_universe=bool(self.cfg["any_universe"]),
            fps=float(self.cfg["fps"]),
            blackout_on_exit=True,
            dry_run=self.dry_run,
            monitor=False,
            backend=self.backend,
            quiet=True,
        )
        self._bridge.start_background()

    def stop(self) -> None:
        with self._lock:
            if self._bridge is not None:
                self._bridge.stop()
                self._bridge = None

    def blackout_now(self) -> None:
        with self._lock:
            if self._bridge is not None:
                self._bridge.blackout_now()

    def toggle_bind(self) -> None:
        with self._lock:
            self.cfg["bind_host"] = "0.0.0.0" if self.cfg["bind_host"] == "127.0.0.1" else "127.0.0.1"
            save_config(self.cfg)
            self._start_locked()

    def toggle_universe(self) -> None:
        with self._lock:
            self.cfg["any_universe"] = not bool(self.cfg["any_universe"])
            save_config(self.cfg)
            self._start_locked()

    def poll_status(self) -> BridgeStatus:
        with self._lock:
            bridge = self._bridge
        if bridge is None:
            return BridgeStatus(
                connected=False,
                artnet_active=False,
                rx_packets=0,
                tx_frames=0,
                poll_replies=0,
                bind_host=str(self.cfg["bind_host"]),
                port=int(self.cfg["port"]),
                any_universe=bool(self.cfg["any_universe"]),
                port_address=int(self.cfg["port_address"]),
                active_channels=(),
                last_source="",
                last_error="Stopped",
                backend=self.backend,
                dry_run=self.dry_run,
            )
        st = bridge.get_status()
        now = time.monotonic()
        dt = now - self._prev_ts
        if dt >= 0.5:
            self.rx_rate = max(0, int(round((st.rx_packets - self._prev_rx) / dt)))
            self.tx_rate = max(0, int(round((st.tx_frames - self._prev_tx) / dt)))
            self._prev_rx = st.rx_packets
            self._prev_tx = st.tx_frames
            self._prev_ts = now
        return st

    def format_lines(self, st: BridgeStatus) -> dict[str, str]:
        status_badge = {
            "streaming": "\U0001F7E2 Streaming (Active)",
            "ready": "\U0001F7E1 Ready (Waiting for Art-Net)",
            "disconnected": "\U0001F534 Disconnected (Waiting for FLX10)",
        }[st.state]

        if st.dry_run:
            flx_line = f"FLX10: Dry-Run ({self.tx_rate} fps)"
        elif st.connected:
            flx_line = f"FLX10: Connected ({self.tx_rate} fps)"
        else:
            flx_line = "FLX10: Waiting for controller..."

        addr = f"{st.bind_host}:{st.port}"
        if st.artnet_active:
            art_line = f"Art-Net: {self.rx_rate} pkt/s ({addr})"
        else:
            art_line = f"Art-Net: Idle ({addr})"

        if st.active_channels:
            ch_preview = " ".join(f"{ch}:{val}" for ch, val in st.active_channels[:8])
            if len(st.active_channels) > 8:
                ch_preview += f" (+{len(st.active_channels) - 8})"
            ch_line = f"Channels: {ch_preview}"
        else:
            ch_line = "Channels: all-zero"

        bind_label = (
            "Listen: Local Only (127.0.0.1)  [Switch to Network]"
            if st.bind_host == "127.0.0.1"
            else "Listen: All Interfaces (0.0.0.0)  [Switch to Local]"
        )
        uni_label = (
            "Universe: Any  [Switch to Universe 0]"
            if st.any_universe
            else f"Universe: {st.port_address}  [Switch to Any]"
        )
        tooltip = f"dmxflx — {flx_line} | {art_line}"
        return {
            "state": st.state,
            "status": f"Status: {status_badge}",
            "flx": flx_line,
            "artnet": art_line,
            "channels": ch_line,
            "bind": bind_label,
            "universe": uni_label,
            "tooltip": tooltip,
        }


def _encode_rgba_png(width: int, height: int, rgba: bytes) -> bytes:
    """Encode an RGBA pixel buffer as a minimal standard PNG without external libraries."""
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    raw_rows = bytearray()
    stride = width * 4
    for y in range(height):
        raw_rows.append(0)  # filter type 0 (None)
        raw_rows.extend(rgba[y * stride : (y + 1) * stride])

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw_rows), level=9))
        + _chunk(b"IEND", b"")
    )


def _make_dmx_badge_png() -> tuple[bytes, float, float]:
    """Build a crisp 2x Retina (52x24 px -> 26x12 pt) monochrome 'DMX' badge PNG.

    Used with macOS `NSImage.setTemplate_(True)` so the menu bar icon stays small,
    static, and automatically matches Light and Dark Mode.
    """
    w, h = 52, 24
    alpha = bytearray(w * h)

    def put(x: int, y: int, a: int = 255) -> None:
        if 0 <= x < w and 0 <= y < h and a > alpha[y * w + x]:
            alpha[y * w + x] = a

    # Rounded-rectangle outline (1 pt = 2 px stroke, 5 px corner radius)
    x0, y0, x1, y1, r = 1.0, 1.0, w - 2.0, h - 2.0, 5.0
    for y in range(h):
        for x in range(w):
            # Signed distance to rounded rectangle
            qx = max(x0 + r - x, 0.0, x - (x1 - r))
            qy = max(y0 + r - y, 0.0, y - (y1 - r))
            if qx > 0.0 or qy > 0.0:
                sd = math.hypot(qx, qy) - r
            else:
                sd = max(x0 - x, x - x1, y0 - y, y - y1)
            # 2 px stroke around sd in [-1.8, 0.2]
            dist_stroke = abs(sd + 0.8) - 0.9
            if dist_stroke <= 0.0:
                put(x, y, 255)
            elif dist_stroke < 1.0:
                put(x, y, int((1.0 - dist_stroke) * 255))

    # Crisp 2x pixel glyphs for "D", "M", "X" (height 7 -> 14 px, centered vertically at y=5..18)
    glyphs = {
        "D": [
            "11110",
            "10001",
            "10001",
            "10001",
            "10001",
            "10001",
            "11110",
        ],
        "M": [
            "100001",
            "110011",
            "101101",
            "100001",
            "100001",
            "100001",
            "100001",
        ],
        "X": [
            "10001",
            "10001",
            "01010",
            "00100",
            "01010",
            "10001",
            "10001",
        ],
    }

    # Total width: D(10) + gap(3) + M(12) + gap(3) + X(10) = 38 px -> start x = (52 - 38) // 2 = 7
    cursor_x = 7
    base_y = 5
    for ch in ("D", "M", "X"):
        rows = glyphs[ch]
        for gy, row in enumerate(rows):
            for gx, bit in enumerate(row):
                if bit == "1":
                    for dy in (0, 1):
                        for dx in (0, 1):
                            put(cursor_x + gx * 2 + dx, base_y + gy * 2 + dy, 255)
        cursor_x += len(rows[0]) * 2 + 3

    rgba = bytearray(w * h * 4)
    for i, a in enumerate(alpha):
        rgba[i * 4 + 3] = a  # black pixels with alpha (NSImage template uses alpha channel)

    return _encode_rgba_png(w, h, bytes(rgba)), w / 2.0, h / 2.0


# ---------------------------------------------------------------------------
# macOS Menu Bar implementation (pure AppKit / libobjc ctypes, zero deps)
# ---------------------------------------------------------------------------

def _run_macos_menubar(ctrl: TrayController) -> int:
    objc = ctypes.cdll.LoadLibrary("/usr/lib/libobjc.A.dylib")
    ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Foundation.framework/Foundation")
    ctypes.cdll.LoadLibrary("/System/Library/Frameworks/AppKit.framework/AppKit")

    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.objc_allocateClassPair.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
    objc.objc_allocateClassPair.restype = ctypes.c_void_p
    objc.objc_registerClassPair.argtypes = [ctypes.c_void_p]
    objc.objc_registerClassPair.restype = None
    objc.class_addMethod.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p]
    objc.class_addMethod.restype = ctypes.c_bool

    class NSSize(ctypes.Structure):
        _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]

    msg_addr = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value
    send0 = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(msg_addr)
    send1_ptr = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(msg_addr)
    send1_cstr = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)(msg_addr)
    send1_long = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long)(msg_addr)
    send1_bool = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)(msg_addr)
    send1_double = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_double)(msg_addr)
    send1_size = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, NSSize)(msg_addr)
    send2_bytes = ctypes.CFUNCTYPE(
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ulong
    )(msg_addr)
    send3_ptr = ctypes.CFUNCTYPE(
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )(msg_addr)
    send_timer = ctypes.CFUNCTYPE(
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_double,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_bool,
    )(msg_addr)

    cls = objc.objc_getClass
    sel = objc.sel_registerName

    NSString = cls(b"NSString")
    NSData = cls(b"NSData")
    NSImage = cls(b"NSImage")
    NSApplication = cls(b"NSApplication")
    NSStatusBar = cls(b"NSStatusBar")
    NSMenu = cls(b"NSMenu")
    NSMenuItem = cls(b"NSMenuItem")
    NSTimer = cls(b"NSTimer")
    NSObject = cls(b"NSObject")
    NSAutoreleasePool = cls(b"NSAutoreleasePool")

    sel_alloc = sel(b"alloc")
    sel_init = sel(b"init")
    sel_str_utf8 = sel(b"stringWithUTF8String:")
    sel_set_title = sel(b"setTitle:")
    sel_set_tooltip = sel(b"setToolTip:")
    sel_set_enabled = sel(b"setEnabled:")
    sel_set_target = sel(b"setTarget:")
    sel_add_item = sel(b"addItem:")
    sel_sep_item = sel(b"separatorItem")
    sel_init_item = sel(b"initWithTitle:action:keyEquivalent:")
    sel_terminate = sel(b"terminate:")

    def nsstr(text: str) -> int:
        return send1_cstr(NSString, sel_str_utf8, text.encode("utf-8"))

    # Create autorelease pool for startup objects
    pool = send0(send0(NSAutoreleasePool, sel_alloc), sel_init)

    app = send0(NSApplication, sel(b"sharedApplication"))
    # NSApplicationActivationPolicyAccessory (1) -> menu bar only, no Dock icon
    send1_long(app, sel(b"setActivationPolicy:"), 1)

    status_bar = send0(NSStatusBar, sel(b"systemStatusBar"))
    status_item = send1_double(status_bar, sel(b"statusItemWithLength:"), -1.0)
    button = send0(status_item, sel(b"button"))

    # Compact static monochrome "DMX" badge icon (no status indicator until clicked)
    png_bytes, pt_w, pt_h = _make_dmx_badge_png()
    ns_data = send2_bytes(NSData, sel(b"dataWithBytes:length:"), png_bytes, len(png_bytes))
    icon_img = send1_ptr(send0(NSImage, sel_alloc), sel(b"initWithData:"), ns_data)
    send1_size(icon_img, sel(b"setSize:"), NSSize(pt_w, pt_h))
    send1_bool(icon_img, sel(b"setTemplate:"), True)
    send1_ptr(button, sel(b"setImage:"), icon_img)
    send1_ptr(button, sel_set_tooltip, nsstr("DMXFLX Art-Net Bridge"))

    menu = send0(send0(NSMenu, sel_alloc), sel_init)
    send1_bool(menu, sel(b"setAutoenablesItems:"), False)

    def make_item(title: str, action_sel: int | None = None, enabled: bool = True) -> int:
        raw = send0(NSMenuItem, sel_alloc)
        item = send3_ptr(raw, sel_init_item, nsstr(title), action_sel or 0, nsstr(""))
        send1_bool(item, sel_set_enabled, enabled)
        return item

    # Dynamically register Objective-C delegate class
    delegate_cls_name = b"DMXFLXMenuBarDelegate"
    delegate_cls = cls(delegate_cls_name)
    if not delegate_cls:
        delegate_cls = objc.objc_allocateClassPair(NSObject, delegate_cls_name, 0)

    ACTION_CB = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    keepalive_refs: list[Any] = [pool, icon_img, png_bytes]

    item_status = make_item("Status: Starting...", enabled=False)
    item_flx = make_item("FLX10: Starting...", enabled=False)
    item_artnet = make_item("Art-Net: Starting...", enabled=False)
    item_channels = make_item("Channels: all-zero", enabled=False)
    item_bind = make_item("Listen: Local Only (127.0.0.1)", sel(b"onToggleBind:"), enabled=True)
    item_uni = make_item("Universe: Any", sel(b"onToggleUniverse:"), enabled=True)
    item_blackout = make_item("Blackout Now", sel(b"onBlackout:"), enabled=True)
    item_quit = make_item("Quit DMXFLX", sel(b"onQuit:"), enabled=True)

    def refresh_ui() -> None:
        st = ctrl.poll_status()
        lines = ctrl.format_lines(st)
        send1_ptr(item_status, sel_set_title, nsstr(lines["status"]))
        send1_ptr(item_flx, sel_set_title, nsstr(lines["flx"]))
        send1_ptr(item_artnet, sel_set_title, nsstr(lines["artnet"]))
        send1_ptr(item_channels, sel_set_title, nsstr(lines["channels"]))
        send1_ptr(item_bind, sel_set_title, nsstr(lines["bind"]))
        send1_ptr(item_uni, sel_set_title, nsstr(lines["universe"]))

    def _on_tick(_self, _cmd, _timer) -> None:
        refresh_ui()

    def _on_menu_will_open(_self, _cmd, _menu) -> None:
        refresh_ui()

    def _on_toggle_bind(_self, _cmd, _sender) -> None:
        ctrl.toggle_bind()
        refresh_ui()

    def _on_toggle_universe(_self, _cmd, _sender) -> None:
        ctrl.toggle_universe()
        refresh_ui()

    def _on_blackout(_self, _cmd, _sender) -> None:
        ctrl.blackout_now()
        refresh_ui()

    def _on_quit(_self, _cmd, _sender) -> None:
        ctrl.stop()
        send1_ptr(app, sel_terminate, None)

    for name, fn in (
        (b"onTick:", _on_tick),
        (b"menuWillOpen:", _on_menu_will_open),
        (b"onToggleBind:", _on_toggle_bind),
        (b"onToggleUniverse:", _on_toggle_universe),
        (b"onBlackout:", _on_blackout),
        (b"onQuit:", _on_quit),
    ):
        cb = ACTION_CB(fn)
        keepalive_refs.append(cb)
        objc.class_addMethod(delegate_cls, sel(name), ctypes.cast(cb, ctypes.c_void_p), b"v@:@")

    objc.objc_registerClassPair(delegate_cls)
    delegate = send0(send0(delegate_cls, sel_alloc), sel_init)
    keepalive_refs.append(delegate)

    for it in (item_bind, item_uni, item_blackout, item_quit):
        send1_ptr(it, sel_set_target, delegate)

    for it in (
        item_status,
        item_flx,
        item_artnet,
        item_channels,
        send0(NSMenuItem, sel_sep_item),
        item_bind,
        item_uni,
        item_blackout,
        send0(NSMenuItem, sel_sep_item),
        item_quit,
    ):
        send1_ptr(menu, sel_add_item, it)

    send1_ptr(menu, sel(b"setDelegate:"), delegate)
    send1_ptr(status_item, sel(b"setMenu:"), menu)

    ctrl.start()
    refresh_ui()

    timer = send_timer(
        NSTimer,
        sel(b"scheduledTimerWithTimeInterval:target:selector:userInfo:repeats:"),
        1.0,
        delegate,
        sel(b"onTick:"),
        None,
        True,
    )
    keepalive_refs.append(timer)

    def _sig_handler(_signum, _frame) -> None:
        ctrl.stop()
        send1_ptr(app, sel_terminate, None)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        send0(app, sel(b"run"))
    finally:
        ctrl.stop()
    return 0


# ---------------------------------------------------------------------------
# Windows System Tray implementation (pure Win32 Shell_NotifyIconW ctypes)
# ---------------------------------------------------------------------------

def _make_circle_rgba_bitmap(rgb: tuple[int, int, int], size: int = 16) -> tuple[bytes, bytes]:
    """Generate a 16x16 BGRA color bitmap and 1bpp transparency mask for a crisp colored dot."""
    r, g, b = rgb
    bgra = bytearray(size * size * 4)
    # 1bpp mask: 1 = transparent, 0 = opaque; each row padded to 16-bit (2 bytes for 16px)
    row_bytes = ((size + 15) // 16) * 2
    mask = bytearray(row_bytes * size)
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    radius = size * 0.42

    for y in range(size):
        for x in range(size):
            dist = math.hypot(x - cx, y - cy)
            idx = (y * size + x) * 4
            if dist <= radius:
                # Subtle dark border for readability on both light and dark taskbars
                shade = 0.72 if dist >= radius - 1.1 else 1.0
                bgra[idx + 0] = int(b * shade)
                bgra[idx + 1] = int(g * shade)
                bgra[idx + 2] = int(r * shade)
                bgra[idx + 3] = 255
            else:
                # Transparent pixel -> set mask bit to 1
                mask[y * row_bytes + (x // 8)] |= 0x80 >> (x % 8)

    return bytes(bgra), bytes(mask)


def _run_windows_tray(ctrl: TrayController) -> int:
    win_dll = ctypes.WinDLL  # type: ignore[attr-defined]
    user32 = win_dll("user32", use_last_error=True)
    shell32 = win_dll("shell32", use_last_error=True)
    gdi32 = win_dll("gdi32", use_last_error=True)
    kernel32 = win_dll("kernel32", use_last_error=True)

    WM_DESTROY = 0x0002
    WM_COMMAND = 0x0111
    WM_TIMER = 0x0113
    WM_NULL = 0x0000
    WM_USER = 0x0400
    WM_TRAYICON = WM_USER + 20
    WM_LBUTTONUP = 0x0202
    WM_RBUTTONUP = 0x0205
    WM_CONTEXTMENU = 0x007B

    NIM_ADD = 0x00000000
    NIM_MODIFY = 0x00000001
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004

    MF_STRING = 0x00000000
    MF_GRAYED = 0x00000001
    MF_SEPARATOR = 0x00000800
    TPM_RIGHTBUTTON = 0x0002
    TPM_BOTTOMALIGN = 0x0020

    ID_TOGGLE_BIND = 1001
    ID_TOGGLE_UNI = 1002
    ID_BLACKOUT = 1003
    ID_QUIT = 1004
    TIMER_ID = 1

    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint, WPARAM, LPARAM)  # type: ignore[attr-defined]

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_uint8 * 8),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("message", ctypes.c_uint),
            ("wParam", WPARAM),
            ("lParam", LPARAM),
            ("time", ctypes.c_uint32),
            ("pt", POINT),
        ]

    class ICONINFO(ctypes.Structure):
        _fields_ = [
            ("fIcon", ctypes.c_int),
            ("xHotspot", ctypes.c_uint32),
            ("yHotspot", ctypes.c_uint32),
            ("hbmMask", ctypes.c_void_p),
            ("hbmColor", ctypes.c_void_p),
        ]

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("style", ctypes.c_uint),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", ctypes.c_void_p),
            ("hIcon", ctypes.c_void_p),
            ("hCursor", ctypes.c_void_p),
            ("hbrBackground", ctypes.c_void_p),
            ("lpszMenuName", ctypes.c_wchar_p),
            ("lpszClassName", ctypes.c_wchar_p),
            ("hIconSm", ctypes.c_void_p),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("hWnd", ctypes.c_void_p),
            ("uID", ctypes.c_uint32),
            ("uFlags", ctypes.c_uint32),
            ("uCallbackMessage", ctypes.c_uint32),
            ("hIcon", ctypes.c_void_p),
            ("szTip", ctypes.c_wchar * 128),
            ("dwState", ctypes.c_uint32),
            ("dwStateMask", ctypes.c_uint32),
            ("szInfo", ctypes.c_wchar * 256),
            ("uTimeoutOrVersion", ctypes.c_uint32),
            ("szInfoTitle", ctypes.c_wchar * 64),
            ("dwInfoFlags", ctypes.c_uint32),
            ("guidItem", GUID),
            ("hBalloonIcon", ctypes.c_void_p),
        ]

    kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_char_p]
    gdi32.CreateBitmap.restype = ctypes.c_void_p
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteObject.restype = ctypes.c_int
    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    user32.CreateIconIndirect.restype = ctypes.c_void_p
    user32.DestroyIcon.argtypes = [ctypes.c_void_p]
    user32.DestroyIcon.restype = ctypes.c_int
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = ctypes.c_uint16
    user32.CreateWindowExW.argtypes = [
        ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    user32.CreateWindowExW.restype = ctypes.c_void_p
    user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.SetTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    user32.KillTimer.restype = ctypes.c_int
    user32.CreatePopupMenu.restype = ctypes.c_void_p
    user32.AppendMenuW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_wchar_p]
    user32.AppendMenuW.restype = ctypes.c_int
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = ctypes.c_int
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = ctypes.c_int
    user32.TrackPopupMenu.argtypes = [
        ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
    ]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [ctypes.c_void_p]
    user32.DestroyMenu.restype = ctypes.c_int
    user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, WPARAM, LPARAM]
    user32.PostMessageW.restype = ctypes.c_int
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.DestroyWindow.argtypes = [ctypes.c_void_p]
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    shell32.Shell_NotifyIconW.argtypes = [ctypes.c_uint32, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = ctypes.c_int

    def create_dot_icon(rgb: tuple[int, int, int]) -> int:
        color_bytes, mask_bytes = _make_circle_rgba_bitmap(rgb, 16)
        hbm_color = gdi32.CreateBitmap(16, 16, 1, 32, color_bytes)
        hbm_mask = gdi32.CreateBitmap(16, 16, 1, 1, mask_bytes)
        ii = ICONINFO(fIcon=1, xHotspot=0, yHotspot=0, hbmMask=hbm_mask, hbmColor=hbm_color)
        hicon = user32.CreateIconIndirect(ctypes.byref(ii))
        gdi32.DeleteObject(hbm_color)
        gdi32.DeleteObject(hbm_mask)
        return hicon

    icons = {
        "streaming": create_dot_icon((34, 197, 94)),     # Green
        "ready": create_dot_icon((245, 158, 11)),        # Amber
        "disconnected": create_dot_icon((239, 68, 68)),  # Red
    }

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.uID = 1
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
    nid.uCallbackMessage = WM_TRAYICON

    last_lines: dict[str, str] = {}

    def update_tray(hwnd: int, action: int = NIM_MODIFY) -> None:
        nonlocal last_lines
        st = ctrl.poll_status()
        last_lines = ctrl.format_lines(st)
        nid.hWnd = hwnd
        nid.hIcon = icons[last_lines["state"]]
        nid.szTip = last_lines["tooltip"][:127]
        shell32.Shell_NotifyIconW(action, ctypes.byref(nid))

    def show_menu(hwnd: int) -> None:
        update_tray(hwnd, NIM_MODIFY)
        hmenu = user32.CreatePopupMenu()
        user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, 0, last_lines["status"])
        user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, 0, last_lines["flx"])
        user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, 0, last_lines["artnet"])
        user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, 0, last_lines["channels"])
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_BIND, last_lines["bind"])
        user32.AppendMenuW(hmenu, MF_STRING, ID_TOGGLE_UNI, last_lines["universe"])
        user32.AppendMenuW(hmenu, MF_STRING, ID_BLACKOUT, "Blackout Now")
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, ID_QUIT, "Quit DMXFLX")

        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(hmenu)

    def wnd_proc(hwnd, msg, wparam, lparam):
        if msg == WM_TIMER and wparam == TIMER_ID:
            update_tray(hwnd, NIM_MODIFY)
            return 0
        if msg == WM_TRAYICON and lparam in (WM_RBUTTONUP, WM_LBUTTONUP, WM_CONTEXTMENU):
            show_menu(hwnd)
            return 0
        if msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == ID_TOGGLE_BIND:
                ctrl.toggle_bind()
                update_tray(hwnd, NIM_MODIFY)
            elif cmd == ID_TOGGLE_UNI:
                ctrl.toggle_universe()
                update_tray(hwnd, NIM_MODIFY)
            elif cmd == ID_BLACKOUT:
                ctrl.blackout_now()
                update_tray(hwnd, NIM_MODIFY)
            elif cmd == ID_QUIT:
                user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.KillTimer(hwnd, TIMER_ID)
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            ctrl.stop()
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wnd_proc_cb = WNDPROC(wnd_proc)
    hinst = kernel32.GetModuleHandleW(None)
    class_name = "DMXFLXTrayWindowClass"

    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = wnd_proc_cb
    wc.hInstance = hinst
    wc.lpszClassName = class_name
    user32.RegisterClassExW(ctypes.byref(wc))

    hwnd = user32.CreateWindowExW(
        0, class_name, "DMXFLX Tray", 0, 0, 0, 0, 0, None, None, hinst, None
    )
    if not hwnd:
        raise OSError(f"CreateWindowExW failed (error={ctypes.get_last_error()})")

    ctrl.start()
    update_tray(hwnd, NIM_ADD)
    user32.SetTimer(hwnd, TIMER_ID, 1000, None)

    msg = MSG()
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    finally:
        ctrl.stop()
        for hicon in icons.values():
            if hicon:
                user32.DestroyIcon(hicon)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DMXFLX Menu Bar (macOS) / System Tray (Windows) Art-Net Bridge"
    )
    parser.add_argument("--bind", default=None, help="Override bind IP (default from config or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Override Art-Net UDP port (default: 6454)")
    parser.add_argument("--universe", type=int, default=None, help="Specific Art-Net Port-Address")
    parser.add_argument("--any-universe", action="store_true", help="Accept any Art-Net universe")
    parser.add_argument("--fps", type=float, default=None, help="DMX refresh rate in Hz (default: 40)")
    parser.add_argument("--dry-run", action="store_true", help="Run without opening FLX10 USB HID")
    parser.add_argument(
        "--backend",
        choices=("auto", "iokit", "win32", "hidapi"),
        default="auto",
        help="USB HID backend",
    )
    args = parser.parse_args(argv)

    cfg = load_config()
    if args.bind is not None:
        cfg["bind_host"] = args.bind
    if args.port is not None:
        cfg["port"] = args.port
    if args.universe is not None:
        cfg["port_address"] = args.universe
        cfg["any_universe"] = False
    if args.any_universe:
        cfg["any_universe"] = True
    if args.fps is not None:
        cfg["fps"] = args.fps

    ctrl = TrayController(cfg, dry_run=args.dry_run, backend=args.backend)

    system = platform.system()
    if system == "Darwin":
        return _run_macos_menubar(ctrl)
    if system == "Windows":
        return _run_windows_tray(ctrl)

    # Linux/other fallback: run headless bridge in terminal
    print(f"[dmxflx] System tray UI is available on macOS and Windows; running CLI bridge on {system}.")
    ctrl.start()
    try:
        while True:
            threading.Event().wait(1.0)
    except KeyboardInterrupt:
        ctrl.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
