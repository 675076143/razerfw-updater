"""Driver for Razer headsets (Kraken / BlackShark families)."""

from __future__ import annotations

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError, RazerDriver
from razerfw.transport.report import RazerReport, checksum

_CLASS_STANDARD = 0x00
_CMD_GET_FIRMWARE_VERSION = 0x81

#: Device reported success. OpenRazer treats 0x02 as OK for a read response.
_STATUS_OK = 0x02

#: Candidate transaction IDs, tried in order by tools/probe_transaction_id.py.
CANDIDATE_TRANSACTION_IDS = (0x1F, 0xFF, 0x3F, 0x08)


class KrakenDriver(RazerDriver):
    #: Provisional. Confirm against real hardware — see Task 12.
    transaction_id = 0x1F

    def read_version(self) -> Version:
        request = RazerReport(
            command_class=_CLASS_STANDARD,
            command_id=_CMD_GET_FIRMWARE_VERSION,
            data_size=0x02,
            transaction_id=self.transaction_id,
        )
        self.transport.send_feature_report(request.pack())
        raw = self.transport.get_feature_report()

        if len(raw) != 90:
            raise DriverError(f"expected a 90-byte response, got {len(raw)} bytes")
        if raw[88] != checksum(raw):
            raise DriverError("response failed checksum validation")

        reply = RazerReport.unpack(raw)
        if reply.status != _STATUS_OK:
            raise DriverError(
                f"device returned status 0x{reply.status:02x}, expected 0x{_STATUS_OK:02x}"
            )

        major, minor = reply.arguments[0], reply.arguments[1]
        parsed = Version.parse(f"{major}.{minor:02d}")
        if parsed is None:
            raise DriverError(f"could not parse version from bytes {major}, {minor}")
        return parsed
