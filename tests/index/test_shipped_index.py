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


def test_no_device_claims_verified_without_firmware():
    """A trust tier above untested is a claim someone flashed it successfully."""
    for device in Index.load(shipped_path()).devices:
        if device.trust is not Trust.UNTESTED:
            assert device.firmware, f"{device.usb_id} claims {device.trust} but lists no firmware"


def test_usb_ids_are_unique():
    ids = [d.usb_id for d in Index.load(shipped_path()).devices]
    assert len(ids) == len(set(ids))
