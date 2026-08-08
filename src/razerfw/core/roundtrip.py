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
worst-consequence unknown -- R1: **what does the bootloader's HID report
descriptor look like?** `recover` refuses any device whose control interface was
guessed rather than identified from its descriptor, so if the bootloader
declares its feature report differently, `recover` would refuse the very device
it exists to rescue. Every descriptor is captured the instant the bootloader
appears, *before* touching it, so the answer survives even if nothing else does.

⚠ **That capture has to go over EP0, not sysfs.** The bootloader has no hidraw
node -- the D2 round-trip's central finding -- so a sysfs sweep would dump every
*other* device's descriptor, miss the only one that matters, and leave a log
that reads as complete. See `_capture_descriptors`. And the `control_verified`
flag it reports is settled here by an explicit `verify_control_interface` call:
detection's usbfs sweep is passive, so an unverified bootloader means nobody
looked, and saying "recover would REFUSE this" on that basis would be a false
alarm at the most alarming moment of the run.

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
from razerfw.core.lock import LockError, process_lock
from razerfw.core.payload import PayloadError, fetch_verified_image, select_usb_blob
from razerfw.core.record import Recorder
from razerfw.core.select import SelectionError, select_device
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
#:
#: Since 2026-08-08 a selector may *choose* the target among connected
#: devices, but the chosen device must still match this constant -- the
#: selector is user input, which this allowlist by design is not.
ROUNDTRIP_USB_ID = "1532:02a2"

#: How many times to retry re-opening the bootloader's usbfs interface after
#: `--pause-in-bootloader` ends, before giving up.
#:
#: The most likely reason a re-open fails at all is a race, not a real
#: problem: the operator's own `recover --allow-untested` in the second
#: terminal may still be inside its `close()` -- which issues
#: `USBDEVFS_RELEASEINTERFACE` -- at the exact instant they press Enter in
#: terminal 1. A few seconds of retrying gives that release a chance to land
#: before this treats it as a real failure. Unlike the lock re-acquisition
#: beside this one, a failure here is NOT allowed to fall through silently:
#: without a transport there is no way to send `DFUExit` at all.
_DEVICE_REOPEN_ATTEMPTS = 5
_DEVICE_REOPEN_RETRY_DELAY_S = 1.0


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


def _read_ep0_descriptor(device: DetectedDevice) -> bytes | None:
    """Default descriptor reader. Imported lazily to keep this module hardware-free."""
    from razerfw.core.access import read_control_descriptor

    return read_control_descriptor(device)


def _verify_control_interface(device: DetectedDevice) -> DetectedDevice:
    """Default verifier. Imported lazily to keep this module hardware-free."""
    from razerfw.core.access import verify_control_interface

    return verify_control_interface(device)


def _capture_descriptors(
    note: Callable[[str], None],
    root: Path,
    device: DetectedDevice | None = None,
    read_descriptor: Callable[[DetectedDevice], bytes | None] = _read_ep0_descriptor,
) -> bytes | None:
    """Dump every report descriptor obtainable, as hex. Returns `device`'s own.

    Cheap, and it is the only chance to answer R1 with the device in a state we
    can still leave. Two sources, because the interesting device may be missing
    from either:

    - **every hidraw node on the machine**, out of sysfs. Every node rather than
      just the interesting one: at this moment we do not yet know which node is
      interesting.
    - **`device`'s own descriptor over EP0**, when it has a usbfs handle.

    ⚠ **The second source is not a nicety, it is the point.** A bootloader-mode
    Ornata has **no hidraw node** -- that is the central finding of the D2
    round-trip -- so the sysfs sweep alone dumps every *other* device's
    descriptor, silently misses the only one that matters, and leaves a log that
    reads as complete. R1 would be lost on the one run where it is answerable.
    """
    try:
        nodes = sorted(root.glob("hidraw*"))
    except OSError as exc:
        note(f"could not list {root}: {exc}")
        nodes = []
    for node in nodes:
        try:
            descriptor = (node / "device" / "report_descriptor").read_bytes()
        except OSError as exc:
            note(f"{node.name}: descriptor unreadable ({exc})")
            continue
        note(f"{node.name}: {len(descriptor)}-byte descriptor `{descriptor.hex()}`")

    if device is None or device.usbfs is None:
        return None
    descriptor = read_descriptor(device)
    if descriptor is None:
        note(
            f"{device.usb_id}: EP0 descriptor unreadable -- and it has no hidraw "
            "node either, so this device's descriptor was NOT captured"
        )
        return None
    note(
        f"{device.usb_id} interface {device.usbfs.interface} over EP0 (no hidraw "
        f"node exists for it): {len(descriptor)}-byte descriptor `{descriptor.hex()}`"
    )
    return descriptor


