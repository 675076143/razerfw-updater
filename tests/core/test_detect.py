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


def test_tolerates_undecodable_uevent(tmp_path):
    """A uevent with invalid UTF-8 must skip that node, not crash the whole scan."""
    good = tmp_path / "hidraw6" / "device"
    good.mkdir(parents=True)
    (good / "uevent").write_text("HID_ID=0003:00001532:00000576\nHID_NAME=Razer X\n")
    bad = tmp_path / "hidraw7" / "device"
    bad.mkdir(parents=True)
    (bad / "uevent").write_bytes(b"\xff\xfe not valid utf-8")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert len(found) == 1
    assert found[0].usb_id == "1532:0576"


def test_skips_device_with_malformed_hid_id(tmp_path):
    make_node(tmp_path, "hidraw6", "not-a-valid-hid-id", "Razer X")
    make_node(tmp_path, "hidraw7", "0003:00001532:00000576", "Razer Y")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert [d.usb_id for d in found] == ["1532:0576"]


def test_uevent_value_containing_equals_is_preserved(tmp_path):
    """MODALIAS lines contain '='/':'; splitting on the first '=' must not drop the device."""
    d = tmp_path / "hidraw6" / "device"
    d.mkdir(parents=True)
    (d / "uevent").write_text(
        "DRIVER=razerkraken\n"
        "HID_ID=0003:00001532:00000576\n"
        "MODALIAS=hid:b0003g0001v00001532p00000576\n"
        "HID_NAME=Razer X\n"
    )
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert len(found) == 1
    assert found[0].usb_id == "1532:0576"


CONTROL_DESCRIPTOR = bytes.fromhex("0600ff0902150025017508955ab101")
OTHER_DESCRIPTOR = bytes.fromhex("0600ff0902150026ff007508953fb102")


def _node(root, name, hid_id, descriptor=OTHER_DESCRIPTOR, hid_name="Razer Test"):
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "uevent").write_text(f"HID_ID={hid_id}\nHID_NAME={hid_name}\n")
    (device / "report_descriptor").write_bytes(descriptor)


def test_prefers_the_node_whose_descriptor_declares_the_control_report(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:0000009C", CONTROL_DESCRIPTOR)
    _node(root, "hidraw10", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    _node(root, "hidraw11", "0003:00001532:0000009C", OTHER_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert len(devices) == 1
    assert devices[0].hidraw_path.name == "hidraw6"


def test_falls_back_to_the_lowest_numbered_node_when_none_match(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw10", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    _node(root, "hidraw6", "0003:00001532:0000009C", OTHER_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert devices[0].hidraw_path.name == "hidraw6"


def test_tolerates_an_unreadable_report_descriptor(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    (root / "hidraw6" / "device" / "report_descriptor").unlink()
    _node(root, "hidraw8", "0003:00001532:0000009C", CONTROL_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert devices[0].hidraw_path.name == "hidraw8"
