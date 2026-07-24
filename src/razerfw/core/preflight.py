"""Preflight safety gates for a flash, as pure predicates.

Each gate returns a human-readable block reason, or None to pass. These are the
master-spec safety gates that are protocol-independent; checksum verification
lives in the fetch layer (hard failure there), and the lockfile / confirmation
are I/O handled by the caller. No gate reads global state — everything is passed
in, so each is unit-testable.
"""

from __future__ import annotations

from razerfw.core.device import DetectedDevice
from razerfw.index.schema import IndexEntry, Trust

BATTERY_MINIMUM = 50


def battery_block(percent: int | None, minimum: int = BATTERY_MINIMUM) -> str | None:
    """Block a flash on low battery. Not applicable when the level is unknown."""
    if percent is None:
        return None
    if percent < minimum:
        return f"battery is {percent}%, below the {minimum}% required to flash safely"
    return None


def trust_block(trust: Trust, allow_untested: bool) -> str | None:
    """Untested index entries require an explicit opt-in. Never relaxes checksums."""
    if trust is Trust.UNTESTED and not allow_untested:
        return "index entry is 'untested'; re-run with --allow-untested to proceed"
    return None


def usb_cable_block(entry: IndexEntry, device: DetectedDevice) -> str | None:
    """Wireless devices must be flashed over the USB cable (a specific PID)."""
    if entry.flash_usb_id is None:
        return None
    if device.usb_id != entry.flash_usb_id:
        return (
            f"device is on {device.usb_id}; connect the USB cable and flash over "
            f"{entry.flash_usb_id}"
        )
    return None


def gather_blocks(
    entry: IndexEntry,
    device: DetectedDevice,
    battery_percent: int | None,
    allow_untested: bool,
) -> list[str]:
    """All blocking reasons, in a stable order. Empty means every gate passed."""
    reasons = [
        battery_block(battery_percent),
        trust_block(entry.trust, allow_untested),
        usb_cable_block(entry, device),
    ]
    return [reason for reason in reasons if reason is not None]
