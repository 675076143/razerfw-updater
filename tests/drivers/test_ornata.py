"""Bytes-on-the-wire tests for the Ornata V3 X DFU commands.

Every expectation here is asserted against `docs/re/ornata-v3-x-updater.md`,
"The flash protocol". None of it has been observed on a wire -- these tests pin
our implementation to our reading of Razer's `FWUpdaterDLL.dll`, which is a
weaker claim than it looks. See the fake-bootloader docstring in phase 3b's
spec for why that distinction matters.
"""

import pytest

from razerfw.drivers.base import DriverError
from razerfw.drivers.ornata import COMMAND_ID_IDENTIFY, COMMAND_ID_READ_VERSION, OrnataDriver
from razerfw.transport.base import FakeTransport
from razerfw.transport.report import RazerReport

#: The DFU command class. Application-mode commands use 0x00.
DFU = 0x10


class _FakeClock:
    """A monotonic clock that advances a fixed step on every read."""

    def __init__(self, step: float) -> None:
        self.step = step
        self.now = 0.0

    def __call__(self) -> float:
        self.now += self.step
        return self.now


class _BusyThenSucceeds:
    """Answers BUSY `busy_replies` times, then success. Records that it got there."""

    def __init__(self, busy_replies: int, command_id: int) -> None:
        self.busy_replies = busy_replies
        self.command_id = command_id
        self.succeeded = False
        self._sent = None

    def send_feature_report(self, payload: bytes) -> None:
        self._sent = RazerReport.unpack(payload)

    def get_feature_report(self) -> bytes:
        status = 0x01
        if self.busy_replies <= 0:
            status, self.succeeded = 0x02, True
        self.busy_replies -= 1
        return RazerReport(
            status=status,
            command_class=0x10,
            command_id=self.command_id,
            data_size=self._sent.data_size,
            transaction_id=0x00,
        ).pack()

    def close(self) -> None:
        pass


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


# --- read_version: class 0x00 / id 0x87 / data_size 8, all three bytes shown --
#
# Probed read-only on this exact device, 2026-08-07, 60/60 deterministic
# (tools/ornata_version_probe.py). Overrides StandardDriver's 0x81, which this
# family also answers but which drops the patch byte.


def version_reply(major, minor, patch, *, status=0x02):
    """`arguments[0..2]` is `M.NN.PP`; the rest of the 8 declared bytes are
    unused by anything we read."""
    arguments = bytes([major, minor, patch]) + bytes(5)
    return reply(
        COMMAND_ID_READ_VERSION, command_class=0x00, arguments=arguments,
        data_size=8, status=status,
    )


def test_read_version_sends_0x87_not_0x81():
    transport = FakeTransport(responses=[version_reply(2, 1, 0)])
    driver(transport).read_version()
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id, sent.data_size) == (0x00, 0x87, 8)


def test_read_version_renders_all_three_bytes_zero_padded():
    """This is the whole point of the override: `0x81` would render this same
    device as `2.1`, blind to the patch byte. `M.NN.PP` is also the index's own
    format, so `check` can show `2.01.00` directly."""
    transport = FakeTransport(responses=[version_reply(2, 1, 0)])
    version = driver(transport).read_version()
    assert str(version) == "2.01.00"


def test_read_version_rejects_a_short_response():
    """The data_size guard is raised from 2 to 3 here: a zero-padded ACK
    carrying only two argument bytes must not read as a plausible version any
    more than one carrying none would."""
    transport = FakeTransport(responses=[
        reply(COMMAND_ID_READ_VERSION, command_class=0x00,
              arguments=bytes([2, 1]), data_size=2, status=0x02)
    ])
    with pytest.raises(DriverError, match="need 3"):
        driver(transport).read_version()


def test_read_version_rejects_a_failure_status():
    transport = FakeTransport(responses=[version_reply(2, 1, 0, status=0x03)])
    with pytest.raises(DriverError, match="0x03"):
        driver(transport).read_version()


