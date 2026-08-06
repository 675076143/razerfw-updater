"""Driver for Razer headsets (Kraken / BlackShark families).

Reads firmware with OpenRazer's razer_kraken_request_report, not the standard
90-byte command report: an output report to EEPROM address 0x0030, a 25 ms wait,
then an input report whose bytes [1]/[2] are the 2-byte BCD version. See
docs/hardware-notes.md and transport/kraken_report.py.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError, RazerDriver
from razerfw.transport import kraken_report
from razerfw.transport.base import Transport, TransportError


class KrakenDriver(RazerDriver):
    #: Delay after the output report before reading the response (OpenRazer msleep(25)).
    _DELAY_S = 0.025
    #: Generous upper bound for the input report to arrive.
    _READ_TIMEOUT_S = 1.0
    #: Bytes to request from the input report (response struct is 37 bytes).
    _RESPONSE_SIZE = 37

    def __init__(
        self,
        transport: Transport,
        transaction_id: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(transport, transaction_id)
        self._sleep = sleep

    def read_version(self) -> Version:
        try:
            self.transport.send_output_report(kraken_report.build_firmware_request())
            self._sleep(self._DELAY_S)
            raw = self.transport.read_input_report(self._RESPONSE_SIZE, self._READ_TIMEOUT_S)
        except TransportError as exc:
            raise DriverError(str(exc)) from exc

        try:
            major, minor = kraken_report.firmware_bytes(raw)
        except ValueError as exc:
            raise DriverError(str(exc)) from exc

        parsed = Version.parse(f"{major:x}.{minor:x}")
        if parsed is None:
            raise DriverError(f"could not parse version from bytes {major:#x}, {minor:#x}")
        return parsed
