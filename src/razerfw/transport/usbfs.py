"""HID feature reports over EP0, for devices Linux will not give a hidraw node.

The Ornata's bootloader is a **control-endpoint-only HID device**: one
interface, class 03, **zero endpoints**, observed on 2026-08-07 during the D2
round-trip (`docs/hardware-notes.md`). Linux `usbhid` refuses to bind it —
`couldn't find an input interrupt endpoint` — so `/dev/hidrawN` never appears
and every hidraw-based path in razerfw is blind to it. Windows' HID stack
drives EP0-only devices happily, which is why Razer's updater never had to
care.

So the same 90-byte reports go out as **class control transfers on endpoint 0**
against `/dev/bus/usb/BBB/DDD`:

    SET_REPORT   bmRequestType 0x21  bRequest 0x09  wValue 0x0300  wIndex <if>
    GET_REPORT   bmRequestType 0xa1  bRequest 0x01  wValue 0x0300  wIndex <if>

`wValue` is `(report type << 8) | report id`; type 3 is Feature and the report
id is `0`.

⚠ **The report-ID byte moves, and this is the one thing a port gets wrong.**
`HidrawTransport` prepends a `0x00` and writes 91 bytes, because that is
hidraw's convention. On the wire there is no such byte: the id lives in
`wValue` and the payload is the bare **90**. Both transports therefore take the
same 90-byte report from the driver and differ only here — which is what lets
`OrnataDriver` run over either without knowing which it has.

**Confidence — the framing is wire-confirmed, the destination is not.**
On 2026-08-07 `tools/ornata_ep0_probe.py` read the Ornata's firmware version
over hidraw and over this transport, 5/5 each, and got identical bytes. So the
ioctl numbers, the `struct usbdevfs_ctrltransfer` packing, `wValue` and the
90-byte framing above are all **observed**, not inferred
(`docs/hardware-notes.md`, "The EP0 probe").

⚠ Read that narrowly. It was obtained in *application* mode with an
*application*-mode command. **No DFU-mode command has ever reached a device
over any transport**, and the bootloader this module exists for has never been
spoken to at all. The probe removes the transport as a source of doubt; it does
not make the bootloader protocol proven, and running this against the real
bootloader is a maintainer decision, not a consequence of it existing.

One rider from the probe, relevant only to application-mode use: usbfs
**requires the interface claim even for a standard `GET_DESCRIPTOR`**, and the
claim fails with `EBUSY` while a kernel driver holds the interface. That never
affects the bootloader, which has no driver bound — but it does affect any tool
that reaches for this transport on a device Linux is already driving, which has
to detach the driver first.
"""

from __future__ import annotations

import ctypes
import fcntl
import os
import re
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from razerfw.transport.base import TransportError
from razerfw.transport.report import REPORT_SIZE

#: `struct usbdevfs_ctrltransfer`, native alignment: u8 u8 u16 u16 u16 u32 ptr,
#: which lands at offsets 0 1 2 4 6 8 16 and 24 bytes total on LP64. Checked
#: against `/usr/include/linux/usbdevice_fs.h` on this machine.
_CTRLTRANSFER = struct.Struct("BBHHHIP")

#: From `linux/usbdevice_fs.h`. Pinned as literals *and* recomputed by the
#: tests, because a wrong ioctl number aimed at a USB device node is not the
#: kind of mistake to discover by trying it.
USBDEVFS_CONTROL = 0xC0185500
USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_RELEASEINTERFACE = 0x80045510

_DIR_OUT, _DIR_IN = 0x00, 0x80
_TYPE_STANDARD, _TYPE_CLASS = 0x00, 0x20
_RECIP_INTERFACE = 0x01

_HID_GET_REPORT, _HID_SET_REPORT = 0x01, 0x09
_HID_REPORT_TYPE_FEATURE = 0x03
_STANDARD_GET_DESCRIPTOR = 0x06
_DESCRIPTOR_TYPE_REPORT = 0x22

#: A control transfer that the device answers takes microseconds. This is only
#: the ceiling for one that never will -- `DFUExit`, or a device mid-reboot.
DEFAULT_TIMEOUT_MS = 1000

_USB_INTERFACE_CLASS_HID = 0x03
_SYSFS_USB = Path("/sys/bus/usb/devices")
#: A USB *device* directory: `1-8`, `1-8.2`. Interface directories carry a
#: colon (`1-8:1.0`) and must not match.
_DEVICE_DIR = re.compile(r"^\d+-[\d.]+$")

Ioctl = Callable[[int, int, bytearray], int]


