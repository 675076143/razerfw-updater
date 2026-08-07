"""EP0 control transfers, for the bootloader Linux gives no hidraw node.

The fake `ioctl` here decodes the real `struct usbdevfs_ctrltransfer` and
writes through the pointer it finds, so the struct packing is genuinely under
test rather than assumed. That matters more than usual: the D2 round-trip
showed the fake bootloader had modelled the protocol plausibly and the
*transport* wrongly, and 503 green tests said nothing about it.
"""

import ctypes
import struct

import pytest

from razerfw.transport import usbfs
from razerfw.transport.base import TransportError
from razerfw.transport.report import REPORT_SIZE
from razerfw.transport.usbfs import UsbfsDevice, UsbfsTransport, find_usb_devices

DEVICE = UsbfsDevice(usb_id="1532:110e", node="/dev/bus/usb/001/015", interface=0)


class FakeIoctl:
    """Records control transfers and answers them, through the real pointer."""

    def __init__(self, replies=None, claim_error=None):
        self.transfers = []
        self.claims = []
        self.releases = []
        self._replies = list(replies or [])
        self._claim_error = claim_error

    def __call__(self, fd, request, argument):
        if request == usbfs.USBDEVFS_CLAIMINTERFACE:
            if self._claim_error:
                raise self._claim_error
            self.claims.append(struct.unpack("I", bytes(argument))[0])
            return 0
        if request == usbfs.USBDEVFS_RELEASEINTERFACE:
            self.releases.append(struct.unpack("I", bytes(argument))[0])
            return 0
        assert request == usbfs.USBDEVFS_CONTROL, f"unexpected ioctl {request:#x}"

        rtype, req, value, index, length, timeout, pointer = struct.unpack(
            "BBHHHIP", bytes(argument)
        )
        outgoing = ctypes.string_at(pointer, length)
        self.transfers.append(
            dict(request_type=rtype, request=req, value=value, index=index,
                 length=length, timeout=timeout, data=outgoing)
        )
        if rtype & 0x80:  # device-to-host: write the reply back through the pointer
            reply = self._replies.pop(0) if self._replies else bytes(length)
            ctypes.memmove(pointer, reply, min(len(reply), length))
            return len(reply)
        return length


def transport(monkeypatch, ioctl):
    monkeypatch.setattr(usbfs.os, "open", lambda *_a, **_k: 7)
    monkeypatch.setattr(usbfs.os, "close", lambda _fd: None)
    return UsbfsTransport(DEVICE, ioctl=ioctl)


# --- The kernel ABI ---


def test_the_ioctl_numbers_match_the_kernel_macros():
    """Recomputed from `_IOWR`/`_IOR` rather than trusted as literals. A wrong
    ioctl number aimed at a USB device node is not a mistake to find by trying
    it."""
    def _ioc(direction, type_, nr, size):
        return (direction << 30) | (size << 16) | (ord(type_) << 8) | nr

    assert usbfs.USBDEVFS_CONTROL == _ioc(3, "U", 0, 24)
    assert usbfs.USBDEVFS_CLAIMINTERFACE == _ioc(2, "U", 15, 4)
    assert usbfs.USBDEVFS_RELEASEINTERFACE == _ioc(2, "U", 16, 4)


def test_the_control_struct_matches_the_kernel_layout():
    """`struct usbdevfs_ctrltransfer`: offsets 0 1 2 4 6 8 16, 24 bytes on
    LP64, verified against /usr/include/linux/usbdevice_fs.h."""
    assert usbfs._CTRLTRANSFER.size == 24
    packed = usbfs._CTRLTRANSFER.pack(0xA1, 0x01, 0x0300, 2, 90, 1000, 0)
    assert packed[0] == 0xA1 and packed[1] == 0x01
    assert struct.unpack_from("H", packed, 2)[0] == 0x0300
    assert struct.unpack_from("H", packed, 4)[0] == 2
    assert struct.unpack_from("H", packed, 6)[0] == 90
    assert struct.unpack_from("I", packed, 8)[0] == 1000


# --- SET_REPORT / GET_REPORT ---


def test_send_uses_a_class_set_report_to_the_interface(monkeypatch):
    fake = FakeIoctl()
    transport(monkeypatch, fake).send_feature_report(bytes(REPORT_SIZE))
    sent = fake.transfers[0]
    assert sent["request_type"] == 0x21  # host-to-device | class | interface
    assert sent["request"] == 0x09       # SET_REPORT
    assert sent["value"] == 0x0300       # Feature, report id 0
    assert sent["index"] == DEVICE.interface


def test_get_uses_a_class_get_report_to_the_interface(monkeypatch):
    fake = FakeIoctl(replies=[bytes(range(REPORT_SIZE))])
    assert transport(monkeypatch, fake).get_feature_report() == bytes(range(REPORT_SIZE))
    received = fake.transfers[0]
    assert received["request_type"] == 0xA1  # device-to-host | class | interface
    assert received["request"] == 0x01       # GET_REPORT
    assert received["value"] == 0x0300