def _open_driver(device: DetectedDevice, entry: IndexEntry):
    """Default driver factory. Imported lazily to keep this module hardware-free."""
    from razerfw.core.access import open_driver

    return open_driver(device, entry)


def _enter_bootloader(device: DetectedDevice, entry: IndexEntry):
    """Open the control interface, send the entry command, close it."""
    from razerfw.core.access import open_driver

    driver = open_driver(device, entry)
    try:
        return driver.enter_bootloader()
    finally:
        driver.transport.close()


def _pause_for_operator() -> None:
    """Default `--pause-in-bootloader` implementation: block on stdin.

    This is what the CLI passes when the operator asks to pause. It exists so
    a second terminal has a real device to test `recover --allow-untested`
    (a dry run) against, in the window between `identify` and `DFUExit` --
    the plain round-trip has no such window, it exits before a second
    terminal can act at all.

    Deliberately dumb: it does not time out, validate the input, or do
    anything with it -- it just blocks until Enter (or Ctrl-C, or a closed
    stdin) ends it. **Catching `KeyboardInterrupt`/`EOFError` is
    deliberately NOT done here** -- it happens once, at the call site in
    `_roundtrip_locked`, so that an injected test double which simply raises
    either exception exercises the exact same catch a real Ctrl-C or a real
    non-interactive `sudo` stdin would hit. Duplicating the catch here too
    would let this function silently absorb the exception before the call
    site's test coverage ever sees it.
    """
    # The `1532:110e` below is the Ornata's own bootloader PID (index
    # `bootloader_usb_id`) -- a future family with a different bootloader PID
    # must not reuse this banner verbatim. It carries no `--allow-untested`
    # because `recover` resolves that bootloader PID back to the application
    # entry `1532:02a2`, which is `maintainer-verified`, before the trust
    # check -- a family still at `trust: untested` would need the flag.
    input(
        "\n>>> Paused in the bootloader. In another terminal, run:\n"
        "        sudo .venv/bin/razerfw recover 1532:110e\n"
        "    (a dry run -- it writes nothing) to see whether recover reaches "
        "this device.\n"
        "    Press Enter here -- or Ctrl-C -- to release the pause and send "
        "DFUExit.\n"
    )


#: The incident guidance for "the bootloader could not be re-opened after the
#: pause", worded once and used by both ways that can happen -- retries
#: exhausted, or the operator hitting Ctrl-C while they were in progress.
#: Two hand-maintained copies of an incident message is exactly the kind of
#: thing that goes stale, and this is the message an operator reads at the
#: least convenient possible moment.
_DEVICE_UNREACHABLE_GUIDANCE = (
    "DFUExit could NOT be sent. Nothing was erased, so the device's original "
    "application image is intact: it has previously been observed to return "
    "to the application on its own within about five minutes. Wait for that "
    "before escalating; see docs/ornata-abort-plan.md."
)


