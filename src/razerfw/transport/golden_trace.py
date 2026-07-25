"""Golden-trace fixture: an ordered, firmware-scrubbed record of a USB flash.

Phase 3a commits these as fixtures; phase 3b's ReplayTransport replays them to
prove the flasher emits the same command framing byte-for-byte. Firmware payload
is NEVER stored inline -- every firmware chunk is an {offset,length,sha256}
placeholder (CLAUDE.md constraint 1, extended to fixtures by the phase-3a spec).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

#: One inline (non-firmware) payload above this many bytes is treated as a
#: firmware leak. Command framing (HID reports) is far smaller (<=64 bytes here).
MAX_INLINE_BYTES = 256
#: Total inline payload across a whole fixture above this is a leak even if every
#: individual transfer is small -- catches firmware streamed as tiny HID reports.
MAX_TOTAL_INLINE_BYTES = 65536


class Direction(Enum):
    OUT = "OUT"
    IN = "IN"


@dataclass(frozen=True)
class FirmwareChunk:
    offset: int   # running byte offset into the redacted firmware stream
    length: int
    sha256: str


@dataclass(frozen=True)
class Transfer:
    dir: Direction
    transfer_type: str          # "control" | "interrupt" | "bulk"
    setup: dict | None          # control setup fields, else None
    data_hex: str | None        # short inline payload (hex), or None if redacted
    firmware_chunk: FirmwareChunk | None


@dataclass(frozen=True)
class GoldenTrace:
    device: str
    description: str
    transfers: tuple[Transfer, ...]


def scrub_transfers(
    raw: list[dict], is_firmware: Callable[[dict, int], bool]
) -> list[Transfer]:
    """Turn raw {dir, transfer_type, setup, data(bytes)} transfers into Transfers,
    redacting any the predicate flags into an {offset,length,sha256} placeholder.

    `is_firmware(transfer, index)` is supplied by the caller: unit tests use a
    trivial rule; Part 4 derives it from the real capture's protocol structure.
    """
    out: list[Transfer] = []
    offset = 0
    for index, t in enumerate(raw):
        data: bytes = t.get("data") or b""
        direction = Direction(t["dir"])
        if is_firmware(t, index):
            out.append(
                Transfer(
                    direction, t["transfer_type"], t.get("setup"), None,
                    FirmwareChunk(offset, len(data), hashlib.sha256(data).hexdigest()),
                )
            )
            offset += len(data)
        else:
            out.append(
                Transfer(direction, t["transfer_type"], t.get("setup"), data.hex(), None)
            )
    return out


def _chunk_to_json(c: FirmwareChunk) -> dict:
    return {"offset": c.offset, "length": c.length, "sha256": c.sha256}


def _transfer_to_json(t: Transfer) -> dict:
    return {
        "dir": t.dir.value,
        "transfer_type": t.transfer_type,
        "setup": t.setup,
        "data_hex": t.data_hex,
        "firmware_chunk": None if t.firmware_chunk is None else _chunk_to_json(t.firmware_chunk),
    }


def dump_golden_trace(trace: GoldenTrace, path: Path) -> None:
    doc = {
        "device": trace.device,
        "description": trace.description,
        "transfers": [_transfer_to_json(t) for t in trace.transfers],
    }
    Path(path).write_text(json.dumps(doc, indent=2) + "\n")


def _transfer_from_json(d: dict) -> Transfer:
    fc = d.get("firmware_chunk")
    return Transfer(
        dir=Direction(d["dir"]),
        transfer_type=d["transfer_type"],
        setup=d.get("setup"),
        data_hex=d.get("data_hex"),
        firmware_chunk=None if fc is None else FirmwareChunk(fc["offset"], fc["length"], fc["sha256"]),
    )


def load_golden_trace(path: Path) -> GoldenTrace:
    doc = json.loads(Path(path).read_text())
    return GoldenTrace(
        device=doc["device"],
        description=doc["description"],
        transfers=tuple(_transfer_from_json(t) for t in doc["transfers"]),
    )


def assert_firmware_free(trace: GoldenTrace) -> None:
    """Raise AssertionError if any inline payload looks like leaked firmware, or a
    transfer is malformed. This is the last line of defense against committing
    firmware (constraint 1), so it checks structure and setup size, not just data.
    """
    total = 0
    for i, t in enumerate(trace.transfers):
        # Every transfer carries exactly one of an inline payload or a firmware
        # placeholder. Both-None means a corrupted/incomplete fixture (e.g. a
        # stripped firmware_chunk) and must not pass silently.
        assert (t.data_hex is None) != (t.firmware_chunk is None), (
            f"transfer {i}: must have exactly one of data_hex / firmware_chunk"
        )
        # setup is structured control metadata (a few short fields). Bound its
        # serialized size so payload can't be smuggled through it, and count it
        # toward the inline budget alongside data_hex.
        inline = 0
        if t.setup is not None:
            inline += len(json.dumps(t.setup, sort_keys=True))
        if t.data_hex is not None:
            inline += len(t.data_hex) // 2
        assert inline <= MAX_INLINE_BYTES, (
            f"transfer {i}: {inline} inline bytes exceeds {MAX_INLINE_BYTES}; "
            "firmware payload must be a firmware_chunk placeholder"
        )
        total += inline
    assert total <= MAX_TOTAL_INLINE_BYTES, (
        f"total inline payload {total} exceeds {MAX_TOTAL_INLINE_BYTES}; "
        "firmware may have leaked as many small inline transfers"
    )
