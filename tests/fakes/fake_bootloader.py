"""Razer's DFU state machine as a `Transport`, so a flash can be tested in CI.

This is what lets the *real* `OrnataDriver`, the *real* `write_image` sequence
and the *real* `run_recover` / `run_update` orchestration run end to end with no
hardware: erase, 309 programs, 309 verifies, exit, and the re-enumeration
either side of it.

⚠ **It is a regression harness, not an oracle, and the difference is the whole
risk of phase 3b.** Nearly every rule below was written from
`docs/re/ornata-v3-x-updater.md` and `docs/re/razer-mouse-flash-protocol.md` --
the same static reverse engineering the implementation was written from. So a
green test proves razerfw matches *our reading of* Razer's `FWUpdaterDLL.dll`.
It cannot prove that reading is right. For that RE-derived majority: if the RE
is wrong about a byte, this fake is wrong about the same byte in the same
direction and agrees with the implementation enthusiastically.

**Two rules are the exception, and they run the other way.** Both came from a
real bootloader rather than the DLL, and both are worth trusting over the
reading they replaced:

- `DFUExit`'s default `status 0x01` reply (see the ⚠ comment on that branch,
  below) came from the 2026-08-07 usbfs round-trip. It deliberately
  *disagrees* with the RE's prediction of silence.
- `DFUVerify` answering *before any erase* with the stored bytes (`0xff` where
  nothing has been programmed), rather than a failure status, came from the
  2026-08-08 flash's pre-flight reads (see the ⚠ comment on that branch,
  below). It disagrees with the RE-derived model this fake shipped with,
  which failed every pre-erase verify.

The thing that would have been an oracle is a golden USB capture, and there
isn't one: the capture needs bare-metal Windows, which is permanently
unavailable (`docs/re/blackshark-v3-usb-capture.md`). No amount of work on this
file changes that. Read it as "we did not break what we believe", never as "this
is what the device does".

Two kinds of wrongness are deliberately reported differently:

- **Something razerfw sent that no Razer device would accept** -- a bad CRC, the
  wrong transaction id, a report of the wrong length -- raises `AssertionError`.
  That is a bug in us, and it should stop the test loudly rather than being
  absorbed into a status byte.
- **Something the device would legitimately refuse** -- programming before an
  erase, an address outside the erased range -- comes back as a failure *status*,
  because that is what the hardware would do and the flasher's handling of it is
  what we are testing.
"""

from __future__ import annotations

from enum import Enum

from razerfw.drivers.ornata import (
    COMMAND_CLASS_APPLICATION,
    COMMAND_CLASS_DFU,
    COMMAND_ID_ENTER_BOOTLOADER,
    COMMAND_ID_ERASE,
    COMMAND_ID_EXIT,
    COMMAND_ID_IDENTIFY,
    COMMAND_ID_PROGRAM,
    COMMAND_ID_READ_VERSION,
    COMMAND_ID_VERIFY,
    PACKET_LENGTH,
)
from razerfw.transport.base import TransportError
from razerfw.transport.report import REPORT_SIZE, RazerReport, checksum

_STATUS_SUCCESSFUL = 0x02
_STATUS_BUSY = 0x01
_STATUS_FAILURE = 0x03
_STATUS_UNSUPPORTED = 0x05

#: The application-mode firmware-version read, so the same fake can answer the
#: preflight gate that `update` runs before it enters anything. `0x81` is
#: OpenRazer's/`StandardDriver`'s read (major, minor only); `COMMAND_ID_READ_
#: VERSION` (`0x87`, imported above) is `OrnataDriver`'s override, Razer's own
#: keyboard updater's read, which also returns the patch byte. Both are
#: answered from the same `self.version`, zero-padded to three components, so
#: the two commands cannot disagree about which firmware is running.
_COMMAND_ID_READ_VERSION = 0x81


class Mode(Enum):
    APPLICATION = "application"
    BOOTLOADER = "bootloader"


