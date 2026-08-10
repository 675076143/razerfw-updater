"""Pure RACE frame + HID report build/parse for the Airoha BlackShark V3 Pro.

No I/O. This module is the safety keystone of the RACE transport: it is the only
place that constructs a RACE frame, and it constructs **only** the race IDs in
``READ_ONLY_OPCODES`` -- ``0x1C07`` (``RACE_FOTA_GET_VERSION``, rung 1),
``0x1C00`` (``RACE_FOTA_INQUIRY``, rung 2) and ``0x0431`` (partition SHA-256,
rung 4), each read-only and parseable in a single 62-byte report. Every other
opcode -- erase, write, commit, ``0x1C08`` session-open -- raises here at
construction.

Framing, all confirmed in ``docs/re/airoha-flash-protocol.md`` (*The RACE frame,
byte for byte*), rebuilt from first principles and matched byte-for-byte against
the RE's oracle::

    RACE frame (from the channel byte):
      [channel][packet_type][race_type][packet_len LE u16][race_id LE u16][payload]
      packet_len = len(payload) + 2   (counts race_id..end)

    HID report (HidTransport::parseTxDataToPacket, mtu = 59):
      [report_id=0x06][nbytes][channel][frame bytes from offset 1 onward][zero pad]
      every report is REPORT_SIZE (62) bytes

Rung 1 (the version read) is on the ordinary command plane, ``packet_type`` (aka
``pt``) ``0x05``; rungs 2 and 4 (FOTA inquiry, partition SHA-256) are on the flash
plane, ``pt 0x15``. ``race_type`` is ``0x5A`` (``CMD_NEED_RESP``) for every
request built here; replies arrive as a ``0x5D`` event.

**Single report only.** A frame whose body exceeds the 59-byte MTU raises rather
than truncating -- chunking belongs to a later spec.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

#: opcode identities
RACE_VERSION_READ = 0x1C07      # rung 1 -- version read              (pt 0x05)
RACE_FOTA_INQUIRY = 0x1C00      # rung 2 -- FOTA inquiry / geometry    (pt 0x15)
RACE_PARTITION_SHA256 = 0x0431  # rung 4 -- partition SHA-256          (pt 0x15)

#: The only race IDs the shipped RACE code may build or send. Read-only in nature
#: and each parseable in a single 62-byte report. 0x0433 is deliberately ABSENT:
#: read-only but its erased-status bitmap overflows one report (see the spec's
#: "Why rung 3 is deferred"); it is added only when multi-report reassembly exists.
READ_ONLY_OPCODES = frozenset(
    {
        RACE_VERSION_READ,
        RACE_FOTA_INQUIRY,
        RACE_PARTITION_SHA256,
    }
)

#: Named here so a future author cannot fold one into the read set by accident: the
#: disjointness test fails loudly if they do. Every one writes device state.
DESTRUCTIVE_OPCODES = frozenset(
    {
        0x1C08,  # session open -- writes device state (Gap 31)
        0x1C06,  # write state
        0x0404,  # partition erase
        0x0402,  # page program
        0x1C02,  # commit
        0x1C0A,  # start transaction
        0x1C03,  # cancel
    }
)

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
PACKET_TYPE_CMD = 0x05    # ordinary command plane (rung 1)
PACKET_TYPE_FLASH = 0x15  # flash plane (rungs 2, 4)
#: Version read is on the ordinary command plane, not the flash plane (0x15).
#: Back-compat name: the rung-1 builder and ``build_reply`` still use this.
PACKET_TYPE = PACKET_TYPE_CMD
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


def _format_read_only_opcodes() -> str:
    """Render READ_ONLY_OPCODES as a stable, numerically-sorted hex set."""
    return "{" + ", ".join(f"0x{x:04X}" for x in sorted(READ_ONLY_OPCODES)) + "}"


def build_race_report(
    race_id: int, payload: bytes, *, packet_type: int = PACKET_TYPE_CMD
) -> bytes:
    """Build a 62-byte HID report for ``race_id`` -- allowlisted to READ_ONLY_OPCODES."""
    if race_id not in READ_ONLY_OPCODES:
        raise RaceFrameError(
            f"race ID 0x{race_id:04X} is not in READ_ONLY_OPCODES "
            f"{_format_read_only_opcodes()}; this module builds only read-only "
            "opcodes. Erase/write/commit/session-open frames cannot be "
            "constructed here."
        )
    return _build_report(race_id, payload, packet_type=packet_type)


def build_version_read_report(role: int = ROLE_AGENT) -> bytes:
    """Build the rung-1 report for ``role`` (0x00 agent, 0x01 partner)."""
    if role not in (ROLE_AGENT, ROLE_PARTNER):
        raise RaceFrameError(f"unknown version-read role {role:#04x}")
    return build_race_report(RACE_VERSION_READ, bytes([role]), packet_type=PACKET_TYPE_CMD)


def build_inquiry_report() -> bytes:
    """Rung 2 -- RACE_FOTA_INQUIRY (0x1C00), payload [0x00], flash plane."""
    return build_race_report(
        RACE_FOTA_INQUIRY, bytes([0x00]), packet_type=PACKET_TYPE_FLASH
    )


def build_sha256_report(
    *, storage_type: int, role: int, address: int, length: int
) -> bytes:
    """Rung 4 -- RACE_PARTITION_SHA256 (0x0431).

    Payload: [storage_type u8][role u8][address u32 LE][length u32 LE]. Field order
    (storage_type first, role second) is RE-confirmed; do not swap. ``storage_type``
    is keyword-only with no default -- it MUST be threaded from the rung-2 reply,
    never guessed, so omitting it is a TypeError rather than a plausible-looking 0.
    """
    payload = (
        bytes([storage_type & 0xFF, role & 0xFF])
        + (address & 0xFFFFFFFF).to_bytes(4, "little")
        + (length & 0xFFFFFFFF).to_bytes(4, "little")
    )
    return build_race_report(
        RACE_PARTITION_SHA256, payload, packet_type=PACKET_TYPE_FLASH
    )


def frame_race_id(report: bytes) -> int:
    """Read the race ID out of a built report (LE at report offset 7..8)."""
    if len(report) < _RACE_ID_HI + 1:
        raise RaceFrameError("report too short to carry a race ID")
    return report[_RACE_ID_LO] | (report[_RACE_ID_HI] << 8)


#: Fixed offsets used by the single-frame-request shape check below. See
#: ``_build_report``: report = [id, nbytes, channel] + [pt, race_type, len_lo,
#: len_hi, id_lo, id_hi] + payload + zero pad, so nbytes == 6 + len(payload) and
#: packet_len == len(payload) + 2, giving the invariant nbytes == packet_len + 4.
_NBYTES = 1
_RACE_TYPE = 4
_PACKET_LEN_LO = 5
_PACKET_LEN_HI = 6
_FRAME_START = 3


def assert_allowed(report: bytes) -> None:
    """Raise unless ``report`` is a single well-formed request frame whose race ID
    is in READ_ONLY_OPCODES.

    RACE packs more than one frame into a report in practice (replies do it --
    see ``_select_event_frame`` -- and nothing about the wire format forbids a
    request-shaped report doing the same). So "the report's opcode" is not the
    fixed-offset value alone: a report could carry a legitimate 0x1C07 request
    frame followed by a smuggled 0x1C08 session-open frame, and reading only
    offset 7..8 would miss it entirely. This function therefore first confirms
    the report is shaped like *exactly one* request frame plus zero padding --
    request report ID, request race_type, and ``nbytes`` matching the frame's own
    declared ``packet_len`` with nothing but zero bytes after it -- before
    trusting the race ID it reads. That rejects packed multi-frame reports,
    reports with non-zero bytes smuggled after the declared frame, and
    reply-shaped reports (wrong report ID / race_type), in addition to the
    disallowed-opcode case the READ_ONLY_OPCODES check alone used to catch.

    The transport calls this on every send, so even a caller that bypasses the
    builder and hands the transport raw bytes cannot put another opcode -- or a
    second, hidden opcode -- on the wire through shipped code.
    """
    if len(report) <= _PACKET_LEN_HI:
        raise RaceFrameError("report too short to carry a RACE frame header")
    if report[0] != HID_REPORT_ID:
        raise RaceFrameError(
            f"report ID {report[0]:#04x} != {HID_REPORT_ID:#04x}; not a request "
            "report this transport may send"
        )
    if report[_RACE_TYPE] != RACE_TYPE_REQUEST:
        raise RaceFrameError(
            f"race_type {report[_RACE_TYPE]:#04x} != {RACE_TYPE_REQUEST:#04x}; "
            "not a single command request"
        )
    packet_len = report[_PACKET_LEN_LO] | (report[_PACKET_LEN_HI] << 8)
    nbytes = report[_NBYTES]
    expected_nbytes = packet_len + 4
    if nbytes != expected_nbytes:
        raise RaceFrameError(
            f"nbytes {nbytes} does not match this frame's own packet_len "
            f"{packet_len} (expected {expected_nbytes}); report may pack more "
            "than one frame"
        )
    frame_end = _FRAME_START + nbytes
    if frame_end > len(report):
        raise RaceFrameError("declared frame runs past the end of the report")
    if any(report[frame_end:]):
        raise RaceFrameError(
            "non-zero bytes after the declared frame; report may smuggle a "
            "second frame past the padding"
        )
    race_id = frame_race_id(report)
    if race_id not in READ_ONLY_OPCODES:
        raise RaceFrameError(
            f"refusing to send race ID {race_id:#06x}; only "
            f"{_format_read_only_opcodes()} are permitted by this transport"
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


class Frame(NamedTuple):
    """One RACE frame lifted from a reply's frame region. No interpretation."""

    race_type: int
    packet_len: int
    raw: bytes


