"""A Razer device found on the system."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

RAZER_VENDOR_ID = 0x1532


@dataclass(frozen=True)
class DetectedDevice:
    vendor_id: int
    product_id: int
    name: str
    #: `None` for a device Linux gives no hidraw node -- see `usbfs`.
    hidraw_path: Path | None
    #: True only when the chosen interface's own report descriptor declares the
    #: standard 90-byte Razer control report. False means the interface is a
    #: best-guess fallback -- see `_pick_control_node` in core/detect.py. **No
    #: write path may treat an unverified interface as a control channel.**
    #:
    #: For a `usbfs` device this is always False out of detection: checking it
    #: means fetching the report descriptor over EP0, which is device I/O and
    #: does not belong in `check`. `core/access.py`'s `verify_control_interface`
    #: does it explicitly, where a caller is about to use the device anyway.
    control_verified: bool = False
    #: Set when the device is reachable only as raw USB -- a control-endpoint-only
    #: HID device, which Linux `usbhid` refuses to bind, so no hidraw node exists.
    #: The Ornata's bootloader is one (observed 2026-08-07). Typed loosely to keep
    #: this module free of transport imports.
    usbfs: object | None = None

    @property
    def usb_id(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}"

    @property
    def reachable(self) -> bool:
        """Is there any transport that can open this device at all?"""
        return self.hidraw_path is not None or self.usbfs is not None
