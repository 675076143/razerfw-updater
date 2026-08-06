"""Driver for device families that speak Razer's standard 90-byte report.

Mice, keyboards, and most non-Kraken devices answer command_class 0x00 /
command_id 0x81 with the running firmware version in the first two argument
bytes. Families differ only in the transaction ID they expect (0x1f / 0x3f /
0xff), which the index supplies per device -- so a new standard-protocol device
is an index entry with no code change. See docs/hardware-notes.md.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError, RazerDriver
from razerfw.transport.base import Transport, TransportError
from razerfw.transport.report import RazerReport

_COMMAND_CLASS = 0x00
_COMMAND_ID = 0x81
_DATA_SIZE = 0x02
#: OpenRazer's RAZER_CMD_SUCCESSFUL.
_STATUS_SUCCESSFUL = 0x02


class StandardDriver(RazerDriver):
    #: Wait between SET_FEATURE and GET_FEATURE. OpenRazer uses 600us for wired
    #: devices but 31ms for the newer wireless receivers (this device among
    #: them). We always use the longer wait: a one-shot CLI read has no latency
    #: budget worth defending, and reading a slow receiver too early returns a
    #: stale buffer that looks like a protocol error.
    _DELAY_S = 0.031

    def __init__(
        self,
        transport: Transport,
        transaction_id: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(transport, transaction_id)
        self._sleep = sleep

    def read_version(self) -> Version:
        request = RazerReport(
            command_class=_COMMAND_CLASS,
            command_id=_COMMAND_ID,
            data_size=_DATA_SIZE,
            transaction_id=self.transaction_id,
        )
        try:
            self.transport.send_feature_report(request.pack())
            self._sleep(self._DELAY_S)
            raw = self.transport.get_feature_report()
        except TransportError as exc:
            raise DriverError(str(exc)) from exc

        try:
            response = RazerReport.unpack(raw)
        except ValueError as exc:
            raise DriverError(str(exc)) from exc

        if response.status != _STATUS_SUCCESSFUL:
            raise DriverError(
                f"device returned status {response.status:#04x}, "
                f"expected {_STATUS_SUCCESSFUL:#04x}"
            )
        if (response.command_class, response.command_id) != (_COMMAND_CLASS, _COMMAND_ID):
            raise DriverError(
                "response does not echo the request command "
                f"({response.command_class:#04x}/{response.command_id:#04x})"
            )

        major, minor = response.arguments[0], response.arguments[1]
        parsed = Version.parse(f"{major}.{minor}")
        if parsed is None:
            raise DriverError(f"could not parse version from bytes {major}, {minor}")
        return parsed
