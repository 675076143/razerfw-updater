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


@pytest.fixture(autouse=True)
def _never_scan_the_real_usb_bus(tmp_path, monkeypatch):
    """Keep `detect_devices` off `/sys/bus/usb/devices` unless a test says so.

    Detection grew a second sweep for devices with no hidraw node, and a test
    handing it a fake `sysfs_root` would otherwise still see whatever is
    genuinely plugged in — passing or failing on the contents of somebody's
    desk. Tests that mean to exercise the sweep pass `usb_root` themselves.
    """
    from razerfw.transport import usbfs

    monkeypatch.setattr(usbfs, "_SYSFS_USB", tmp_path / "no-usb-bus")
