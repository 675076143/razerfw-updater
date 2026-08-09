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
import re
from dataclasses import dataclass, replace

from razerfw.core.version import Version
from razerfw.fetch.assemble import AssembleError, intel_hex_image_and_span
from razerfw.index.schema import Blob, BlobEncoding, BlobSource, BlobTransport

#: The neutral role this drafter emits. `role` is human semantics
#: ("keyboard", "dongle") that the vendor metadata does not encode, so the
#: drafter states the one thing it knows and leaves the naming to review.
_ROLE = "device"

#: ⚠ **`transport` is the one field not derived from the resources**, so it is
#: named here rather than buried in a constructor call. What makes it sound is
#: not the scheme but the *checked* `BLVER<N>`/`FWType<N>` precondition below:
#: `blver` is what selects the vendor's transport, and only `2.0` is the
#: stock-HID branch razerfw implements. `draft_blobs` refuses anything else, so
#: by the time this constant is used, USB HID has been established from the
#: table rather than assumed. Were that gate removed, razerfw could draft a
#: USB write authorization for a device that does not speak USB HID -- and it
#: must never push a BLE image over USB (CLAUDE.md, "Index").
_TRANSPORT = BlobTransport.USB

#: The only `BLVER` that selects `FWUpdaterDLL`'s stock-HID branch. `1.0`,
#: `1.1` and `3.0` select vendor-class WinUSB instead, which razerfw has no
#: path to at all (`docs/re/ornata-v3-x-updater.md`, "The bootloader-mode
#: protocol").
_SUPPORTED_BLVER = "2.0"

#: The only `FWType` whose image layout is the Intel-HEX writer this drafter
#: assembles with. The vendor's own guard is
#: `if (bLVer != 1f) { if (devFWType != 2) return; ... }`
#: (`CustomerFWU2Point5/FormFWUStep1.cs:1301-1305`), i.e. it branches on both.
#: It is also the BLE marker: the sibling BLE table declares `MouseFWType=4`.
_SUPPORTED_FWTYPE = 2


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


#: The inverse of the `Dev{n}FWLine` key `draft_blobs` emits below. Anchored at
#: both ends so `Dev2FWLineNum` cannot be read as the line family itself.
_LINE_KEY = re.compile(r"Dev(\d+)FWLine\Z")


def device_index_for_line_key(line_key: str | None) -> int | None:
    """The `N` in a `Dev<N>FWLine` family, or None if the key is not one.

    The forward direction of this binding is `draft_blobs`' `f"Dev{n}FWLine"`,
    where `n` is the index whose `PID{n}` matched the connected device. Read
    back, it is the only thing in an index entry that says *which device in a
    multi-device updater an image belongs to* -- and `line_key` is
    contributor-supplied, so without checking it back against `PID{n}` an entry
    can name one device and pin another's firmware. See
    `index/verify.py::_names_another_device`.

    Returns None for every other key shape (`DockFWLine`, sector families, raw
    keys). That is not a failure: those updaters carry one device's image and
    have no index to cross-check against.
    """
    if line_key is None:
        return None
    found = _LINE_KEY.fullmatch(line_key)
    return int(found.group(1)) if found else None


def declared_pid(resources: dict[str, object], index: int) -> str | None:
    """`PID<index>` as the updater declares it, or None if absent or not a string.

    Same access `parse_family` makes when it selects an image, kept here so the
    two never drift: the value that authorises a draft must be the value that
    later re-checks it.
    """
    pid = resources.get(f"PID{index}")
    return pid if isinstance(pid, str) else None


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
        found = (
            "it declares none"
            if "DeviceNum" not in resources
            else f"it declares DeviceNum={resources['DeviceNum']!r}"
        )
        return DraftRefusal(
            "updater family unknown: this drafter understands one updater "
            "layout, which lists its devices with a positive 'DeviceNum' key, "
            f"and {found}. Nothing here is wrong with your device -- razerfw "
            "just cannot read this updater's images automatically. The "
            "inventory report is the starting point for a manual RE pass."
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

    # The transport check, and the reason `_TRANSPORT` may be a constant.
    # `blver` is what selects the vendor's transport inside FWUpdaterDLL, so
    # this establishes USB HID from the table rather than assuming it.
    blver = resources.get(f"BLVER{n}")
    if blver != _SUPPORTED_BLVER:
        return DraftRefusal(
            f"unsupported transport: BLVER{n}={blver!r}, but razerfw drafts "
            f"only for BLVER {_SUPPORTED_BLVER}. The vendor's updater uses "
            "this value to choose how it talks to the device, and only "
            f"{_SUPPORTED_BLVER} selects the stock USB-HID path razerfw "
            "implements; the others select a vendor-class (WinUSB) path it "
            "has no route to. Drafting anyway would authorize a USB write to "
            "a device that may not speak USB HID."
        )

    fw_type = _as_int(resources.get(f"FWType{n}"))
    if fw_type != _SUPPORTED_FWTYPE:
        return DraftRefusal(
            f"unsupported image type: FWType{n}={resources.get(f'FWType{n}')!r}, "
            f"but razerfw drafts only for FWType {_SUPPORTED_FWTYPE}, the "
            "Intel-HEX layout it knows how to assemble. The vendor's own "
            "assembler guards on this value alongside BLVER, and it is also "
            "how BLE-flashed devices are marked."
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

    # `replace` rather than a second literal: two full constructor calls that
    # must stay in sync diverge silently the day someone adds a `Blob` field.
    blob = replace(
        candidate, sha256=hashlib.sha256(image).hexdigest(), start_address=start
    )
    return DraftResult(blobs=(blob,), version=info.version)
