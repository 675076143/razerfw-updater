from importlib.resources import files

from razerfw.core.version import Version
from razerfw.index.schema import BlobEncoding, BlobSource, BlobTransport, Index, Trust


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
    """1532:0576 is the headset on its USB cable; 1532:0577 is the wireless
    dongle, a separate device. Both must be recognised so `check` never reports
    either as unknown."""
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


def test_blackshark_entries_each_flash_over_their_own_pid():
    """Each BlackShark PID is flashed over itself, because they are two devices.

    This previously asserted that 0577 flashes over 0576, on the belief that
    0577 was the same headset seen through the dongle. The static RE
    (docs/re/airoha-flash-protocol.md) and Razer's own procedure both refute
    that: the dongle is a separate device with its own image, plugged into the
    PC on its own and flashed FIRST, and only then is the headset connected by
    cable. Redirecting 0577 at 0576 pointed the dongle's flash at the headset."""
    by_id = {d.usb_id: d for d in Index.load(shipped_path()).devices}
    assert by_id["1532:0576"].flash_usb_id == "1532:0576"
    assert by_id["1532:0577"].flash_usb_id == "1532:0577"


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


def test_deathadder_release_indexes_all_three_updater_images():
    """The 009C entry carries the v1.02.00 release with all three images the
    vendor updater flashes: the receiver over USB HID, and the mouse's Nordic
    init packet + application image over BLE. The two mouse blobs are indexed
    because they ship in the same .exe -- razerfw has no BLE path to write them.
    See docs/re/deathadder-v2-x-updater.md."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:009c")
    release = entry.latest
    assert release is not None
    assert release.version == Version.parse("1.02.00")
    assert release.url.endswith("_FirmwareUpdater_v1.02.00_r2.exe")
    assert release.url.startswith("https://")
    assert len(release.sha256) == 64

    blobs = {b.role: b for b in release.blobs}
    assert set(blobs) == {"receiver", "mouse_init", "mouse_app"}
    for blob in blobs.values():
        assert blob.source is BlobSource.RESOURCE, f"{blob.role} must be resource-sourced"
        assert blob.path is None, f"{blob.role} must not carry an SFX path"
        assert len(blob.sha256) == 64 and blob.sha256 == blob.sha256.lower()

    # The receiver is 2,958 Intel-HEX text lines; the mouse images are stored
    # verbatim. Same source (a .NET .resources file), different layouts.
    assert blobs["receiver"].encoding is BlobEncoding.INTEL_HEX_LINES
    assert blobs["receiver"].line_key == "DockFWLine"
    assert blobs["receiver"].count_key == "DockFWLineNum"
    assert blobs["mouse_init"].encoding is BlobEncoding.RAW
    assert blobs["mouse_init"].key == "InitPKTData"
    assert blobs["mouse_app"].encoding is BlobEncoding.RAW
    assert blobs["mouse_app"].key == "FWPKTData"


def test_deathadder_mouse_blobs_are_marked_ble_and_the_receiver_usb():
    """The two mouse images go to the mouse over Nordic Secure DFU (BLE); only
    the receiver is a USB-flashable target. This must be readable from the index
    itself -- the YAML comment saying so is discarded at load, and constraint 3
    makes the index the write-authorization list. A flasher that iterated
    release.blobs unfiltered would push a signed BLE application image into the
    receiver's flash."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:009c")
    blobs = {b.role: b for b in entry.latest.blobs}
    assert blobs["mouse_init"].transport is BlobTransport.BLE
    assert blobs["mouse_app"].transport is BlobTransport.BLE
    assert blobs["receiver"].transport is BlobTransport.USB


def test_every_other_shipped_blob_is_a_usb_target():
    """Nothing outside the DeathAdder's two mouse images is BLE -- notably the
    BlackShark's three, which are unedited and rely on the USB default."""
    index = Index.load(shipped_path())
    non_usb = {
        (entry.usb_id, blob.role)
        for entry in index.devices
        for release in entry.firmware
        for blob in release.blobs
        if blob.transport is not BlobTransport.USB
    }
    assert non_usb == {("1532:009c", "mouse_init"), ("1532:009c", "mouse_app")}