@dataclass(frozen=True)
class UsbfsDevice:
    """Enough to open a device that has no hidraw node."""

    usb_id: str
    node: Path
    interface: int
    #: `bcdDevice`. The Ornata's bootloader carries the *application* PID here,
    #: which is the same identity `GetBCDPID` asks for over the wire.
    bcd_device: int | None = None


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _hid_interfaces(device_dir: Path, root: Path) -> list[int]:
    """Every HID-class interface number on this device, ascending.

    Interface directories appear in two places and sysfs offers both: as
    children of the device (`…/1-8/1-8:1.0`) and as sibling symlinks in
    `/sys/bus/usb/devices` (`1-8:1.0`). Both are checked, so this works whether
    it is pointed at the bus directory or at a real device path.
    """
    pattern = f"{device_dir.name}:*"
    numbers = set()
    for interface_dir in list(device_dir.glob(pattern)) + list(root.glob(pattern)):
        if _read(interface_dir / "bInterfaceClass") != f"{_USB_INTERFACE_CLASS_HID:02x}":
            continue
        number = _read(interface_dir / "bInterfaceNumber")
        if number is not None:
            numbers.add(int(number, 16))
    return sorted(numbers)


def find_usb_devices(usb_id: str | None = None, root: Path = _SYSFS_USB,
                     vendor_id: int | None = None) -> list[UsbfsDevice]:
    """Every HID interface of every USB device matching `usb_id`.

    Walks sysfs rather than hidraw on purpose: the device this exists for
    *cannot* have a hidraw node. Only HID-class interfaces are returned, because
    a non-HID interface has no SET_REPORT to send.

    ⚠ **One entry per interface, and it does not pick.** Returning "the first
    HID interface" would be the same bug as the lexicographic hidraw pick that
    chose `hidraw10` on the five-interface mouse -- an interface that cannot
    answer a firmware query. It happens to be harmless on the bootloader, which
    has exactly one interface, and wrong on the application device, whose
    control interface is if2. Use `verified_control_interface` to choose.
    """
    wanted_vendor, wanted_product = None, None
    if usb_id is not None:
        wanted_vendor, _, wanted_product = usb_id.lower().partition(":")
    elif vendor_id is not None:
        wanted_vendor = f"{vendor_id:04x}"

    found = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    for device_dir in entries:
        if not _DEVICE_DIR.match(device_dir.name):
            continue
        vendor = _read(device_dir / "idVendor")
        product = _read(device_dir / "idProduct")
        if vendor is None or product is None:
            continue
        if wanted_vendor is not None and vendor != wanted_vendor:
            continue
        if wanted_product is not None and product != wanted_product:
            continue
        busnum, devnum = _read(device_dir / "busnum"), _read(device_dir / "devnum")
        if busnum is None or devnum is None:
            continue
        bcd = _read(device_dir / "bcdDevice")
        for interface in _hid_interfaces(device_dir, root):
            found.append(
                UsbfsDevice(
                    usb_id=f"{vendor}:{product}",
                    node=Path(f"/dev/bus/usb/{int(busnum):03d}/{int(devnum):03d}"),
                    interface=interface,
                    bcd_device=int(bcd, 16) if bcd else None,
                )
            )
    return found


def verified_control_interface(
    devices: list[UsbfsDevice],
    *,
    open_transport=None,
) -> UsbfsDevice | None:
    """The interface whose report descriptor declares the 90-byte control report.

    This is what `control_verified` means for a device with no hidraw node.
    Detection normally reads the descriptor sysfs exposes for a bound driver;
    there is no bound driver here, so it has to be asked for over EP0 with a
    standard `GET_DESCRIPTOR`.

    ⚠ **This opens devices and talks to them.** It sends only
    `GET_DESCRIPTOR(report)` -- a standard read, no HID class request, nothing
    from the DFU command set -- so it is outside CLAUDE.md constraint 7 the same
    way the version-read probes were. That is an argument about *what it sends*,
    not permission to run it: the bootloader has never been spoken to at all,
    and doing so for the first time is a maintainer decision.

    Returns `None` when nothing qualifies, and the caller must treat that as
    "unverified" rather than falling back to a guess.
    """
    from razerfw.transport.report_descriptor import declares_standard_control_report

    factory = open_transport or UsbfsTransport
    for device in devices:
        try:
            with factory(device) as transport:
                descriptor = transport.read_report_descriptor()
        except TransportError:
            continue
        if declares_standard_control_report(descriptor):
            return device
    return None


