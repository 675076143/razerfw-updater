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
    [88]    checksum
    [89]    reserved
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

REPORT_SIZE = 90
ARGUMENTS_SIZE = 80
_STRUCT = struct.Struct(">BBHBBBB80sBB")

# Checksum covers these byte indices, inclusive of start, exclusive of stop.
_CHECKSUM_START, _CHECKSUM_STOP = 2, 88

# Status byte (report[0]) values, from OpenRazer's `driver/razercommon.h`
# (`RAZER_CMD_*`, verified against openrazer-driver 3.12.2). The explanations
# are ours -- OpenRazer's own driver only branches on RAZER_CMD_SUCCESSFUL and
# does not surface human text for the rest. 0x04 in particular was observed
# on a real Razer DeathAdder V2 X HyperSpeed receiver (1532:009c): the
# receiver answered fine, but its own request to the paired wireless mouse
# timed out. See docs/hardware-notes.md for the 0x00 case (a device that
# doesn't speak this report format at all, e.g. the BlackShark's Kraken
# protocol).
STATUS_MESSAGES = {
    0x00: "device echoed back an unprocessed buffer -- it does not understand this report format",
    0x01: "device is still busy with a previous command",
    0x02: "success",
    0x03: "device reported failure processing the command",
    0x04: "the paired/wireless device did not respond -- check it is powered on and in range",
    0x05: "device does not support this command",
}


def describe_status(status: int) -> str:
    """Human explanation for a status byte, for error messages. Never raises."""
    return STATUS_MESSAGES.get(status, "unrecognised status")


def checksum(raw: bytes) -> int:
    """XOR of report bytes 2..87. Matches OpenRazer's razer_calculate_crc()."""
    if len(raw) != REPORT_SIZE:
        raise ValueError(f"report must be exactly {REPORT_SIZE} bytes, got {len(raw)}")
    result = 0
    for byte in raw[_CHECKSUM_START:_CHECKSUM_STOP]:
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

    def __post_init__(self) -> None:
        if len(self.arguments) > ARGUMENTS_SIZE:
            raise ValueError(
                f"arguments must be at most {ARGUMENTS_SIZE} bytes, got {len(self.arguments)}"
            )
        object.__setattr__(self, "arguments", self.arguments.ljust(ARGUMENTS_SIZE, b"\x00"))

    def pack(self) -> bytes:
        raw = _STRUCT.pack(
            self.status,
            self.transaction_id,
            self.remaining_packets,
            self.protocol_type,
            self.data_size,
            self.command_class,
            self.command_id,
            self.arguments,
            0x00,  # checksum placeholder
            0x00,  # reserved
        )
        return raw[:_CHECKSUM_STOP] + bytes([checksum(raw)]) + raw[_CHECKSUM_STOP + 1 :]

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