def test_deathadder_blob_hashes_are_pinned():
    """Oracle-verified in docs/re/deathadder-v2-x-updater.md: the receiver by
    Intel-HEX record checksums + contiguity, the mouse pair cryptographically --
    the signed init packet's SHA-256 field IS the app image's SHA-256."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:009c")
    blobs = {b.role: b.sha256 for b in entry.latest.blobs}
    assert blobs["receiver"] == "48fec022f4efcc22235270dc295cc7c5757a57e701187dc1b0f5f908891c7447"
    assert blobs["mouse_init"] == "2aaa2fe6c8b0a948b78192ad320d9ef2d81a5fb52d8bad17b7140caacc062f7c"
    assert blobs["mouse_app"] == "d1e0274fdc0bb574f713d6f5d22622798dd0e51deee5521f904deb6c4a1798b3"
    assert entry.latest.sha256 == "bc58639e38149002d0dd456f925701fa0b4935c4750cc436a5e81b35fa8a06f2"


def test_ornata_v3_x_is_indexed():
    """The keyboard family's first entry. Transaction id 0xFF is not a mouse-style
    per-model quirk: razerkbd_driver.c's razer_attr_read_firmware_version hardcodes
    0xFF for every keyboard it supports, with no switch on the PID."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:02a2")
    # `ornata`, not `standard`: it subclasses StandardDriver, so the version read
    # is byte-for-byte unchanged, but it also carries the DFU commands that
    # `recover` needs. Switched in phase 3b stage 1.
    assert entry.driver == "ornata"
    assert entry.transaction_id == 0xFF
    # Promoted 2026-08-08: the maintainer flashed 2.01.00 successfully and the
    # device read it back (docs/hardware-notes.md, "The first flash").
    assert entry.trust is Trust.MAINTAINER_VERIFIED
    # Observed on a bus 2026-08-07 (D2 round-trip) -- the only bootloader PID in
    # the index that is a fact rather than a vendor declaration.
    assert entry.bootloader_usb_id == "1532:110e"
    assert entry.flash_usb_id == "1532:02a2"


def test_ornata_release_indexes_only_the_02a2_image():
    """Razer's updater is a two-device package (DeviceNum=2: PID1=0294, PID2=02A2)
    and the two firmware images are NOT identical -- 19,616 vs 19,736 bytes. So the
    blob must name the Dev2 resource keys specifically; Dev1 belongs to a PID this
    project has never seen. Oracle-verified in docs/re/ornata-v3-x-updater.md:
    every Intel-HEX record checksum validates and the records are contiguous, so the
    image length is exactly EndAddr - StartAddr."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:02a2")
    release = entry.latest
    assert release is not None
    assert release.version == Version.parse("2.01.00")
    assert release.url.endswith("_FirmwareUpdater_v2.01.00_r1.exe")
    assert release.url.startswith("https://")
    assert release.sha256 == "34e7da0570ab765194b04b913bbde43652bf92e59e35e4b184601d15ed270617"

    blobs = {b.role: b for b in release.blobs}
    assert set(blobs) == {"keyboard"}
    blob = blobs["keyboard"]
    assert blob.source is BlobSource.RESOURCE
    assert blob.path is None
    assert blob.transport is BlobTransport.USB
    assert blob.encoding is BlobEncoding.INTEL_HEX_LINES
    assert blob.line_key == "Dev2FWLine"
    assert blob.count_key == "Dev2FWLineNum"
    assert blob.sha256 == "abb2f88b97d1bc964c37e50b5af36e16084a0b85d5fe723372286ba4dfffc00a"


def test_only_the_observed_ornata_pid_is_indexed():
    """0x0294 is the non-ALT Ornata V3 X. OpenRazer supports both PIDs, but only
    0x02A2 has ever been on this project's bus, and the index is the
    write-authorization list (constraint 3) -- it records observed hardware, not
    everything a vendor might ship. The BlackShark's two entries are not a
    counter-precedent: those are two connection modes of one observed unit, and
    the second carries real safety content (flash_usb_id pointing back at 0576).
    Delete this test the day a 0x0294 enumerates here."""
    ids = {d.usb_id for d in Index.load(shipped_path()).devices}
    assert "1532:0294" not in ids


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
    # All three hashes are pinned, not just one: they are the only record of what
    # razerfw is permitted to write, and a schema migration that silently altered
    # one would be undetectable otherwise.
    assert blobs["headset_slave"].sha256 == "93760262c0f9703dd89e5b72d744213c63900f191c983da6407eb87ecedc29f0"
    assert blobs["dongle"].sha256 == "82774c32ebeea497c785f8193793484ab361ccd228d72b332f0687915ef051f6"
    assert blobs["headset_master"].sha256 == "1d19230be121ce0d4c40a66e8f18b3e1fe239b908644ca47d708ce264d477b8b"


def test_only_the_ornata_is_trusted_above_untested():
    """The default flash path permits exactly the devices with a wire-confirmed
    successful flash. Today that is the Ornata V3 X alone (2026-08-08,
    docs/hardware-notes.md, "The first flash"). Raising any other entry above
    `untested` must be a conscious act here as well as in the YAML: update this
    list with the new USB ID and cite the evidence in the index entry."""
    trusted = [
        d.usb_id
        for d in Index.load(shipped_path()).devices
        if d.trust is not Trust.UNTESTED
    ]
    assert trusted == ["1532:02a2"]