def test_read_version_uses_the_index_transaction_id_not_the_dfu_one():
    """This is a read, like the base class's 0x81 -- not a flash command -- so
    it must carry the index's transaction id, not the DFU path's hardcoded
    0x00 (see DFU_TRANSACTION_ID's own comment)."""
    transport = FakeTransport(responses=[version_reply(2, 1, 0)])
    OrnataDriver(transport, transaction_id=0xFF, sleep=lambda _s: None).read_version()
    assert only_sent(transport).transaction_id == 0xFF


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
    transport = FakeTransport(responses=[reply(0x01, status=0x03)] * 20)
    with pytest.raises(DriverError, match="0x03"):
        driver(transport).erase(0x2000, 0x6D18)


# --- The transact loop: busy is not failure ---
#
# The vendor's helper polls `getrepretry` times past status 0x00/0x01, ignores a
# reply that does not echo the request, and re-sends the whole command three
# times before giving up. razerfw did none of that until the stage 3 conformance
# review; a single BUSY failed the command outright. That matters most on
# DFUErase, which is a flash erase rather than a register read and has no reason
# to finish inside the 2 ms delay -- and a spurious erase failure strands a
# device that was working a second earlier.


def test_a_busy_reply_is_polled_past_not_treated_as_failure():
    """RAZER_CMD_BUSY (0x01) means "ask again". This keyboard is already known to
    answer BUSY to a wait that is merely slightly too short -- see
    docs/known-issues.md, where it cost OpenRazer a silently wrong version."""
    transport = FakeTransport(responses=[
        reply(0x01, status=0x01), reply(0x01, status=0x01), reply(0x01, status=0x02),
    ])
    driver(transport).erase(0x2000, 0x6D18)  # must not raise
    assert len(transport.sent) == 1, "one send; the retries are reply polls"


def test_a_not_ready_reply_is_polled_past_too():
    transport = FakeTransport(responses=[reply(0x01, status=0x00), reply(0x01, status=0x02)])
    driver(transport).erase(0x2000, 0x6D18)


def test_the_command_is_resent_when_a_whole_poll_round_finds_nothing():
    """The vendor's outer loop. Five silent polls, then send it again.

    Routed through `program()` rather than `erase()`: erase is now wall-clock
    budgeted (Task 2, R2), so `poll_attempts` no longer bounds it and it can no
    longer demonstrate the vendor's attempt-count resend. `program` shares the
    same `_dfu_transact` path and stays unbudgeted, so this is still a
    public-method, black-box test of the resend behaviour -- just via a
    different command id (0x02 in the replies, to match).
    """
    from razerfw.drivers.ornata import _POLL_ATTEMPTS

    transport = FakeTransport(responses=[reply(0x02, status=0x01)] * _POLL_ATTEMPTS
                              + [reply(0x02, status=0x02)])
    driver(transport).program(0x2000, bytes(64))
    assert len(transport.sent) == 2


def test_it_gives_up_after_the_vendor_send_budget():
    """Same reason as above: with erase itself budgeted, this is routed
    through `program()` to keep testing the vendor's attempt-count give-up
    through a public method rather than the wall clock -- routing it through
    `erase` here would busy-loop for a real 5 seconds instead of failing
    fast."""
    from razerfw.drivers.ornata import _POLL_ATTEMPTS, _SEND_ATTEMPTS

    transport = FakeTransport(responses=[])  # every get raises
    with pytest.raises(DriverError, match="never answered"):
        driver(transport).program(0x2000, bytes(64))
    assert len(transport.sent) == _SEND_ATTEMPTS == 3
    assert _POLL_ATTEMPTS == 5


def test_a_reply_for_a_different_command_is_ignored_not_fatal():
    """The vendor skips a non-echoing reply and polls again -- that is how it
    resynchronises when other traffic is in flight. Failing on it would turn a
    stray report into a failed erase."""
    transport = FakeTransport(responses=[reply(0x05), reply(0x01, status=0x02)])
    driver(transport).erase(0x2000, 0x6D18)
    assert len(transport.sent) == 1


def test_a_reply_carrying_the_wrong_transaction_id_is_ignored():
    """`rbuf[2] != exp_tid` in the DLL's matcher. Cheap here, because every DFU
    command goes out at 0x00 and a device that never populates the field returns
    0x00 anyway -- so this only rejects a reply that is actively someone else's."""
    stray = RazerReport(command_class=DFU, command_id=0x01, data_size=0,
                        status=0x02, transaction_id=0x1F).pack()
    transport = FakeTransport(responses=[stray, reply(0x01, status=0x02)])
    driver(transport).erase(0x2000, 0x6D18)