def _assert_flash_transaction_id(request: RazerReport) -> None:
    """Every command on the flash path goes out at transaction id `0x00`.

    Deliberately *not* checked for the version read, which legitimately uses the
    index's `transaction_id` (`0xff` for this keyboard) because it is OpenRazer's
    command, not the updater's. Conflating the two is exactly the mistake this
    guards -- the flasher must never reach for `entry.transaction_id`.
    """
    assert request.transaction_id == 0x00, (
        f"flash commands go out at transaction id 0x00, got "
        f"{request.transaction_id:#04x}. The index's value is the *read* id."
    )


class FakeBootloader:
    """One device, across both of its modes.

    A real device changes USB PID and re-enumerates between them; a `Transport`
    has no notion of that, so one instance serves both nodes and `mode` is the
    only difference. Tests drive re-enumeration themselves by handing the
    detector different `DetectedDevice`s.
    """

    def __init__(
        self,
        *,
        application_pid: int = 0x02A2,
        mode: Mode = Mode.APPLICATION,
        #: `(major, minor)` or `(major, minor, patch)` -- a missing patch reads
        #: as 0 over `0x87`, so existing two-tuple callers need no change.
        version: tuple[int, int] | tuple[int, int, int] = (2, 0),
        program_ack_id: int = COMMAND_ID_PROGRAM,
        verify_overstates_length: bool = False,
        answers_entry: bool = True,
        answers_exit: bool = True,
        busy_replies: int = 0,
    ) -> None:
        self.application_pid = application_pid
        self.mode = mode
        self.version = version
        #: Which command id a `DFUProgram` is answered with. `0x06` is the alias
        #: the 2025 transport helper added; whether *this* device uses it is
        #: unknown, so both must work.
        self.program_ack_id = program_ack_id
        #: Reproduce the device-supplied length Razer's own code trusts and
        #: overruns on. A port must clamp to what it asked for.
        self.verify_overstates_length = verify_overstates_length
        #: A device that has already jumped to its bootloader cannot answer the
        #: command that sent it there. Silence is the expected case.
        self.answers_entry = answers_entry
        #: Defaults to the behaviour observed on hardware 2026-08-07: the real
        #: bootloader answers `DFUExit` with `status 0x01` (BUSY) and exits
        #: correctly anyway. `False` reproduces the RE's prediction of silence
        #: (the vendor sets `getrepretry = 1` because it does not expect a
        #: reply at all) -- kept so `test_dfu_exit_never_answering_is_success`
        #: still exercises that branch.
        self.answers_exit = answers_exit
        #: How many `RAZER_CMD_BUSY` answers precede each real one. A flash
        #: erase is not a register read, and this keyboard already answers BUSY
        #: to a wait that is merely slightly too short -- so a flasher that
        #: cannot survive this would fail an erase and strand a working device.
        self.busy_replies = busy_replies

        self.memory: dict[int, bytes] = {}
        self.erased: tuple[int, int] | None = None
        self.entered = False
        self.exited = False
        self.closed = False
        #: Every command id seen, in order -- the call *sequence* is as much a
        #: part of the protocol as the bytes.
        self.log: list[tuple[int, int]] = []
        self._replies: list[bytes] = []

    # --- Transport ---

    def send_feature_report(self, payload: bytes) -> None:
        assert len(payload) == REPORT_SIZE, (
            f"a Razer feature report is {REPORT_SIZE} bytes plus the leading "
            f"report id; got {len(payload)}. Razer's own 2025 updater has a bug "
            "that sends 64 here -- do not reproduce it."
        )
        assert payload[88] == checksum(payload), "report CRC is wrong"
        request = RazerReport.unpack(payload)
        self.log.append((request.command_class, request.command_id))
        reply = self._handle(request)
        # A device answers BUSY while it is still working, and the poll loop is
        # supposed to wait it out rather than call it a failure.
        self._replies = [self._reply_to(request, status=_STATUS_BUSY)] * self.busy_replies
        if reply is not None:
            self._replies.append(reply)

    def get_feature_report(self) -> bytes:
        if not self._replies:
            raise TransportError("device did not answer")
        return self._replies.pop(0)

    def send_output_report(self, payload: bytes) -> None:
        raise TransportError("this device does not speak output reports")

    def read_input_report(self, max_size: int, timeout_s: float) -> bytes:
        raise TransportError("this device does not speak input reports")

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> FakeBootloader:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # --- Inspection, for assertions ---

    def image(self) -> bytes:
        """Everything programmed, in address order."""
        return b"".join(self.memory[address] for address in sorted(self.memory))

    # --- The state machine ---

    def _handle(self, request: RazerReport) -> bytes | None:
        if self.mode is Mode.APPLICATION:
            return self._handle_application(request)
        return self._handle_bootloader(request)

    def _handle_application(self, request: RazerReport) -> bytes | None:
        if request.command_class != COMMAND_CLASS_APPLICATION:
            # A DFU command sent to running firmware. The device has no
            # bootloader to route it to.
            return self._reply_to(request, status=_STATUS_UNSUPPORTED)

        if request.command_id == COMMAND_ID_ENTER_BOOTLOADER:
            _assert_flash_transaction_id(request)
            assert request.data_size == 2, "EnterDeviceMode carries data_size 2"
            mode = request.arguments[0]
            assert mode == 0x01, (
                f"bootloader entry is mode 0x01, got {mode:#04x}. OpenRazer's "
                "set_device_mode is this same command with the mode clamped -- "
                "which is exactly why the byte is a constant."
            )
            self.entered = True
            self.mode = Mode.BOOTLOADER
            self.exited = False
            return self._reply_to(request) if self.answers_entry else None

        if request.command_id == _COMMAND_ID_READ_VERSION:
            major, minor = self.version[0], self.version[1]
            return self._reply_to(request, arguments=bytes([major, minor]), data_size=2)

        if request.command_id == COMMAND_ID_READ_VERSION:
            major, minor, patch = (tuple(self.version) + (0, 0))[:3]
            arguments = bytes([major, minor, patch]) + bytes(5)
            return self._reply_to(request, arguments=arguments, data_size=8)

        return self._reply_to(request, status=_STATUS_UNSUPPORTED)

    def _handle_bootloader(self, request: RazerReport) -> bytes | None:
        if request.command_class != COMMAND_CLASS_DFU:
            return self._reply_to(request, status=_STATUS_UNSUPPORTED)
        _assert_flash_transaction_id(request)

        if request.command_id == COMMAND_ID_IDENTIFY:
            arguments = bytes(7) + bytes(
                [self.application_pid >> 8, self.application_pid & 0xFF]
            )
            return self._reply_to(request, arguments=arguments, data_size=9)

        if request.command_id == COMMAND_ID_ERASE:
            start = int.from_bytes(request.arguments[0:4], "big")
            end = int.from_bytes(request.arguments[4:8], "big")
            if end <= start:
                return self._reply_to(request, status=_STATUS_FAILURE)
            self.erased = (start, end)
            self.memory.clear()
            return self._reply_to(request)

        if request.command_id == COMMAND_ID_PROGRAM:
            length = request.arguments[0]
            address = int.from_bytes(request.arguments[1:5], "big")
            chunk = request.arguments[5 : 5 + length]
            assert length <= PACKET_LENGTH, f"PACKLEN is {PACKET_LENGTH}, got {length}"
            if not self._within_erased(address, length):
                # Programming un-erased flash is the classic way to write a
                # corrupt image that verifies as garbage.
                return self._reply_to(request, status=_STATUS_FAILURE)
            self.memory[address] = chunk
            # The 2025 helper accepts `0x06` here as well as the echoed `0x02`.
            return self._reply_to(request, command_id=self.program_ack_id)

        if request.command_id == COMMAND_ID_VERIFY:
            length = request.arguments[0]
            address = int.from_bytes(request.arguments[1:5], "big")
            # ⚠ Observed on hardware 2026-08-08 (the first successful flash):
            # all four pre-flight DFUVerify reads, sent before any erase in
            # that session, succeeded in 5 ms each and returned real flash
            # contents -- one of them an ARM Cortex-M vector table, not an
            # echo or a canned reply. This is the SECOND rule in this file
            # corrected from an observation rather than from the RE (the
            # first was DFUExit's BUSY reply, above); the RE-derived model
            # here failed every pre-erase verify, which is what `erased is
            # None` used to gate on. `self.memory.get(..., b"\xff" * length)`
            # already reads as 0xff for anything unprogrammed, which is
            # exactly hardware's behaviour for the blank tail of an old
            # image -- so the fix is simply to stop treating "before any
            # erase" as its own failure case.
            stored = self.memory.get(address, b"\xff" * length)[:length]
            echoed = 0xFF if self.verify_overstates_length else len(stored)
            return self._reply_to(
                request,
                arguments=bytes([echoed]) + bytes(4) + stored,
                data_size=5,
            )

        if request.command_id == COMMAND_ID_EXIT:
            self.exited = True
            self.mode = Mode.APPLICATION
            # ⚠ Observed on hardware 2026-08-07: the real bootloader answers
            # DFUExit with status 0x01 (BUSY) and then exits correctly. The RE
            # predicted silence -- the vendor sets getrepretry = 1 because it
            # does not expect a reply at all. This is the ONE place the fake has
            # been corrected from an observation rather than from the RE, and
            # the divergence is the point: nothing may gate on this byte.
            return self._reply_to(request, status=_STATUS_BUSY) if self.answers_exit else None

        return self._reply_to(request, status=_STATUS_UNSUPPORTED)

    def _within_erased(self, address: int, length: int) -> bool:
        if self.erased is None:
            return False
        start, end = self.erased
        return start <= address and address + length <= end

    def _reply_to(
        self,
        request: RazerReport,
        *,
        status: int = _STATUS_SUCCESSFUL,
        arguments: bytes = b"",
        data_size: int | None = None,
        command_id: int | None = None,
    ) -> bytes:
        return RazerReport(
            command_class=request.command_class,
            command_id=request.command_id if command_id is None else command_id,
            data_size=request.data_size if data_size is None else data_size,
            arguments=arguments,
            transaction_id=request.transaction_id,
            status=status,
            remaining_packets=0,
        ).pack()


