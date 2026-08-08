"""Deterministic blob drafting for updater families razerfw fully understands.

Today that is exactly one family: the CustomerFWU2Point5 framework
(`docs/re/ornata-v3-x-updater.md`), whose `DeviceUpdater.resources` declares
per-device metadata (`PID<N>`, `DevFWVer<N>`, image flags) and per-device
Intel-HEX line families (`Dev<N>FWLine*` / `Dev<N>FWLineNum`).

A drafted blob is a **write authorization** (CLAUDE.md constraint 3), so this
module never guesses: the image is selected by matching the *connected
device's* PID against the updater's *own declared* PIDs, assembled with the
validated Intel-HEX assembler, and every rule that cannot be met
deterministically is a named refusal, not a fallback. The gating oracle
(`tests/fetch/test_draft_oracle.py`) requires this module to re-derive the
hand-RE'd Ornata blob entry exactly or the feature does not ship.

Nothing here is a *decision* to write: the drafted entry still has to survive
human review and land in the index before `core/payload.py` will check an
image against it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from razerfw.core.version import Version
from razerfw.fetch.assemble import AssembleError, intel_hex_image_and_span
from razerfw.index.schema import Blob, BlobEncoding, BlobSource, BlobTransport

#: The neutral role this drafter emits. `role` is human semantics
#: ("keyboard", "dongle") that the vendor metadata does not encode, so the
#: drafter states the one thing it knows and leaves the naming to review.
_ROLE = "device"

#: ⚠ **`transport` is the one field not derived from the resources**, so it is
#: named here rather than buried in a constructor call. It is safe only because
#: `parse_family`'s `DeviceNum`/`PID<N>` gate admits exactly the
#: CustomerFWU2Point5 scheme, whose `BLVER 2.0` selects `FWUpdaterDLL`'s HID
#: branch (`docs/re/ornata-v3-x-updater.md`, "Device metadata"). The updater
#: that *does* carry BLE images -- the DeathAdder's `BLECustomerFWU` -- uses a
#: wholly different table (`Dock*`/`Mouse*`, no `DeviceNum`) and is refused at
#: that first gate; `tests/fetch/test_draft_oracle.py` pins that. If a future
#: family is ever admitted through the gate, this must become derived, because
#: razerfw must never push a BLE image over USB (CLAUDE.md, "Index").
_TRANSPORT = BlobTransport.USB


@dataclass(frozen=True)
class DraftRefusal:
    reason: str


@dataclass(frozen=True)
class FamilyInfo:
    device_index: int
    version: Version


@dataclass(frozen=True)
class DraftResult:
    blobs: tuple[Blob, ...]
    version: Version


def _as_int(value: object) -> int | None:
    """Metadata ints arrive as int or decimal string depending on the key.

    Not defensive breadth: in the real Ornata `DeviceUpdater.resources`,
    `DeviceNum` and `Dev<N>FWLineNum` come back from `read_resources` as
    `int` while `DevFWUpdate<N>`/`ExtraFWUpdate<N>`/`FlashFWUpdate<N>` come
    back as `str`. Both forms are live. `bool` is excluded deliberately --
    it subclasses `int` and no metadata field is ever one.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def parse_family(
    resources: dict[str, object], device_pid: str
) -> FamilyInfo | DraftRefusal:
    """Identify the CustomerFWU2Point5 metadata and the device it names.

    Refuses (never guesses) when the metadata is absent or incomplete, when no
    declared PID matches the connected device, or when more than one does.
    """
    device_num = _as_int(resources.get("DeviceNum"))
    if device_num is None or device_num < 1:
        return DraftRefusal(
            "updater family unknown: no CustomerFWU2Point5 'DeviceNum' "
            "metadata in the resources; the inventory report is the starting "
            "point for a manual RE pass"
        )

    matches: list[int] = []
    for n in range(1, device_num + 1):
        pid = resources.get(f"PID{n}")
        if not isinstance(pid, str):
            return DraftRefusal(
                f"updater family incomplete: PID{n} missing or not a string"
            )
        if pid.lower() == device_pid.lower():
            matches.append(n)

    if not matches:
        declared = ", ".join(
            str(resources.get(f"PID{n}")) for n in range(1, device_num + 1)
        )
        return DraftRefusal(
            f"no declared PID matches the connected device ({device_pid}); "
            f"the updater declares: {declared}. Drafting only ever selects "
            "the image for the device actually on the bus."
        )
    if len(matches) > 1:
        return DraftRefusal(
            f"ambiguous: {len(matches)} declared devices carry PID "
            f"{device_pid}; a deterministic selection is impossible"
        )

    n = matches[0]
    version_raw = resources.get(f"DevFWVer{n}")
    version = Version.parse(version_raw) if isinstance(version_raw, str) else None
    if version is None:
        return DraftRefusal(
            f"updater family incomplete: DevFWVer{n} missing or unparseable "
            f"({version_raw!r})"
        )
    return FamilyInfo(device_index=n, version=version)


def draft_blobs(
    resources: dict[str, object], device_pid: str
) -> DraftResult | DraftRefusal:
    """Draft the `blobs:` entry for the device `device_pid` names, or refuse.

    The returned blob's `sha256` and `start_address` are both *derived from
    the assembled records* -- nothing in the vendor metadata declares either,
    and a drafter that took them on trust would be authorizing bytes it had
    never seen.
    """
    info = parse_family(resources, device_pid)
    if isinstance(info, DraftRefusal):
        return info
    n = info.device_index

    flags = {
        name: _as_int(resources.get(f"{name}{n}"))
        for name in ("DevFWUpdate", "ExtraFWUpdate", "FlashFWUpdate")
    }
    if (
        flags["DevFWUpdate"] != 1
        or flags["ExtraFWUpdate"] != 0
        or flags["FlashFWUpdate"] != 0
    ):
        return DraftRefusal(
            f"multi-image or unusual device: DevFWUpdate{n}="
            f"{flags['DevFWUpdate']}, ExtraFWUpdate{n}={flags['ExtraFWUpdate']}, "
            f"FlashFWUpdate{n}={flags['FlashFWUpdate']} (need 1/0/0). "
            "Image roles and transports for multi-image devices are exactly "
            "the part that needs human RE."
        )

    candidate = Blob(
        role=_ROLE,
        sha256="",
        source=BlobSource.RESOURCE,
        transport=_TRANSPORT,
        encoding=BlobEncoding.INTEL_HEX_LINES,
        line_key=f"Dev{n}FWLine",
        count_key=f"Dev{n}FWLineNum",
    )
    try:
        image, start, _end = intel_hex_image_and_span(resources, candidate)
    except AssembleError as exc:
        return DraftRefusal(f"assembly/validation failed: {exc}")

    blob = Blob(
        role=_ROLE,
        sha256=hashlib.sha256(image).hexdigest(),
        source=BlobSource.RESOURCE,
        transport=_TRANSPORT,
        encoding=BlobEncoding.INTEL_HEX_LINES,
        start_address=start,
        line_key=f"Dev{n}FWLine",
        count_key=f"Dev{n}FWLineNum",
    )
    return DraftResult(blobs=(blob,), version=info.version)
