"""RaceTransport: the Airoha RACE transport over hidraw control transfers.

Reproduces the vendor's transfer primitive on Linux. Razer's ``AirohaHidCoreDll``
drives the headset with ``HidD_SetOutputReport`` / ``HidD_GetInputReport`` -- i.e.
``SET_REPORT(Output)`` and ``GET_REPORT(Input)`` **control** transfers, report ID
``0x06``, 62-byte reports -- not interrupt-endpoint traffic and not WinUSB (see
``docs/re/airoha-flash-protocol.md``, *The HID report*).

⚠ **Transport correctness rests on an endpoint fact, so this module verifies it.**
On Linux, the ``HIDIOCSOUTPUT`` ioctl and a plain ``write()`` are the *same*
kernel path (``hidraw_send_report`` with ``HID_OUTPUT_REPORT``): both try the
interrupt OUT endpoint first and fall back to a control ``SET_REPORT`` **only when
the interface has no interrupt OUT endpoint**. The BlackShark's HID interface
(``:1.5``) declares only an interrupt IN endpoint, so the kernel issues the
vendor's control ``SET_REPORT``. Rather than assume that, ``RaceTransport``
refuses to send on any interface that presents an interrupt OUT endpoint -- there
the ioctl would take the wrong transfer, and forcing ``SET_REPORT`` would need a
usbfs control transfer (out of scope). ``GET_REPORT(Input)`` via ``HIDIOCGINPUT``
is always a control transfer and matches the vendor regardless of endpoints.

This is **not** a ``Transport`` Protocol implementation. Its semantics differ and
it must not be substitutable for one. Everything it can put on a wire is pinned
to ``race_frame.READ_ONLY_OPCODES`` -- today ``0x1C07`` (version read), ``0x1C00``
(FOTA inquiry) and ``0x0431`` (partition SHA-256), all read-only -- enforced by
``race_frame``'s builder allowlist and re-checked here on every send. Destructive
opcodes -- erase, write, commit, ``0x1C08`` session-open -- cannot be built or
sent.
"""

from __future__ import annotations

import fcntl
import os
import time
from collections.abc import Callable
from pathlib import Path

from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError

_IOC_WRITE, _IOC_READ = 1, 2
_HID_IOC_MAGIC = ord("H")
_NR_GET_RDESC_SIZE = 0x01
_NR_GET_RDESC = 0x02
_NR_GET_INPUT = 0x0A
_NR_SET_OUTPUT = 0x0B

#: struct hidraw_report_descriptor { __u32 size; __u8 value[HID_MAX_DESCRIPTOR_SIZE=4096]; }
_HID_MAX_DESCRIPTOR_SIZE = 4096

#: Read poll defaults. 2 s matches the RE's non-long-command timeout (Task 5:
#: 2,000 ms for ordinary commands); the version read is an ordinary command.
_READ_TIMEOUT_S = 2.0
_POLL_INTERVAL_S = 0.05