def _reopen_bootloader_driver(open_driver, bootloader, entry, sleep, note):
    """Re-open `bootloader` after the pause, retrying transient failures.

    Unlike the lock re-acquisition beside this call in `_roundtrip_locked`, a
    failure here is not survivable and must not be swallowed: with no
    transport there is no way to send `DFUExit`. But the device is not
    thereby stranded forever -- `roundtrip` erases nothing, so its
    application image is exactly as intact as it was before entry, and the
    bootloader has been observed to self-exit back to that image on its own.
    So this raises after recording exactly that, rather than pretending the
    run succeeded or leaving the operator to guess what state the device is in.

    ⚠ **`KeyboardInterrupt` during the retry loop -- most likely inside
    `sleep()` -- is caught here too, narrowly, and only to record the same
    guidance before re-raising it unchanged.** This is not the pause's
    Ctrl-C handling repeated: that one *swallows* the interrupt and proceeds
    to `DFUExit` regardless, because at that point the device is untouched
    and waiting. Here the device may not even be open, so there is nothing
    to fall through to -- the operator still gets interrupt semantics and a
    non-zero exit, they are just told first. This window is worth the
    special case where the pause's other failure modes are not: it is new
    (it did not exist before the device was closed for the pause at all),
    and it only opens once the re-open is already failing -- precisely the
    moment an operator reaches for Ctrl-C.
    """
    last_exc: Exception | None = None
    try:
        for attempt in range(1, _DEVICE_REOPEN_ATTEMPTS + 1):
            try:
                driver = open_driver(bootloader, entry)
            except Exception as exc:  # noqa: BLE001 - recorded, retried, or fatal below
                last_exc = exc
                note(f"re-open attempt {attempt}/{_DEVICE_REOPEN_ATTEMPTS} failed: {exc}")
                if attempt < _DEVICE_REOPEN_ATTEMPTS:
                    sleep(_DEVICE_REOPEN_RETRY_DELAY_S)
                continue
            note(f"device re-opened after the pause (attempt {attempt}/{_DEVICE_REOPEN_ATTEMPTS})")
            return driver
    except KeyboardInterrupt:
        note(f"re-open interrupted (Ctrl-C) before it finished -- {_DEVICE_UNREACHABLE_GUIDANCE}")
        raise

    note(f"could not re-open the bootloader after the pause -- {_DEVICE_UNREACHABLE_GUIDANCE}")
    raise RoundTripError(
        f"could not re-open {bootloader.usb_id} after the pause: {last_exc}"
    ) from last_exc


