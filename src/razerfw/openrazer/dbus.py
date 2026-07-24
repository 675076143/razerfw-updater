"""Read firmware over OpenRazer's D-Bus API by shelling out to busctl.

Avoids a Python D-Bus binding: `busctl --json=short` returns structured JSON we
parse with the stdlib. OpenRazer registers `org.razer` on the session bus, with
`getDevices` (razer.devices) returning serials at /org/razer and `getFirmware`
(razer.device.misc) at /org/razer/device/<serial>.

Best-effort, like the sysfs source: any failure returns None so the caller falls
through. Because OpenRazer exposes no VID/PID over D-Bus, and getFirmware merely
re-reads the same root-gated firmware_version node the daemon can see, we only
trust the D-Bus firmware when exactly one device is registered. With several we
return None and let the (per-node-precise) sysfs source handle it.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.openrazer.version import parse_openrazer_version

#: A runner takes a busctl argv and returns its stdout, or raises on any failure.
Runner = Callable[[list[str]], str]

_BUS = "org.razer"
_ROOT_PATH = "/org/razer"
_DEVICES_IFACE = "razer.devices"
_MISC_IFACE = "razer.device.misc"
_BUSCTL = ["busctl", "--user", "--json=short", "call"]


def _default_run(args: list[str]) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=5
    ).stdout


def _call(run: Runner, path: str, iface: str, method: str) -> object:
    """Run one busctl call and return the decoded single return value."""
    stdout = run(_BUSCTL + [_BUS, path, iface, method])
    payload = json.loads(stdout)
    return payload["data"][0]


def firmware_from_dbus(device: DetectedDevice, run: Runner = _default_run) -> Version | None:
    """Return the firmware version via OpenRazer D-Bus, or None if unavailable."""
    try:
        serials = _call(run, _ROOT_PATH, _DEVICES_IFACE, "getDevices")
        if not isinstance(serials, list) or len(serials) != 1:
            return None
        serial = serials[0]
        firmware = _call(run, f"{_ROOT_PATH}/device/{serial}", _MISC_IFACE, "getFirmware")
    except (
        subprocess.SubprocessError,
        FileNotFoundError,
        OSError,
        json.JSONDecodeError,
        KeyError,
        IndexError,
        TypeError,
    ):
        return None
    if not isinstance(firmware, str):
        return None
    return parse_openrazer_version(firmware)
