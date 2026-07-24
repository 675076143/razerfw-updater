"""Map a detected device to its index entry."""

from __future__ import annotations

from razerfw.core.device import DetectedDevice
from razerfw.index.schema import Index, IndexEntry


def resolve(index: Index, device: DetectedDevice) -> IndexEntry | None:
    """Return the index entry for `device`, or None if it isn't known."""
    for entry in index.devices:
        if entry.usb_id == device.usb_id:
            return entry
    return None
