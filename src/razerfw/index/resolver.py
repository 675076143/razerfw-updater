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


#: Generic "Razer Bootloader" USB ID, used across several device families.
GENERIC_BOOTLOADER_IDS = frozenset({"1532:110d"})


def is_bootloader_id(usb_id: str) -> bool:
    """True if this USB ID is a known generic Razer bootloader."""
    return usb_id.lower() in GENERIC_BOOTLOADER_IDS


def resolve_bootloader(index: Index, device: DetectedDevice) -> IndexEntry | None:
    """Return the entry whose bootloader USB ID matches `device`, if any.

    A device in bootloader mode presents a different PID from its normal one and
    will not answer standard firmware-version queries.
    """
    for entry in index.devices:
        if entry.bootloader_usb_id and entry.bootloader_usb_id.lower() == device.usb_id:
            return entry
    return None
