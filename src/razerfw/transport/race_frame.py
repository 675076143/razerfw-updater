"""Pure RACE frame + HID report build/parse for the Airoha BlackShark V3 Pro.

No I/O. This module is the safety keystone of the RACE transport: it is the only
place that constructs a RACE frame, and it constructs **only** race ID
``0x1C07`` -- ``RACE_FOTA_GET_VERSION``, the one read-only, known-good-standalone
operation in the whole protocol (rung 1 of the safe ladder). Every other opcode --
erase, write, commit, ``0x1C08`` session-open -- raises here at construction.

Framing, all confirmed in ``docs/re/airoha-flash-protocol.md`` (*The RACE frame,
byte for byte*), rebuilt from first principles and matched byte-for-byte against
the RE's oracle::

    RACE frame (from the channel byte):
      [channel][packet_type][race_type][packet_len LE u16][race_id LE u16][payload]
      packet_len = len(payload) + 2   (counts race_id..end)

    HID report (HidTransport::parseTxDataToPacket, mtu = 59):
      [report_id=0x06][nbytes][channel][frame bytes from offset 1 onward][zero pad]
      every report is REPORT_SIZE (62) bytes

The version read is on the ordinary command plane, so ``packet_type`` is ``0x05``
(not the ``0x15`` the flash-path tasks set). ``race_type`` is ``0x5A``
(``CMD_NEED_RESP``); the reply is a ``0x5D`` event.

**Single report only.** A frame whose body exceeds the 59-byte MTU raises rather
than truncating -- chunking belongs to a later spec.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The only race ID this module -- and therefore the shipped RACE code -- may build.
RACE_VERSION_READ = 0x1C07
HID_REPORT_ID = 0x06
#: The reply arrives under a *different* report ID. The RE only ever established
#: the TX side (``parseTxDataToPacket`` emits ``movb $0x6``); it never covered
#: which report ID the device answers under. The BlackShark's own report
#: descriptor settles it: on vendor usage page 0xFF13 the collection declares
#: report ID 0x06 as **Output** (61 data bytes) and report ID 0x07 as **Input**
#: (61 data bytes). Asking for 0x06 on the input side matches nothing, which is
#: exactly how the first hardware probe failed. Read from the device, 2026-08-09.
HID_REPLY_REPORT_ID = 0x07
MTU = 59
REPORT_SIZE = 62
#: Version read is on the ordinary command plane, not the flash plane (0x15).
PACKET_TYPE = 0x05
RACE_TYPE_REQUEST = 0x5A  # CMD_NEED_RESP
RESP_TYPE_EVENT = 0x5D  # the 0x1C07 reply arrives as an event/notification
ROLE_AGENT = 0x00  # RACE_FW_VERSION_AGENT
ROLE_PARTNER = 0x01  # RACE_FW_VERSION_PARTNER
DEFAULT_CHANNEL = 0x00  # constructor default link selector -> channel 0x00

#: Fixed offsets into a built report, for the transport-boundary opcode re-check.
_RACE_ID_LO = 7  # report[7..8] = race_id LE (frame offset 5..6)
_RACE_ID_HI = 8


class RaceFrameError(Exception):
    """A frame could not be built or a reply could not be parsed/validated."""


@dataclass(frozen=True)
class VersionReply:
    """The parsed 0x1C07 reply. ``ok`` is status == 0 (inferred 'ok' value)."""

    status: int
    role: int
    data: bytes
    text: str

    @property
    def ok(self) -> bool:
        return self.status == 0x00


def _build_report(race_id: int, payload: bytes, *, packet_type: int) -> bytes:
    frame_after_channel = bytes(
        [
            packet_type,
            RACE_TYPE_REQUEST,
            (len(payload) + 2) & 0xFF,
            ((len(payload) + 2) >> 8) & 0xFF,
            race_id & 0xFF,
            (race_id >> 8) & 0xFF,
        ]
    ) + payload
    if len(frame_after_channel) > MTU:
        raise RaceFrameError(
            f"frame body {len(frame_after_channel)} bytes exceeds MTU {MTU}; "
            "this builder emits a single report only and will not truncate"
        )
    report = bytes([HID_REPORT_ID, len(frame_after_channel), DEFAULT_CHANNEL])
    report += frame_after_channel
    report += bytes(REPORT_SIZE - len(report))
    return report


def build_race_report(race_id: int, payload: bytes) -> bytes:
    """Build a 62-byte HID report for ``race_id`` -- allowlisted to 0x1C07 only."""
    if race_id != RACE_VERSION_READ:
        raise RaceFrameError(
            f"race ID 0x{race_id:04X} is not allowed; this module builds only "
            "0x1C07 (RACE_FOTA_GET_VERSION). Erase/write/commit/0x1C08 frames "
            "cannot be constructed here."
        )
    return _build_report(race_id, payload, packet_type=PACKET_TYPE)


def build_version_read_report(role: int = ROLE_AGENT) -> bytes:
    """Build the rung-1 report for ``role`` (0x00 agent, 0x01 partner)."""
    if role not in (ROLE_AGENT, ROLE_PARTNER):
        raise RaceFrameError(f"unknown version-read role {role:#04x}")
    return build_race_report(RACE_VERSION_READ, bytes([role]))


def frame_race_id(report: bytes) -> int:
    """Read the race ID out of a built report (LE at report offset 7..8)."""
    if len(report) < _RACE_ID_HI + 1:
        raise RaceFrameError("report too short to carry a race ID")
    return report[_RACE_ID_LO] | (report[_RACE_ID_HI] << 8)


def assert_allowed(report: bytes) -> None:
    """Raise unless ``report`` carries race ID 0x1C07.

    The transport calls this on every send, so even a caller that bypasses the
    builder and hands the transport raw bytes cannot put another opcode on the
    wire through shipped code.
    """
    race_id = frame_race_id(report)
    if race_id != RACE_VERSION_READ:
        raise RaceFrameError(
            f"refusing to send race ID {race_id:#06x}; only "
            f"{RACE_VERSION_READ:#06x} is permitted by this transport"
        )


def build_reply(*, status: int, role: int, data: bytes) -> bytes:
    """Build a canned 0x1C07 (0x5D) reply report -- for tests and round-trips.

    Mirrors the reply layout the device is inferred to emit: the same 3-byte HID
    wrapper, then ``packet_type, 0x5D, packet_len LE, race_id LE, status, role,
    data_len, data``.
    """
    payload = bytes([status, role, len(data)]) + data
    frame_after_channel = bytes(
        [
            PACKET_TYPE,
            RESP_TYPE_EVENT,
            (len(payload) + 2) & 0xFF,
            ((len(payload) + 2) >> 8) & 0xFF,
            RACE_VERSION_READ & 0xFF,
            (RACE_VERSION_READ >> 8) & 0xFF,
        ]
    ) + payload
    if len(frame_after_channel) > MTU:
        raise RaceFrameError("canned reply exceeds a single report")
    report = bytes([HID_REPLY_REPORT_ID, len(frame_after_channel), DEFAULT_CHANNEL])
    report += frame_after_channel
    report += bytes(REPORT_SIZE - len(report))
    return report


def _select_event_frame(frames: bytes) -> bytes:
    """Return the ``0x5D`` event frame from a reply that may pack several.

    Observed on hardware 2026-08-09: one reply report carries **two** RACE
    frames back to back -- an ``0x5B`` acknowledgement of the request, then the
    ``0x5D`` event holding the payload:

        05 5b 03 00 07 1c 00                          <- ack, packet_len 3
        05 5d 0c 00 07 1c 00 00 07 "1.3.3.0"          <- event, packet_len 12

    The RE never saw this: it read the frame builder, not a live reply. Reading
    only the first frame rejects a perfectly good answer as a wrong
    ``race_type``, which surfaces as an indistinguishable timeout.

    Frames are walked using each one's own ``packet_len`` (payload + 2), so a
    reply carrying only the event still parses. A frame whose length runs past
    the buffer stops the walk rather than raising, leaving the caller's own
    checks to produce the error message.
    """
    offset = 0
    first = b""
    while offset + 6 <= len(frames):
        packet_len = frames[offset + 2] | (frames[offset + 3] << 8)
        end = offset + 6 + max(0, packet_len - 2)
        if end > len(frames):
            break
        candidate = frames[offset:end]
        if not first:
            first = candidate
        if candidate[1] == RESP_TYPE_EVENT:
            return candidate
        offset = end
    # No event frame found: hand back the first frame so the caller's race_type
    # check reports what actually arrived.
    return first or frames


def parse_version_reply(report: bytes) -> VersionReply:
    """Unwrap and validate a 0x1C07 reply report; return the parsed fields.

    Raises ``RaceFrameError`` on any wrapper/opcode mismatch. A non-zero status
    is **not** an error here -- it is returned in the result (``ok`` is False) so
    the caller can report it verbatim; the RE never observed the version status
    byte, so its 'ok' value is inferred to be 0x00.
    """
    if len(report) < 3:
        raise RaceFrameError("reply shorter than the HID wrapper")
    if report[0] != HID_REPLY_REPORT_ID:
        raise RaceFrameError(
            f"reply report ID {report[0]:#04x} != {HID_REPLY_REPORT_ID:#04x}"
        )
    nbytes = report[1]
    frame = _select_event_frame(report[3 : 3 + nbytes])
    # frame = packet_type, race_type, len_lo, len_hi, id_lo, id_hi, status, role,
    #         data_len, data...
    if len(frame) < 9:
        raise RaceFrameError("reply frame too short for a version response")
    race_type = frame[1]
    if race_type != RESP_TYPE_EVENT:
        raise RaceFrameError(
            f"reply race_type {race_type:#04x} != {RESP_TYPE_EVENT:#04x}"
        )
    race_id = frame[4] | (frame[5] << 8)
    if race_id != RACE_VERSION_READ:
        raise RaceFrameError(f"reply race ID {race_id:#06x} != {RACE_VERSION_READ:#06x}")
    status = frame[6]
    role = frame[7]
    data_len = frame[8]
    data = bytes(frame[9 : 9 + data_len])
    if len(data) != data_len:
        raise RaceFrameError(
            f"reply declares {data_len} data bytes but carries {len(data)}"
        )
    text = data.decode("ascii", errors="replace")
    return VersionReply(status=status, role=role, data=data, text=text)


def looks_like_version_reply(report: bytes) -> bool:
    """Cheap predicate for the transport's read poll loop -- no exceptions."""
    try:
        parse_version_reply(report)
    except RaceFrameError:
        return False
    return True
