"""Choose one device from whatever detection found.

One rule for every device-touching command (`extract`, `update`, `recover`,
`roundtrip`), so the wording and the semantics cannot drift between them:

- no devices: error;
- one device, no selector: that device;
- two or more devices, no selector: error -- **always**, even when only one
  of them is eligible for the command (the maintainer chose explicitness
  over convenience for commands that can write to hardware, 2026-08-08);
- a selector must match exactly one device.

A selector is compared against three spellings of a device: its USB id
(`1532:02a2`), its hidraw node (`/dev/hidraw9`), and its usbfs node
(`/dev/bus/usb/001/013`). The last one is not a nicety: a bootloader-mode
device has no hidraw node, and the Ornata and DeathAdder receiver share
bootloader PID `1532:110e`, so the usbfs node path is the only spelling that
can distinguish two stranded devices.

Selection is pure filtering. It never decides whether the chosen device is
*appropriate* for the command -- `recover`'s bootloader-mode check and
`roundtrip`'s expendable allowlist stay with those commands, as their own
explicit refusals. No device I/O happens here.

Spec: docs/superpowers/specs/2026-08-08-device-selection-design.md.
"""

from __future__ import annotations

from razerfw.core.device import DetectedDevice

#: What the CLI help and error messages call the accepted selector forms.
SELECTOR_FORMS = "a USB id (1532:02a2), /dev/hidrawN, or /dev/bus/usb/BBB/DDD"


class SelectionError(Exception):
    """The selector matched nothing, matched several devices, or was required
    and absent. Nothing has been opened or written."""


def _node_of(device: DetectedDevice) -> str:
    """The device's path spelling for listings: hidraw node, usbfs node, or
    `unreachable`. `getattr` because `DetectedDevice.usbfs` is deliberately
    typed `object` to keep `core/device.py` free of transport imports."""
    if device.hidraw_path is not None:
        return str(device.hidraw_path)
    node = getattr(device.usbfs, "node", None)
    return str(node) if node is not None else "unreachable"


def _matches(device: DetectedDevice, selector: str) -> bool:
    """USB ids compare case-insensitively (they always render lowercase);
    node paths compare exactly."""
    if selector.lower() == device.usb_id:
        return True
    if device.hidraw_path is not None and selector == str(device.hidraw_path):
        return True
    node = getattr(device.usbfs, "node", None)
    return node is not None and selector == str(node)


def _listing(devices: list[DetectedDevice]) -> str:
    return "\n".join(f"  {d.usb_id}  {_node_of(d)}  {d.name}" for d in devices)


def select_device(
    devices: list[DetectedDevice], selector: str | None
) -> DetectedDevice:
    """Return the one device `selector` names, or the only device present.

    Raises `SelectionError` in every other case; its message is the exact
    user-facing text, composed here so every command speaks with one voice.
    """
    if not devices:
        raise SelectionError("no Razer devices found")

    if selector is None:
        if len(devices) == 1:
            return devices[0]
        raise SelectionError(
            f"multiple devices present; pass {SELECTOR_FORMS}:\n"
            + _listing(devices)
        )

    matches = [d for d in devices if _matches(d, selector)]
    if not matches:
        raise SelectionError(
            f"no connected device matches {selector!r}; connected:\n"
            + _listing(devices)
        )
    if len(matches) > 1:
        raise SelectionError(
            f"{selector!r} matches {len(matches)} devices; use the device "
            "path, which is unique:\n" + _listing(matches)
        )
    return matches[0]
