"""One test per refusal rule; drafting is deterministic or it does not happen."""

import hashlib

import pytest

from razerfw.fetch.draft import DraftRefusal, draft_blobs, parse_family
from razerfw.index.schema import BlobEncoding, BlobSource, BlobTransport


def hex_line(address: int, data: bytes) -> str:
    record = bytes([len(data), (address >> 8) & 0xFF, address & 0xFF, 0x00]) + data
    checksum = (-sum(record)) & 0xFF
    return ":" + (record + bytes([checksum])).hex().upper()


def family(pid="02A2", n=2, device_num=2, lines=None, **overrides):
    """A CustomerFWU2Point5 metadata table shaped like the real Ornata one.

    Value types match `read_resources`' actual output for the real
    `DeviceUpdater.resources`: `DeviceNum` and `Dev<N>FWLineNum` come back as
    `int`, every other metadata field -- including the image-count flags -- as
    a decimal `str`. Verified 2026-08-08 against the cached updater.
    """
    if lines is None:
        lines = [hex_line(0x2000, b"\x01\x02"), hex_line(0x2002, b"\x03\x04")]
    resources = {
        "DeviceNum": device_num,
        f"PID{n}": pid,
        f"VID{n}": "1532",
        f"DevFWVer{n}": "2.01.00",
        f"DevFWUpdate{n}": "1",
        f"ExtraFWUpdate{n}": "0",
        f"FlashFWUpdate{n}": "0",
        f"BLVER{n}": "2.0",
        f"FWType{n}": "2",
        f"Dev{n}FWLineNum": len(lines),
    }
    for i, line in enumerate(lines):
        resources[f"Dev{n}FWLine{i}"] = line
    # A sibling device so DeviceNum=2 is honest.
    other = 1 if n != 1 else 2
    resources.update({
        f"PID{other}": "0294", f"VID{other}": "1532",
        f"DevFWVer{other}": "2.01.00", f"DevFWUpdate{other}": "1",
        f"ExtraFWUpdate{other}": "0", f"FlashFWUpdate{other}": "0",
        f"BLVER{other}": "2.0", f"FWType{other}": "2",
        f"Dev{other}FWLineNum": len(lines),
    })
    for i, line in enumerate(lines):
        resources[f"Dev{other}FWLine{i}"] = line
    resources.update(overrides)
    return resources


def test_drafts_the_matching_device():
    result = draft_blobs(family(), device_pid="02a2")
    assert not isinstance(result, DraftRefusal)
    (blob,) = result.blobs
    assert blob.line_key == "Dev2FWLine"
    assert blob.count_key == "Dev2FWLineNum"
    assert blob.start_address == 0x2000
    assert blob.encoding is BlobEncoding.INTEL_HEX_LINES
    assert blob.source is BlobSource.RESOURCE
    assert blob.transport is BlobTransport.USB
    assert str(result.version) == "2.01.00"
    assert blob.sha256 == hashlib.sha256(b"\x01\x02\x03\x04").hexdigest()


def test_drafts_when_the_flags_arrive_as_integers():
    """Some builds store the flags as ints rather than decimal strings."""
    resources = family(**{"DevFWUpdate2": 1, "ExtraFWUpdate2": 0, "FlashFWUpdate2": 0})
    result = draft_blobs(resources, device_pid="02a2")
    assert not isinstance(result, DraftRefusal), getattr(result, "reason", None)


