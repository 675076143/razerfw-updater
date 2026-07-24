"""Razer's 90-byte HID feature report.

Layout mirrors OpenRazer's `struct razer_report`:

    [0]     status
    [1]     transaction_id
    [2:4]   remaining_packets (big-endian)
    [4]     protocol_type
    [5]     data_size
    [6]     command_class
    [7]     command_id
    [8:88]  arguments (80 bytes, zero-padded)
    [88]    crc
    [89]    reserved
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

REPORT_SIZE = 90
ARGUMENTS_SIZE = 80
_STRUCT = struct.Struct(">BBHBBBB80sBB")

# Checksum covers these byte indices, inclusive of start, exclusive of stop.
_CRC_START, _CRC_STOP = 2, 88


def checksum(raw: bytes) -> int:
    """XOR of report bytes 2..87. Matches OpenRazer's razer_calculate_crc()."""
    result = 0
    for byte in raw[_CRC_START:_CRC_STOP]:
        result ^= byte
    return result


@dataclass(frozen=True)
class RazerReport:
    command_class: int
    command_id: int
    data_size: int
    arguments: bytes = b""
    transaction_id: int = 0xFF
    status: int = 0x00
    remaining_packets: int = 0x0000
    protocol_type: int = 0x00

    def pack(self) -> bytes:
        if len(self.arguments) > ARGUMENTS_SIZE:
            raise ValueError(
                f"arguments must be at most {ARGUMENTS_SIZE} bytes, got {len(self.arguments)}"
            )
        raw = _STRUCT.pack(
            self.status,
            self.transaction_id,
            self.remaining_packets,
            self.protocol_type,
            self.data_size,
            self.command_class,
            self.command_id,
            self.arguments.ljust(ARGUMENTS_SIZE, b"\x00"),
            0x00,  # crc placeholder
            0x00,  # reserved
        )
        return raw[:88] + bytes([checksum(raw)]) + raw[89:]

    @classmethod
    def unpack(cls, raw: bytes) -> RazerReport:
        if len(raw) != REPORT_SIZE:
            raise ValueError(f"report must be exactly {REPORT_SIZE} bytes, got {len(raw)}")
        (status, transaction_id, remaining, protocol, size,
         cmd_class, cmd_id, arguments, _crc, _reserved) = _STRUCT.unpack(raw)
        return cls(
            command_class=cmd_class,
            command_id=cmd_id,
            data_size=size,
            arguments=arguments,
            transaction_id=transaction_id,
            status=status,
            remaining_packets=remaining,
            protocol_type=protocol,
        )