def test_the_report_id_byte_is_not_on_the_wire(monkeypatch):
    """The one thing a port gets wrong. hidraw prepends 0x00 and writes 91
    bytes; on the wire the id lives in wValue and the payload is the bare 90.
    A stray leading zero would shift every field of the report by one."""
    payload = bytes([0xAA]) + bytes(REPORT_SIZE - 1)
    fake = FakeIoctl()
    transport(monkeypatch, fake).send_feature_report(payload)
    sent = fake.transfers[0]
    assert sent["length"] == REPORT_SIZE == 90
    assert sent["data"] == payload
    assert sent["data"][0] == 0xAA, "the report must start where the driver put it"


def test_both_transports_take_the_same_bytes_from_a_driver(monkeypatch):
    """`OrnataDriver` must not know which transport it has. The 91-vs-90
    difference lives entirely inside the transports."""
    from razerfw.transport.report import RazerReport

    request = RazerReport(command_class=0x10, command_id=0x80, data_size=9,
                          transaction_id=0x00).pack()
    fake = FakeIoctl()
    transport(monkeypatch, fake).send_feature_report(request)
    assert fake.transfers[0]["data"] == request


def test_a_short_set_report_is_an_error(monkeypatch):
    """A partial SET_REPORT means the device took some of a command, which is
    worse than taking none of it."""
    class Short(FakeIoctl):
        def __call__(self, fd, request, argument):
            super().__call__(fd, request, argument)
            return 40 if request == usbfs.USBDEVFS_CONTROL else 0

    with pytest.raises(TransportError, match="moved 40"):
        transport(monkeypatch, Short()).send_feature_report(bytes(REPORT_SIZE))


def test_a_short_get_report_is_an_error(monkeypatch):
    fake = FakeIoctl(replies=[bytes(12)])
    with pytest.raises(TransportError, match="returned 12"):
        transport(monkeypatch, fake).get_feature_report()


def test_a_failed_transfer_names_the_node(monkeypatch):
    class Broken(FakeIoctl):
        def __call__(self, fd, request, argument):
            if request == usbfs.USBDEVFS_CONTROL:
                raise OSError(19, "No such device")
            return super().__call__(fd, request, argument)

    with pytest.raises(TransportError, match="/dev/bus/usb/001/015"):
        transport(monkeypatch, Broken()).get_feature_report()


def test_the_report_descriptor_is_fetched_as_a_standard_get_descriptor(monkeypatch):
    """The only way to verify an EP0-only device's control interface: there is
    no bound driver, so sysfs exposes no descriptor to read."""
    fake = FakeIoctl(replies=[bytes([0x06, 0x00, 0xFF, 0x95, 0x5A, 0xB1, 0x01])])
    descriptor = transport(monkeypatch, fake).read_report_descriptor()
    request = fake.transfers[0]
    assert request["request_type"] == 0x81  # device-to-host | standard | interface
    assert request["request"] == 0x06       # GET_DESCRIPTOR
    assert request["value"] == 0x2200       # report descriptor, index 0
    assert descriptor.startswith(bytes([0x06, 0x00, 0xFF]))


# --- Interface claim/release ---


def test_it_claims_the_interface_on_open_and_releases_it_on_close(monkeypatch):
    fake = FakeIoctl()
    handle = transport(monkeypatch, fake)
    assert fake.claims == [DEVICE.interface]
    handle.close()
    assert fake.releases == [DEVICE.interface]


def test_a_failed_claim_closes_the_descriptor_rather_than_leaking_it(monkeypatch):
    closed = []
    monkeypatch.setattr(usbfs.os, "open", lambda *_a, **_k: 7)
    monkeypatch.setattr(usbfs.os, "close", closed.append)
    with pytest.raises(TransportError, match="cannot claim"):
        UsbfsTransport(DEVICE, ioctl=FakeIoctl(claim_error=OSError(16, "Device busy")))
    assert closed == [7]


def test_endpoint_reports_are_refused_with_the_reason(monkeypatch):
    """This device has no endpoints at all -- that is why it has no hidraw
    node. Failing with the reason beats failing with ENODEV."""
    handle = transport(monkeypatch, FakeIoctl())
    with pytest.raises(TransportError, match="no endpoints"):
        handle.send_output_report(b"x")
    with pytest.raises(TransportError, match="no endpoints"):
        handle.read_input_report(64, 1.0)


# --- Finding a device that has no hidraw node ---


