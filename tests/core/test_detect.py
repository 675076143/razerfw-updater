from razerfw.core.detect import detect_devices


def make_node(root, node, hid_id, name):
    device_dir = root / node / "device"
    device_dir.mkdir(parents=True)
    (device_dir / "uevent").write_text(
        f"DRIVER=razerkraken\nHID_ID={hid_id}\nHID_NAME={name}\n"
    )


def test_finds_razer_device(tmp_path):
    make_node(tmp_path, "hidraw6", "0003:00001532:00000576", "Razer Inc BlackShark V3 Pro USB")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert len(found) == 1
    assert found[0].usb_id == "1532:0576"
    assert found[0].name == "Razer Inc BlackShark V3 Pro USB"
    assert found[0].hidraw_path.name == "hidraw6"


def test_ignores_non_razer_devices(tmp_path):
    make_node(tmp_path, "hidraw0", "0003:0000046D:0000C33F", "Logitech G815")
    assert detect_devices(sysfs_root=tmp_path, dev_root=tmp_path) == []


def test_deduplicates_multiple_nodes_for_one_device(tmp_path):
    make_node(tmp_path, "hidraw6", "0003:00001532:00000576", "Razer BlackShark")
    make_node(tmp_path, "hidraw7", "0003:00001532:00000576", "Razer BlackShark")
    assert len(detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)) == 1


def test_tolerates_unreadable_uevent(tmp_path):
    (tmp_path / "hidraw9").mkdir(parents=True)  # no device/uevent at all
    make_node(tmp_path, "hidraw6", "0003:00001532:00000576", "Razer BlackShark")
    assert len(detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)) == 1


def test_missing_sysfs_root_returns_empty(tmp_path):
    assert detect_devices(sysfs_root=tmp_path / "nope", dev_root=tmp_path) == []


def test_results_sorted_by_usb_id(tmp_path):
    make_node(tmp_path, "hidraw1", "0003:00001532:00000999", "Razer B")
    make_node(tmp_path, "hidraw0", "0003:00001532:00000111", "Razer A")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert [d.usb_id for d in found] == ["1532:0111", "1532:0999"]
