import pytest


@pytest.fixture(autouse=True)
def _never_touch_the_real_lock(tmp_path, monkeypatch):
    """Redirect the machine-wide flock into the test's own directory.

    Belt and braces: most tests inject a lock explicitly, but anything reaching
    the default must not touch `/run/lock/razerfw.lock`. Unprivileged that fails
    loudly; **as root, in CI, it would quietly succeed** and let the whole suite
    contend on one real machine-wide lock. This makes the failure mode
    impossible rather than merely unlikely.
    """
    from razerfw.core import lock

    monkeypatch.setattr(lock, "DEFAULT_LOCK", tmp_path / "razerfw-default.lock")
