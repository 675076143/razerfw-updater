#!/usr/bin/env python3
"""Prove the usbfs/EP0 transport on a device that cannot be stranded.

READ-ONLY.

    sudo ./.venv/bin/python tools/ornata_ep0_probe.py

## Why

The D2 round-trip showed razerfw cannot reach a bootloader-mode Ornata over
hidraw — the bootloader has no endpoints, `usbhid` refuses it, and no hidraw
node appears. `transport/usbfs.py` answers that by sending the same 90-byte
reports as EP0 control transfers. **It has never touched hardware.**

The obvious way to test it is against the bootloader, which is also the
expensive way. This is the cheap way: the Ornata in *application* mode carries
the same 90-byte control report on interface 2, so the whole usbfs stack —
ioctl numbers, `struct usbdevfs_ctrltransfer` packing, `wValue`, the 90-byte
framing — can be validated against a device that is a working keyboard
throughout and cannot end up in a bootloader.

It reads the firmware version twice, over both transports, and compares. If
hidraw and EP0 return the same bytes, the transport is right.

## It was run, and it passed (2026-08-07)

`sudo ./.venv/bin/python tools/ornata_ep0_probe.py --detach` — hidraw `02 00`
5/5, EP0 `02 00` 5/5, MATCH. Keep it: it is the cheap regression check for the
transport, and re-running it costs a keyboard nothing. Findings are in
`docs/hardware-notes.md`, "The EP0 probe"; the one that changed a design
assumption is that **`--detach` turned out to be required**, not optional (see
below).

## What it sends

Two things, both reads:

- `GET_DESCRIPTOR(report)` — standard request, no HID class involvement, used
  to find which interface declares the control report.
- `GET_REPORT`/`SET_REPORT` for `command_class 0x00 / command_id 0x81`, the
  firmware-version query OpenRazer and razerfw already send on this device
  every time `check` runs.

**No DFU-mode command, no bootloader entry, no erase, no write, no reset.**
`_check_read_only` asserts it per report. CLAUDE.md constraint 7 is untouched.

## The one invasive part, and it is opt-in — but it turned out to be needed

In application mode the kernel has `usbhid`/`razerkbd` bound to these
interfaces, and usbfs may refuse to claim one a driver holds. Whether a
*standard* `GET_DESCRIPTOR` needs the claim at all was unknown; finding out was
harmless, because the failure is `EBUSY`.

**Answered 2026-08-07: it does.** All three interfaces returned `EBUSY` without
`--detach`. ⚠ This says nothing about the bootloader, which has no driver bound
and needs no detach — it is a fact about using usbfs on a device Linux is
already driving.

`--detach` unbinds the kernel driver from **that one interface** for the
duration and rebinds it afterwards, which is what every libusb tool does. It is
off by default. If a rebind is ever missed, unplugging and replugging the
keyboard restores everything.
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from razerfw.core.detect import detect_devices  # noqa: E402
from razerfw.transport.hidraw import HidrawTransport  # noqa: E402
from razerfw.transport.report import RazerReport  # noqa: E402
from razerfw.transport.report_descriptor import (  # noqa: E402
    declares_standard_control_report,
)
from razerfw.transport.usbfs import UsbfsTransport, find_usb_devices  # noqa: E402

TARGET = "1532:02a2"
VERSION_COMMAND = (0x00, 0x81, 0x02, 0xFF)  # class, id, data_size, transaction id

#: `struct usbdevfs_ioctl { int ifno; int ioctl_code; void *data; }` and the
#: per-interface driver detach/reattach codes, read out of
#: /usr/include/linux/usbdevice_fs.h on this machine rather than from memory.
_USBDEVFS_IOCTL_STRUCT = struct.Struct("iiP")
USBDEVFS_IOCTL = 0xC0105512
USBDEVFS_DISCONNECT = 0x00005516
USBDEVFS_CONNECT = 0x00005517


def _check_read_only(request: RazerReport) -> None:
    """Auditable guarantee: this script can only ever emit the version read."""
    assert (request.command_class, request.command_id) == (0x00, 0x81), (
        f"{request.command_class:#04x}/{request.command_id:#04x} is not the "
        "firmware-version read, the only command this script may send"
    )
    assert not any(request.arguments), "a version read populates no arguments"


def _driver_ioctl(fd: int, interface: int, code: int) -> None:
    import fcntl

    payload = bytearray(_USBDEVFS_IOCTL_STRUCT.pack(interface, code, 0))
    fcntl.ioctl(fd, USBDEVFS_IOCTL, payload)


def read_version(transport, wait_s: float = 0.031):
    """One firmware-version exchange. Returns the raw response, or None."""
    import time

    request = RazerReport(
        command_class=VERSION_COMMAND[0], command_id=VERSION_COMMAND[1],
        data_size=VERSION_COMMAND[2], transaction_id=VERSION_COMMAND[3],
    )
    _check_read_only(request)
    transport.send_feature_report(request.pack())
    time.sleep(wait_s)
    return RazerReport.unpack(transport.get_feature_report())


def describe(label: str, response) -> None:
    print(f"  {label:22s} status={response.status:#04x} ds={response.data_size} "
          f"args={response.arguments[:4].hex(' ')}  -> v{response.arguments[0]}."
          f"{response.arguments[1]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--detach", action="store_true",
                        help="temporarily unbind the kernel driver from the "
                             "control interface if usbfs will not claim it")
    parser.add_argument("-n", "--samples", type=int, default=5)
    args = parser.parse_args()

    hid_device = next((d for d in detect_devices() if d.usb_id == TARGET), None)
    if hid_device is None or hid_device.hidraw_path is None:
        print(f"no {TARGET} with a hidraw node found", file=sys.stderr)
        return 1
    print(f"target {TARGET}: hidraw {hid_device.hidraw_path}, "
          f"control_verified={hid_device.control_verified}")

    candidates = find_usb_devices(TARGET)
    print(f"usb interfaces: {[c.interface for c in candidates]} on {candidates[0].node}")

    # --- Baseline: the transport razerfw already trusts -----------------------
    print("\nhidraw (the transport we already trust):")
    try:
        with HidrawTransport(hid_device.hidraw_path) as transport:
            hidraw_results = [read_version(transport) for _ in range(args.samples)]
    except Exception as exc:  # noqa: BLE001 - a tool never dumps a traceback at a user
        print(f"  cannot read over hidraw: {exc}", file=sys.stderr)
        print("  This keyboard's hidraw nodes are root:root 0600 -- run with sudo.",
              file=sys.stderr)
        return 1
    for index, response in enumerate(hidraw_results):
        describe(f"read {index}", response)

    # --- The one under test ---------------------------------------------------
    print("\nEP0 (the transport under test):")
    verified, ep0_results = None, []
    for candidate in candidates:
        detached = False
        try:
            transport = UsbfsTransport(candidate)
        except Exception as exc:  # noqa: BLE001 - a refusal is data
            if not args.detach:
                print(f"  interface {candidate.interface}: {exc}")
                print("      (a kernel driver holds it; re-run with --detach to "
                      "unbind that one interface temporarily)")
                continue
            import os

            fd = os.open(candidate.node, os.O_RDWR)
            try:
                _driver_ioctl(fd, candidate.interface, USBDEVFS_DISCONNECT)
                detached = True
                print(f"  interface {candidate.interface}: detached the kernel driver")
                transport = UsbfsTransport(candidate)
            finally:
                os.close(fd)
        try:
            descriptor = transport.read_report_descriptor()
            declares = declares_standard_control_report(descriptor)
            print(f"  interface {candidate.interface}: {len(descriptor)}-byte "
                  f"descriptor, declares control report: {declares}")
            if declares:
                verified = candidate
                ep0_results = [read_version(transport) for _ in range(args.samples)]
        finally:
            transport.close()
            if detached:
                import os

                fd = os.open(candidate.node, os.O_RDWR)
                try:
                    _driver_ioctl(fd, candidate.interface, USBDEVFS_CONNECT)
                    print(f"  interface {candidate.interface}: kernel driver rebound")
                finally:
                    os.close(fd)

    if verified is None:
        print("\nno interface answered a report descriptor over EP0. The transport "
              "is unproven; see --detach.", file=sys.stderr)
        return 1

    print(f"\nEP0 reads on interface {verified.interface}:")
    for index, response in enumerate(ep0_results):
        describe(f"read {index}", response)

    # --- The verdict ----------------------------------------------------------
    hidraw_bytes = {r.arguments[:2] for r in hidraw_results}
    ep0_bytes = {r.arguments[:2] for r in ep0_results}
    print("\nverdict:")
    print(f"  hidraw returned {[b.hex(' ') for b in sorted(hidraw_bytes)]}")
    print(f"  EP0    returned {[b.hex(' ') for b in sorted(ep0_bytes)]}")
    if hidraw_bytes == ep0_bytes and len(ep0_bytes) == 1:
        print("  MATCH — the usbfs/EP0 transport puts the same bytes on the wire.")
        print("  Struct packing, ioctl numbers, wValue and the 90-byte framing are")
        print("  all confirmed on hardware. Only the DFU commands remain unexercised.")
        return 0
    print("  MISMATCH — do not use this transport against a bootloader.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
