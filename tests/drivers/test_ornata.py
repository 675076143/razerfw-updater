"""Bytes-on-the-wire tests for the Ornata V3 X DFU commands.

Every expectation here is asserted against `docs/re/ornata-v3-x-updater.md`,
"The flash protocol". None of it has been observed on a wire -- these tests pin
our implementation to our reading of Razer's `FWUpdaterDLL.dll`, which is a
weaker claim than it looks. See the fake-bootloader docstring in phase 3b's
spec for why that distinction matters.
"""

import pytest

from razerfw.drivers.base import DriverError
from razerfw.drivers.ornata import COMMAND_ID_IDENTIFY, OrnataDriver
from razerfw.transport.base import FakeTransport
from razerfw.transport.report import RazerReport

#: The DFU command class. Application-mode commands use 0x00.
DFU = 0x10


def reply(command_id, *, arguments=b"", status=0x02, command_class=DFU,
          data_size=0, remaining_packets=0):
    return RazerReport(
        command_class=command_class,
        command_id=command_id,
        data_size=data_size,
        arguments=arguments,
        status=status,
        transaction_id=0x00,
        remaining_packets=remaining_packets,
    ).pack()


def driver(transport):
    return OrnataDriver(transport, sleep=lambda _seconds: None)


def only_sent(transport):
    assert len(transport.sent) == 1, f"expected one report, got {len(transport.sent)}"
    return RazerReport.unpack(transport.sent[0])


# --- DFUErase: class 0x10 / id 0x01 / data_size 8 / start BE32, end BE32 ---


def test_erase_sends_the_documented_command():
    transport = FakeTransport(responses=[reply(0x01)])
    driver(transport).erase(0x00002000, 0x00006D18)
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id) == (DFU, 0x01)
    assert sent.data_size == 8


def test_erase_encodes_both_addresses_big_endian():
    """The managed layer holds addresses as native little-endian uints; the
    report carries them big-endian. Getting this backwards would erase a range
    the device has never heard of."""
    transport = FakeTransport(responses=[reply(0x01)])
    driver(transport).erase(0x00002000, 0x00006D18)
    assert only_sent(transport).arguments[:8] == bytes(
        [0x00, 0x00, 0x20, 0x00, 0x00, 0x00, 0x6D, 0x18]
    )


def test_dfu_commands_use_transaction_id_zero_not_the_read_id():
    """Every DFU command in FWUpdaterDLL.dll goes out at tid 0x00, left there by
    the vendor's memset. The index's 0xff is the *read* transaction id and must
    not leak into the flash path."""
    transport = FakeTransport(responses=[reply(0x01)])
    driver(transport).erase(0x2000, 0x6D18)
    assert only_sent(transport).transaction_id == 0x00


def test_erase_rejects_a_failure_status():
    transport = FakeTransport(responses=[reply(0x01, status=0x03)])
    with pytest.raises(DriverError, match="0x03"):
        driver(transport).erase(0x2000, 0x6D18)


def test_erase_rejects_a_reply_for_a_different_command():
    transport = FakeTransport(responses=[reply(0x05)])
    with pytest.raises(DriverError, match="echo"):
        driver(transport).erase(0x2000, 0x6D18)


# --- GetDevPIDInBootloader: class 0x10 / id 0x80 / data_size 9 ---


def identify_reply(pid):
    """The reply carries the *application* PID at arguments[7..8], big-endian."""
    arguments = bytes(7) + bytes([pid >> 8, pid & 0xFF])
    return reply(COMMAND_ID_IDENTIFY, arguments=arguments, data_size=9)


def test_identify_sends_the_documented_command():
    transport = FakeTransport(responses=[identify_reply(0x02A2)])
    driver(transport).identify_bootloader()
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id, sent.data_size) == (DFU, 0x80, 9)


def test_identify_returns_the_application_pid_from_arguments_7_and_8():
    """`(args[7] << 8) | args[8]`. This is the only way to confirm a device in
    bootloader mode is the one we think it is -- there is no version to read,
    because GetBLFWVERInBootloader sends nothing for blver 2.0."""
    transport = FakeTransport(responses=[identify_reply(0x02A2)])
    assert driver(transport).identify_bootloader() == 0x02A2


def test_identify_does_not_confuse_argument_order():
    transport = FakeTransport(responses=[identify_reply(0x1234)])
    assert driver(transport).identify_bootloader() == 0x1234


# --- DFUProgram: class 0x10 / id 0x02 / data_size LITERAL 8 ---


def test_program_sends_length_then_address_then_data():
    transport = FakeTransport(responses=[reply(0x02)])
    driver(transport).program(0x00002040, bytes(range(64)))
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id) == (DFU, 0x02)
    assert sent.arguments[0] == 64
    assert sent.arguments[1:5] == bytes([0x00, 0x00, 0x20, 0x40])
    assert sent.arguments[5:69] == bytes(range(64))


def test_program_hardcodes_data_size_8_even_though_it_sends_69_bytes():
    """Razer's DLL sets data_size to a literal 8 here while populating 5 + n
    argument bytes -- every other command sets it to the true count. It looks
    like a copy-paste from DFUErase, but the device evidently accepts it, and
    we have no way to test the alternative. Reproduce the literal; do not
    compute it. See docs/re/razer-mouse-flash-protocol.md."""
    transport = FakeTransport(responses=[reply(0x02)])
    driver(transport).program(0x2000, bytes(64))
    assert only_sent(transport).data_size == 8