def _ioc(direction: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (_HID_IOC_MAGIC << 8) | nr


def hidiocsoutput(size: int) -> int:
    return _ioc(_IOC_WRITE | _IOC_READ, _NR_SET_OUTPUT, size)


def hidiocginput(size: int) -> int:
    return _ioc(_IOC_WRITE | _IOC_READ, _NR_GET_INPUT, size)


def hidiocgrdescsize() -> int:
    return _ioc(_IOC_READ, _NR_GET_RDESC_SIZE, 4)


def hidiocgrdesc() -> int:
    return _ioc(_IOC_READ, _NR_GET_RDESC, 4 + _HID_MAX_DESCRIPTOR_SIZE)


# --- report-descriptor gate (Gap 34) -------------------------------------------

_TAG_USAGE_PAGE = 0x04
_TAG_REPORT_ID = 0x84
_TAG_OUTPUT = 0x90  # main item: Output
_LONG_ITEM_PREFIX = 0xFE


def declares_output_report_id(descriptor: bytes, report_id: int) -> bool:
    """True if the descriptor declares ``report_id`` on an Output main item.

    A focused walk over HID short items -- the existing ``report_descriptor.py``
    parser is specific to the 90-byte Feature report, so this asks the narrower
    question the RACE gate needs: is report ID ``0x06`` genuinely an Output report
    on this interface, before we ever SET_REPORT(Output) to it.
    """
    current_id = 0
    index = 0
    n = len(descriptor)
    while index < n:
        prefix = descriptor[index]
        if prefix == _LONG_ITEM_PREFIX:
            if index + 1 >= n:
                return False
            index += 3 + descriptor[index + 1]
            continue
        length = prefix & 0x03
        if length == 3:
            length = 4
        data = descriptor[index + 1 : index + 1 + length]
        if len(data) != length:
            return False
        value = int.from_bytes(data, "little")
        tag = prefix & 0xFC
        if tag == _TAG_REPORT_ID:
            current_id = value
        elif tag == _TAG_OUTPUT:
            if current_id == report_id:
                return True
        index += 1 + length
    return False


# --- endpoint gate -------------------------------------------------------------


def _interface_has_interrupt_out(
    hidraw_path: Path,
    sysfs_class_root: Path = Path("/sys/class/hidraw"),
) -> bool:
    """Does the USB interface backing this hidraw node have an interrupt OUT ep?

    Derives the interface dir from ``/sys/class/hidraw/<node>/device``'s realpath
    parent (the HID device dir's parent is the USB interface dir) and scans its
    ``ep_*`` children. If the layout cannot be read, returns True (fail closed:
    an unknown endpoint layout is treated as unsafe to SET_REPORT over).
    """
    node = hidraw_path.name
    device_link = sysfs_class_root / node / "device"
    try:
        interface_dir = device_link.resolve().parent
    except OSError:
        return True
    for ep in interface_dir.glob("ep_*"):
        try:
            ep_type = (ep / "type").read_text().strip()
            direction = (ep / "direction").read_text().strip()
        except OSError:
            return True
        if ep_type == "Interrupt" and direction == "out":
            return True
    # No interrupt OUT endpoint: the kernel falls back to a control SET_REPORT.
    # (No endpoints at all -> control-only interface -> also fine.)
    return False


def _read_report_descriptor(fd: int) -> bytes:
    size_buf = bytearray(4)
    fcntl.ioctl(fd, hidiocgrdescsize(), size_buf)
    size = int.from_bytes(size_buf, "little")
    desc_buf = bytearray(4 + _HID_MAX_DESCRIPTOR_SIZE)
    desc_buf[:4] = size.to_bytes(4, "little")
    fcntl.ioctl(fd, hidiocgrdesc(), desc_buf)
    return bytes(desc_buf[4 : 4 + size])


class RaceTransport:
    """Open a hidraw node and drive read-only RACE commands over control transfers only."""

    def __init__(
        self,
        path: str | Path,
        *,
        ioctl: Callable = fcntl.ioctl,
        opener: Callable[[str, int], int] = os.open,
        closer: Callable[[int], None] = os.close,
        read_descriptor: Callable[[int], bytes] | None = None,
        interrupt_out_present: Callable[[], bool] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.path = Path(path)
        self._ioctl = ioctl
        self._closer = closer
        self._sleep = sleep
        self._monotonic = monotonic
        self._read_descriptor = read_descriptor or _read_report_descriptor
        self._interrupt_out_present = interrupt_out_present or (
            lambda: _interface_has_interrupt_out(self.path)
        )
        self._verified = False
        try:
            self._fd = opener(str(self.path), os.O_RDWR)
        except OSError as exc:
            raise TransportError(
                f"cannot open {self.path}: {exc.strerror}. "
                "The BlackShark's hidraw node is typically root-only here; "
                "run with sudo."
            ) from exc

    # -- the two gates, run once before the first send --------------------------

    def _ensure_verified(self) -> None:
        if self._verified:
            return
        if self._interrupt_out_present():
            raise TransportError(
                f"{self.path}'s interface presents an interrupt OUT endpoint; "
                "HIDIOCSOUTPUT would take the interrupt-OUT path, not the vendor's "
                "SET_REPORT. Refusing to send (a usbfs control transfer would be "
                "needed, which is out of scope)."
            )
        try:
            descriptor = self._read_descriptor(self._fd)
        except OSError as exc:
            raise TransportError(
                f"cannot read report descriptor of {self.path}: {exc.strerror}"
            ) from exc
        if not declares_output_report_id(descriptor, rf.HID_REPORT_ID):
            raise TransportError(
                f"{self.path} does not declare report ID 0x06 as an Output report; "
                "refusing to send RACE to an unverified interface (Gap 34)."
            )
        self._verified = True

    # -- the wire ---------------------------------------------------------------

    def send(self, report: bytes) -> None:
        """Send an allowlisted read-only report via HIDIOCSOUTPUT. No write() fallback, ever."""
        if len(report) != rf.REPORT_SIZE:
            raise TransportError(
                f"report must be {rf.REPORT_SIZE} bytes, got {len(report)}"
            )
        try:
            rf.assert_allowed(report)  # re-check the opcode at the transport edge
        except rf.RaceFrameError:
            raise
        self._ensure_verified()
        buffer = bytearray(report)
        try:
            self._ioctl(self._fd, hidiocsoutput(rf.REPORT_SIZE), buffer)
        except OSError as exc:
            raise TransportError(
                f"HIDIOCSOUTPUT failed on {self.path}: {exc.strerror}"
            ) from exc

    def get_input_report(self) -> bytes:
        """Issue one HIDIOCGINPUT (GET_REPORT Input) and return 62 bytes."""
        buffer = bytearray(rf.REPORT_SIZE)
        buffer[0] = rf.HID_REPLY_REPORT_ID
        try:
            self._ioctl(self._fd, hidiocginput(rf.REPORT_SIZE), buffer)
        except OSError as exc:
            raise TransportError(
                f"HIDIOCGINPUT failed on {self.path}: {exc.strerror}"
            ) from exc
        return bytes(buffer)

    def read_reply(
        self,
        *,
        is_complete: Callable[[bytes], bool],
        timeout_s: float = _READ_TIMEOUT_S,
        interval_s: float = _POLL_INTERVAL_S,
    ) -> bytes:
        """Poll GET_REPORT until ``is_complete`` or the deadline, then raise.

        GET_REPORT is synchronous and returns whatever the device currently
        holds, so a valid reply is obtained by polling -- exactly as the vendor
        does with ``HidD_GetInputReport``.
        """
        deadline = self._monotonic() + timeout_s
        last = b""
        while True:
            last = self.get_input_report()
            if is_complete(last):
                return last
            if self._monotonic() >= deadline:
                # Preserve the last polled bytes on the exception rather than
                # discarding them: an ack arriving alone -- never satisfying
                # is_complete -- is exactly the reply shape a caller may need
                # to record (Gap 35), and a bare timeout with no bytes would
                # answer nothing about it.
                preview = last.hex(" ") if last else "<empty>"
                exc = TransportError(
                    f"no valid RACE reply from {self.path} within {timeout_s}s "
                    f"(last polled report: {preview})"
                )
                exc.last_report = last
                raise exc
            self._sleep(interval_s)

    def close(self) -> None:
        fd = getattr(self, "_fd", None)
        if fd is not None:
            self._closer(fd)
            self._fd = None

    def __enter__(self) -> RaceTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