def test_a_send_failure_is_raised_rather_than_retried():
    """Unlike Windows' HidD_SetFeature, a failed HIDIOCSFEATURE is a real error --
    no permission, or no device. Retrying only delays the report."""
    from razerfw.transport.base import TransportError

    class Deaf(FakeTransport):
        def send_feature_report(self, payload):
            raise TransportError("no such device")

    with pytest.raises(DriverError, match="no such device"):
        driver(Deaf()).erase(0x2000, 0x6D18)


def test_erase_keeps_polling_past_the_ordinary_attempt_limit():
    """R2: the ~36 ms per-command budget is the vendor's, measured on Windows'
    HID stack. DFUExit blocked EP0 for ~378 ms on ours. Erase is the one
    unretried command and the one whose failure leaves a device with no image,
    so it polls against a wall clock rather than an attempt count."""
    from razerfw.drivers.ornata import _ERASE_BUDGET_S

    # 0.01 s/poll x ~500 available slots inside the 5 s budget -- comfortably
    # more than the 51 get_feature_report calls _BusyThenSucceeds needs (50
    # busy + 1 success), while still being far more than the vendor's 5-attempt
    # x 3-send = 15-poll limit that an un-budgeted erase would be confined to.
    clock = _FakeClock(step=0.01)
    # Busy for far longer than 5 polls x 3 sends = 15, but well inside the budget.
    transport = _BusyThenSucceeds(busy_replies=50, command_id=0x01)
    driver = OrnataDriver(transport, sleep=lambda _s: None, monotonic=clock)

    driver.erase(0x2000, 0x6D18)

    assert transport.succeeded, "erase gave up inside the vendor's attempt count"
    assert _ERASE_BUDGET_S == 5.0


def test_erase_still_gives_up_when_the_budget_runs_out():
    """Generous is not infinite. A device that never answers must fail, so the
    caller can decline to exit the bootloader and leave it for `recover`."""
    clock = _FakeClock(step=1.0)  # 1 s per poll: the 5 s budget dies fast
    transport = _BusyThenSucceeds(busy_replies=10_000, command_id=0x01)
    driver = OrnataDriver(transport, sleep=lambda _s: None, monotonic=clock)

    with pytest.raises(DriverError, match="failed after"):
        driver.erase(0x2000, 0x6D18)


def test_commands_other_than_erase_keep_the_vendor_attempt_count():
    """618 program+verify commands on a generous timeout is a materially slower
    flash for no evidenced benefit. Only erase diverges.

    No `monotonic` injected on purpose: `program` never passes `budget_s`, so
    `_dfu_transact` never calls it -- a real clock here would be dead setup
    that implies the opposite of what the test checks.
    """
    transport = _BusyThenSucceeds(busy_replies=50, command_id=0x02)
    driver = OrnataDriver(transport, sleep=lambda _s: None)

    with pytest.raises(DriverError):
        driver.program(0x2000, b"\x00" * 64)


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


def test_program_does_not_accept_command_id_06_when_packets_remain():
    """The vendor's alias is guarded on remaining_packets == 0. Accepting it
    unconditionally would treat an out-of-sequence reply as success. It is
    ignored rather than fatal, like any other non-echoing reply, so the command
    runs out its send budget and then says the device never answered."""
    transport = FakeTransport(responses=[reply(0x06, remaining_packets=1)] * 20)
    with pytest.raises(DriverError, match="never answered"):
        driver(transport).program(0x2000, bytes(64))


