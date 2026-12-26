"""Unit tests for DDJ-FLX10 HID DMX framing, backend selection, and Art-Net handling."""

from __future__ import annotations

import ctypes
import struct
import unittest

from dmxflx.bridge import (
    ARTNET_HEADER,
    OP_DMX,
    OP_POLL,
    OP_POLL_REPLY,
    build_art_poll_reply,
    parse_artnet_packet,
)
from dmxflx.driver import (
    CHUNK_PAYLOAD_SIZE,
    DMX_CMD_ID,
    NUM_CHUNKS,
    REPORT_SIZE,
    _Win32GUID,
    _Win32HIDDAttributes,
    _Win32HIDPCaps,
    _Win32SPDeviceInterfaceData,
    build_dmx_reports,
    default_backend_for_system,
    parse_channel_assignments,
)


class TestFLX10HIDProtocol(unittest.TestCase):
    def test_build_dmx_reports_all_zero(self) -> None:
        reports = build_dmx_reports(bytes(512))
        self.assertEqual(len(reports), NUM_CHUNKS)
        for idx, pkt in enumerate(reports, start=1):
            self.assertEqual(len(pkt), REPORT_SIZE)
            self.assertEqual(pkt[:6], bytes([0x00, DMX_CMD_ID, idx, 0x00, NUM_CHUNKS, 0x00]))
            self.assertEqual(pkt[6:], bytes(CHUNK_PAYLOAD_SIZE))

    def test_build_dmx_reports_chunk_boundaries(self) -> None:
        uni = bytearray(512)
        sentinels = {
            1: 0xAA,
            2: 0x55,
            3: 0xFF,
            121: 0x11,  # last byte of chunk 1
            122: 0x22,  # first byte of chunk 2
            243: 0x33,  # last byte of chunk 2
            244: 0x44,  # first byte of chunk 3
            365: 0x66,  # last byte of chunk 3
            366: 0x77,  # first byte of chunk 4
            487: 0x88,  # last byte of chunk 4
            488: 0x99,  # first byte of chunk 5
            512: 0xEE,  # final DMX channel
        }
        for ch, val in sentinels.items():
            uni[ch - 1] = val

        reports = build_dmx_reports(uni)
        self.assertEqual(reports[0][6], 0x00)
        self.assertEqual(reports[0][7:10], bytes([0xAA, 0x55, 0xFF]))
        self.assertEqual(reports[0][127], 0x11)
        self.assertEqual(reports[1][6], 0x22)
        self.assertEqual(reports[1][127], 0x33)
        self.assertEqual(reports[2][6], 0x44)
        self.assertEqual(reports[2][127], 0x66)
        self.assertEqual(reports[3][6], 0x77)
        self.assertEqual(reports[3][127], 0x88)
        self.assertEqual(reports[4][6], 0x99)
        self.assertEqual(reports[4][30], 0xEE)
        self.assertEqual(reports[4][31:], bytes(97))

        reconstructed = b"".join(r[6:] for r in reports)
        self.assertEqual(reconstructed[0], 0x00)
        self.assertEqual(reconstructed[1:513], bytes(uni))
        self.assertEqual(reconstructed[513:], bytes(97))

    def test_build_dmx_reports_rejects_invalid_length(self) -> None:
        with self.assertRaises(ValueError):
            build_dmx_reports(bytes(511))
        with self.assertRaises(ValueError):
            build_dmx_reports(bytes(513))

    def test_parse_channel_assignments(self) -> None:
        uni = parse_channel_assignments(["1=0xAA", "10=128", "512=255"])
        self.assertEqual(uni[0], 0xAA)
        self.assertEqual(uni[9], 128)
        self.assertEqual(uni[511], 255)

        with self.assertRaises(ValueError):
            parse_channel_assignments(["0=10"])
        with self.assertRaises(ValueError):
            parse_channel_assignments(["513=10"])
        with self.assertRaises(ValueError):
            parse_channel_assignments(["1=256"])

    def test_backend_selection_and_win32_struct_layouts(self) -> None:
        self.assertEqual(default_backend_for_system("Darwin"), "iokit")
        self.assertEqual(default_backend_for_system("Windows"), "win32")
        self.assertEqual(default_backend_for_system("Linux"), "hidapi")

        self.assertEqual(ctypes.sizeof(_Win32GUID), 16)
        self.assertEqual(ctypes.sizeof(_Win32HIDDAttributes), 12)
        self.assertEqual(ctypes.sizeof(_Win32HIDPCaps), 64)
        expected_iface_size = 32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(_Win32SPDeviceInterfaceData), expected_iface_size)


class TestArtNetProtocol(unittest.TestCase):
    def test_build_art_poll_reply(self) -> None:
        reply = build_art_poll_reply(b"\x7f\x00\x00\x01", 6454, 0x123)
        self.assertEqual(len(reply), 239)
        self.assertEqual(reply[:8], ARTNET_HEADER)
        self.assertEqual(struct.unpack_from("<H", reply, 8)[0], OP_POLL_REPLY)
        self.assertEqual(reply[10:14], b"\x7f\x00\x00\x01")
        self.assertEqual(struct.unpack_from("<H", reply, 14)[0], 6454)
        self.assertEqual(reply[18], 1)     # NetSwitch
        self.assertEqual(reply[19], 2)     # SubSwitch
        self.assertEqual(reply[190], 3)    # SwOut[0]
        self.assertEqual(reply[174], 0x80) # DMX output port
        self.assertTrue(reply[26:44].startswith(b"DDJ-FLX10 DMX\x00"))

    def test_parse_op_poll(self) -> None:
        pkt = ARTNET_HEADER + struct.pack("<H", OP_POLL) + struct.pack(">H", 14) + bytes([0, 0])
        self.assertEqual(parse_artnet_packet(pkt), (OP_POLL, {}))

    def test_parse_op_dmx(self) -> None:
        payload = bytes([0xAA, 0x55, 0xFF, 0x00, 0x10, 0x20])
        pkt = (
            ARTNET_HEADER
            + struct.pack("<H", OP_DMX)
            + struct.pack(">H", 14)
            + bytes([7, 0, 0x15, 0x02])
            + struct.pack(">H", len(payload))
            + payload
        )
        parsed = parse_artnet_packet(pkt)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        opcode, info = parsed
        self.assertEqual(opcode, OP_DMX)
        self.assertEqual(info["seq"], 7)
        self.assertEqual(info["net"], 2)
        self.assertEqual(info["subnet"], 1)
        self.assertEqual(info["universe"], 5)
        self.assertEqual(info["port_address"], 0x215)
        self.assertEqual(info["dmx"], payload)

    def test_parse_rejects_malformed_packets(self) -> None:
        self.assertIsNone(parse_artnet_packet(b"NOT-ARTNET"))
        self.assertIsNone(parse_artnet_packet(ARTNET_HEADER + struct.pack("<H", OP_DMX)))
        bad = (
            ARTNET_HEADER
            + struct.pack("<H", OP_DMX)
            + struct.pack(">H", 14)
            + bytes([0, 0, 0, 0])
            + struct.pack(">H", 100)
            + bytes(10)
        )
        self.assertIsNone(parse_artnet_packet(bad))


if __name__ == "__main__":
    unittest.main()
