"""razerfw command line interface.

Phase 1 provides `check` only. It is strictly read-only and performs no
network I/O — the index ships with the package.
"""

from __future__ import annotations

import argparse
import os
import sys
from importlib.resources import files

from razerfw.core.detect import detect_devices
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
            "interrupted. Recovery arrives in phase 3.",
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="razerfw", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("check", help="list Razer devices and their firmware status")

    extract_parser = subparsers.add_parser(
        "extract", help="download and unpack a device's firmware blob (no device I/O)"
    )
    extract_parser.add_argument("selector", nargs="?", help="USB id (1532:0576) or /dev/hidrawN")

    args = parser.parse_args(argv)  # argparse exits on bad args; let that through
    try:
        if args.command == "check":
            return _check()
        if args.command == "extract":
            return _extract(args.selector)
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
