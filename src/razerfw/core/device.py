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
    hidraw_path: Path
    #: True only when `hidraw_path`'s own report descriptor declares the standard
    #: 90-byte Razer control report. False means the node is a best-guess fallback
    #: -- see `_pick_control_node` in core/detect.py. Recorded now so a future
    #: write path can refuse to flash through an unverified interface; nothing
    #: reads it yet.
    control_verified: bool = False

    @property
    def usb_id(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}"