# --- Driving the fake through the real usbfs/EP0 transport --------------------


def usbfs_ioctl(bootloader: FakeBootloader, report_descriptor: bytes | None = None):
    """An `ioctl` that puts `FakeBootloader` behind the real `UsbfsTransport`.

    ⚠ **This is the coverage whose absence hid a whole broken transport.** Until
    the D2 round-trip, every end-to-end test drove the fake as a `Transport`
    directly, so the protocol was exercised and the *framing* never was — and
    razerfw turned out to have no way at all to reach a bootloader-mode device.
    503 tests were green throughout. Routing the same state machine through the
    real control-transfer path means the struct packing, the `wValue`, and the
    90-versus-91-byte question are under test rather than assumed.

    It still cannot catch an error in the RE, and it is still not a wire. The
    framing it accepts is the framing razerfw believes in.
    """
    import ctypes
    import struct

    from razerfw.transport import usbfs

    default_descriptor = bytes(
        [0x06, 0x00, 0xFF, 0x09, 0x02, 0x15, 0x00, 0x25, 0x01,
         0x75, 0x08, 0x95, 0x5A, 0xB1, 0x01, 0xC0]
    )
    descriptor = default_descriptor if report_descriptor is None else report_descriptor

    def handler(_fd, request, argument):
        if request in (usbfs.USBDEVFS_CLAIMINTERFACE, usbfs.USBDEVFS_RELEASEINTERFACE):
            return 0
        assert request == usbfs.USBDEVFS_CONTROL, f"unexpected ioctl {request:#x}"

        rtype, req, value, _index, length, _timeout, pointer = struct.unpack(
            "BBHHHIP", bytes(argument)
        )
        if rtype == 0x21 and req == 0x09:  # SET_REPORT (Feature)
            assert value == 0x0300, f"wValue must be Feature/id 0, got {value:#06x}"
            bootloader.send_feature_report(ctypes.string_at(pointer, length))
            return length
        if rtype == 0xA1 and req == 0x01:  # GET_REPORT (Feature)
            assert value == 0x0300, f"wValue must be Feature/id 0, got {value:#06x}"
            reply = bootloader.get_feature_report()
            ctypes.memmove(pointer, reply, min(len(reply), length))
            return len(reply)
        if rtype == 0x81 and req == 0x06:  # GET_DESCRIPTOR (report)
            ctypes.memmove(pointer, descriptor, min(len(descriptor), length))
            return len(descriptor)
        raise AssertionError(
            f"a Razer bootloader speaks no request {rtype:#04x}/{req:#04x}"
        )

    return handler