def test_the_06_alias_does_not_apply_to_other_commands():
    """The escape hatch is DFUProgram-specific -- guarded on the *request* being
    0x02. A command that is not DFUProgram, answered 0x06, is not answered.

    `program()` is the wrong vehicle for this one: the whole point is that a
    *different* request accepts no 0x06 alias, so sending the request as
    `program`'s own command id (0x02) would make the alias apply and invert
    what the test is checking. `identify_bootloader()` (command id 0x80) is
    unbudgeted like `program`, shares the same `_dfu_transact` path, and is not
    the aliased command -- so it keeps this a public-method, black-box test
    without routing through `erase`, which is now wall-clock budgeted (Task 2)
    and would busy-loop for a real 5 seconds against the real clock instead of
    failing fast once the 20 non-echoing replies run out.
    """
    transport = FakeTransport(responses=[reply(0x06)] * 20)
    with pytest.raises(DriverError, match="never answered"):
        driver(transport).identify_bootloader()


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


# --- EnterDeviceMode: class 0x00 / id 0x04 / data_size 2 / [mode, 0x00] ---
#
# The irreversible command. Every assertion here is against the table in
# docs/re/ornata-v3-x-updater.md, "EnterDeviceMode -- the constraint-7 function",
# which was read instruction by instruction out of both the 2022 and 2025 builds.


def entry_reply(status=0x02):
    return reply(0x04, command_class=0x00, data_size=2, status=status)


def test_enter_bootloader_sends_the_documented_command():
    transport = FakeTransport(responses=[entry_reply()])
    driver(transport).enter_bootloader()
    sent = only_sent(transport)
    assert (sent.command_class, sent.command_id, sent.data_size) == (0x00, 0x04, 2)


def test_enter_bootloader_sends_mode_one_then_a_zero():
    """`EnterBLMode()` calls `EnterDevMode(handle, 1)`; the second argument byte
    is the memset zero. `ForceEnterUSBMode()` passes 7 -- a mode we never send."""
    transport = FakeTransport(responses=[entry_reply()])
    driver(transport).enter_bootloader()
    assert only_sent(transport).arguments[:2] == bytes([0x01, 0x00])


def test_enter_bootloader_is_an_application_class_command_not_a_dfu_one():
    """It is sent to a device that is still running its firmware, so it carries
    class 0x00. Sending it as 0x10 would address a bootloader that is not there
    yet. It is also byte-for-byte OpenRazer's set_device_mode with an unclamped
    mode -- which is the whole of CLAUDE.md constraint 7."""
    transport = FakeTransport(responses=[entry_reply()])
    driver(transport).enter_bootloader()
    assert only_sent(transport).command_class != DFU


def test_enter_bootloader_uses_transaction_id_zero_even_on_a_driver_built_with_ff():
    """The index carries 0xff for this device because that is the *read*
    transaction id. The entry command goes out at 0x00 like every other command
    in the DLL. Conflating them would put the wrong byte on the wire on the one
    command that cannot be retried."""
    transport = FakeTransport(responses=[entry_reply()])
    OrnataDriver(transport, transaction_id=0xFF, sleep=lambda _s: None).enter_bootloader()
    assert only_sent(transport).transaction_id == 0x00


def test_enter_bootloader_sends_a_full_length_report_with_a_computed_crc():
    """Razer's 2025 build reads an undeclared third argument off uninitialised
    stack and may send a 64-byte, CRC-less report instead. Do not reproduce that
    bug -- target what the device accepts. See the RE doc, 'The ABI bug is worse
    than previously recorded'."""
    from razerfw.transport.report import REPORT_SIZE, checksum

    transport = FakeTransport(responses=[entry_reply()])
    driver(transport).enter_bootloader()
    raw = transport.sent[0]
    assert len(raw) == REPORT_SIZE
    assert raw[88] == checksum(raw)


def test_enter_bootloader_takes_no_mode_parameter():
    """Safety invariant 1. The mode byte is a module constant and must never
    become an argument, because a caller that can pass a mode can pass 0x01 by
    accident. `_BOOTLOADER_MODE` is the only place the value exists."""
    import inspect

    from razerfw.drivers.ornata import _BOOTLOADER_MODE

    parameters = inspect.signature(OrnataDriver.enter_bootloader).parameters
    assert list(parameters) == ["self"]
    assert _BOOTLOADER_MODE == 0x01


def test_enter_bootloader_tolerates_no_reply_at_all():
    """A device that entered the bootloader has already rebooted and cannot
    answer. Silence is the expected outcome of success, not a failure -- Razer's
    own EnterBLMode() discards the return value and waits on a 50 s arrival
    timer. Raising here would report a successful entry as failed."""
    transport = FakeTransport(responses=[])
    assert driver(transport).enter_bootloader() is None


