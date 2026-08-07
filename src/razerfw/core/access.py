"""Opening a detected device, whichever way it happens to be reachable.

razerfw had one answer to "how do I talk to this" — `HidrawTransport` — and the
D2 round-trip proved it insufficient: a bootloader-mode Ornata has no hidraw
node and never will, because it exposes no endpoints and Linux `usbhid` refuses
to bind it. Rather than teach four call sites the difference, they ask here.

The two transports take and return the same 90-byte reports, so nothing above
this line has to care which it got. The only asymmetry is what a caller is
allowed to *assume*: a hidraw device arrives from detection already verified or
knowingly guessed, while a usbfs device arrives unverified because checking it
requires device I/O — see `verify_control_interface`.
"""

from __future__ import annotations

from razerfw.core.device import DetectedDevice
from razerfw.transport.base import Transport, TransportError


def open_transport(device: DetectedDevice) -> Transport:
    """Open `device` over whichever transport can reach it."""
    from razerfw.transport.hidraw import HidrawTransport
    from razerfw.transport.usbfs import UsbfsTransport

    if device.hidraw_path is not None:
        return HidrawTransport(device.hidraw_path)
    if device.usbfs is not None:
        return UsbfsTransport(device.usbfs)
    raise TransportError(
        f"{device.usb_id}: no way to reach this device. It has no hidraw node, "
        "and no single usb interface was identified for it -- so there is "
        "nothing to open."
    )


def open_driver(device: DetectedDevice, entry, *, sleep=None):
    """Open `device` and wrap it in the driver its index entry names."""
    from razerfw.drivers.registry import driver_for

    driver_class = driver_for(entry.driver)
    transport = open_transport(device)
    if sleep is None:
        return driver_class(transport, transaction_id=entry.transaction_id)
    return driver_class(transport, transaction_id=entry.transaction_id, sleep=sleep)


def read_control_descriptor(device: DetectedDevice, *, open_usbfs=None) -> bytes | None:
    """The HID report descriptor of `device`'s interface, fetched over EP0.

    Only meaningful for a device with no hidraw node. A hidraw device's
    descriptor is already in sysfs, where detection read it; this is for the
    devices sysfs cannot describe, because Linux never bound a driver to them.

    ⚠ **The bootloader's descriptor is obtainable only from here, and only while
    it is in bootloader mode.** It is 22 bytes, its contents have never been
    read, and it is the R1 answer in `docs/re/ornata-conformance-review.md` --
    whether `recover` would accept the device it exists to rescue. A sysfs sweep
    cannot see it at all.

    Sends only `GET_DESCRIPTOR`: a standard read, no HID class request, nothing
    from the DFU set.

    `None` when there is nothing to ask -- no usbfs handle -- or when the device
    will not answer. A caller here is usually standing in front of a bootloader
    mid-experiment, where an unreadable descriptor is an observation to record
    rather than a crash to propagate.
    """
    from razerfw.transport.usbfs import UsbfsTransport

    if device.usbfs is None:
        return None
    factory = open_usbfs or UsbfsTransport
    try:
        with factory(device.usbfs) as transport:
            return transport.read_report_descriptor()
    except TransportError:
        return None


def verify_control_interface(device: DetectedDevice, *, open_usbfs=None) -> DetectedDevice:
    """Return `device` with `control_verified` settled, opening it if need be.

    For a hidraw device this is a no-op: detection already read the descriptor
    sysfs exposes for the bound driver.

    For a usbfs device it is not, and cannot be. There is no bound driver, so
    the report descriptor has to be fetched from the device with a standard
    `GET_DESCRIPTOR` — which is device I/O, and is why detection leaves the flag
    False rather than doing this inside `check`.

    ⚠ It sends **only** `GET_DESCRIPTOR`: a standard read, no HID class request,
    nothing from the DFU set. That places it outside CLAUDE.md constraint 7 on
    the same footing as the version-read probes. It is not, however, permission:
    the bootloader has never been spoken to at all, and the first time is the
    maintainer's call.

    A device that cannot be opened, or whose descriptor does not declare the
    90-byte control report, comes back **unverified rather than raising** —
    callers already refuse to write to an unverified interface, and that refusal
    carries a better message than an exception from here.
    """
    from razerfw.transport.report_descriptor import declares_standard_control_report

    if device.control_verified or device.usbfs is None:
        return device

    from dataclasses import replace

    descriptor = read_control_descriptor(device, open_usbfs=open_usbfs)
    if descriptor is None:
        return device
    return replace(device, control_verified=declares_standard_control_report(descriptor))
