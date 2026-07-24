from importlib.resources import files

from razerfw.index.schema import Index, Trust


def shipped_path():
    return files("razerfw.index").joinpath("devices.yaml")


def test_shipped_index_is_valid():
    index = Index.load(shipped_path())
    assert len(index.devices) >= 1


def test_blackshark_v3_pro_present():
    index = Index.load(shipped_path())
    entry = next(d for d in index.devices if d.usb_id == "1532:0576")
    assert entry.driver == "kraken"
    assert entry.trust is Trust.UNTESTED


def test_blackshark_recognised_in_both_usb_and_wireless_modes():
    """The BlackShark V3 Pro presents 1532:0576 on its USB cable and 1532:0577
    on the wireless dongle. Both must be recognised so `check` never reports the
    headset as unknown just because it is on the dongle."""
    by_id = {d.usb_id: d for d in Index.load(shipped_path()).devices}
    assert "1532:0576" in by_id, "USB-cable PID missing"
    assert "1532:0577" in by_id, "wireless-dongle PID missing"
    assert by_id["1532:0576"].driver == by_id["1532:0577"].driver == "kraken"


def test_no_device_claims_verified_without_firmware():
    """A trust tier above untested is a claim someone flashed it successfully."""
    for device in Index.load(shipped_path()).devices:
        if device.trust is not Trust.UNTESTED:
            assert device.firmware, f"{device.usb_id} claims {device.trust} but lists no firmware"


def test_usb_ids_are_unique():
    ids = [d.usb_id for d in Index.load(shipped_path()).devices]
    assert len(ids) == len(set(ids))


def test_blackshark_entries_flash_over_the_usb_pid():
    """Both the USB (0576) and wireless (0577) entries must flash over 0576."""
    by_id = {d.usb_id: d for d in Index.load(shipped_path()).devices}
    assert by_id["1532:0576"].flash_usb_id == "1532:0576"
    assert by_id["1532:0577"].flash_usb_id == "1532:0576"


def test_blackshark_usb_entry_has_a_real_release():
    """The 0576 entry carries the reverse-engineered v1.3.3 release with a
    verified .exe checksum and at least one hashed blob (headset-slave image)."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:0576")
    assert entry.latest is not None
    assert entry.latest.url.startswith("https://")
    assert len(entry.latest.sha256) == 64
    assert entry.latest.blobs
    assert all(len(b.sha256) == 64 for b in entry.latest.blobs)