def usb_tree(root, name="1-8", vendor="1532", product="110e", klass="03",
             interface="00", busnum="1", devnum="15", bcd="02a2"):
    device_dir = root / name
    device_dir.mkdir(parents=True)
    for key, value in (("idVendor", vendor), ("idProduct", product),
                       ("busnum", busnum), ("devnum", devnum), ("bcdDevice", bcd)):
        (device_dir / key).write_text(value + "\n")
    interface_dir = root / f"{name}:1.{int(interface, 16)}"
    interface_dir.mkdir()
    (interface_dir / "bInterfaceClass").write_text(klass + "\n")
    (interface_dir / "bInterfaceNumber").write_text(interface + "\n")
    return device_dir


def test_finds_a_device_with_no_hidraw_node(tmp_path):
    """The whole point: this device cannot have a hidraw node, so detection has
    to come from sysfs' USB tree instead."""
    usb_tree(tmp_path)
    found = find_usb_devices("1532:110e", root=tmp_path)
    assert len(found) == 1
    assert found[0].node == usbfs.Path("/dev/bus/usb/001/015")
    assert found[0].interface == 0


def test_it_records_bcd_device_because_the_bootloader_identifies_itself_there(tmp_path):
    """Observed 2026-08-07: the bootloader's bcdDevice carries the *application*
    PID, which is the same identity `GetBCDPID` asks for over the wire — and it
    is readable without sending anything."""
    usb_tree(tmp_path, bcd="02a2")
    assert find_usb_devices("1532:110e", root=tmp_path)[0].bcd_device == 0x02A2


def test_it_ignores_a_device_with_no_hid_interface(tmp_path):
    """A non-HID interface has no SET_REPORT to send."""
    usb_tree(tmp_path, klass="ff")
    assert find_usb_devices("1532:110e", root=tmp_path) == []


def test_it_does_not_mistake_an_interface_directory_for_a_device(tmp_path):
    """`1-8` is a device, `1-8:1.0` is an interface. Matching both would report
    the same device repeatedly and read idVendor off a directory that has none."""
    usb_tree(tmp_path)
    assert len(find_usb_devices("1532:110e", root=tmp_path)) == 1


def test_it_ignores_devices_with_a_different_id(tmp_path):
    usb_tree(tmp_path, product="02a2")
    assert find_usb_devices("1532:110e", root=tmp_path) == []


def test_a_missing_sysfs_tree_is_empty_not_an_error(tmp_path):
    assert find_usb_devices("1532:110e", root=tmp_path / "nope") == []


# --- Choosing an interface, without guessing ---


def test_it_returns_every_hid_interface_rather_than_picking_one(tmp_path):
    """Returning "the first HID interface" would be the same bug as the
    lexicographic hidraw pick that chose hidraw10 on the five-interface mouse.
    Harmless on the bootloader, which has one interface; wrong on the
    application device, whose control interface is if2."""
    device_dir = usb_tree(tmp_path, product="02a2", interface="00")
    for number in ("01", "02"):
        interface_dir = tmp_path / f"1-8:1.{int(number, 16)}"
        interface_dir.mkdir()
        (interface_dir / "bInterfaceClass").write_text("03\n")
        (interface_dir / "bInterfaceNumber").write_text(number + "\n")
    assert device_dir.exists()
    found = find_usb_devices("1532:02a2", root=tmp_path)
    assert [d.interface for d in found] == [0, 1, 2]


def test_the_control_interface_is_the_one_whose_descriptor_says_so():
    """`control_verified` for an EP0-only device: there is no bound driver, so
    the descriptor is fetched over EP0 instead of read from sysfs."""
    from razerfw.transport.usbfs import verified_control_interface

    # 90 bytes = report size 8 x count 0x5a, on a vendor usage page.
    qualifying = bytes([0x06, 0x00, 0xFF, 0x09, 0x02, 0x75, 0x08, 0x95, 0x5A, 0xB1, 0x01])
    other = bytes([0x05, 0x01, 0x09, 0x06, 0x75, 0x08, 0x95, 0x08, 0xB1, 0x01])
    descriptors = {0: other, 1: other, 2: qualifying}

    class FakeTransport:
        def __init__(self, device):
            self.device = device

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def read_report_descriptor(self, length=256):
            return descriptors[self.device.interface]

    candidates = [UsbfsDevice("1532:02a2", "/dev/bus/usb/001/016", n) for n in (0, 1, 2)]
    chosen = verified_control_interface(candidates, open_transport=FakeTransport)
    assert chosen is not None and chosen.interface == 2


def test_nothing_qualifying_returns_none_rather_than_a_guess():
    """A guessed interface is never a write target — the same rule the hidraw
    path has. None means unverified, not "use the first one"."""
    from razerfw.transport.usbfs import verified_control_interface

    class Useless:
        def __init__(self, device):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def read_report_descriptor(self, length=256):
            return b"\x05\x01"

    candidates = [UsbfsDevice("1532:110e", "/dev/bus/usb/001/015", 0)]
    assert verified_control_interface(candidates, open_transport=Useless) is None