class UsbfsTransport:
    """A `Transport` that speaks HID feature reports as EP0 control transfers.

    Takes and returns the same bare 90-byte reports as `HidrawTransport`, so a
    driver cannot tell which one it has -- see the module docstring for the one
    place they differ.
    """

    def __init__(
        self,
        device: UsbfsDevice,
        *,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        ioctl: Ioctl = fcntl.ioctl,
    ) -> None:
        self.device = device
        self.timeout_ms = timeout_ms
        self._ioctl = ioctl
        self._claimed = False
        try:
            self._fd = os.open(device.node, os.O_RDWR)
        except OSError as exc:
            raise TransportError(
                f"cannot open {device.node}: {exc.strerror}. A bootloader-mode "
                "device has no hidraw node; this is its usbfs node instead."
            ) from exc
        try:
            self._claim()
        except TransportError:
            os.close(self._fd)
            self._fd = None
            raise

    def _claim(self) -> None:
        """Claim the interface.

        usbfs auto-claims on the first interface-directed control transfer, but
        doing it explicitly keeps a kernel warning out of the log and makes the
        release symmetric. It succeeds here because no driver is bound -- that
        is the whole reason this transport exists.
        """
        argument = bytearray(struct.pack("I", self.device.interface))
        try:
            self._ioctl(self._fd, USBDEVFS_CLAIMINTERFACE, argument)
        except OSError as exc:
            raise TransportError(
                f"cannot claim interface {self.device.interface} on "
                f"{self.device.node}: {exc.strerror}"
            ) from exc
        self._claimed = True

    def _control(
        self,
        request_type: int,
        request: int,
        value: int,
        length: int,
        payload: bytes | None = None,
    ) -> bytes:
        buffer = ctypes.create_string_buffer(payload or bytes(length), length)
        packed = bytearray(
            _CTRLTRANSFER.pack(
                request_type,
                request,
                value,
                self.device.interface,
                length,
                self.timeout_ms,
                ctypes.addressof(buffer),
            )
        )
        try:
            transferred = self._ioctl(self._fd, USBDEVFS_CONTROL, packed)
        except OSError as exc:
            raise TransportError(
                f"control transfer {request_type:#04x}/{request:#04x} failed on "
                f"{self.device.node}: {exc.strerror}"
            ) from exc
        return buffer.raw[: max(0, transferred)]

    def send_feature_report(self, payload: bytes) -> None:
        if len(payload) != REPORT_SIZE:
            raise TransportError(
                f"payload must be {REPORT_SIZE} bytes, got {len(payload)}"
            )
        transferred = self._control(
            _DIR_OUT | _TYPE_CLASS | _RECIP_INTERFACE,
            _HID_SET_REPORT,
            (_HID_REPORT_TYPE_FEATURE << 8) | 0x00,
            REPORT_SIZE,
            payload,
        )
        # The kernel returns what it actually moved. A short SET_REPORT means
        # the device took some of the command, which is worse than none.
        if len(transferred) != REPORT_SIZE:
            raise TransportError(
                f"SET_REPORT moved {len(transferred)} of {REPORT_SIZE} bytes on "
                f"{self.device.node}"
            )

    def get_feature_report(self) -> bytes:
        data = self._control(
            _DIR_IN | _TYPE_CLASS | _RECIP_INTERFACE,
            _HID_GET_REPORT,
            (_HID_REPORT_TYPE_FEATURE << 8) | 0x00,
            REPORT_SIZE,
        )
        if len(data) != REPORT_SIZE:
            raise TransportError(
                f"GET_REPORT returned {len(data)} bytes, expected {REPORT_SIZE}"
            )
        return data

    def read_report_descriptor(self, length: int = 256) -> bytes:
        """Fetch the HID report descriptor over EP0.

        This is how an EP0-only device can still be *verified* rather than
        guessed at. `control_verified` normally comes from the descriptor sysfs
        exposes for a bound hidraw node; there is no bound driver here, so the
        descriptor has to be asked for directly. The bootloader's was observed
        to be 22 bytes and **its contents have never been read** -- reading them
        is the first thing this transport should be used for.
        """
        return self._control(
            _DIR_IN | _TYPE_STANDARD | _RECIP_INTERFACE,
            _STANDARD_GET_DESCRIPTOR,
            (_DESCRIPTOR_TYPE_REPORT << 8) | 0x00,
            length,
        )

    def send_output_report(self, payload: bytes) -> None:
        raise TransportError(
            "this device has no endpoints -- output reports are impossible on it, "
            "which is why it has no hidraw node"
        )

    def read_input_report(self, max_size: int, timeout_s: float) -> bytes:
        raise TransportError(
            "this device has no endpoints -- input reports are impossible on it, "
            "which is why it has no hidraw node"
        )

    def close(self) -> None:
        if getattr(self, "_fd", None) is None:
            return
        if self._claimed:
            try:
                self._ioctl(
                    self._fd,
                    USBDEVFS_RELEASEINTERFACE,
                    bytearray(struct.pack("I", self.device.interface)),
                )
            except OSError:
                pass  # closing the fd releases it anyway
            self._claimed = False
        os.close(self._fd)
        self._fd = None

    def __enter__(self) -> UsbfsTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
