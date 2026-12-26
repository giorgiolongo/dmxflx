"""dmxflx — Art-Net to AlphaTheta DDJ-FLX10 USB HID DMX512 bridge."""

from __future__ import annotations

__version__ = "0.1.0"

_DRIVER_EXPORTS = {
    "CHUNK_PAYLOAD_SIZE",
    "DMX_CMD_ID",
    "FLX10DMX",
    "HID_USAGE_PAGE",
    "NUM_CHUNKS",
    "PID_DDJ_FLX10",
    "REPORT_SIZE",
    "VID_ALPHATHETA",
    "build_dmx_reports",
}

__all__ = [*sorted(_DRIVER_EXPORTS), "__version__"]


def __getattr__(name: str):
    if name in _DRIVER_EXPORTS:
        from . import driver

        return getattr(driver, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