def run_roundtrip(
    index: Index,
    *,
    confirm: bool,
    selector: str | None = None,
    cache_dir: Path = DEFAULT_CACHE,
    record_path: Path | None = None,
    detect: Callable[[], list[DetectedDevice]] | None = None,
    read_version: Callable[[DetectedDevice, IndexEntry], object] | None = None,
    enter=_enter_bootloader,
    open_driver=_open_driver,
    verify_interface=_verify_control_interface,
    read_descriptor=_read_ep0_descriptor,
    pause: Callable[[], None] | None = None,
    wait_bootloader=wait_for_bootloader,
    wait_application=wait_for_usb_id,
    download=download_firmware,
    extract=extract_firmware,
    stop=stop_daemon,
    start=start_daemon,
    lock=process_lock,
    hidraw_root: Path = Path("/sys/class/hidraw"),
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> RoundTripResult:
    """Enter the bootloader, identify, and exit. Writes nothing to flash.

    With `confirm=False` every precondition is checked and nothing is entered,
    which is the useful rehearsal: it proves the image is on disk and verified,
    the daemon can be managed, and the device is the one we think it is.

    `pause`, when not `None`, is called once, after `identify` and before
    `DFUExit` -- the CLI's `--pause-in-bootloader`. It gives a second terminal
    a real bootloader-mode device to run `recover --allow-untested` (a dry
    run) against, which the plain round-trip never offers: it exits before a
    second terminal could act at all. `None` (the default) means no pause,
    and that default must never change -- every existing caller and test
    depends on the round-trip running start to finish uninterrupted.

    ⚠ **The lock is released for the pause window and best-effort
    re-acquired afterwards -- but only when `pause is not None`.** The lock
    exists to stop a second razerfw process touching a device mid-sequence,
    which is exactly backwards during the pause: the whole point is a second
    terminal's `recover --allow-untested` touching this same device while
    this process sits idle. Holding the lock through the pause (as shipped
    in 1c5b592) makes that rehearsal impossible -- found on hardware, at the
    cost of a real bootloader entry that produced nothing (2026-08-08).
    Re-acquisition is deliberately best-effort and never gates `DFUExit`
    (see `_roundtrip_locked`): a stuck or refused re-acquire must fall
    straight through to the exit, or this becomes a device-stranding trap
    by a different route than the one the Ctrl-C handling was built to
    avoid.

    ⚠ **The bootloader's usbfs interface claim is released for the pause
    window too, and re-acquired before `DFUExit` -- but that re-acquisition
    is NOT best-effort.** The lock fix alone (2026-08-08) was not enough:
    `_roundtrip_locked` kept the bootloader driver open for the whole
    sequence, so a second terminal's `recover --allow-untested` still hit
    `EBUSY` on `USBDEVFS_CLAIMINTERFACE` even with the lock free -- found on
    hardware, same day, same real bootloader entry. The device is closed
    right after the lock and before `pause()`, and re-opened right after the
    pause and before the lock is re-acquired (see `_reopen_bootloader_driver`).
    It is retried for a few seconds -- the operator's own `recover` releasing
    the claim is the most likely reason a first attempt fails -- and if it
    never succeeds, this raises rather than pretending the run finished:
    with no transport there is no way to send `DFUExit` at all.
    """
    if detect is None:  # pragma: no cover - the real detector needs a bus
        from razerfw.core.detect import detect_devices

        detect = detect_devices
    if read_version is None:
        from razerfw.core.session import read_version_over_hidraw

        read_version = read_version_over_hidraw

    # A single-element list, not a plain variable, so `_roundtrip_locked` can
    # swap its contents from inside the pause window (release for the pause,
    # best-effort re-acquire after) and this `finally` still releases
    # whatever is actually held when the round-trip ends -- the original
    # lock, a freshly re-acquired one, or nothing at all if the pause was
    # never taken or re-acquisition failed.
    held = [lock()]
    held[0].__enter__()
    try:
        return _roundtrip_locked(
            index, confirm=confirm, selector=selector, cache_dir=cache_dir,
            record_path=record_path,
            detect=detect, read_version=read_version, enter=enter,
            open_driver=open_driver, verify_interface=verify_interface,
            read_descriptor=read_descriptor, pause=pause,
            wait_bootloader=wait_bootloader,
            wait_application=wait_application, download=download, extract=extract,
            stop=stop, start=start, hidraw_root=hidraw_root, monotonic=monotonic,
            sleep=sleep, lock=lock, held=held,
        )
    finally:
        if held[0] is not None:
            held[0].__exit__(None, None, None)


def _roundtrip_locked(
    index: Index,
    *,
    confirm: bool,
    selector: str | None,
    cache_dir: Path,
    record_path: Path | None,
    detect,
    read_version,
    enter,
    open_driver,
    verify_interface,
    read_descriptor,
    pause,
    wait_bootloader,
    wait_application,
    download,
    extract,
    stop,
    start,
    hidraw_root: Path,
    monotonic,
    sleep,
    lock,
    held: list,
) -> RoundTripResult:
    """The body, with the lock held.

    `lock` and `held` exist only for the pause window: `held[0]` is
    `run_roundtrip`'s currently-held lock context manager (or `None`), and
    `lock` is the factory to get a fresh one from. Nothing outside the
    `pause is not None` branch touches either -- the rest of this function
    behaves exactly as it did before the pause existed.
    """
    # --- Preconditions. Every one of these is a hard refusal. ---

    # Selection chooses; the allowlist decides. These are different refusals
    # on purpose: `select_device` owns the strict 2+ rule and its wording,
    # and the expendable check stays here as this command's own contract --
    # the selector is user input, which the allowlist by design is not.
    try:
        device = select_device(detect(), selector)
    except SelectionError as exc:
        raise RoundTripError(str(exc)) from exc
    # Checked before the allowlist below, not after: a bootloader-mode Ornata
    # IS the expendable device, merely mid-recovery, and an operator copying
    # its id straight out of a multiple-devices listing at incident time must
    # not be told it "is not declared expendable" -- that reads as refusing
    # the wrong device when it is actually refusing the right one for the
    # right reason.
    if is_bootloader_id(device.usb_id):
        raise RoundTripError(
            f"{device.usb_id} is already in bootloader mode; run "
            f"`razerfw recover {device.usb_id}` -- the round-trip cannot "
            "enter a bootloader from a bootloader."
        )
    if device.usb_id != ROUNDTRIP_USB_ID:
        raise RoundTripError(
            f"{device.usb_id} is not declared expendable; the round-trip may "
            f"only target {ROUNDTRIP_USB_ID}."
        )
    if not device.control_verified:
        raise RoundTripError(
            f"{device.usb_id}: the control interface was guessed, not identified "
            "from its report descriptor; refusing to send a bootloader-entry "
            "command to a node we are not sure about"
        )

    entry = next((e for e in index.devices if e.usb_id == device.usb_id), None)
    if entry is None:
        raise RoundTripError(f"{device.usb_id} is not in the index")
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
    _capture_descriptors(record.note, hidraw_root, device, read_descriptor)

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

        # Before anything is asked of it. This is the R1 answer, and it is the
        # observation most likely to be wanted later and least likely to survive
        # an improvised recovery.
        record.note("bootloader report descriptors:")
        descriptor = _capture_descriptors(
            record.note, hidraw_root, bootloader, read_descriptor
        )

        # Settle the flag before saying anything about it. Detection's usbfs
        # sweep is deliberately passive -- it opens nothing -- so a bootloader
        # arrives `control_verified=False` because nobody looked, not because
        # anything failed. Reporting that as "recover would REFUSE this" raises
        # a false alarm at the most alarming moment of the most expensive run
        # this project makes. `verify_control_interface` sends only
        # GET_DESCRIPTOR, and it is the same call `recover` makes -- so what it
        # answers here is what recover would answer, by construction rather
        # than by re-implementing the check.
        #
        # `checked` is what separates an R1 answer from an absence of one. A
        # hidraw device has already had its descriptor read out of sysfs by
        # detection; a usbfs device has had it read just above, or not at all.
        checked = bootloader.hidraw_path is not None or descriptor is not None
        bootloader = verify_interface(bootloader)
        if bootloader.control_verified:
            record.note(
                "bootloader control_verified=True -- its report descriptor declares "
                "the standard 90-byte control report, so recover would accept this "
                "interface"
            )
        elif checked:
            record.note(
                "bootloader control_verified=False -- its report descriptor was read "
                "and does NOT declare the standard 90-byte control report"
                "  <-- R1: recover would REFUSE this"
            )
        else:
            record.note(
                "bootloader control_verified=False, but nothing could read its report "
                "descriptor at all, so R1 is UNANSWERED rather than answered no. Do "
                "not read this as recover refusing the device."
            )

        driver = open_driver(bootloader, entry)
        reported_pid = driver.identify_bootloader()
        record.note(
            f"identify (0x10/0x80) returned {reported_pid:#06x}"
            + ("  <-- matches" if reported_pid == 0x02A2 else "  <-- UNEXPECTED")
        )

        if pause is not None:
            record.note(
                "PAUSED in the bootloader, operator control. In another "
                f"terminal: `sudo .venv/bin/razerfw recover {bootloader.usb_id} "
                "--allow-untested` -- a dry run, it writes nothing -- to see "
                "whether recover reaches this device. This is the only "
                "rehearsal window `recover` gets before a real flash; the "
                "plain round-trip exits before a second terminal could ever "
                "act. ⚠ Not unlimited time: the bootloader self-exited to the "
                "application on its own at t+299s the one occasion it was "
                "left idle (watchdog vs. internal key-scan, unresolved). "
                "Press Enter, or Ctrl-C, to release the pause and send DFUExit."
            )

            # The lock exists to stop a second razerfw process touching this
            # device mid-sequence -- which is exactly backwards right now:
            # the pause exists *so that* a second terminal's
            # `recover --allow-untested` can touch this same device while
            # this process sits idle. Holding the lock through the pause (as
            # shipped in 1c5b592) makes that rehearsal impossible -- found on
            # hardware, at the cost of a real bootloader entry that produced
            # nothing. Released here, after the operator has been told to
            # act and before `pause()` blocks, so the second terminal has a
            # free lock the moment it is told to try.
            record.note(
                "releasing the process lock for the pause window -- this "
                "process is deliberately idle until the pause ends, so it "
                "has no business holding a lock a second terminal needs"
            )
            held[0].__exit__(None, None, None)
            held[0] = None

            # Same reasoning, for the resource the second terminal actually
            # has to touch: `recover`'s `verify_control_interface` claims
            # this same usbfs interface, and `USBDEVFS_CLAIMINTERFACE` fails
            # EBUSY while anything else holds it -- this process included.
            # The lock-only fix (2026-08-08) left this part held, so the
            # rehearsal it exists for still could not work: a real
            # bootloader entry, on hardware, that produced nothing.
            record.note(
                "releasing the bootloader's usb interface claim for the "
                "pause window -- a second terminal's `recover "
                "--allow-untested` has to claim this same interface itself, "
                "and it cannot while this process still holds it"
            )
            driver.transport.close()

            pause_started = monotonic()
            # `pause()` can end three ways and all three must fall through to
            # `DFUExit` below -- that is the entire safety argument for this
            # flag existing at all.
            #
            # `KeyboardInterrupt` is what a nervous operator actually presses,
            # and it is a `BaseException`, not an `Exception` -- invisible to
            # the `except Exception` wrapping this whole sequence further
            # down. Left uncaught, it would unwind straight past `DFUExit`
            # and every other step in this function, leaving the device
            # sitting in the bootloader -- the one outcome a "pause" flag must
            # never produce; an operator hitting Ctrl-C wants OUT, and out
            # means back in the application, not the tool quitting on them.
            # It is caught right here, narrowly, around only the pause --
            # NOT by widening the outer `except Exception` to `BaseException`.
            # That would change what happens on every *other* failure in this
            # function (a failed `enter`, a `wait_bootloader` timeout, a
            # broken `identify`), where letting Ctrl-C abort immediately is
            # the correct, existing, and unrelated behaviour. Do not
            # "simplify" this by removing the narrow catch in favour of a
            # broader one -- that swaps a contained, deliberate fix for a
            # much bigger behavioural change, in the one file where that
            # change would be hardest to catch in review.
            #
            # `EOFError` is what a non-interactive stdin gives `input()`
            # immediately -- `sudo` with piped or redirected input, most
            # commonly -- and it is not an operator decision, just the
            # absence of one. It must be equally harmless: proceed exactly as
            # if no pause had been requested at all.
            try:
                pause()
                outcome = "released by the operator"
            except KeyboardInterrupt:
                outcome = "interrupted (Ctrl-C) -- proceeding to DFUExit, not stranding the device"
            except EOFError:
                outcome = "stdin closed (EOFError), no pause available -- proceeding to DFUExit"
            pause_duration = monotonic() - pause_started
            record.note(f"pause ended after {pause_duration:.3f}s: {outcome}")

            # Re-open the device before touching the lock again. Unlike the
            # lock re-acquisition just below, this one is not optional and
            # not best-effort -- there is no way to send `DFUExit` without a
            # transport, so a failure here has to raise rather than fall
            # through. See `_reopen_bootloader_driver`.
            driver = _reopen_bootloader_driver(open_driver, bootloader, entry, sleep, record.note)

            # Best-effort re-acquisition. `process_lock` is already
            # `LOCK_EX | LOCK_NB` and fails closed by raising `LockError`
            # (never blocks), so this cannot hang -- but even so, it must
            # NEVER gate what follows. If a second terminal is still mid
            # `recover --allow-untested` (a dry run; it takes and releases
            # the lock itself) the re-acquire is *expected* to fail here,
            # and `DFUExit` still has to go out on schedule regardless. A
            # `held[0] is None` for the rest of this function's lifetime
            # just means nobody re-locked it -- not a reason to strand the
            # device a second way after the Ctrl-C handling above was
            # written specifically to avoid the first one.
            try:
                candidate = lock()
                candidate.__enter__()
            except LockError as exc:
                record.note(
                    f"lock NOT re-acquired after the pause ({exc}); "
                    "proceeding to DFUExit regardless -- a free lock during "
                    "the pause is the whole point, so a second process "
                    "still holding it here is expected, not an error"
                )
            else:
                held[0] = candidate
                record.note("lock re-acquired after the pause")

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
                f"section C. `razerfw recover {entry.bootloader_usb_id}` is the way "
                "back, and it is a full flash."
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
