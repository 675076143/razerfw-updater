import pytest

from razerfw.core.lock import LockHeld, process_lock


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
