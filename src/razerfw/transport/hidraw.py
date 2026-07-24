"""Real device I/O over /dev/hidrawN using HID feature reports.

Sending a feature report requires opening the node read-write, even for a
read-only version query. See packaging/udev/99-razerfw.rules.
"""

from __future__ import annotations

import fcntl
import os
import select
from pathlib import Path

from razerfw.transport.base import TransportError
from razerfw.transport.report import REPORT_SIZE

#: Leading report-ID byte (0x00) plus the 90-byte report.
BUFFER_SIZE = REPORT_SIZE + 1

_IOC_WRITE, _IOC_READ = 1, 2
_HID_IOC_MAGIC = ord("H")
_NR_SET_FEATURE, _NR_GET_FEATURE = 0x06, 0x07


def _ioc(direction: int, type_: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (type_ << 8) | nr


def hidiocsfeature(size: int) -> int:
    return _ioc(_IOC_WRITE | _IOC_READ, _HID_IOC_MAGIC, _NR_SET_FEATURE, size)


def hidiocgfeature(size: int) -> int:
    return _ioc(_IOC_WRITE | _IOC_READ, _HID_IOC_MAGIC, _NR_GET_FEATURE, size)


class HidrawTransport:
    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self._fd = os.open(path, os.O_RDWR)
        except OSError as exc:
            raise TransportError(
                f"cannot open {path}: {exc.strerror}. "
                "Install packaging/udev/99-razerfw.rules and join the 'razerfw' group, "
                "or run with sudo."
            ) from exc

    def send_feature_report(self, payload: bytes) -> None:
        if len(payload) != REPORT_SIZE:
            raise TransportError(f"payload must be {REPORT_SIZE} bytes, got {len(payload)}")
        buffer = bytearray([0x00]) + payload
        try:
            fcntl.ioctl(self._fd, hidiocsfeature(BUFFER_SIZE), buffer)
        except OSError as exc:
            raise TransportError(f"SET_FEATURE failed on {self.path}: {exc.strerror}") from exc

    def get_feature_report(self) -> bytes:
        buffer = bytearray(BUFFER_SIZE)
        buffer[0] = 0x00
        try:
            fcntl.ioctl(self._fd, hidiocgfeature(BUFFER_SIZE), buffer)
        except OSError as exc:
            raise TransportError(f"GET_FEATURE failed on {self.path}: {exc.strerror}") from exc
        return bytes(buffer[1:])

    def send_output_report(self, payload: bytes) -> None:
        """Write an OUTPUT report. payload[0] is the report id (e.g. 0x04)."""
        try:
            os.write(self._fd, payload)
        except OSError as exc:
            raise TransportError(f"output write failed on {self.path}: {exc.strerror}") from exc

    def read_input_report(self, max_size: int, timeout_s: float) -> bytes:
        """Read one INPUT report, waiting up to timeout_s for it to arrive."""
        ready, _, _ = select.select([self._fd], [], [], timeout_s)
        if not ready:
            raise TransportError(f"no input report from {self.path} within {timeout_s}s")
        try:
            return os.read(self._fd, max_size)
        except OSError as exc:
            raise TransportError(f"input read failed on {self.path}: {exc.strerror}") from exc

    def close(self) -> None:
        if getattr(self, "_fd", None) is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> HidrawTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
