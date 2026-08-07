"""Razer's DFU (bootloader-mode) protocol, as spoken by the Ornata V3 X.

Reversed statically from `FWUpdaterDLL.dll`; see
`docs/re/ornata-v3-x-updater.md`, "The flash protocol". **No byte here has been
observed on a wire.** The flash core is byte-identical between Razer's 2022 and
2025 builds, so `docs/re/razer-mouse-flash-protocol.md` is the reference for
anything this module does not restate.

Application mode and bootloader mode share the same 91-byte feature-report
framing and differ only in `command_class` (`0x00` vs `0x10`) and in the USB
PID. That is why this subclasses `StandardDriver` rather than replacing it: the
version read is unchanged, and only the flash commands are new.

⚠ **This module deliberately cannot enter the bootloader.** `enter_bootloader`
stays `NotImplementedError` here, so that during phase 3b stage 1 there is no
code path in razerfw capable of sending `command_class 0x00 / command_id 0x04`
at all. Recovery ships first precisely so the irreversible command arrives last.
See CLAUDE.md constraint 7.
"""

from __future__ import annotations

from razerfw.drivers.base import DriverError
from razerfw.drivers.standard import StandardDriver
from razerfw.transport.base import TransportError
from razerfw.transport.report import RazerReport, describe_status

#: Bootloader/DFU command class. Application commands are `0x00`.
COMMAND_CLASS_DFU = 0x10

COMMAND_ID_ERASE = 0x01
COMMAND_ID_PROGRAM = 0x02
COMMAND_ID_VERIFY = 0x83
COMMAND_ID_EXIT = 0x05
COMMAND_ID_IDENTIFY = 0x80

#: Every DFU command in the vendor DLL is sent at transaction id `0x00` -- left
#: there by its `memset`, never written. This is NOT the index's
#: `transaction_id`, which describes the *version read* and is `0xff` for this
#: family. Conflating the two would put the wrong byte on the wire.
DFU_TRANSACTION_ID = 0x00

_STATUS_SUCCESSFUL = 0x02

#: `DFUProgram` may be answered with this id instead of its own, provided no
#: packets remain. New in the 2025 transport helper -- 2022 rejected any
#: mismatch -- so some device answers a programmed packet this way and Razer
#: added a workaround. Which device, and what `0x06` means, is unknown. Matching
#: strictly on command_id would poll until the retry budget ran out.
_COMMAND_ID_PROGRAM_ACK = 0x06

#: The vendor's `PACKLEN`. Chunks larger than this have no defined encoding --
#: `arguments[0]` is a single length byte and the 91-byte report has room for
#: 5 + 64 argument bytes with the framing intact.
PACKET_LENGTH = 64


def _echoes_request(response: RazerReport, command_id: int) -> bool:
    """Does this reply answer the command we sent?

    Mirrors the vendor transact helper's matcher, including its one escape
    hatch. Everything must echo exactly, except that a `DFUProgram` (`0x02`) may
    be answered `0x06` when `remaining_packets == 0`.
    """
    if response.command_class != COMMAND_CLASS_DFU:
        return False
    if response.command_id == command_id:
        return True
    return (
        command_id == COMMAND_ID_PROGRAM
        and response.command_id == _COMMAND_ID_PROGRAM_ACK
        and response.remaining_packets == 0
    )