def test_enter_bootloader_returns_the_reply_when_one_arrives():
    """Returned only so stage 4 can record whether the device answered -- one of
    the four questions the round-trip exists to settle. It is never a gate."""
    transport = FakeTransport(responses=[entry_reply()])
    response = driver(transport).enter_bootloader()
    assert response is not None and response.status == 0x02


def test_enter_bootloader_polls_past_busy_replies():
    """The vendor helper treats status 0x00/0x01 as 'ask again', not as an
    answer. This keyboard is already known to answer BUSY to a too-short wait
    (docs/known-issues.md), so this is not hypothetical."""
    transport = FakeTransport(responses=[entry_reply(status=0x01),
                                         entry_reply(status=0x00),
                                         entry_reply(status=0x02)])
    response = driver(transport).enter_bootloader()
    assert response is not None and response.status == 0x02


def test_enter_bootloader_gives_up_politely_after_the_vendor_retry_budget():
    from razerfw.drivers.ornata import _POLL_ATTEMPTS

    transport = FakeTransport(responses=[entry_reply(status=0x01)] * 50)
    assert driver(transport).enter_bootloader() is None
    # One send, and no more. Every other command re-sends up to _SEND_ATTEMPTS
    # times; this one deliberately does not, because we cannot tell "ignored"
    # from "entered and no longer answering" and must not guess at the
    # irreversible command's expense.
    assert len(transport.sent) == 1
    assert _POLL_ATTEMPTS == 5


def test_enter_bootloader_is_the_one_command_that_is_never_resent():
    from razerfw.drivers.ornata import _SEND_ATTEMPTS

    transport = FakeTransport(responses=[])
    driver(transport).enter_bootloader()
    assert len(transport.sent) == 1 < _SEND_ATTEMPTS


def test_enter_bootloader_ignores_a_reply_for_a_different_command():
    """The vendor helper skips a non-echoing reply and polls again rather than
    failing -- that is how it resynchronises when other traffic is in flight."""
    transport = FakeTransport(responses=[reply(0x81, command_class=0x00), entry_reply()])
    response = driver(transport).enter_bootloader()
    assert response is not None and response.command_id == 0x04


def test_enter_bootloader_raises_when_the_command_cannot_be_sent():
    """A failed SET_FEATURE means nothing reached the device, so there is no
    transition to wait 50 seconds for. That is a real error, unlike silence
    afterwards."""
    from razerfw.transport.base import TransportError

    class Deaf(FakeTransport):
        def send_feature_report(self, payload):
            raise TransportError("permission denied")

    with pytest.raises(DriverError, match="bootloader-entry"):
        driver(Deaf()).enter_bootloader()


# --- Safety pins ---


def test_only_the_ornata_driver_can_enter_the_bootloader():
    """The base class still refuses. A device family whose flash protocol has
    not been reversed -- the BlackShark's Airoha path, the DeathAdder's BLE
    one -- must not acquire bootloader entry by inheriting it."""
    from razerfw.drivers.kraken import KrakenDriver
    from razerfw.drivers.standard import StandardDriver

    for driver_class in (KrakenDriver, StandardDriver):
        with pytest.raises(NotImplementedError):
            driver_class(FakeTransport(), sleep=lambda _s: None).enter_bootloader()


def test_no_call_site_passes_a_mode_to_enter_bootloader():
    """Safety invariant 1, enforced across the whole package rather than at the
    signature. A call with any argument at all is a bug worth failing the build
    over: the mode byte is what separates OpenRazer's routine set_device_mode
    from the irreversible command."""
    import ast
    from pathlib import Path

    def called_name(node):
        function = node.func
        if isinstance(function, ast.Attribute):
            return function.attr
        return getattr(function, "id", None)

    source_root = Path(__file__).resolve().parents[2] / "src" / "razerfw"
    offenders = [
        (path.name, node.lineno)
        for path in source_root.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Call)
        and called_name(node) in ("enter_bootloader", "_enter_bootloader")
        and (node.args or node.keywords)
    ]
    assert offenders == []
