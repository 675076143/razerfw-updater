import subprocess

import pytest

from razerfw.openrazer.daemon import DaemonError, daemon_status, start_daemon, stop_daemon


def recorder(status_output="active", fail_on=None):
    """Fake runner. Real argv is ['systemctl', '--user', <verb>, 'openrazer-daemon']."""
    calls = []

    def run(args):
        calls.append(args)
        verb = args[2]  # after 'systemctl', '--user'
        if fail_on and verb == fail_on:
            raise subprocess.CalledProcessError(1, "systemctl")
        if verb == "is-active":
            return status_output
        return ""

    run.calls = calls
    return run


def test_status_returns_daemon_state():
    run = recorder(status_output="inactive")
    assert daemon_status(run=run) == "inactive"


def test_stop_calls_systemctl_stop():
    run = recorder()
    stop_daemon(run=run)
    assert "stop" in run.calls[0] and "openrazer-daemon" in run.calls[0]


def test_start_calls_systemctl_start():
    run = recorder()
    start_daemon(run=run)
    assert any("start" in c for c in run.calls)


def test_stop_failure_raises_daemon_error():
    run = recorder(fail_on="stop")
    with pytest.raises(DaemonError):
        stop_daemon(run=run)


def test_status_failure_returns_unknown():
    def run(args):
        raise FileNotFoundError("systemctl")
    assert daemon_status(run=run) == "unknown"
