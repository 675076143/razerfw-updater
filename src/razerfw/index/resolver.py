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


#: Generic "Razer Bootloader" USB IDs, used across several device families.
#:
#: `110e` is the one that matters here: it is the `BLPID` both the Ornata V3 X
#: and the DeathAdder receiver updaters declare in their resources
#: (docs/re/ornata-v3-x-updater.md). `110d` was the master spec's *guess* for
#: those devices before the RE, and the guess was wrong -- but it is a real
#: Razer bootloader ID for other hardware, so it stays.
#:
#: This set carries more weight than it looks like it should. Neither of our
#: devices has a `bootloader_usb_id` in the index, because the value is
#: vendor-declared and has never been observed on a bus, so `resolve_bootloader`
#: cannot match one. That makes this set the only thing standing between a
#: stranded device and `check` reporting `unknown device`.
GENERIC_BOOTLOADER_IDS = frozenset({"1532:110d", "1532:110e"})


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
