import pytest

from razerfw.transport.kraken_report import (
    REQUEST_SIZE,
    build_firmware_request,
    firmware_bytes,
)


def test_request_is_37_bytes():
    assert len(build_firmware_request()) == REQUEST_SIZE == 37


def test_request_header_matches_openrazer_firmware_read():
    raw = build_firmware_request()
    assert raw[0] == 0x04   # report_id
    assert raw[1] == 0x20   # destination
    assert raw[2] == 0x02   # length
    assert raw[3] == 0x00   # addr_h (0x0030 >> 8)
    assert raw[4] == 0x30   # addr_l (0x0030 & 0xFF)


def test_request_arguments_are_zero_padded():
    assert build_firmware_request()[5:] == bytes(32)


def test_firmware_bytes_reads_indices_1_and_2():
    response = bytes([0x04, 0x01, 0x00]) + bytes(34)
    assert firmware_bytes(response) == (0x01, 0x00)


def test_firmware_bytes_preserves_non_zero_minor():
    response = bytes([0x04, 0x02, 0x05]) + bytes(34)
    assert firmware_bytes(response) == (0x02, 0x05)


@pytest.mark.parametrize("raw", [b"", bytes(1), bytes(2)])
def test_firmware_bytes_rejects_short_response(raw):
    with pytest.raises(ValueError, match="at least 3 bytes"):
        firmware_bytes(raw)
