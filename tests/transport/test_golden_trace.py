import hashlib

import pytest

from razerfw.transport.golden_trace import (
    MAX_INLINE_BYTES,
    MAX_TOTAL_INLINE_BYTES,
    Direction,
    FirmwareChunk,
    GoldenTrace,
    Transfer,
    assert_firmware_free,
    dump_golden_trace,
    load_golden_trace,
    scrub_transfers,
)


def test_scrub_redacts_flagged_transfer_into_a_chunk():
    payload = bytes(range(256)) * 8  # 2048 bytes of "firmware"
    raw = [
        {"dir": "OUT", "transfer_type": "control",
         "setup": {"bRequest": 9}, "data": b"\x01\x02"},
        {"dir": "OUT", "transfer_type": "bulk", "setup": None, "data": payload},
    ]
    result = scrub_transfers(raw, is_firmware=lambda t, i: i == 1)

    assert result[0].data_hex == "0102"
    assert result[0].firmware_chunk is None
    assert result[1].data_hex is None
    assert result[1].firmware_chunk == FirmwareChunk(
        offset=0, length=2048, sha256=hashlib.sha256(payload).hexdigest()
    )


def test_scrub_accumulates_running_offset_across_chunks():
    raw = [
        {"dir": "OUT", "transfer_type": "bulk", "setup": None, "data": b"A" * 1000},
        {"dir": "OUT", "transfer_type": "bulk", "setup": None, "data": b"B" * 500},
    ]
    result = scrub_transfers(raw, is_firmware=lambda t, i: True)
    assert result[0].firmware_chunk.offset == 0
    assert result[1].firmware_chunk.offset == 1000
    assert result[1].firmware_chunk.length == 500


def test_round_trip_dump_then_load(tmp_path):
    trace = GoldenTrace(
        device="1532:0576",
        description="test",
        transfers=(
            Transfer(Direction.OUT, "control", {"bRequest": 9}, "0102", None),
            Transfer(Direction.OUT, "bulk", None, None,
                     FirmwareChunk(0, 2048, "ab" * 32)),
        ),
    )
    path = tmp_path / "trace.json"
    dump_golden_trace(trace, path)
    assert load_golden_trace(path) == trace


def test_assert_firmware_free_passes_on_placeholders():
    trace = GoldenTrace(
        device="d", description="",
        transfers=(
            Transfer(Direction.OUT, "control", None, "00" * MAX_INLINE_BYTES, None),
            Transfer(Direction.OUT, "bulk", None, None, FirmwareChunk(0, 999999, "aa" * 32)),
        ),
    )
    assert_firmware_free(trace)  # no raise


def test_assert_firmware_free_rejects_oversized_inline():
    trace = GoldenTrace(
        device="d", description="",
        transfers=(Transfer(Direction.OUT, "bulk", None, "00" * (MAX_INLINE_BYTES + 1), None),),
    )
    with pytest.raises(AssertionError, match="exceeds"):
        assert_firmware_free(trace)


def test_assert_firmware_free_rejects_many_small_inline_totalling_too_much():
    n = (MAX_TOTAL_INLINE_BYTES // MAX_INLINE_BYTES) + 2
    trace = GoldenTrace(
        device="d", description="",
        transfers=tuple(
            Transfer(Direction.OUT, "interrupt", None, "00" * MAX_INLINE_BYTES, None)
            for _ in range(n)
        ),
    )
    with pytest.raises(AssertionError, match="total inline"):
        assert_firmware_free(trace)


def test_assert_firmware_free_rejects_oversized_setup():
    """setup is serialized into the fixture; payload must not hide there."""
    big_setup = {"smuggled": "ff" * MAX_INLINE_BYTES}  # serializes well past the cap
    trace = GoldenTrace(device="d", description="", transfers=(
        Transfer(Direction.OUT, "control", big_setup, "", None),
    ))
    with pytest.raises(AssertionError, match="exceeds"):
        assert_firmware_free(trace)


def test_assert_firmware_free_rejects_transfer_with_neither_field():
    """A transfer that lost its firmware_chunk placeholder must not pass silently."""
    trace = GoldenTrace(device="d", description="", transfers=(
        Transfer(Direction.OUT, "bulk", None, None, None),
    ))
    with pytest.raises(AssertionError, match="exactly one"):
        assert_firmware_free(trace)


def test_assert_firmware_free_allows_normal_control_setup():
    """A realistic control SETUP (a few short fields) plus a tiny payload passes."""
    trace = GoldenTrace(device="d", description="", transfers=(
        Transfer(Direction.OUT, "control",
                 {"bmRequestType": "0x21", "bRequest": "0x09", "wValue": "0x0300",
                  "wIndex": "0x0005", "wLength": "0x0002"}, "0102", None),
    ))
    assert_firmware_free(trace)  # must not raise
