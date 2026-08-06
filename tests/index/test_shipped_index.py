from importlib.resources import files

from razerfw.index.schema import BlobSource, Index, Trust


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


def test_deathadder_v2_x_hyperspeed_is_indexed():
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:009c")
    assert entry.driver == "standard"
    assert entry.transaction_id == 0x1F
    assert entry.trust is Trust.UNTESTED
    assert entry.bootloader_usb_id is None


def test_blackshark_usb_release_has_all_three_resource_images():
    """The 0576 v1.3.3 release must index all three flashed images -- dongle,
    headset-master, headset-slave -- ALL resource-generated (the shipped FW/*.bin
    are stale leftovers; see docs/re/blackshark-v3-updater.md). No SFX blob."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:0576")
    blobs = {b.role: b for b in entry.latest.blobs}
    assert set(blobs) == {"headset_slave", "dongle", "headset_master"}
    for role in ("headset_slave", "dongle", "headset_master"):
        blob = blobs[role]
        assert blob.source is BlobSource.RESOURCE, f"{role} must be resource-sourced"
        assert blob.path is None, f"{role} must not carry an SFX path"
        assert blob.size_key and blob.sector_key, f"{role} missing resource keys"
        assert len(blob.sha256) == 64 and blob.sha256 == blob.sha256.lower()
    assert blobs["headset_slave"].sha256 == "93760262c0f9703dd89e5b72d744213c63900f191c983da6407eb87ecedc29f0"