def test_program_handles_the_short_final_chunk():
    """The Ornata image is 19,736 bytes: 308 full 64-byte chunks then 24."""
    transport = FakeTransport(responses=[reply(0x02)])
    driver(transport).program(0x00006D00, bytes(24))
    sent = only_sent(transport)
    assert sent.arguments[0] == 24
    assert sent.arguments[1:5] == bytes([0x00, 0x00, 0x6D, 0x00])


def test_program_accepts_a_reply_carrying_command_id_06():
    """New in the 2025 transport helper: a program command may be answered with
    command_id 0x06 when remaining_packets is 0, and Razer added a workaround
    for it. A strict command_id match would hang here."""
    transport = FakeTransport(responses=[reply(0x06, remaining_packets=0)])
    driver(transport).program(0x2000, bytes(64))  # must not raise


def test_program_rejects_command_id_06_when_packets_remain():
    """The vendor's alias is guarded on remaining_packets == 0. Accepting it
    unconditionally would treat an out-of-sequence reply as success."""
    transport = FakeTransport(responses=[reply(0x06, remaining_packets=1)])
    with pytest.raises(DriverError, match="echo"):
        driver(transport).program(0x2000, bytes(64))


def test_the_06_alias_does_not_apply_to_other_commands():
    """The escape hatch is DFUProgram-specific -- guarded on the *request* being
    0x02. An erase answered 0x06 is a protocol error, not a success."""
    transport = FakeTransport(responses=[reply(0x06)])
    with pytest.raises(DriverError, match="echo"):
        driver(transport).erase(0x2000, 0x6D18)


def test_program_refuses_a_chunk_larger_than_the_vendor_packet_length():
    with pytest.raises(ValueError, match="64"):
        driver(FakeTransport()).program(0x2000, bytes(65))


# --- DFUVerify: class 0x10 / id 0x83 / data_size 5 / [len, addr BE32] ---


def verify_reply(payload, *, echoed_length=None):
    """The device echoes a length at arguments[0] and the data from args[5]."""
    length = len(payload) if echoed_length is None else echoed_length
    return reply(0x83, arguments=bytes([length]) + bytes(4) + payload, data_size=5)


def test_verify_sends_length_and_address():
    transport = FakeTransport(responses=[verify_reply(bytes(64))])
    driver(transport).verify_region(0x00002040, 64)
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id, sent.data_size) == (DFU, 0x83, 5)
    assert sent.arguments[0] == 64
    assert sent.arguments[1:5] == bytes([0x00, 0x00, 0x20, 0x40])


def test_verify_returns_the_read_back_bytes():
    payload = bytes(range(64))
    transport = FakeTransport(responses=[verify_reply(payload)])
    assert driver(transport).verify_region(0x2000, 64) == payload


def test_verify_clamps_to_the_requested_length_not_the_device_reported_one():
    """Razer's DLL memcpy's `arguments[0]` bytes -- a device-supplied byte, so up
    to 255 -- from a 91-byte frame into a buffer it zeroed 5 bytes of, and the
    managed caller allocates only 64. That is a real heap overflow in the
    vendor's own tool. A device that reports 255 must not make us read 255."""
    transport = FakeTransport(responses=[verify_reply(bytes(range(64)), echoed_length=255)])
    assert len(driver(transport).verify_region(0x2000, 64)) == 64


def test_verify_refuses_a_length_above_the_packet_length():
    with pytest.raises(ValueError, match="64"):
        driver(FakeTransport()).verify_region(0x2000, 65)


# --- DFUExit: class 0x10 / id 0x05 / data_size 0, polled once ---


def test_exit_sends_the_documented_command():
    transport = FakeTransport(responses=[reply(0x05)])
    driver(transport).exit_bootloader()
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id, sent.data_size) == (DFU, 0x05, 0)


def test_exit_tolerates_no_reply_at_all():
    """The device reboots and cannot answer; the vendor polls once for exactly
    that reason. Treating the silence as a failure would report a successful
    flash as failed and invite a destructive retry. Success is judged by
    re-enumeration, never by this call."""
    transport = FakeTransport(responses=[])  # get_feature_report raises
    driver(transport).exit_bootloader()  # must not raise


def test_exit_tolerates_a_garbage_reply():
    transport = FakeTransport(responses=[reply(0x01, status=0x03)])
    driver(transport).exit_bootloader()  # must not raise


# --- Safety pins ---


def test_entering_the_bootloader_is_not_implemented():
    """Phase 3b stage 1 ships recovery only. Until stage 2, no code path in
    razerfw can send command_class 0x00 / command_id 0x04 -- the irreversible
    one. CLAUDE.md constraint 7."""
    with pytest.raises(NotImplementedError):
        driver(FakeTransport()).enter_bootloader()


def test_the_module_defines_no_bootloader_entry_command_id():
    """A stronger claim than the test above: the constant does not exist here at
    all, so it cannot be reached by accident or by a partial refactor."""
    from razerfw.drivers import ornata

    assert not any("0x04" in repr(getattr(ornata, n)) for n in dir(ornata)
                   if n.startswith("COMMAND_ID"))
