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

    @property
    def usb_id(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}"
