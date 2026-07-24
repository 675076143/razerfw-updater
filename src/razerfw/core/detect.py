"""Find Razer devices by scanning sysfs for hidraw nodes.

Deliberately does not use OpenRazer's sysfs attributes: they are 0440
root:openrazer and unreadable by a normal user. See CLAUDE.md.
"""

from __future__ import annotations

from pathlib import Path

from razerfw.core.device import RAZER_VENDOR_ID, DetectedDevice

DEFAULT_SYSFS_ROOT = Path("/sys/class/hidraw")
DEFAULT_DEV_ROOT = Path("/dev")


def _parse_uevent(text: str) -> dict[str, str]:
    fields = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if value:
            fields[key] = value
    return fields


def _parse_hid_id(hid_id: str) -> tuple[int, int] | None:
    """Parse 'HID_ID=0003:00001532:00000576' into (vendor, product)."""
    parts = hid_id.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[1], 16), int(parts[2], 16)
    except ValueError:
        return None


def detect_devices(
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
    dev_root: Path = DEFAULT_DEV_ROOT,
) -> list[DetectedDevice]:
    """Return one DetectedDevice per distinct Razer USB ID, sorted by USB ID."""
    if not sysfs_root.is_dir():
        return []

    seen: dict[str, DetectedDevice] = {}
    for node in sorted(sysfs_root.glob("hidraw*")):
        uevent = node / "device" / "uevent"
        try:
            fields = _parse_uevent(uevent.read_text())
        except (OSError, UnicodeDecodeError):
            continue

        ids = _parse_hid_id(fields.get("HID_ID", ""))
        if ids is None:
            continue
        vendor_id, product_id = ids
        if vendor_id != RAZER_VENDOR_ID:
            continue

        device = DetectedDevice(
            vendor_id=vendor_id,
            product_id=product_id,
            name=fields.get("HID_NAME", "Unknown Razer device"),
            hidraw_path=dev_root / node.name,
        )
        seen.setdefault(device.usb_id, device)

    return [seen[key] for key in sorted(seen)]
