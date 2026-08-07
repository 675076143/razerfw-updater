"""`core/access.py`: the one place that chooses how to reach a device.

`read_control_descriptor` is the EP0 half of that. It exists because a
bootloader-mode Ornata has no hidraw node -- so its report descriptor is not in
sysfs, and the only way to see it is to ask the device. That descriptor is the
R1 answer in `docs/re/ornata-conformance-review.md`, and the moment it is
obtainable is the moment a round-trip is standing in front of a bootloader.
"""

from pathlib import Path

import pytest

from razerfw.core.access import (
    open_transport,
    read_control_descriptor,
    verify_control_interface,
)
from razerfw.core.device import DetectedDevice
from razerfw.transport.base import TransportError
from razerfw.transport.usbfs import UsbfsDevice

#: A vendor usage page carrying a 90-byte Feature item -- the shape if2 of the
#: Ornata declares in application mode. The bootloader's descriptor is 22 bytes
#: and its contents have never been read, so nothing here is taken from it.
CONTROL_DESCRIPTOR = bytes.fromhex("0600ff0902a1017508955ab101c0")
#: Generic Desktop rather than a vendor page: parses fine, declares nothing.
NO_CONTROL_DESCRIPTOR = bytes.fromhex("05010906a10175089508b101c0")


def usbfs_device(pid=0x110E, *, verified=False):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer device (no hidraw node)",
        hidraw_path=None, control_verified=verified,
        usbfs=UsbfsDevice(
            usb_id=f"1532:{pid:04x}", node=Path("/dev/bus/usb/001/007"), interface=0,
        ),
    )


def hidraw_device(pid=0x02A2, *, verified=True):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Ornata V3 X",
        hidraw_path=Path("/dev/hidraw9"), control_verified=verified,
    )


class FakeTransport:
    """Stands in for `UsbfsTransport`, which needs a real USB device node."""

    def __init__(self, descriptor=CONTROL_DESCRIPTOR, error=None):
        self.descriptor = descriptor
        self.error = error
        self.closed = False

    def __call__(self, _device):
        if isinstance(self.error, Exception):
            raise self.error
        return self

    def read_report_descriptor(self):
        return self.descriptor

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.closed = True


# --- read_control_descriptor ---


def test_reads_the_descriptor_over_ep0():
    fake = FakeTransport()
    assert read_control_descriptor(usbfs_device(), open_usbfs=fake) == CONTROL_DESCRIPTOR


def test_closes_the_device_afterwards():
    """It is opened in the middle of an irreversible experiment; leaving a
    claimed interface behind would block the next thing that needs it."""
    fake = FakeTransport()
    read_control_descriptor(usbfs_device(), open_usbfs=fake)
    assert fake.closed


def test_returns_none_for_a_device_with_no_usbfs_handle():
    """A hidraw device's descriptor is already in sysfs, and a multi-interface
    device has no single interface to ask -- neither is an error."""
    opened = []
    assert read_control_descriptor(
        hidraw_device(), open_usbfs=lambda d: opened.append(d)
    ) is None
    assert opened == []


def test_a_device_that_will_not_open_comes_back_as_none_not_an_exception():
    """The caller is mid-round-trip with a bootloader in front of it. An
    unreadable descriptor is an observation to record, not a crash."""
    fake = FakeTransport(error=TransportError("cannot open /dev/bus/usb/001/007"))
    assert read_control_descriptor(usbfs_device(), open_usbfs=fake) is None


# --- verify_control_interface, which is what `recover` would decide ---


def test_a_usbfs_device_is_verified_from_its_descriptor():
    fake = FakeTransport(CONTROL_DESCRIPTOR)
    assert verify_control_interface(usbfs_device(), open_usbfs=fake).control_verified


def test_a_usbfs_device_declaring_no_control_report_stays_unverified():
    fake = FakeTransport(NO_CONTROL_DESCRIPTOR)
    assert not verify_control_interface(usbfs_device(), open_usbfs=fake).control_verified


def test_a_device_that_will_not_open_stays_unverified_rather_than_raising():
    fake = FakeTransport(error=TransportError("no such device"))
    assert not verify_control_interface(usbfs_device(), open_usbfs=fake).control_verified


def test_a_hidraw_device_is_left_exactly_as_detection_found_it():
    """Detection already read the descriptor sysfs exposes for the bound
    driver. There is nothing here to add and nothing to open."""
    opened = []
    for verified in (True, False):
        device = hidraw_device(verified=verified)
        assert verify_control_interface(
            device, open_usbfs=lambda d: opened.append(d)
        ) is device
    assert opened == []


def test_an_already_verified_device_is_not_reopened():
    fake = FakeTransport()
    device = usbfs_device(verified=True)
    assert verify_control_interface(device, open_usbfs=fake) is device
    assert not fake.closed


# --- open_transport, the choice itself ---


def test_a_device_with_neither_transport_is_a_clear_refusal():
    device = DetectedDevice(
        vendor_id=0x1532, product_id=0x110E, name="Razer device",
        hidraw_path=None, usbfs=None,
    )
    with pytest.raises(TransportError, match="no way to reach this device"):
        open_transport(device)
