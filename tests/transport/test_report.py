import pytest

from razerfw.transport.report import ARGUMENTS_SIZE, REPORT_SIZE, RazerReport, checksum


def test_packed_report_is_90_bytes():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02)
    assert len(report.pack()) == REPORT_SIZE


def test_field_offsets():
    report = RazerReport(
        command_class=0x03,
        command_id=0x0A,
        data_size=0x02,
        transaction_id=0x1F,
        arguments=bytes([0xAA, 0xBB]),
    )
    raw = report.pack()
    assert raw[0] == 0x00      # status
    assert raw[1] == 0x1F      # transaction_id
    assert raw[2:4] == b"\x00\x00"  # remaining_packets
    assert raw[4] == 0x00      # protocol_type
    assert raw[5] == 0x02      # data_size
    assert raw[6] == 0x03      # command_class
    assert raw[7] == 0x0A      # command_id
    assert raw[8] == 0xAA
    assert raw[9] == 0xBB
    assert raw[89] == 0x00     # reserved


def test_checksum_is_xor_of_bytes_2_through_87():
    body = bytes(range(90))
    expected = 0
    for i in range(2, 88):
        expected ^= body[i]
    assert checksum(body) == expected


def test_pack_sets_checksum_byte():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02)
    raw = report.pack()
    assert raw[88] == checksum(raw)


def test_checksum_rejects_wrong_length():
    with pytest.raises(ValueError, match="90"):
        checksum(bytes(50))


def test_arguments_are_zero_padded_to_80_bytes():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=b"\x01")
    raw = report.pack()
    assert raw[8] == 0x01
    assert raw[9:88] == bytes(79)


def test_arguments_normalised_to_80_bytes_on_construction():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=b"\x01")
    assert len(report.arguments) == ARGUMENTS_SIZE


def test_exactly_80_bytes_of_arguments_accepted():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=bytes(80))
    assert len(report.pack()) == REPORT_SIZE


def test_arguments_longer_than_80_bytes_rejected():
    with pytest.raises(ValueError, match="80"):
        RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=bytes(81)).pack()


def test_unpack_roundtrips():
    original = RazerReport(
        command_class=0x00, command_id=0x81, data_size=0x02,
        transaction_id=0x1F, arguments=bytes([0x01, 0x02]),
    )
    restored = RazerReport.unpack(original.pack())
    assert restored.command_class == 0x00
    assert restored.command_id == 0x81
    assert restored.data_size == 0x02
    assert restored.transaction_id == 0x1F
    assert restored.arguments[:2] == bytes([0x01, 0x02])


def test_unpack_preserves_every_field():
    original = RazerReport(
        command_class=0x03, command_id=0x0A, data_size=0x05,
        arguments=bytes(range(80)), transaction_id=0x1F,
        status=0x01, remaining_packets=0xBEEF, protocol_type=0x02,
    )
    assert RazerReport.unpack(original.pack()) == original


def test_unpack_rejects_wrong_length():
    with pytest.raises(ValueError, match="90"):
        RazerReport.unpack(bytes(50))
