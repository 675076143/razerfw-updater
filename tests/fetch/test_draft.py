"""One test per refusal rule; drafting is deterministic or it does not happen."""

import hashlib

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


def test_refuses_when_assembly_fails():
    bad = family(lines=[hex_line(0x2000, b"\x01\x02"), hex_line(0x3000, b"\x03")])
    result = draft_blobs(bad, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "assembl" in result.reason.lower()


def test_parse_family_reports_declared_version():
    info = parse_family(family(), device_pid="02a2")
    assert not isinstance(info, DraftRefusal)
    assert str(info.version) == "2.01.00"
    assert info.device_index == 2