class OrnataDriver(StandardDriver):
    #: Vendor `delaytime` for the DFU commands, in seconds (2 ms).
    _DFU_DELAY_S = 0.002

    def _dfu_transact(
        self,
        command_id: int,
        data_size: int,
        arguments: bytes = b"",
    ) -> RazerReport:
        """Send one DFU command and return the validated reply."""
        request = RazerReport(
            command_class=COMMAND_CLASS_DFU,
            command_id=command_id,
            data_size=data_size,
            arguments=arguments,
            transaction_id=DFU_TRANSACTION_ID,
        )
        try:
            self.transport.send_feature_report(request.pack())
            self._sleep(self._DFU_DELAY_S)
            raw = self.transport.get_feature_report()
        except TransportError as exc:
            raise DriverError(str(exc)) from exc

        response = RazerReport.unpack(raw)
        if not _echoes_request(response, command_id):
            raise DriverError(
                "response does not echo the request command "
                f"({response.command_class:#04x}/{response.command_id:#04x}), "
                f"expected {COMMAND_CLASS_DFU:#04x}/{command_id:#04x}"
            )
        if response.status != _STATUS_SUCCESSFUL:
            raise DriverError(
                f"device returned status {response.status:#04x} "
                f"({describe_status(response.status)}), expected {_STATUS_SUCCESSFUL:#04x}"
            )
        return response

    def erase(self, start: int, end: int) -> None:
        """Erase the flash region [start, end). Addresses are big-endian 32-bit."""
        arguments = start.to_bytes(4, "big") + end.to_bytes(4, "big")
        self._dfu_transact(COMMAND_ID_ERASE, data_size=8, arguments=arguments)

    def identify_bootloader(self) -> int:
        """Return the *application* PID this bootloader reports for itself.

        The only identification a `blver 2.0` bootloader offers: there is no
        version to read, because `GetBLFWVERInBootloader` sends nothing on this
        path and can never satisfy its own caller. A flasher must check this
        against the index entry before writing anything.
        """
        response = self._dfu_transact(COMMAND_ID_IDENTIFY, data_size=9)
        return (response.arguments[7] << 8) | response.arguments[8]

    def program(self, address: int, chunk: bytes) -> None:
        """Program one chunk at `address`.

        `data_size` is the literal `8` the vendor sends, not the true argument
        count -- see the module docs and the test for why that is deliberate.
        """
        if len(chunk) > PACKET_LENGTH:
            raise ValueError(
                f"chunk is {len(chunk)} bytes, above the vendor packet length "
                f"of {PACKET_LENGTH}"
            )
        arguments = bytes([len(chunk)]) + address.to_bytes(4, "big") + chunk
        self._dfu_transact(COMMAND_ID_PROGRAM, data_size=8, arguments=arguments)

    def verify_region(self, address: int, length: int) -> bytes:
        """Read back `length` bytes from `address`.

        Named `verify_region` rather than `verify` because `RazerDriver.verify`
        is the whole-image predicate; this is the single-chunk read-back it will
        be built from.

        ⚠ The read-back length is **ours**, not the device's. Razer's DLL copies
        `arguments[0]` bytes -- a device-supplied byte, so up to 255 -- out of a
        91-byte stack frame and into a buffer its managed caller sized at 64.
        That overruns both. We ignore the echoed length entirely.
        """
        if length > PACKET_LENGTH:
            raise ValueError(
                f"length is {length} bytes, above the vendor packet length "
                f"of {PACKET_LENGTH}"
            )
        arguments = bytes([length]) + address.to_bytes(4, "big")
        response = self._dfu_transact(COMMAND_ID_VERIFY, data_size=5, arguments=arguments)
        return response.arguments[5 : 5 + length]

    def exit_bootloader(self) -> None:
        """Leave bootloader mode and jump to the application firmware.

        **Never raises.** The device reboots as it processes this and cannot
        answer -- which is why the vendor polls exactly once here. Treating the
        silence, or a garbage reply from a half-rebooted device, as a failure
        would report a successful flash as failed and invite a retry that erases
        working firmware. Success is judged by re-enumeration, in
        `core/bootloader.py`, never by this call.
        """
        request = RazerReport(
            command_class=COMMAND_CLASS_DFU,
            command_id=COMMAND_ID_EXIT,
            data_size=0,
            transaction_id=DFU_TRANSACTION_ID,
        )
        try:
            self.transport.send_feature_report(request.pack())
            self._sleep(self._DFU_DELAY_S)
            self.transport.get_feature_report()
        except TransportError:
            pass
