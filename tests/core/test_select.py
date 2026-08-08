"""One selection rule for every device-touching command.

The strict rule (maintainer decision, 2026-08-08): whenever two or more
devices are detected, an explicit selector is required -- even if only one of
them is eligible for the command at hand. Selection is pure filtering; whether
the chosen device is *appropriate* stays with each command.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.select import SelectionError, select_device


def dev(pid=0x02A2, *, hidraw="/dev/hidraw9", usbfs_node=None, name="Razer Ornata V3 X"):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name=name,
        hidraw_path=Path(hidraw) if hidraw else None,
        usbfs=SimpleNamespace(node=Path(usbfs_node)) if usbfs_node else None,
    )


# --- no selector ---


def test_no_devices_is_an_error():
    with pytest.raises(SelectionError, match="no Razer devices found"):
        select_device([], None)


def test_a_single_device_needs_no_selector():
    only = dev()
    assert select_device([only], None) is only


def test_two_devices_without_a_selector_is_refused_with_a_listing():
    """The strict rule. The message must list every candidate in a form the
    operator can copy-paste as a selector."""
    devices = [dev(0x02A2), dev(0x0577, hidraw="/dev/hidraw6", name="BlackShark V3 Pro")]
    with pytest.raises(SelectionError) as exc:
        select_device(devices, None)
    message = str(exc.value)
    assert "1532:02a2" in message
    assert "1532:0577" in message
    assert "/dev/hidraw6" in message
    assert "BlackShark V3 Pro" in message


# --- selector forms ---


def test_selects_by_usb_id():
    target = dev(0x02A2)
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "1532:02a2") is target


def test_selects_by_hidraw_path():
    target = dev(0x02A2, hidraw="/dev/hidraw9")
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "/dev/hidraw9") is target


def test_selects_by_usbfs_node_path():
    """A bootloader-mode device has no hidraw node; the usbfs node path is the
    only path spelling it has."""
    target = dev(0x110E, hidraw=None, usbfs_node="/dev/bus/usb/001/013")
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "/dev/bus/usb/001/013") is target


def test_a_selector_matching_nothing_is_an_error():
    with pytest.raises(SelectionError, match="1532:9999"):
        select_device([dev(0x02A2)], "1532:9999")


def test_an_ambiguous_usb_id_is_refused_and_points_at_the_path_form():
    """Real, not theoretical: the Ornata and the DeathAdder receiver both
    declare bootloader PID 1532:110e, so two stranded devices are
    indistinguishable by USB id. The usbfs node path is always unique."""
    a = dev(0x110E, hidraw=None, usbfs_node="/dev/bus/usb/001/013", name="Razer bootloader")
    b = dev(0x110E, hidraw=None, usbfs_node="/dev/bus/usb/001/014", name="Razer bootloader")
    with pytest.raises(SelectionError) as exc:
        select_device([a, b], "1532:110e")
    message = str(exc.value)
    assert "/dev/bus/usb/001/013" in message
    assert "/dev/bus/usb/001/014" in message


def test_an_unreachable_device_is_listed_as_such():
    """A device with neither a hidraw node nor a usbfs handle can still be
    detected; the listing must render it honestly rather than crash."""
    devices = [dev(0x02A2), dev(0x0576, hidraw=None, name="BlackShark V3 Pro USB")]
    with pytest.raises(SelectionError) as exc:
        select_device(devices, None)
    assert "unreachable" in str(exc.value)


def test_usb_id_selector_is_case_insensitive():
    """USB ids always render lowercase; an operator typing 02A2 should not
    hit a dead end over case."""
    target = dev(0x02A2)
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "1532:02A2") is target


def test_no_match_error_lists_what_is_connected():
    """A dead-end selector still gets the copy-pasteable listing the other
    error paths give."""
    with pytest.raises(SelectionError) as exc:
        select_device([dev(0x02A2)], "1532:9999")
    message = str(exc.value)
    assert "1532:02a2" in message
    assert "/dev/hidraw9" in message


def test_the_usbfs_node_attribute_matches_the_real_transport_type():
    """The SimpleNamespace fakes above pin behavior; this pins the attribute
    NAME against the real UsbfsDevice, so a rename there cannot silently
    degrade usbfs-path selection into 'no match'."""
    from razerfw.transport.usbfs import UsbfsDevice

    real = UsbfsDevice(usb_id="1532:110e", node=Path("/dev/bus/usb/001/013"), interface=0)
    target = DetectedDevice(
        vendor_id=0x1532, product_id=0x110E, name="Razer bootloader",
        hidraw_path=None, usbfs=real,
    )
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([target, other], "/dev/bus/usb/001/013") is target
