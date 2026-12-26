#!/usr/bin/env python3
"""Enumerate USB interfaces, alternate settings, and endpoints for the AlphaTheta DDJ-FLX10."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys

from .driver import PID_DDJ_FLX10, VID_ALPHATHETA

CLASS_NAMES = {
    0x00: "Defined at Interface",
    0x01: "Audio",
    0x02: "CDC Control",
    0x03: "HID",
    0x0A: "CDC Data",
    0xEF: "Miscellaneous",
    0xFE: "Application Specific",
    0xFF: "Vendor Specific",
}

AUDIO_SUBCLASS_NAMES = {
    0x01: "Audio Control",
    0x02: "Audio Streaming",
    0x03: "MIDI Streaming",
}

TRANSFER_TYPES = {
    0: "Control",
    1: "Isochronous",
    2: "Bulk",
    3: "Interrupt",
}


class LibusbDeviceDescriptor(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8),
        ("bDescriptorType", ctypes.c_uint8),
        ("bcdUSB", ctypes.c_uint16),
        ("bDeviceClass", ctypes.c_uint8),
        ("bDeviceSubClass", ctypes.c_uint8),
        ("bDeviceProtocol", ctypes.c_uint8),
        ("bMaxPacketSize0", ctypes.c_uint8),
        ("idVendor", ctypes.c_uint16),
        ("idProduct", ctypes.c_uint16),
        ("bcdDevice", ctypes.c_uint16),
        ("iManufacturer", ctypes.c_uint8),
        ("iProduct", ctypes.c_uint8),
        ("iSerialNumber", ctypes.c_uint8),
        ("bNumConfigurations", ctypes.c_uint8),
    ]


class LibusbEndpointDescriptor(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8),
        ("bDescriptorType", ctypes.c_uint8),
        ("bEndpointAddress", ctypes.c_uint8),
        ("bmAttributes", ctypes.c_uint8),
        ("wMaxPacketSize", ctypes.c_uint16),
        ("bInterval", ctypes.c_uint8),
        ("bRefresh", ctypes.c_uint8),
        ("bSynchAddress", ctypes.c_uint8),
        ("extra", ctypes.POINTER(ctypes.c_uint8)),
        ("extra_length", ctypes.c_int),
    ]


class LibusbInterfaceDescriptor(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8),
        ("bDescriptorType", ctypes.c_uint8),
        ("bInterfaceNumber", ctypes.c_uint8),
        ("bAlternateSetting", ctypes.c_uint8),
        ("bNumEndpoints", ctypes.c_uint8),
        ("bInterfaceClass", ctypes.c_uint8),
        ("bInterfaceSubClass", ctypes.c_uint8),
        ("bInterfaceProtocol", ctypes.c_uint8),
        ("iInterface", ctypes.c_uint8),
        ("endpoint", ctypes.POINTER(LibusbEndpointDescriptor)),
        ("extra", ctypes.POINTER(ctypes.c_uint8)),
        ("extra_length", ctypes.c_int),
    ]


class LibusbInterface(ctypes.Structure):
    _fields_ = [
        ("altsetting", ctypes.POINTER(LibusbInterfaceDescriptor)),
        ("num_altsetting", ctypes.c_int),
    ]


class LibusbConfigDescriptor(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8),
        ("bDescriptorType", ctypes.c_uint8),
        ("wTotalLength", ctypes.c_uint16),
        ("bNumInterfaces", ctypes.c_uint8),
        ("bConfigurationValue", ctypes.c_uint8),
        ("iConfiguration", ctypes.c_uint8),
        ("bmAttributes", ctypes.c_uint8),
        ("MaxPower", ctypes.c_uint8),
        ("interface", ctypes.POINTER(LibusbInterface)),
        ("extra", ctypes.POINTER(ctypes.c_uint8)),
        ("extra_length", ctypes.c_int),
    ]


def _load_libusb() -> ctypes.CDLL:
    candidates = [
        "/opt/homebrew/lib/libusb-1.0.dylib",
        "/usr/local/lib/libusb-1.0.dylib",
        ctypes.util.find_library("usb-1.0"),
        "libusb-1.0.so.0",
        "libusb-1.0.dylib",
    ]
    for path in candidates:
        if not path:
            continue
        if path.startswith("/") and not os.path.exists(path):
            continue
        try:
            return ctypes.cdll.LoadLibrary(path)
        except OSError:
            continue
    raise RuntimeError("Could not locate libusb-1.0 (install with `brew install libusb` on macOS)")


def _parse_extra_descriptors(extra_ptr, extra_len: int):
    if not extra_ptr or extra_len <= 0:
        return []
    raw = bytes(extra_ptr[i] for i in range(extra_len))
    out = []
    idx = 0
    while idx + 2 <= len(raw):
        dlen = raw[idx]
        if dlen < 2 or idx + dlen > len(raw):
            out.append(("RAW", raw[idx:]))
            break
        dtype = raw[idx + 1]
        out.append((dtype, raw[idx : idx + dlen]))
        idx += dlen
    return out


def main() -> int:
    lib = _load_libusb()

    lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_init.restype = ctypes.c_int
    lib.libusb_exit.argtypes = [ctypes.c_void_p]
    lib.libusb_get_device_list.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))]
    lib.libusb_get_device_list.restype = ctypes.c_ssize_t
    lib.libusb_free_device_list.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int]
    lib.libusb_get_device_descriptor.argtypes = [ctypes.c_void_p, ctypes.POINTER(LibusbDeviceDescriptor)]
    lib.libusb_get_device_descriptor.restype = ctypes.c_int
    lib.libusb_get_config_descriptor.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint8,
        ctypes.POINTER(ctypes.POINTER(LibusbConfigDescriptor)),
    ]
    lib.libusb_get_config_descriptor.restype = ctypes.c_int
    lib.libusb_free_config_descriptor.argtypes = [ctypes.POINTER(LibusbConfigDescriptor)]
    lib.libusb_get_bus_number.argtypes = [ctypes.c_void_p]
    lib.libusb_get_bus_number.restype = ctypes.c_uint8
    lib.libusb_get_device_address.argtypes = [ctypes.c_void_p]
    lib.libusb_get_device_address.restype = ctypes.c_uint8
    lib.libusb_open.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_open.restype = ctypes.c_int
    lib.libusb_close.argtypes = [ctypes.c_void_p]
    lib.libusb_get_string_descriptor_ascii.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint8,
        ctypes.c_char_p,
        ctypes.c_int,
    ]
    lib.libusb_get_string_descriptor_ascii.restype = ctypes.c_int

    ctx = ctypes.c_void_p()
    rc = lib.libusb_init(ctypes.byref(ctx))
    if rc != 0:
        print(f"libusb_init failed: {rc}", file=sys.stderr)
        return 1

    devs = ctypes.POINTER(ctypes.c_void_p)()
    cnt = lib.libusb_get_device_list(ctx, ctypes.byref(devs))
    if cnt < 0:
        print(f"libusb_get_device_list failed: {cnt}", file=sys.stderr)
        lib.libusb_exit(ctx)
        return 1

    found = False
    for i in range(cnt):
        dev = devs[i]
        desc = LibusbDeviceDescriptor()
        if lib.libusb_get_device_descriptor(dev, ctypes.byref(desc)) != 0:
            continue
        if desc.idVendor != VID_ALPHATHETA or desc.idProduct != PID_DDJ_FLX10:
            continue

        found = True
        bus = lib.libusb_get_bus_number(dev)
        addr = lib.libusb_get_device_address(dev)
        print(f"Found DDJ-FLX10 on Bus {bus:03d} Device {addr:03d}")
        print(
            f"  VID=0x{desc.idVendor:04x} PID=0x{desc.idProduct:04x} "
            f"bcdUSB=0x{desc.bcdUSB:04x} bcdDevice=0x{desc.bcdDevice:04x} "
            f"Class=0x{desc.bDeviceClass:02x} SubClass=0x{desc.bDeviceSubClass:02x} "
            f"Protocol=0x{desc.bDeviceProtocol:02x} NumConfigs={desc.bNumConfigurations}"
        )

        handle = ctypes.c_void_p()
        can_read_strings = lib.libusb_open(dev, ctypes.byref(handle)) == 0

        def get_str(idx: int) -> str:
            if not can_read_strings or idx == 0:
                return ""
            buf = ctypes.create_string_buffer(256)
            n = lib.libusb_get_string_descriptor_ascii(handle, idx, buf, 256)
            if n > 0:
                return f' "{buf.value.decode("ascii", "replace")}"'
            return ""

        if can_read_strings:
            print(f"  iManufacturer={desc.iManufacturer}{get_str(desc.iManufacturer)}")
            print(f"  iProduct={desc.iProduct}{get_str(desc.iProduct)}")
            print(f"  iSerialNumber={desc.iSerialNumber}{get_str(desc.iSerialNumber)}")

        for c in range(desc.bNumConfigurations):
            cfg_ptr = ctypes.POINTER(LibusbConfigDescriptor)()
            if lib.libusb_get_config_descriptor(dev, c, ctypes.byref(cfg_ptr)) != 0:
                continue
            cfg = cfg_ptr.contents
            print(
                f"\nConfiguration {cfg.bConfigurationValue}: "
                f"wTotalLength={cfg.wTotalLength}, bNumInterfaces={cfg.bNumInterfaces}, "
                f"MaxPower={cfg.MaxPower * 2}mA"
            )
            for iface_idx in range(cfg.bNumInterfaces):
                iface = cfg.interface[iface_idx]
                for alt_idx in range(iface.num_altsetting):
                    alt = iface.altsetting[alt_idx]
                    cls_name = CLASS_NAMES.get(alt.bInterfaceClass, f"0x{alt.bInterfaceClass:02x}")
                    sub_name = (
                        AUDIO_SUBCLASS_NAMES.get(alt.bInterfaceSubClass, f"0x{alt.bInterfaceSubClass:02x}")
                        if alt.bInterfaceClass == 0x01
                        else f"0x{alt.bInterfaceSubClass:02x}"
                    )
                    print(
                        f"  Interface {alt.bInterfaceNumber} (Alt {alt.bAlternateSetting}): "
                        f"Class=0x{alt.bInterfaceClass:02x} ({cls_name}), "
                        f"SubClass=0x{alt.bInterfaceSubClass:02x} ({sub_name}), "
                        f"Protocol=0x{alt.bInterfaceProtocol:02x}, "
                        f"Endpoints={alt.bNumEndpoints}, "
                        f"iInterface={alt.iInterface}{get_str(alt.iInterface)}"
                    )
                    for dtype, raw in _parse_extra_descriptors(alt.extra, alt.extra_length):
                        if alt.bInterfaceClass == 0x03 and dtype == 0x21 and len(raw) >= 9:
                            bcd_hid = raw[2] | (raw[3] << 8)
                            desc_len = raw[7] | (raw[8] << 8)
                            print(
                                f"    [HID Descriptor] bcdHID=0x{bcd_hid:04x}, "
                                f"NumDescriptors={raw[5]}, ReportDescType=0x{raw[6]:02x}, "
                                f"ReportDescLength={desc_len}"
                            )
                        elif alt.bInterfaceClass == 0x01 and alt.bInterfaceSubClass == 0x03:
                            subtype = raw[2] if len(raw) > 2 else -1
                            st_map = {1: "MS_HEADER", 2: "MIDI_IN_JACK", 3: "MIDI_OUT_JACK", 4: "ELEMENT"}
                            print(f"    [MIDI CS Desc] {st_map.get(subtype, f'sub={subtype}')}: {raw.hex(' ')}")
                        else:
                            print(f"    [Extra Desc 0x{dtype:02x}] ({len(raw)}B): {raw.hex(' ')}")

                    for ep_idx in range(alt.bNumEndpoints):
                        ep = alt.endpoint[ep_idx]
                        direction = "IN " if (ep.bEndpointAddress & 0x80) else "OUT"
                        ttype = TRANSFER_TYPES.get(ep.bmAttributes & 0x03, "?")
                        max_pkt = ep.wMaxPacketSize & 0x07FF
                        mult = ((ep.wMaxPacketSize >> 11) & 0x03) + 1
                        mult_str = f" (x{mult})" if mult > 1 else ""
                        print(
                            f"    EP 0x{ep.bEndpointAddress:02x} ({direction}) "
                            f"{ttype:11s} MaxPacket={max_pkt}{mult_str} bInterval={ep.bInterval}"
                        )

            lib.libusb_free_config_descriptor(cfg_ptr)

        if can_read_strings:
            lib.libusb_close(handle)

    lib.libusb_free_device_list(devs, 1)
    lib.libusb_exit(ctx)

    if not found:
        print(f"DDJ-FLX10 (0x{VID_ALPHATHETA:04x}:0x{PID_DDJ_FLX10:04x}) not found.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
