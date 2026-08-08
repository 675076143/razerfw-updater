"""razerfw command line interface.

`check` is read-only and does no network I/O. `extract` downloads and unpacks a
firmware blob (network, no device I/O). `update` and `recover` are the write
path: both are dry runs by default and write only behind `--confirm`.

⚠ Neither is authorised to run against hardware. CLAUDE.md constraint 7 forbids
sending a bootloader-entry, erase, write or reset command to any device until
the maintainer says otherwise; `--confirm` guards against accident, not against
that decision.
"""

from __future__ import annotations

import argparse
import os
import sys
from importlib.resources import files

from razerfw.core.detect import detect_devices
from razerfw.core.lock import LockError
from razerfw.core.session import CheckResult, Status, run_check
from razerfw.index.schema import Index, IndexError_

EXIT_OK = 0
EXIT_OUTDATED = 1
EXIT_NO_DEVICES = 2
EXIT_ERROR = 3
EXIT_ATTENTION = 4  # a device is unreadable or stranded in bootloader mode

_HEADERS = ("DEVICE", "USB ID", "CURRENT", "LATEST", "STATUS")


def load_shipped_index() -> Index:
    return Index.load(files("razerfw.index").joinpath("devices.yaml"))


def format_table(results: list[CheckResult]) -> str:
    if not results:
        return "No Razer devices found."

    rows = [
        (
            result.device.name,
            result.device.usb_id,
            str(result.current) if result.current else "-",
            str(result.latest) if result.latest else "-",
            result.status.value,
        )
        for result in results
    ]

    widths = [max(len(row[i]) for row in (_HEADERS, *rows)) for i in range(len(_HEADERS))]
    lines = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(_HEADERS)).rstrip()]
    lines.append("  ".join("-" * w for w in widths))
    lines.extend("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows)

    notes = [
        f"\n{r.device.usb_id}: {r.detail}" for r in results if r.status is Status.UNREADABLE and r.detail
    ]
    return "\n".join(lines) + "".join(notes)


def _check() -> int:
    try:
        index = load_shipped_index()
    except IndexError_ as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    results = run_check(devices=detect_devices(), index=index)
    print(format_table(results))

    if not results:
        return EXIT_NO_DEVICES
    if any(r.status is Status.IN_BOOTLOADER for r in results):
        print(
            "\nA device is in bootloader mode — a previous flash may have been "
            "interrupted. Run `razerfw recover` to re-drive it.",
            file=sys.stderr,
        )
    if any(r.status is Status.OUTDATED for r in results):
        return EXIT_OUTDATED
    if any(r.status in (Status.UNREADABLE, Status.IN_BOOTLOADER) for r in results):
        return EXIT_ATTENTION
    return EXIT_OK


def _select_device(selector, devices):
    """Pick one device by USB id or hidraw path. Returns None (after printing an
    error to stderr) if the selector is ambiguous or matches nothing, so callers
    keep the int-return exit-code contract."""
    if selector is None:
        if len(devices) == 1:
            return devices[0]
        print("error: multiple devices present; pass a USB id or /dev/hidrawN", file=sys.stderr)
        return None
    for device in devices:
        if selector in (device.usb_id, str(device.hidraw_path)):
            return device
    print(f"error: no connected device matches {selector!r}", file=sys.stderr)
    return None


def _extract(selector: str | None) -> int:
    from razerfw.core.session import run_extract
    from razerfw.index.resolver import resolve

    index = load_shipped_index()
    devices = detect_devices()
    if not devices:
        print("No Razer devices found.")
        return EXIT_NO_DEVICES
    device = _select_device(selector, devices)
    if device is None:
        return EXIT_ERROR
    entry = resolve(index, device)
    if entry is None or entry.latest is None:
        print(f"{device.usb_id}: no firmware known in the index; nothing to extract.")
        return EXIT_ERROR
    results = run_extract(entry.latest)
    print(f"Extracted {len(results)} blob(s) for {entry.name}:")
    for blob, path in results:
        print(f"  {blob.role}: {path}")
    return EXIT_OK


def _progress_printer():
    def show(done: int, total: int) -> None:
        print(f"\r  writing chunk {done}/{total}", end="", flush=True)
        if done == total:
            print()

    return show


def _update(args) -> int:
    """Enter the bootloader and flash. Writes only behind `--confirm`.

    ⚠ CLAUDE.md constraint 7 still forbids running this against hardware. The
    flag guards against accident; it is not the maintainer's decision.
    """
    from razerfw.core import update as update_module
    from razerfw.index.resolver import is_bootloader_id, resolve, resolve_bootloader
    from razerfw.openrazer.sysfs import battery_from_sysfs

    index = load_shipped_index()
    devices = detect_devices()
    if not devices:
        print("No Razer devices found.")
        return EXIT_NO_DEVICES
    device = _select_device(args.selector, devices)
    if device is None:
        return EXIT_ERROR

    # Checked here as well as in run_update, because a bootloader-mode device
    # does not resolve to an index entry and would otherwise be reported as
    # "no firmware known" -- the least useful thing to say to someone whose
    # keyboard has stopped being a keyboard.
    if is_bootloader_id(device.usb_id) or resolve_bootloader(index, device) is not None:
        print(
            f"{device.usb_id}: this device is already in bootloader mode. "
            "Run `razerfw recover` — `update` cannot enter a bootloader from a "
            "bootloader.",
            file=sys.stderr,
        )
        return EXIT_ATTENTION

    entry = resolve(index, device)
    if entry is None or entry.latest is None:
        print(f"{device.usb_id}: no firmware known in the index; nothing to flash.")
        return EXIT_ERROR

    if args.confirm:
        print("WARNING: flashing firmware can brick your device.")

    try:
        result = update_module.run_update(
            index, device, entry,
            allow_untested=args.allow_untested,
            confirm=args.confirm,
            battery_percent=battery_from_sysfs(device),
            progress=_progress_printer() if args.confirm else None,
        )
    except (update_module.UpdateError, LockError) as exc:
        print(f"update: {exc}", file=sys.stderr)
        return EXIT_ATTENTION

    if result.blocks:
        print("Preflight blocked the update:")
        for reason in result.blocks:
            print(f"  - {reason}")
        return EXIT_ATTENTION
    print(result.message)
    return EXIT_OK


def _recover(args) -> int:
    """Re-drive a flash on a device already in bootloader mode.

    Recovery ships before flashing (phase 3b), so this is the first razerfw
    command that can write to a device -- and only behind `--confirm`. Without
    it, every step runs except the write.
    """
    from razerfw.core import recover as recover_module

    index = load_shipped_index()

    try:
        result = recover_module.run_recover(
            index=index,
            allow_untested=args.allow_untested,
            confirm=args.confirm,
            progress=_progress_printer() if args.confirm else None,
        )
    except (recover_module.RecoverError, LockError) as exc:
        print(f"recover: {exc}", file=sys.stderr)
        return EXIT_ATTENTION

    print(result.message)
    # `None` on a dry run -- no `Recorder` is opened until `--confirm`, so
    # there is nothing to point at.
    if result.record_path is not None:
        print(f"\nObservations: {result.record_path}")
    return EXIT_OK


def _roundtrip(args) -> int:
    """Enter the bootloader, identify, and come back out. Erases nothing.

    ⚠ Requires the maintainer's D2. The flag is spelled out in full and shares
    no prefix with `--confirm`, so it cannot be reached by fat-fingering the
    flash path or by shell history.
    """
    from razerfw.core import roundtrip as roundtrip_module

    if args.confirm_bootloader_entry:
        print(
            "WARNING: this sends the irreversible bootloader-entry command.\n"
            "It erases nothing, but a device that will not come back out can "
            "only be recovered by a full flash.\n"
            "Read docs/ornata-abort-plan.md first — including the part about "
            "having a second keyboard plugged in.",
            file=sys.stderr,
        )

    try:
        result = roundtrip_module.run_roundtrip(
            index=load_shipped_index(),
            confirm=args.confirm_bootloader_entry,
        )
    except (roundtrip_module.RoundTripError, LockError) as exc:
        print(f"roundtrip: {exc}", file=sys.stderr)
        return EXIT_ATTENTION

    print(f"\nObservations: {result.record_path}")
    if result.entered and not result.returned:
        return EXIT_ATTENTION
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="razerfw", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("check", help="list Razer devices and their firmware status")

    extract_parser = subparsers.add_parser(
        "extract", help="download and unpack a device's firmware blob (no device I/O)"
    )
    extract_parser.add_argument("selector", nargs="?", help="USB id (1532:0576) or /dev/hidrawN")

    # Both write commands take `--confirm`, not `--dry-run`: a dry run is the
    # default and writing is the thing you have to ask for, so that no argument
    # can be *omitted* into a write. They used to disagree on this, which is
    # exactly the kind of difference that gets a device bricked by muscle
    # memory. `--dry-run` is gone rather than accepted-and-ignored, so a script
    # carrying it fails loudly instead of silently meaning something new.
    update_parser = subparsers.add_parser(
        "update", help="enter the bootloader and flash a device's firmware"
    )
    update_parser.add_argument("selector", nargs="?", help="USB id or /dev/hidrawN")
    update_parser.add_argument(
        "--confirm", action="store_true",
        help="actually enter the bootloader and write; without this every step "
             "runs except the irreversible ones",
    )
    update_parser.add_argument("--allow-untested", action="store_true",
                               help="permit an 'untested' index entry")

    # `recover` takes no selector -- it finds the bootloader-mode device itself,
    # because a stranded device does not answer the queries a selector would be
    # matched against.
    recover_parser = subparsers.add_parser(
        "recover", help="re-drive a flash on a device already in bootloader mode"
    )
    recover_parser.add_argument(
        "--confirm", action="store_true",
        help="actually write firmware; without this every step runs except the write",
    )
    recover_parser.add_argument("--allow-untested", action="store_true",
                                help="permit an 'untested' index entry")

    # A separate command rather than a flag on `update`, so the flash path can
    # never be reached by fat-fingering this one -- and the opt-in is spelled
    # out in full, sharing no prefix with `--confirm`, so shell history and
    # muscle memory cannot carry you from one to the other.
    roundtrip_parser = subparsers.add_parser(
        "roundtrip",
        help="enter the bootloader, identify the device, and exit — erases nothing",
    )
    roundtrip_parser.add_argument(
        "--confirm-bootloader-entry", action="store_true",
        help="actually send the irreversible entry command; without this every "
             "precondition is checked and nothing is entered",
    )

    args = parser.parse_args(argv)  # argparse exits on bad args; let that through
    try:
        if args.command == "check":
            return _check()
        if args.command == "extract":
            return _extract(args.selector)
        if args.command == "recover":
            return _recover(args)
        if args.command == "roundtrip":
            return _roundtrip(args)
        if args.command == "update":
            return _update(args)
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - top-level guard: never dump a traceback at a user
        # run_check deliberately lets unexpected exceptions propagate; this is
        # where they stop. Set RAZERFW_DEBUG=1 to get the traceback for a bug report.
        if os.environ.get("RAZERFW_DEBUG"):
            raise
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
