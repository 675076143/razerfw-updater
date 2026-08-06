import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.standard import StandardDriver
from razerfw.transport.base import FakeTransport
from razerfw.transport.report import RazerReport


def response(major, minor, *, status=0x02, command_class=0x00, command_id=0x81, data_size=0x02):
    return RazerReport(
        command_class=command_class,
        command_id=command_id,
        data_size=data_size,
        arguments=bytes([major, minor]),
        status=status,
        transaction_id=0x1F,
    ).pack()


def driver(transport, transaction_id=0x1F):
    # inject a no-op sleep so tests do not actually wait 31ms
    return StandardDriver(transport, transaction_id, sleep=lambda _seconds: None)


def test_reads_version_from_response_arguments():
    transport = FakeTransport(responses=[response(1, 2)])
    assert driver(transport).read_version() == Version.parse("1.2")


def test_renders_argument_bytes_as_decimal_like_openrazer():
    # OpenRazer's razermouse prints "v%d.%d" -- decimal, unlike the Kraken's hex
    transport = FakeTransport(responses=[response(0x10, 0x00)])
    assert str(driver(transport).read_version()) == "16.0"


def test_sends_the_firmware_request_with_the_given_transaction_id():
    transport = FakeTransport(responses=[response(1, 0)])
    driver(transport, transaction_id=0x3F).read_version()
    assert len(transport.sent) == 1
    sent = RazerReport.unpack(transport.sent[0])
    assert sent.transaction_id == 0x3F
    assert (sent.command_class, sent.command_id, sent.data_size) == (0x00, 0x81, 0x02)


def test_waits_between_send_and_read():
    delays = []
    transport = FakeTransport(responses=[response(1, 0)])
    StandardDriver(transport, 0x1F, sleep=delays.append).read_version()
    assert delays == [StandardDriver._DELAY_S]


def test_rejects_an_unsuccessful_status():
    # status 0x00: the device echoed back an unprocessed buffer -- it never
    # understood the request at all (how the BlackShark's different protocol
    # was found; see docs/hardware-notes.md).
    transport = FakeTransport(responses=[response(1, 0, status=0x00)])
    with pytest.raises(DriverError, match="status 0x00") as excinfo:
        driver(transport).read_version()
    assert "understand" in str(excinfo.value)


def test_explains_a_timeout_status_as_the_paired_device_not_responding():
    # Observed on a real DeathAdder V2 X HyperSpeed receiver (1532:009c):
    # RAZER_CMD_TIMEOUT means the receiver answered fine but its own request
    # to the paired wireless mouse timed out -- the mouse is asleep/off/out
    # of range, not a protocol bug.
    transport = FakeTransport(responses=[response(1, 0, status=0x04)])
    with pytest.raises(DriverError, match="status 0x04") as excinfo:
        driver(transport).read_version()
    message = str(excinfo.value)
    assert "0x04" in message
    assert "power" in message.lower() or "range" in message.lower()


def test_explains_a_busy_status():
    transport = FakeTransport(responses=[response(1, 0, status=0x01)])
    with pytest.raises(DriverError, match="status 0x01") as excinfo:
        driver(transport).read_version()
    assert "busy" in str(excinfo.value).lower()


def test_explains_an_unknown_status_without_raising_keyerror():
    transport = FakeTransport(responses=[response(1, 0, status=0x7F)])
    with pytest.raises(DriverError, match="status 0x7f") as excinfo:
        driver(transport).read_version()
    # No decoded explanation exists, but the hex value must still be present
    # and the message must not blow up with a KeyError.
    assert "0x7f" in str(excinfo.value)


def test_rejects_a_response_that_does_not_echo_the_command():
    transport = FakeTransport(responses=[response(1, 0, command_id=0x82)])
    with pytest.raises(DriverError, match="does not echo"):
        driver(transport).read_version()


def test_rejects_an_ack_that_carries_no_version_payload():
    # unpack() zero-pads arguments, so an empty ACK would otherwise read as "0.0"
    transport = FakeTransport(responses=[response(0, 0, data_size=0x00)])
    with pytest.raises(DriverError, match="need 2"):
        driver(transport).read_version()


def test_wraps_a_transport_failure_as_a_driver_error():
    transport = FakeTransport(responses=[])  # get_feature_report raises TransportError
    with pytest.raises(DriverError, match="no queued response"):
        driver(transport).read_version()


def test_wraps_a_malformed_response_as_a_driver_error():
    transport = FakeTransport(responses=[bytes(10)])
    with pytest.raises(DriverError, match="exactly 90 bytes"):
        driver(transport).read_version()


def test_falls_back_to_the_class_transaction_id_when_none_given():
    transport = FakeTransport(responses=[response(1, 0)])
    StandardDriver(transport, sleep=lambda _seconds: None).read_version()
    assert RazerReport.unpack(transport.sent[0]).transaction_id == 0xFF


@pytest.mark.parametrize("method,args", [
    ("enter_bootloader", ()),
    ("flash", (b"", lambda _done, _total: None)),
    ("verify", (b"",)),
    ("reset", ()),
])
def test_flash_methods_are_not_implemented(method, args):
    # The safety pin: this cycle ships no code capable of writing to a device.
    transport = FakeTransport()
    with pytest.raises(NotImplementedError, match="phase 3"):
        getattr(driver(transport), method)(*args)
