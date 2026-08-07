"""The advisory lock that keeps two razerfw processes off one device.

The interesting property is not that a lock works -- it is *which* lock, and
that it fails closed. Both were wrong before phase 3b stage 3.
"""

import pytest

from razerfw.core import lock as lock_module
from razerfw.core.lock import DEFAULT_LOCK, LockError, LockHeld, process_lock


def test_lock_acquires_and_releases(tmp_path):
    lockfile = tmp_path / "razerfw.lock"
    with process_lock(lockfile):
        assert lockfile.exists()
    # released; a second acquisition succeeds
    with process_lock(lockfile):
        pass


def test_second_lock_while_held_raises(tmp_path):
    lockfile = tmp_path / "razerfw.lock"
    with process_lock(lockfile):
        with pytest.raises(LockHeld):
            with process_lock(lockfile):
                pass


def test_the_default_lock_is_machine_wide_not_per_user():
    """It guards a USB device, which the whole machine shares.

    This used to live under `~/.local/state`, which quietly failed to exclude
    the two processes most likely to collide on this hardware: the keyboard's
    hidraw node is root-only, so a flash runs under `sudo` while a `check` or a
    dry run runs as the user -- two `Path.home()`s, two lockfiles, no exclusion.
    """
    assert str(DEFAULT_LOCK) == "/run/lock/razerfw.lock"
    assert "home" not in str(DEFAULT_LOCK)


def test_the_default_path_is_read_at_call_time(tmp_path, monkeypatch):
    """So the suite can redirect it. Baked into the signature it would be
    unpatchable, and every test would contend on the real machine-wide lock --
    silently, if CI runs as root."""
    monkeypatch.setattr(lock_module, "DEFAULT_LOCK", tmp_path / "redirected.lock")
    with process_lock():
        pass
    assert (tmp_path / "redirected.lock").exists()


def test_the_lockfile_is_created_writable_by_everyone(tmp_path):
    """Whoever gets there first must not lock the other out. Root creating it
    with a default umask would leave 0644 and make every later unprivileged run
    fail to take a lock it should be sharing."""
    lockfile = tmp_path / "razerfw.lock"
    with process_lock(lockfile):
        pass
    assert lockfile.stat().st_mode & 0o777 == 0o666


def test_an_unopenable_lock_path_fails_closed(tmp_path):
    """Not being able to take the lock is a refusal, never a shrug. Carrying on
    unlocked would make the lock decorative at exactly the moment it matters."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    with pytest.raises(LockError, match="will not talk to a device"):
        with process_lock(blocker / "sub" / "razerfw.lock"):
            pass


def test_contention_is_a_kind_of_lock_error(tmp_path):
    """So a caller that only wants "we could not lock" can catch one type."""
    assert issubclass(LockHeld, LockError)
