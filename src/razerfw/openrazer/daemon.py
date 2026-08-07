"""Manage the OpenRazer daemon lifecycle for flashing.

A daemon polling the device mid-flash can corrupt the write, so the write path
stops it, flashes with exclusive access, and restarts it. Stopping the daemon
affects lighting/DPI, not the USB-Audio path, so audio is unaffected.

The safety property is "no openrazer-daemon *process* is running", not
"systemctl exited 0" — the daemon may have been started outside systemd (on
the maintainer's machine, `sg input -c openrazer-daemon` is the documented
workaround for the input-group crash), or not be running at all. So the
process table is the judge: `stop_daemon` is a no-op success when nothing is
running, and a hard failure when a process survives systemctl's best effort.

The write path runs under sudo, where plain `systemctl --user` talks to
*root's* user manager — not where the daemon lives. Commands are scoped to
the invoking user via `--machine=<SUDO_USER>@.host` when running as root.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable

#: A runner takes an argv and returns its stdout, or raises on failure.
Runner = Callable[[list[str]], str]

_UNIT = "openrazer-daemon"


class DaemonError(Exception):
    """Raised when a daemon lifecycle operation fails."""


def _default_run(args: list[str]) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=10
    ).stdout


def _user_systemctl(
    tail: list[str], euid: int | None, environ: dict[str, str] | None
) -> list[str]:
    euid = os.geteuid() if euid is None else euid
    environ = dict(os.environ) if environ is None else environ
    cmd = ["systemctl", "--user"]
    sudo_user = environ.get("SUDO_USER")
    if euid == 0 and sudo_user:
        cmd.append(f"--machine={sudo_user}@.host")
    return cmd + tail


def daemon_processes(run: Runner = _default_run) -> list[int] | None:
    """PIDs of running openrazer-daemon processes, however they were started.

    Returns [] when none are running, and None when it cannot tell (pgrep
    unavailable) — callers must treat None as "unknown", not as "none".
    """
    try:
        out = run(["pgrep", "-f", _UNIT])
    except subprocess.CalledProcessError:
        return []  # pgrep exits 1 when nothing matches
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return None
    return [int(tok) for tok in out.split() if tok.isdigit()]


def daemon_status(
    run: Runner = _default_run,
    euid: int | None = None,
    environ: dict[str, str] | None = None,
) -> str:
    """Return 'active', 'inactive', or 'unknown' (systemctl absent/errored)."""
    try:
        out = run(_user_systemctl(["is-active", _UNIT], euid, environ))
        return out.strip() or "unknown"
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return "unknown"


def stop_daemon(
    run: Runner = _default_run,
    euid: int | None = None,
    environ: dict[str, str] | None = None,
) -> bool:
    """Stop the daemon if it is running.

    Returns True if a stop was performed (the caller owes a restart), False
    if there was nothing to stop (the caller must NOT restart — leave the
    system as it was found). Raises DaemonError only when a daemon process
    is still alive after the attempt: that process would poll mid-operation,
    which is the exact hazard this exists to remove.
    """
    before = daemon_processes(run)
    if before == []:
        return False

    try:
        run(_user_systemctl(["stop", _UNIT], euid, environ))
        systemctl_error: Exception | None = None
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        # Not conclusive by itself: the unit may simply not exist. The
        # process re-check below is the judge.
        systemctl_error = exc

    after = daemon_processes(run)
    if after:
        pids = ", ".join(str(p) for p in after)
        raise DaemonError(
            f"openrazer-daemon is still running (pid {pids}) and systemctl "
            "could not stop it — it was likely started outside systemd "
            "(e.g. `sg input -c openrazer-daemon`). Stop it manually "
            "(`pkill -ef openrazer-daemon`) and re-run."
        )
    if after is None and systemctl_error is not None:
        # No process check available and systemctl failed: cannot establish
        # the safety property, so fail closed (the pre-fix behaviour).
        raise DaemonError(f"failed to stop {_UNIT}: {systemctl_error}") from systemctl_error
    return True


def start_daemon(
    run: Runner = _default_run,
    euid: int | None = None,
    environ: dict[str, str] | None = None,
) -> None:
    """Start the daemon, raising DaemonError on failure.

    Callers restarting in a `finally` must catch DaemonError and report it
    rather than let it propagate: a restart failure after a successful flash
    must never make the flash look failed.
    """
    try:
        run(_user_systemctl(["start", _UNIT], euid, environ))
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        raise DaemonError(f"failed to start {_UNIT}: {exc}") from exc
