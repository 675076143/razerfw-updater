"""Enter the bootloader, identify the device, and come straight back out.

Phase 3b stage 4. This is the cheapest possible test of everything the project
has reverse-engineered and never run, and it is deliberately not a flash:

    EnterDeviceMode(mode=1) -> re-enumerate as a bootloader -> identify
    (class 0x10 / id 0x80) -> DFUExit -> re-enumerate as 1532:02a2

**Nothing here erases or programs anything.** That is enforced structurally --
this module never imports `write_image` and never calls `erase` or `program`,
and a test walks its syntax tree to prove it. The application firmware is never
touched, so the failure mode that strands a device (an erased or half-written
image with nowhere to jump back to) is not reachable from here.

⚠ **It is not zero risk, and the one assumption it rests on is unverified.**
Some bootloaders set a sticky "update pending" flag on entry and refuse to
return to the application until a program completes. On such a device, entering
the bootloader *is already* the irreversible step and this buys nothing a flash
would not. Nothing in the RE tells us which kind this is -- Razer's updater
never enters the bootloader without going on to flash, so its code cannot
distinguish the two. Read `docs/ornata-abort-plan.md` before running this, in
particular the part about a second keyboard and about what recovering from a
failure actually costs.

**Requires the maintainer's D2.** Implementing it does not grant it.

## What it is really for

Four questions no further static work can touch, answered in one experiment:

- Does `1532:110E` enumerate at all? It is vendor-declared and has never been
  seen on a bus.
- Does the bootloader answer `0x10`/`0x80` at transaction id `0x00`?
- What is the re-enumeration timing, in both directions?
- Can we get **out** again?

And one the spec did not list, which the conformance review promoted to the
worst-consequence unknown: **what does the bootloader's HID report descriptor
look like?** `recover` refuses any device whose control interface was guessed
rather than identified from its descriptor, so if the bootloader declares its
feature report differently, `recover` would refuse the very device it exists to
rescue. This captures every descriptor the instant the bootloader appears,
*before* touching it, so the answer survives even if nothing else does.

## Everything is written to disk as it happens

The device being driven is the operator's keyboard, and after entry it stops
being one. Observations are appended and flushed line by line rather than
printed at the end, because the terminal may not be usable when the interesting
part happens.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime
from dataclasses import dataclass, field
from pathlib import Path

from razerfw.core.bootloader import wait_for_bootloader, wait_for_usb_id
from razerfw.core.device import DetectedDevice
from razerfw.core.lock import process_lock
from razerfw.core.payload import PayloadError, fetch_verified_image, select_usb_blob
from razerfw.fetch.cache import restore_owner
from razerfw.fetch.download import DEFAULT_CACHE, download_firmware
from razerfw.fetch.extract import extract_firmware
from razerfw.index.resolver import is_bootloader_id
from razerfw.index.schema import Index, IndexEntry
from razerfw.openrazer.daemon import start_daemon, stop_daemon

#: ⚠ The **only** device this command will touch, as a module constant.
#:
#: Locked decision 1 of the phase 3b spec: one device, the Ornata V3 X, because
#: it is the only one the maintainer has declared expendable. Deliberately *not*
#: an index field -- whether `expendable` belongs in the index is an open
#: question the maintainer has not decided, and a command that sends the
#: irreversible byte is the wrong place to pre-empt it. A constant here is the
#: most restrictive option available and it is reviewable in a diff.
ROUNDTRIP_USB_ID = "1532:02a2"


class RoundTripError(Exception):
    """Raised when the round-trip cannot proceed. The device was not entered."""


@dataclass
class RoundTripResult:
    entered: bool
    returned: bool
    bootloader_usb_id: str | None
    reported_pid: int | None
    record_path: Path
    notes: list[str] = field(default_factory=list)


class Recorder:
    """Append-and-flush observation log. Also prints, but never relies on it."""

    def __init__(self, path: Path, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self._monotonic = monotonic
        self._start = monotonic()
        self.notes: list[str] = []
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# razerfw round-trip observations\n\n")
        # Written under sudo, but the operator has to be able to read, edit and
        # paste this afterwards without another privilege escalation -- it is
        # the record that goes into docs/hardware-notes.md.
        restore_owner(path)

    def note(self, message: str) -> None:
        line = f"- `t+{self._monotonic() - self._start:7.3f}s`  {message}"
        self.notes.append(line)
        with self.path.open("a") as handle:
            handle.write(line + "\n")
            handle.flush()
        print(line, flush=True)


def _capture_descriptors(note: Callable[[str], None], root: Path) -> None:
    """Dump every hidraw report descriptor on the machine, as hex.

    Cheap, and it is the only chance to answer R1 with the device in a state we
    can still leave. Every node rather than just the interesting one: at this
    moment we do not yet know which node is interesting.
    """
    try:
        nodes = sorted(root.glob("hidraw*"))
    except OSError as exc:
        note(f"could not list {root}: {exc}")
        return
    for node in nodes:
        try:
            descriptor = (node / "device" / "report_descriptor").read_bytes()
        except OSError as exc:
            note(f"{node.name}: descriptor unreadable ({exc})")
            continue
        note(f"{node.name}: {len(descriptor)}-byte descriptor `{descriptor.hex()}`")


def _open_driver(device: DetectedDevice, entry: IndexEntry):
    """Default driver factory. Imported lazily to keep this module hardware-free."""
    from razerfw.drivers.registry import driver_for
    from razerfw.transport.hidraw import HidrawTransport

    return driver_for(entry.driver)(
        HidrawTransport(device.hidraw_path), transaction_id=entry.transaction_id
    )


def _enter_bootloader(device: DetectedDevice, entry: IndexEntry):
    """Open the control interface, send the entry command, close it."""
    from razerfw.drivers.registry import driver_for
    from razerfw.transport.hidraw import HidrawTransport

    with HidrawTransport(device.hidraw_path) as transport:
        driver = driver_for(entry.driver)(transport, transaction_id=entry.transaction_id)
        return driver.enter_bootloader()


def run_roundtrip(
    index: Index,
    *,
    confirm: bool,
    cache_dir: Path = DEFAULT_CACHE,
    record_path: Path | None = None,
    detect: Callable[[], list[DetectedDevice]] | None = None,
    read_version: Callable[[DetectedDevice, IndexEntry], object] | None = None,
    enter=_enter_bootloader,
    open_driver=_open_driver,
    wait_bootloader=wait_for_bootloader,
    wait_application=wait_for_usb_id,
    download=download_firmware,
    extract=extract_firmware,
    stop=stop_daemon,
    start=start_daemon,
    lock=process_lock,
    hidraw_root: Path = Path("/sys/class/hidraw"),
    monotonic: Callable[[], float] = time.monotonic,
) -> RoundTripResult:
    """Enter the bootloader, identify, and exit. Writes nothing to flash.

    With `confirm=False` every precondition is checked and nothing is entered,
    which is the useful rehearsal: it proves the image is on disk and verified,
    the daemon can be managed, and the device is the one we think it is.
    """
    if detect is None:  # pragma: no cover - the real detector needs a bus
        from razerfw.core.detect import detect_devices

        detect = detect_devices
    if read_version is None:
        from razerfw.core.session import read_version_over_hidraw

        read_version = read_version_over_hidraw

    with lock():
        return _roundtrip_locked(
            index, confirm=confirm, cache_dir=cache_dir, record_path=record_path,
            detect=detect, read_version=read_version, enter=enter,
            open_driver=open_driver, wait_bootloader=wait_bootloader,
            wait_application=wait_application, download=download, extract=extract,
            stop=stop, start=start, hidraw_root=hidraw_root, monotonic=monotonic,
        )


def _roundtrip_locked(
    index: Index,
    *,
    confirm: bool,
    cache_dir: Path,
    record_path: Path | None,
    detect,
    read_version,
    enter,
    open_driver,
    wait_bootloader,
    wait_application,
    download,
    extract,
    stop,
    start,
    hidraw_root: Path,
    monotonic,
) -> RoundTripResult:
    """The body, with the lock held."""
    # --- Preconditions. Every one of these is a hard refusal. ---

    device = next((d for d in detect() if d.usb_id == ROUNDTRIP_USB_ID), None)
    if device is None:
        raise RoundTripError(
            f"no {ROUNDTRIP_USB_ID} on the bus. The round-trip runs on that "
            "device and no other -- it is the only one declared expendable."
        )
    if is_bootloader_id(device.usb_id):  # pragma: no cover - contradicts the match above
        raise RoundTripError("that device is already in bootloader mode; run `razerfw recover`")
    if not device.control_verified:
        raise RoundTripError(
            f"{device.usb_id}: the control interface was guessed, not identified "
            "from its report descriptor; refusing to send a bootloader-entry "
            "command to a node we are not sure about"
        )

    entry = next((e for e in index.devices if e.usb_id == ROUNDTRIP_USB_ID), None)
    if entry is None:
        raise RoundTripError(f"{ROUNDTRIP_USB_ID} is not in the index")
    release = entry.latest
    if release is None:
        raise RoundTripError(f"{entry.usb_id}: the index lists no firmware for this device")

    # The image is required even though nothing is written, because failure
    # mode 2 -- a device that refuses to leave its bootloader -- turns the next
    # five minutes into a real flash, and that is not the moment to discover
    # the download is broken.
    try:
        blob = select_usb_blob(entry, release.blobs)
        image = fetch_verified_image(
            entry, release, blob, cache_dir, download=download, extract=extract
        )
    except PayloadError as exc:
        raise RoundTripError(
            f"{exc}. The round-trip writes nothing, but it refuses to start "
            "without a verified image on disk: if the device will not come back, "
            "flashing it is the only way out and there is no time to fix a "
            "download then."
        ) from exc

    # Timestamped, because a second run must not overwrite the first run's
    # record. These observations are the most expensive thing this project will
    # ever produce -- the first bytes anyone has seen on this wire -- and the
    # most likely moment for a second run is right after a confusing first one.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    record = Recorder(
        record_path or cache_dir / f"roundtrip-{stamp}.md", monotonic=monotonic
    )
    record.note(f"target {device.usb_id} on {device.hidraw_path}, control_verified=True")
    record.note(f"image {len(image)} bytes, sha256 {blob.sha256.lower()}, verified on disk")

    try:
        version = read_version(device, entry)
        record.note(f"application-mode version read: {version}")
    except Exception as exc:  # noqa: BLE001 - a failed read is data, not a crash
        record.note(f"application-mode version read FAILED: {exc}")

    record.note("application-mode report descriptors, for comparison:")
    _capture_descriptors(record.note, hidraw_root)

    if not confirm:
        record.note("dry run: stopping here. Nothing was entered.")
        return RoundTripResult(
            entered=False, returned=False, bootloader_usb_id=None, reported_pid=None,
            record_path=record.path, notes=record.notes,
        )

    stopped_daemon = stop()
    record.note(
        "openrazer-daemon stopped for the duration"
        if stopped_daemon
        else "openrazer-daemon was not running; nothing stopped, nothing to restart"
    )
    entered = returned = False
    bootloader_usb_id: str | None = None
    reported_pid: int | None = None
    try:
        record.note("sending EnterDeviceMode(mode=1) -- THE IRREVERSIBLE COMMAND")
        reply = enter(device, entry)
        entered = True
        record.note(
            f"entry acknowledged with status {reply.status:#04x}"
            if reply is not None
            else "entry was not acknowledged (expected: the device reboots and cannot answer)"
        )

        bootloader = wait_bootloader(detect=detect, expected_usb_id=entry.bootloader_usb_id)
        bootloader_usb_id = bootloader.usb_id
        record.note(f"re-enumerated as {bootloader.usb_id} on {bootloader.hidraw_path}")
        record.note(
            f"bootloader control_verified={bootloader.control_verified}"
            + ("" if bootloader.control_verified else "  <-- R1: recover would REFUSE this")
        )

        # Before anything is asked of it. This is the R1 answer, and it is the
        # observation most likely to be wanted later and least likely to survive
        # an improvised recovery.
        record.note("bootloader report descriptors:")
        _capture_descriptors(record.note, hidraw_root)

        driver = open_driver(bootloader, entry)
        reported_pid = driver.identify_bootloader()
        record.note(
            f"identify (0x10/0x80) returned {reported_pid:#06x}"
            + ("  <-- matches" if reported_pid == 0x02A2 else "  <-- UNEXPECTED")
        )

        record.note("sending DFUExit (0x10/0x05)")
        exit_reply = driver.exit_bootloader()
        record.note(
            f"exit answered with status {exit_reply.status:#04x}"
            if exit_reply is not None
            else "exit did not answer (expected; success is judged by re-enumeration)"
        )

        back = wait_application(entry.usb_id, detect=detect)
        returned = True
        record.note(f"returned as {back.usb_id} on {back.hidraw_path}")
    except Exception as exc:  # noqa: BLE001 - record before re-raising, always
        record.note(f"FAILED: {exc}")
        if entered and not returned:
            record.note(
                "the device is in bootloader mode. Follow docs/ornata-abort-plan.md, "
                "section C. `razerfw recover` is the way back, and it is a full flash."
            )
        raise
    finally:
        # A restart failure must never change the recorded outcome of the
        # round-trip itself -- misreporting success as failure invites a
        # destructive retry. Note it and move on.
        if stopped_daemon:
            try:
                start()
            except Exception as exc:  # noqa: BLE001 - record, never mask the outcome
                record.note(f"WARNING: could not restart openrazer-daemon: {exc}")
        record.note(f"observations written to {record.path}")

    return RoundTripResult(
        entered=entered, returned=returned, bootloader_usb_id=bootloader_usb_id,
        reported_pid=reported_pid, record_path=record.path, notes=record.notes,
    )
