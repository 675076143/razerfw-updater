#!/usr/bin/env python3
"""Determine which Razer transaction ID a device accepts.

READ-ONLY. Sends only firmware-version queries (class 0x00, command 0x81).
Does not write firmware and cannot brick a device.

Usage: python tools/probe_transaction_id.py [/dev/hidrawN]
"""

import sys
from pathlib import Path

from razerfw.core.detect import detect_devices
from razerfw.drivers.kraken import CANDIDATE_TRANSACTION_IDS, KrakenDriver
from razerfw.transport.hidraw import HidrawTransport

# Versions that parse fine but almost certainly mean the device echoed an empty
# or saturated buffer rather than a real answer — a wrong transaction_id can
# still yield a status byte that passes validation.
_SUSPICIOUS = {"0.00", "255.255"}


def main() -> int:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        devices = detect_devices()
        if len(devices) != 1:
            print(f"expected exactly one Razer device, found {len(devices)}", file=sys.stderr)
            return 1
        path = devices[0].hidraw_path

    print(f"probing {path} (read-only)")
    print(
        "note: if the OpenRazer daemon is running it polls this device concurrently, "
        "which can corrupt a probe read. If results look inconsistent between runs, "
        "stop it first (`sudo systemctl stop openrazer-daemon` or kill the user unit) "
        "and re-run.\n"
    )
    for candidate in CANDIDATE_TRANSACTION_IDS:
        try:
            with HidrawTransport(path) as transport:
                driver = KrakenDriver(transport)
                driver.transaction_id = candidate
                version = driver.read_version()
            flag = "  <-- SUSPICIOUS, likely not a real answer" if str(version) in _SUSPICIOUS else ""
            print(f"  0x{candidate:02X}  ->  OK, firmware {version}{flag}")
        except Exception as exc:  # noqa: BLE001 - a probe reports every failure verbatim
            print(f"  0x{candidate:02X}  ->  {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
