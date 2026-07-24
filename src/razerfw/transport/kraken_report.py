"""Framing for OpenRazer's razer_kraken_request_report.

The Kraken / BlackShark family does not use the standard 90-byte command report;
it reads EEPROM addresses with a 37-byte request whose response is pushed back as
an input report. Layout mirrors OpenRazer's `struct razer_kraken_request_report`:

    [0]      report_id
    [1]      destination
    [2]      length
    [3]      addr_h
    [4]      addr_l
    [5:37]   arguments (32 bytes, zero-padded)

Firmware lives at EEPROM address 0x0030 (2 bytes, BCD). See docs/hardware-notes.md.
"""

from __future__ import annotations

REQUEST_SIZE = 37
_ARGUMENTS_SIZE = 32

_REPORT_ID = 0x04
_DESTINATION = 0x20
_FIRMWARE_LENGTH = 0x02
_FIRMWARE_ADDRESS = 0x0030


def build_firmware_request() -> bytes:
    """The 37-byte output report that asks the device for its firmware version."""
    return bytes(
        [
            _REPORT_ID,
            _DESTINATION,
            _FIRMWARE_LENGTH,
            (_FIRMWARE_ADDRESS >> 8) & 0xFF,
            _FIRMWARE_ADDRESS & 0xFF,
        ]
    ) + bytes(_ARGUMENTS_SIZE)


def firmware_bytes(response: bytes) -> tuple[int, int]:
    """Extract (major, minor) from a Kraken firmware response report.

    OpenRazer reads response bytes [1] and [2] (the report id is at [0]).
    """
    if len(response) < 3:
        raise ValueError(f"kraken response must be at least 3 bytes, got {len(response)}")
    return response[1], response[2]
