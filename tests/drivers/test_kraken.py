import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.kraken import KrakenDriver
from razerfw.transport.base import FakeTransport
from razerfw.transport.report import RazerReport


def response(major, minor, status=0x02):
    return RazerReport(
        command_class=0x00, command_id=0x81, data_size=0x02,
        arguments=bytes([major, minor]), status=status,
    ).pack()


def test_reads_version():
    transport = FakeTransport(responses=[response(1, 2)])
    assert KrakenDriver(transport).read_version() == Version.parse("1.02")


def test_renders_minor_zero_padded():
    transport = FakeTransport(responses=[response(1, 2)])
    assert str(KrakenDriver(transport).read_version()) == "1.02"


def test_sends_correct_command():
    transport = FakeTransport(responses=[response(1, 2)])
    KrakenDriver(transport).read_version()
    sent = RazerReport.unpack(transport.sent[0])
    assert sent.command_class == 0x00
    assert sent.command_id == 0x81
    assert sent.data_size == 0x02


def test_sends_drivers_transaction_id():
    transport = FakeTransport(responses=[response(1, 2)])
    driver = KrakenDriver(transport)
    driver.read_version()
    assert RazerReport.unpack(transport.sent[0]).transaction_id == driver.transaction_id


def test_rejects_response_with_bad_checksum():
    corrupt = bytearray(response(1, 2))
    corrupt[88] ^= 0xFF
    transport = FakeTransport(responses=[bytes(corrupt)])
    with pytest.raises(DriverError, match="checksum"):
        KrakenDriver(transport).read_version()


def test_rejects_device_failure_status():
    transport = FakeTransport(responses=[response(1, 2, status=0x03)])
    with pytest.raises(DriverError, match="status"):
        KrakenDriver(transport).read_version()


@pytest.mark.parametrize("raw", [bytes(0), bytes(50), bytes(89), bytes(91), bytes(200)])
def test_rejects_wrong_length_response_without_crashing(raw):
    """A truncated or over-long hidraw read must raise DriverError, never
    IndexError (raw[88]) or ValueError (checksum() on a non-90-byte buffer)."""
    transport = FakeTransport(responses=[raw])
    with pytest.raises(DriverError, match="90-byte response"):
        KrakenDriver(transport).read_version()
