import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.kraken import KrakenDriver
from razerfw.transport.base import FakeTransport


def response(major, minor):
    return bytes([0x04, major, minor]) + bytes(34)


def driver(transport):
    # inject a no-op sleep so tests do not actually wait 25ms
    return KrakenDriver(transport, sleep=lambda _seconds: None)


def test_reads_version_from_bcd_bytes():
    transport = FakeTransport(input_reports=[response(0x01, 0x00)])
    assert driver(transport).read_version() == Version.parse("1.0")


def test_renders_bytes_as_hex_like_openrazer():
    transport = FakeTransport(input_reports=[response(0x02, 0x05)])
    assert str(driver(transport).read_version()) == "2.5"


def test_sends_the_firmware_request_output_report():
    transport = FakeTransport(input_reports=[response(0x01, 0x00)])
    driver(transport).read_version()
    assert len(transport.sent_output) == 1
    sent = transport.sent_output[0]
    assert sent[0] == 0x04 and sent[1] == 0x20 and sent[3] == 0x00 and sent[4] == 0x30


def test_waits_between_send_and_read():
    delays = []
    transport = FakeTransport(input_reports=[response(0x01, 0x00)])
    KrakenDriver(transport, sleep=delays.append).read_version()
    assert delays == [KrakenDriver._DELAY_S]


def test_rejects_short_response():
    transport = FakeTransport(input_reports=[bytes([0x04])])
    with pytest.raises(DriverError, match="at least 3 bytes"):
        driver(transport).read_version()


def test_kraken_has_no_flash_path():
    """The BlackShark is Airoha-chipset; its flash protocol is unREd and
    unproven, and there is no recovery path (no capture, no Windows). Until its
    own reviewed spec, KrakenDriver must inherit RazerDriver's NotImplementedError
    stubs -- this test fails the moment anyone gives it a real flash method."""
    driver = KrakenDriver(FakeTransport(input_reports=[]), sleep=lambda _s: None)
    with pytest.raises(NotImplementedError):
        driver.enter_bootloader()
    with pytest.raises(NotImplementedError):
        driver.flash(b"", lambda _done, _total: None)
    with pytest.raises(NotImplementedError):
        driver.verify(b"")
    with pytest.raises(NotImplementedError):
        driver.reset()
