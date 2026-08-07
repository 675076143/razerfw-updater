from razerfw.core.detect import detect_devices
from tests.fixtures.hid_descriptors import DEATHADDER_CONTROL, DEATHADDER_NOT_CONTROL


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


#: Real descriptors from a DeathAdder V2 X HyperSpeed -- see tests/fixtures.
CONTROL_DESCRIPTOR = DEATHADDER_CONTROL
OTHER_DESCRIPTOR = DEATHADDER_NOT_CONTROL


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


def test_falls_back_when_no_descriptor_is_readable_at_all(tmp_path):
    """Every descriptor missing must still yield the device, not drop it."""
    root = tmp_path / "hidraw"
    root.mkdir()
    for name in ("hidraw10", "hidraw6"):
        _node(root, name, "0003:00001532:0000009C")
        (root / name / "device" / "report_descriptor").unlink()

    devices = detect_devices(root, tmp_path / "dev")
    assert len(devices) == 1
    assert devices[0].hidraw_path.name == "hidraw6"
    assert devices[0].control_verified is False


def test_marks_a_descriptor_matched_node_as_control_verified(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:0000009C", CONTROL_DESCRIPTOR)

    assert detect_devices(root, tmp_path / "dev")[0].control_verified is True


def test_leaves_a_guessed_fallback_node_unverified(tmp_path):
    """A device whose only node declares no control report falls back unverified.

    Exercises the fallback path with a real non-control DeathAdder descriptor.
    It does *not* exercise the claim that Kraken devices always land here --
    no BlackShark report descriptor has ever been read, so none exists to test
    against; only the PID here is a BlackShark's.
    """
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:00000576", OTHER_DESCRIPTOR)

    device = detect_devices(root, tmp_path / "dev")[0]
    assert device.hidraw_path.name == "hidraw6"
    assert device.control_verified is False


def test_sorts_a_non_numeric_node_name_last(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidrawX", "0003:00001532:0000009C")
    _node(root, "hidraw6", "0003:00001532:0000009C")

    assert detect_devices(root, tmp_path / "dev")[0].hidraw_path.name == "hidraw6"


def test_tolerates_a_non_decimal_digit_in_a_node_name(tmp_path):
    """A superscript two is a digit but not a decimal: "²".isdigit() is True
    while int("²") raises, so isdigit() is the wrong test. A crash here would
    take down the whole scan from inside sorted()."""
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw²", "0003:00001532:0000009C")
    _node(root, "hidraw6", "0003:00001532:0000009C")

    assert detect_devices(root, tmp_path / "dev")[0].hidraw_path.name == "hidraw6"


def test_groups_and_picks_independently_for_two_usb_ids(tmp_path):
    """Each USB ID gets its own candidate list and its own control-node pick."""
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    _node(root, "hidraw9", "0003:00001532:0000009C", CONTROL_DESCRIPTOR)
    _node(root, "hidraw10", "0003:00001532:00000576", OTHER_DESCRIPTOR)
    _node(root, "hidraw11", "0003:00001532:00000576", OTHER_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert [(d.usb_id, d.hidraw_path.name, d.control_verified) for d in devices] == [
        ("1532:009c", "hidraw9", True),
        ("1532:0576", "hidraw10", False),
    ]


# --- Devices Linux gives no hidraw node ---
#
# The Ornata's bootloader is control-endpoint-only, so `usbhid` refuses it and
# no hidraw node ever appears. Before the sweep below, `razerfw check` reported
# a bootloader-mode keyboard as simply absent — indistinguishable from
# unplugged, at the moment that distinction matters most.


def usb_device(root, name="1-8", product="110e", interfaces=("00",), bcd="02a2"):
    device_dir = root / name
    device_dir.mkdir(parents=True, exist_ok=True)
    for key, value in (("idVendor", "1532"), ("idProduct", product),
                       ("busnum", "1"), ("devnum", "15"), ("bcdDevice", bcd)):
        (device_dir / key).write_text(value + "\n")
    for number in interfaces:
        interface_dir = root / f"{name}:1.{int(number, 16)}"
        interface_dir.mkdir(exist_ok=True)
        (interface_dir / "bInterfaceClass").write_text("03\n")
        (interface_dir / "bInterfaceNumber").write_text(number + "\n")
    return device_dir


def test_finds_a_device_that_has_no_hidraw_node(tmp_path):
    usb_root = tmp_path / "usb"
    usb_device(usb_root)
    found = detect_devices(tmp_path / "hid", tmp_path / "dev", usb_root=usb_root)
    assert [d.usb_id for d in found] == ["1532:110e"]
    assert found[0].hidraw_path is None
    assert found[0].usbfs is not None and found[0].usbfs.interface == 0


def test_a_usbfs_device_is_never_reported_verified_from_detection(tmp_path):
    """Checking it means fetching the report descriptor over EP0, which is
    device I/O and has no business running inside `check`.
    `access.verify_control_interface` does it where a caller is about to use
    the device anyway."""
    usb_root = tmp_path / "usb"
    usb_device(usb_root)
    found = detect_devices(tmp_path / "hid", tmp_path / "dev", usb_root=usb_root)
    assert found[0].control_verified is False


def test_it_does_not_guess_between_several_hid_interfaces(tmp_path):
    """One interface is not a choice; several would be. The lexicographic
    hidraw pick that chose hidraw10 on the five-interface mouse is exactly the
    bug this refuses to repeat — so it records none and forces an explicit
    verification."""
    usb_root = tmp_path / "usb"
    usb_device(usb_root, interfaces=("00", "01", "02"))
    found = detect_devices(tmp_path / "hid", tmp_path / "dev", usb_root=usb_root)
    assert found[0].usbfs is None
    assert found[0].reachable is False


def test_hidraw_wins_when_a_device_has_both(tmp_path):
    """A bound driver means a better transport and a real descriptor to check.
    Reporting the same device twice would also break every `usb_id` lookup."""
    hid_root, usb_root = tmp_path / "hid", tmp_path / "usb"
    make_node(hid_root, "hidraw6", "0003:00001532:000002a2", "Razer Ornata V3 X")
    usb_device(usb_root, product="02a2")
    found = detect_devices(hid_root, tmp_path / "dev", usb_root=usb_root)
    assert [d.usb_id for d in found] == ["1532:02a2"]
    assert found[0].hidraw_path is not None and found[0].usbfs is None


def test_both_kinds_are_returned_together_sorted(tmp_path):
    hid_root, usb_root = tmp_path / "hid", tmp_path / "usb"
    make_node(hid_root, "hidraw6", "0003:00001532:000002a2", "Razer Ornata V3 X")
    usb_device(usb_root, product="110e")
    found = detect_devices(hid_root, tmp_path / "dev", usb_root=usb_root)
    assert [d.usb_id for d in found] == ["1532:02a2", "1532:110e"]