def test_refuses_when_family_metadata_is_absent():
    result = draft_blobs({"SomethingElse": 1}, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "family" in result.reason


def test_refuses_when_a_declared_pid_is_missing():
    resources = family()
    del resources["PID1"]
    result = draft_blobs(resources, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "PID1" in result.reason


def test_refuses_when_no_declared_pid_matches():
    result = draft_blobs(family(), device_pid="beef")
    assert isinstance(result, DraftRefusal)
    assert "PID" in result.reason


def test_refuses_when_two_declared_pids_match():
    resources = family()
    resources["PID1"] = "02A2"  # now both devices declare the same PID
    result = draft_blobs(resources, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "ambiguous" in result.reason.lower()


def test_refuses_when_the_declared_version_is_unparseable():
    result = draft_blobs(family(**{"DevFWVer2": "v2.01.00-beta"}), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "DevFWVer2" in result.reason


def test_refuses_multi_image_devices():
    result = draft_blobs(family(**{"ExtraFWUpdate2": "1"}), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "multi-image" in result.reason


def test_refuses_when_the_device_declares_no_image():
    result = draft_blobs(family(**{"DevFWUpdate2": "0"}), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "multi-image" in result.reason


@pytest.mark.parametrize("blver", ["1.0", "1.1", "3.0", "", None])
def test_refuses_transports_other_than_stock_hid(blver):
    """`BLVER` selects the vendor's transport; only 2.0 is the USB-HID branch.

    Without this gate an updater declaring BLVER 3.0 (vendor-class WinUSB)
    passes every other check and gets drafted `transport: usb` -- a USB write
    authorization for a device that may not speak USB HID.
    """
    result = draft_blobs(family(**{"BLVER2": blver}), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "BLVER2" in result.reason


@pytest.mark.parametrize("fw_type", ["4", "0", "", None])
def test_refuses_image_types_other_than_intel_hex(fw_type):
    """`FWType` guards the image layout, and marks BLE devices (`MouseFWType=4`)."""
    result = draft_blobs(family(**{"FWType2": fw_type}), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "FWType2" in result.reason


def test_the_transport_gate_is_checked_not_assumed():
    """A device passing every other gate is still refused on BLVER alone."""
    ok = draft_blobs(family(), device_pid="02a2")
    assert not isinstance(ok, DraftRefusal)
    assert ok.blobs[0].transport is BlobTransport.USB

    winusb = draft_blobs(family(**{"BLVER2": "3.0"}), device_pid="02a2")
    assert isinstance(winusb, DraftRefusal)


def test_reports_the_offending_device_num():
    result = draft_blobs({"DeviceNum": 0}, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "DeviceNum=0" in result.reason


def test_refuses_when_assembly_fails():
    bad = family(lines=[hex_line(0x2000, b"\x01\x02"), hex_line(0x3000, b"\x03")])
    result = draft_blobs(bad, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "assembl" in result.reason.lower()


def _record(data: bytes, address: int = 0x2000, kind: int = 0x00, declared=None) -> str:
    """Build a HEX record, optionally lying about its data length."""
    count = len(data) if declared is None else declared
    record = bytes([count, (address >> 8) & 0xFF, address & 0xFF, kind]) + data
    return ":" + (record + bytes([(-sum(record)) & 0xFF])).hex().upper()


def test_refuses_a_zero_length_extended_address_record():
    """`:00000004FC` used to raise IndexError straight out of draft_blobs.

    The record is self-consistent (5 bytes, declaring 0 data bytes) and passes
    its own checksum, so only the type-04 length rule catches it -- and the
    validator then indexed record[5] on a 5-byte record. A contributor-facing
    tool must refuse, not traceback.
    """
    result = draft_blobs(family(lines=[":00000004FC", _record(b"\x01\x02")]),
                         device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "assembl" in result.reason.lower()


def test_refuses_an_extended_address_record_of_the_wrong_length():
    """The validator and the writer read this field differently.

    `_validate_hex_records` reads record[4:6]; `_write_padded_image` reads
    `count * 2` hex chars. For a type-04 record declaring 4 data bytes the two
    disagree, so the writer acts on an address jump the validator approved --
    which produced a ~16 MB image of padding that passed every check and had a
    sha256 drafted onto it.
    """
    bad = _record(bytes.fromhex("00000001"), address=0, kind=0x04)
    result = draft_blobs(family(lines=[bad, _record(b"\x01\x02")]), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "exactly 2" in result.reason


def test_refuses_a_data_record_that_lies_about_its_length():
    """Declaring 8 data bytes while carrying 2 used to raise ValueError."""
    bad = _record(b"\x01\x02", declared=8)
    result = draft_blobs(family(lines=[bad]), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "declares 8 data bytes but carries 2" in result.reason


def test_parse_family_reports_declared_version():
    info = parse_family(family(), device_pid="02a2")
    assert not isinstance(info, DraftRefusal)
    assert str(info.version) == "2.01.00"
    assert info.device_index == 2