def walk_frames(frames: bytes) -> list[Frame]:
    """Return the ordered list of RACE frames packed in a reply's frame region.

    Pure. No selection, no interpretation -- this is what records whether a reply
    packs an 0x5B ack ahead of the 0x5D event, whether an ack arrives alone, and in
    what order (Gap 35), as observed data. Each frame's own packet_len (payload + 2)
    advances the cursor; a frame whose declared length runs past the buffer stops
    the walk without raising, so a truncated/overrun report degrades to the frames
    that did fit rather than an exception.
    """
    out: list[Frame] = []
    offset = 0
    n = len(frames)
    while offset + 6 <= n:
        packet_len = frames[offset + 2] | (frames[offset + 3] << 8)
        end = offset + 6 + max(0, packet_len - 2)
        if end > n:
            break
        raw = frames[offset:end]
        out.append(Frame(race_type=raw[1], packet_len=packet_len, raw=bytes(raw)))
        offset = end
    return out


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

    Reimplemented on ``walk_frames`` so there is one walking implementation.
    Behaviour is unchanged from phase 1: an event is preferred, otherwise the
    first frame is handed back so the caller's race_type check reports what
    actually arrived, otherwise the raw region.
    """
    walked = walk_frames(frames)
    for frame in walked:
        if frame.race_type == RESP_TYPE_EVENT:
            return frame.raw
    if walked:
        return walked[0].raw
    return frames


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


@dataclass(frozen=True)
class InquiryReply:
    """Parsed 0x1C00 reply. byte1 is recorded raw, not interpreted (Gap 29)."""

    status: int
    byte1_partition_id_or_count: int
    storage_type: int
    address: int
    length: int
    frames: tuple[Frame, ...]
    raw: bytes

    @property
    def ok(self) -> bool:
        return self.status == 0x00


@dataclass(frozen=True)
class Sha256Reply:
    """Parsed 0x0431 reply. Bytes 0-2 are unread; the digest is a fixed 32 bytes."""

    head: bytes            # payload bytes 0-2, recorded raw, unread by the vendor
    address_echo: int
    length_echo: int
    digest: bytes
    frames: tuple[Frame, ...]
    raw: bytes


def _ack_frame(race_id: int, packet_type: int) -> bytes:
    # Mirror the observed ack shape: packet_len 3, one 0x00 payload byte.
    return bytes([packet_type, 0x5B, 0x03, 0x00, race_id & 0xFF, (race_id >> 8) & 0xFF, 0x00])


def _wrap_reply(frame_after_channel: bytes) -> bytes:
    report = bytes([HID_REPLY_REPORT_ID, len(frame_after_channel), DEFAULT_CHANNEL])
    report += frame_after_channel
    if len(report) > REPORT_SIZE:
        raise RaceFrameError("canned reply exceeds a single report")
    report += bytes(REPORT_SIZE - len(report))
    return report


def build_inquiry_reply(
    *, status: int, byte1: int, storage_type: int,
    address: int, length: int, with_ack: bool = False,
    race_type: int = RESP_TYPE_EVENT,
) -> bytes:
    """Build a canned 0x1C00 reply -- for tests and the ladder's fakes.

    ``race_type`` defaults to ``RESP_TYPE_EVENT`` (0x5D) so existing callers keep
    their meaning unchanged. The opcode book's confirmed ``resp`` value for
    0x1C00 is actually **0x5B** (``docs/re/airoha-flash-protocol.md``, "The
    opcode book") -- pass ``race_type=0x5B`` to build that variant.
    """
    payload = (
        bytes([status, byte1, storage_type])
        + (address & 0xFFFFFFFF).to_bytes(4, "little")
        + (length & 0xFFFFFFFF).to_bytes(4, "little")
    )
    event = bytes([
        PACKET_TYPE_FLASH, race_type,
        (len(payload) + 2) & 0xFF, ((len(payload) + 2) >> 8) & 0xFF,
        RACE_FOTA_INQUIRY & 0xFF, (RACE_FOTA_INQUIRY >> 8) & 0xFF,
    ]) + payload
    ack = _ack_frame(RACE_FOTA_INQUIRY, PACKET_TYPE_FLASH) if with_ack else b""
    return _wrap_reply(ack + event)


def build_sha256_reply(
    *, address: int, length: int, digest: bytes,
    head: bytes = b"\x00\x00\x00", with_ack: bool = False,
) -> bytes:
    """Build a canned 0x0431 (0x5D) reply carrying a 32-byte digest."""
    if len(digest) != 32:
        raise RaceFrameError("digest must be 32 bytes")
    payload = (
        bytes(head[:3]).ljust(3, b"\x00")
        + (address & 0xFFFFFFFF).to_bytes(4, "little")
        + (length & 0xFFFFFFFF).to_bytes(4, "little")
        + digest
    )
    event = bytes([
        PACKET_TYPE_FLASH, RESP_TYPE_EVENT,
        (len(payload) + 2) & 0xFF, ((len(payload) + 2) >> 8) & 0xFF,
        RACE_PARTITION_SHA256 & 0xFF, (RACE_PARTITION_SHA256 >> 8) & 0xFF,
    ]) + payload
    ack = _ack_frame(RACE_PARTITION_SHA256, PACKET_TYPE_FLASH) if with_ack else b""
    return _wrap_reply(ack + event)


#: Per-command accepted reply race_types, from the opcode book's ``resp`` column
#: (``docs/re/airoha-flash-protocol.md``, "The opcode book", confidence: confirmed).
#: 0x1C00's confirmed resp is 0x5B; 0x5D is accepted too because the opcode book's
#: `resp` is what the *host class* will accept, and there is no hardware
#: observation yet for this command -- being liberal here costs nothing, and a
#: wrong guess costs the run. 0x0431's resp is 0x5D only, and that one IS
#: hardware-proven (rung 1 uses the same value) -- do not loosen it.
_INQUIRY_ACCEPTED_TYPES = frozenset({0x5B, RESP_TYPE_EVENT})
_SHA256_ACCEPTED_TYPES = frozenset({RESP_TYPE_EVENT})


def _unwrap_event(
    report: bytes, expected_race_id: int, accepted_types: frozenset[int]
) -> tuple[bytes, list[Frame]]:
    """Select the reply frame for ``expected_race_id`` from a possibly multi-frame
    reply, by race_id first and race_type second -- never by race_type alone.

    0x5B is both the observed ack race_type (seen ahead of rung 1's 0x5D event)
    and, per the opcode book, a legitimate *payload* race_type for other
    commands. A reply could in principle carry an 0x5B ack and an 0x5B payload
    frame for the same race_id, so "the first frame whose race_type matches" is
    not a safe selector. Among frames whose race_id matches AND whose race_type
    is in ``accepted_types``, the one with the larger ``packet_len`` wins -- an
    ack is ``packet_len`` 3; every payload-bearing reply this module builds is
    larger.
    """
    if len(report) < 3:
        raise RaceFrameError("reply shorter than the HID wrapper")
    if report[0] != HID_REPLY_REPORT_ID:
        raise RaceFrameError(
            f"reply report ID {report[0]:#04x} != {HID_REPLY_REPORT_ID:#04x}"
        )
    frames_region = report[3 : 3 + report[1]]
    frames = walk_frames(frames_region)
    candidates = [
        f for f in frames
        if len(f.raw) >= 6
        and (f.raw[4] | (f.raw[5] << 8)) == expected_race_id
        and f.race_type in accepted_types
    ]
    if not candidates:
        accepted = ", ".join(f"0x{t:02X}" for t in sorted(accepted_types))
        seen = ", ".join(
            f"race_type 0x{f.race_type:02X} race_id "
            f"0x{(f.raw[4] | (f.raw[5] << 8)) if len(f.raw) >= 6 else -1:04X}"
            for f in frames
        ) or "none"
        raise RaceFrameError(
            f"no frame with race ID {expected_race_id:#06x} and race_type in "
            f"{{{accepted}}} in reply; frames present: {seen}"
        )
    event = max(candidates, key=lambda f: f.packet_len).raw
    return event, frames


def parse_inquiry_reply(report: bytes) -> InquiryReply:
    event, frames = _unwrap_event(report, RACE_FOTA_INQUIRY, _INQUIRY_ACCEPTED_TYPES)
    if len(event) < 6 + 11:
        raise RaceFrameError("inquiry reply frame too short for its 11-byte payload")
    return InquiryReply(
        status=event[6],
        byte1_partition_id_or_count=event[7],
        storage_type=event[8],
        address=int.from_bytes(event[9:13], "little"),
        length=int.from_bytes(event[13:17], "little"),
        frames=tuple(frames),
        raw=bytes(report),
    )


def parse_sha256_reply(report: bytes) -> Sha256Reply:
    event, frames = _unwrap_event(report, RACE_PARTITION_SHA256, _SHA256_ACCEPTED_TYPES)
    if len(event) < 6 + 43:
        raise RaceFrameError("sha256 reply frame too short for a 32-byte digest")
    return Sha256Reply(
        head=bytes(event[6:9]),
        address_echo=int.from_bytes(event[9:13], "little"),
        length_echo=int.from_bytes(event[13:17], "little"),
        digest=bytes(event[17:49]),
        frames=tuple(frames),
        raw=bytes(report),
    )


def looks_like_inquiry_reply(report: bytes) -> bool:
    try:
        parse_inquiry_reply(report)
    except RaceFrameError:
        return False
    return True


def looks_like_sha256_reply(report: bytes) -> bool:
    try:
        parse_sha256_reply(report)
    except RaceFrameError:
        return False
    return True
