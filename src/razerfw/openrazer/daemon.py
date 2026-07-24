"""Manage the OpenRazer daemon lifecycle for flashing.

A daemon polling the device mid-flash can corrupt the write, so phase-3 `update`
stops it, flashes with exclusive access, and restarts it. This module builds that
control through an injectable runner (the user unit `openrazer-daemon`). Stopping
the daemon affects lighting/DPI, not the USB-Audio path, so audio is unaffected.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

#: A runner takes a systemctl argv and returns its stdout, or raises on failure.
Runner = Callable[[list[str]], str]

_UNIT = "openrazer-daemon"


class DaemonError(Exception):
    """Raised when a daemon lifecycle operation fails."""


def _default_run(args: list[str]) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=10
    ).stdout


def daemon_status(run: Runner = _default_run) -> str:
    """Return 'active', 'inactive', or 'unknown' (systemctl absent/errored)."""
    try:
        return run(["systemctl", "--user", "is-active", _UNIT]).strip() or "unknown"
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return "unknown"


def stop_daemon(run: Runner = _default_run) -> None:
    """Stop the daemon, raising DaemonError on failure."""
    try:
        run(["systemctl", "--user", "stop", _UNIT])
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        raise DaemonError(f"failed to stop {_UNIT}: {exc}") from exc


def start_daemon(run: Runner = _default_run) -> None:
    """Start the daemon, raising DaemonError on failure."""
    try:
        run(["systemctl", "--user", "start", _UNIT])
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        raise DaemonError(f"failed to start {_UNIT}: {exc}") from exc
