"""Read a device's firmware version from OpenRazer's kernel sysfs node.

The OpenRazer kernel drivers (razerkraken and siblings) expose a read-only
`firmware_version` attribute on the HID device, next to the hidraw node. It is
the only place a device's firmware is exposed when the OpenRazer *daemon* does
not register the device over D-Bus — the kernel driver reads it regardless.

This is OpenRazer's internal sysfs interface, not a stable API, so this source
is deliberately best-effort: any failure (node absent, unreadable, contents we
can't parse) returns ``None`` so the caller falls through to the next source.

The node is `0440 root:openrazer` — readable with `openrazer` group membership.
The value carries a leading ``v``, but the number format is **driver-dependent**:
``razerkraken_driver.c`` uses ``"v%x.%x"`` while ``razermouse_driver.c`` uses
``"v%d.%d"``. See ``openrazer.version`` for why parsing decimal is correct for
both; under the kraken's hex path a component >= 0x0A prints as a hex letter and
will not parse (see docs/known-issues).
"""

from __future__ import annotations

from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.openrazer.version import parse_openrazer_version

DEFAULT_SYSFS_ROOT = Path("/sys/class/hidraw")


def firmware_from_sysfs(
    device: DetectedDevice,
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
) -> Version | None:
    """Return the firmware version OpenRazer's kernel driver read, or None.

    None means "this source can't help" (OpenRazer absent, no hidraw node,
    node unreadable, or contents unparseable) — never an error to propagate.
    """
    if device.hidraw_path is None:
        # No hidraw node at all -- Linux `usbhid` never bound the device, so it
        # is reachable only over its raw control endpoint (see
        # `_detect_endpointless` in core/detect.py). There is no sysfs path to
        # even attempt; this source simply has nothing.
        return None
    node = sysfs_root / device.hidraw_path.name / "device" / "firmware_version"
    try:
        raw = node.read_text().strip()
    except (OSError, UnicodeDecodeError):
        # OSError: node absent or root-gated. UnicodeDecodeError: a malformed node
        # must not crash the whole check — this source just passes. (Same defensive
        # posture as core.detect for the same class of sysfs input.)
        return None
    return parse_openrazer_version(raw)


def battery_from_sysfs(
    device: DetectedDevice,
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
) -> int | None:
    """Return the battery charge as a percentage 0–100, or None if unavailable.

    OpenRazer's `charge_level` is a 0–255 raw value; the daemon's own client
    scales it as round(raw / 255 * 100). Best-effort: any failure returns None,
    including a device with no hidraw node at all (see firmware_from_sysfs).
    """
    if device.hidraw_path is None:
        return None
    node = sysfs_root / device.hidraw_path.name / "device" / "charge_level"
    try:
        raw = node.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    if not 0 <= value <= 255:
        return None
    return round(value / 255 * 100)
