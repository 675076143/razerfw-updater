import subprocess

import pytest

from razerfw.openrazer.daemon import (
    DaemonError,
    daemon_processes,
    daemon_status,
    start_daemon,
    stop_daemon,
)


def fake_runner(pids=(), pids_after_stop=(), fail_stop=False, fail_start=False,
                pgrep_missing=False, status_output="active"):
    """Fake runner speaking both pgrep and systemctl.

    `pids` is what pgrep reports before a systemctl stop is attempted,
    `pids_after_stop` what it reports afterwards.
    """
    calls = []
    state = {"stopped": False}

    def run(args):
        calls.append(args)
        if args[0] == "pgrep":
            if pgrep_missing:
                raise FileNotFoundError("pgrep")
            current = pids_after_stop if state["stopped"] else pids
            if not current:
                raise subprocess.CalledProcessError(1, "pgrep")
            return "\n".join(str(p) for p in current) + "\n"
        verb = next(a for a in args[1:] if not a.startswith("--"))
        if verb == "stop":
            state["stopped"] = True
            if fail_stop:
                raise subprocess.CalledProcessError(1, "systemctl")
            return ""
        if verb == "start":
            if fail_start:
                raise subprocess.CalledProcessError(1, "systemctl")
            return ""
        if verb == "is-active":
            return status_output
        return ""

    run.calls = calls
    return run


def systemctl_calls(run):
    return [c for c in run.calls if c[0] == "systemctl"]


# --- daemon_processes ---------------------------------------------------

def test_processes_parses_pgrep_output():
    run = fake_runner(pids=(1234, 5678))
    assert daemon_processes(run=run) == [1234, 5678]


def test_processes_empty_when_pgrep_finds_nothing():
    run = fake_runner(pids=())
    assert daemon_processes(run=run) == []


def test_processes_unknown_when_pgrep_missing():
    run = fake_runner(pgrep_missing=True)
    assert daemon_processes(run=run) is None


# --- stop_daemon --------------------------------------------------------

def test_stop_is_a_noop_when_no_daemon_is_running():
    """The daemon not running is success, not an error — and nothing to restart."""
    run = fake_runner(pids=())
    assert stop_daemon(run=run, euid=1000, environ={}) is False
    assert systemctl_calls(run) == []


def test_stop_stops_a_running_daemon_and_reports_it():
    run = fake_runner(pids=(1234,), pids_after_stop=())
    assert stop_daemon(run=run, euid=1000, environ={}) is True
    (call,) = systemctl_calls(run)
    assert call == ["systemctl", "--user", "stop", "openrazer-daemon"]


def test_stop_under_sudo_targets_the_invoking_users_manager():
    """Plain `systemctl --user` as root talks to root's manager, where the
    daemon does not live. It must be scoped to SUDO_USER."""
    run = fake_runner(pids=(1234,), pids_after_stop=())
    stop_daemon(run=run, euid=0, environ={"SUDO_USER": "buga"})
    (call,) = systemctl_calls(run)
    assert "--machine=buga@.host" in call


def test_stop_raises_when_a_process_survives_systemctl():
    """A daemon started outside systemd (e.g. `sg input -c openrazer-daemon`)
    is invisible to systemctl. Leaving it polling is the hazard, so this must
    block with instructions, not proceed."""
    run = fake_runner(pids=(1234,), pids_after_stop=(1234,))
    with pytest.raises(DaemonError, match="1234"):
        stop_daemon(run=run, euid=1000, environ={})
    with pytest.raises(DaemonError, match="pkill"):
        stop_daemon(run=run, euid=1000, environ={})


def test_stop_tolerates_systemctl_failure_if_the_process_is_gone():
    """systemctl erroring (unit not loaded, no manager) does not matter if no
    daemon process is left — the safety property is about processes."""
    run = fake_runner(pids=(1234,), pids_after_stop=(), fail_stop=True)
    assert stop_daemon(run=run, euid=1000, environ={}) is True


def test_stop_without_pgrep_falls_back_to_systemctl_semantics():
    """No pgrep means the process check is unavailable; behave like the old
    code: stop via systemctl, raise if that fails."""
    ok = fake_runner(pgrep_missing=True)
    assert stop_daemon(run=ok, euid=1000, environ={}) is True
    bad = fake_runner(pgrep_missing=True, fail_stop=True)
    with pytest.raises(DaemonError):
        stop_daemon(run=bad, euid=1000, environ={})


# --- start_daemon -------------------------------------------------------

def test_start_calls_systemctl_start():
    run = fake_runner()
    start_daemon(run=run, euid=1000, environ={})
    (call,) = systemctl_calls(run)
    assert call == ["systemctl", "--user", "start", "openrazer-daemon"]


def test_start_under_sudo_targets_the_invoking_users_manager():
    run = fake_runner()
    start_daemon(run=run, euid=0, environ={"SUDO_USER": "buga"})
    (call,) = systemctl_calls(run)
    assert "--machine=buga@.host" in call


def test_start_failure_raises_daemon_error():
    run = fake_runner(fail_start=True)
    with pytest.raises(DaemonError):
        start_daemon(run=run, euid=1000, environ={})


# --- daemon_status ------------------------------------------------------

def test_status_returns_daemon_state():
    run = fake_runner(status_output="inactive")
    assert daemon_status(run=run, euid=1000, environ={}) == "inactive"


def test_status_failure_returns_unknown():
    def run(args):
        raise FileNotFoundError("systemctl")
    assert daemon_status(run=run, euid=1000, environ={}) == "unknown"
