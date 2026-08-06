"""Find Razer devices by scanning sysfs for hidraw nodes.

Deliberately does not use OpenRazer's sysfs attributes: they are 0440
root:openrazer and unreadable by a normal user. See CLAUDE.md.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from razerfw.core.device import RAZER_VENDOR_ID, DetectedDevice
from razerfw.transport.report_descriptor import declares_standard_control_report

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


def _node_number(node: Path) -> tuple[int, str]:
    """Sort key: hidraw9 before hidraw10, which plain string sorting reverses.

    Names without a decimal suffix sort last. `isdecimal` rather than `isdigit`
    because superscripts satisfy `isdigit` but raise in `int()`, and raising
    inside a sort key would take down the whole scan.
    """
    suffix = node.name.removeprefix("hidraw")
    return (int(suffix), node.name) if suffix.isdecimal() else (1 << 31, node.name)


def _pick_control_node(
    candidates: list[tuple[Path, DetectedDevice]],
) -> DetectedDevice:
    """Choose the interface to talk to, preferring a verified control channel.

    A device can expose several hidraw nodes and only one accepts the 90-byte
    control report. A node whose own report descriptor declares that report is
    returned with `control_verified=True`.

    Otherwise fall back to the lowest-numbered node, returned with
    `control_verified=False`. **That fallback node is a guess**: nothing has
    confirmed it accepts the control report. It exists so `check` can still
    report a device it cannot read -- as unreadable, rather than silently
    absent, which is indistinguishable from unplugged. No write path may treat
    an unverified node as a control interface.

    The fallback is a permanent path, not an edge case: Kraken-family devices
    (the BlackShark) speak a 37-byte output report and are expected to declare
    no 90-byte vendor Feature item, so they should never match and should always
    arrive here. `control_verified is False` on a BlackShark is expected, not a
    regression.

    That last claim is *reasoned from the protocol, not observed* -- no
    BlackShark report descriptor has been read. If one does declare a qualifying
    Feature item, this returns `control_verified=True` for an interface that
    cannot answer a firmware query, which is the inverse of what the flag
    promises. Check it before any write path relies on the flag.
    """
    for node, device in candidates:
        try:
            descriptor = (node / "device" / "report_descriptor").read_bytes()
        except OSError:
            continue
        if declares_standard_control_report(descriptor):
            return replace(device, control_verified=True)
    return candidates[0][1]


def detect_devices(
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
    dev_root: Path = DEFAULT_DEV_ROOT,
) -> list[DetectedDevice]:
    """Return one DetectedDevice per distinct Razer USB ID, sorted by USB ID.

    Each device's `hidraw_path` is the interface chosen by `_pick_control_node`,
    which may be an unverified fallback -- check `control_verified` before
    relying on it as a control channel.
    """
    if not sysfs_root.is_dir():
        return []

    candidates: dict[str, list[tuple[Path, DetectedDevice]]] = {}
    for node in sorted(sysfs_root.glob("hidraw*"), key=_node_number):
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
        candidates.setdefault(device.usb_id, []).append((node, device))

    return [_pick_control_node(candidates[key]) for key in sorted(candidates)]
