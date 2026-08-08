from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.openrazer.sysfs import battery_from_sysfs, firmware_from_sysfs


def device(node="hidraw6"):
    return DetectedDevice(
        vendor_id=0x1532, product_id=0x0577, name="BlackShark", hidraw_path=Path(f"/dev/{node}")
    )


def write_fw(root, node, contents):
    d = root / node / "device"
    d.mkdir(parents=True)
    (d / "firmware_version").write_text(contents)


def test_reads_firmware_and_strips_v_prefix(tmp_path):
    write_fw(tmp_path, "hidraw6", "v1.10\n")
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) == Version.parse("1.10")


def test_reads_firmware_without_v_prefix(tmp_path):
    write_fw(tmp_path, "hidraw6", "2.05\n")
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) == Version.parse("2.05")


def test_locates_node_by_the_devices_hidraw_name(tmp_path):
    write_fw(tmp_path, "hidraw3", "v1.0\n")
    # a device on hidraw3 finds hidraw3's node, not some other
    assert firmware_from_sysfs(device("hidraw3"), sysfs_root=tmp_path) == Version.parse("1.0")


def test_missing_node_returns_none(tmp_path):
    # OpenRazer not present / no firmware_version attribute -> pass, let the next source try
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) is None


def test_unreadable_node_returns_none(tmp_path):
    # e.g. the 0440 root-only node when not in the openrazer group: a read raises
    # OSError, which must become None (source passes), never propagate.
    node_dir = tmp_path / "hidraw6" / "device"
    node_dir.mkdir(parents=True)
    (node_dir / "firmware_version").mkdir()  # a directory where the file should be -> read fails
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) is None


def test_unparseable_contents_returns_none(tmp_path):
    write_fw(tmp_path, "hidraw6", "not-a-version\n")
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) is None


def test_empty_contents_returns_none(tmp_path):
    write_fw(tmp_path, "hidraw6", "\n")
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) is None


def test_no_hidraw_node_returns_none_not_crash(tmp_path):
    """A device with no hidraw node at all (e.g. exposed only over its control
    endpoint -- the real BlackShark 1532:0577 on this machine) must pass, not
    crash trying to read .name off a None hidraw_path."""
    no_hidraw = DetectedDevice(
        vendor_id=0x1532, product_id=0x0577, name="BlackShark", hidraw_path=None
    )
    assert firmware_from_sysfs(no_hidraw, sysfs_root=tmp_path) is None


def test_undecodable_contents_returns_none_not_crash(tmp_path):
    """A node with invalid UTF-8 must pass (return None), not raise a
    UnicodeDecodeError that escapes run_check's caught set and crashes the whole
    check for every device."""
    node_dir = tmp_path / "hidraw6" / "device"
    node_dir.mkdir(parents=True)
    (node_dir / "firmware_version").write_bytes(b"\xff\xfe not utf-8")
    assert firmware_from_sysfs(device(), sysfs_root=tmp_path) is None


def _make_node(tmp_path, hidraw, attr, value):
    d = tmp_path / hidraw / "device"
    d.mkdir(parents=True, exist_ok=True)
    (d / attr).write_text(value)


def _device(tmp_path, hidraw="hidraw6"):
    from razerfw.core.device import DetectedDevice
    from pathlib import Path
    return DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev") / hidraw)


def test_battery_scales_255_to_100(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "255\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) == 100


def test_battery_scales_half(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "128\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) == 50


def test_battery_missing_node_returns_none(tmp_path):
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) is None


def test_battery_non_numeric_returns_none(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "n/a\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) is None


def test_battery_out_of_range_returns_none(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "999\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) is None


def test_battery_no_hidraw_node_returns_none_not_crash(tmp_path):
    no_hidraw = DetectedDevice(0x1532, 0x0577, "BlackShark", hidraw_path=None)
    assert battery_from_sysfs(no_hidraw, sysfs_root=tmp_path) is None
