#!/usr/bin/env python3
"""Distil a usbmon capture.pcapng into a firmware-scrubbed golden-trace fixture.

Runs tshark to a stable field list, parses transfers, applies a firmware
redaction rule, and writes a golden trace via razerfw.transport.golden_trace.
The capture stays outside the repo; only the scrubbed fixture is committed.

    python tools/scrub_capture.py CAPTURE.pcapng OUT.json \\
        --device "1532:0576 -> bootloader" --description "flash 1.0 -> 1.3.3" \\
        --redact-min-bytes 256          # OR --redact-index 42:8137
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from razerfw.transport.golden_trace import (  # noqa: E402
    GoldenTrace,
    dump_golden_trace,
    scrub_transfers,
)

_DIRECTION = {"0": "OUT", "1": "IN"}
_TYPE = {"0x00": "isochronous", "0x01": "interrupt", "0x02": "control", "0x03": "bulk"}
_FIELDS = [
    "usb.endpoint_address.direction", "usb.transfer_type",
    "usb.bmRequestType", "usb.setup.bRequest", "usb.setup.wValue",
    "usb.setup.wIndex", "usb.setup.wLength", "usb.capdata",
]


def parse_tshark_fields(text: str) -> list[dict]:
    """Parse `tshark -T fields -E separator='|'` lines into raw transfer dicts."""
    transfers: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        cols = line.split("|")
        cols += [""] * (8 - len(cols))
        direction, ttype, brt, breq, wval, widx, wlen, capdata = cols[:8]
        setup = None
        if brt:  # a control transfer carries setup fields
            setup = {"bmRequestType": brt, "bRequest": breq,
                     "wValue": wval, "wIndex": widx, "wLength": wlen}
        data = bytes.fromhex(capdata.replace(":", "")) if capdata else b""
        transfers.append({
            "dir": _DIRECTION.get(direction, "OUT"),
            "transfer_type": _TYPE.get(ttype, ttype or "unknown"),
            "setup": setup,
            "data": data,
        })
    return transfers


def run_tshark(capture: Path) -> str:
    args = ["tshark", "-r", str(capture), "-Y", "usb", "-T", "fields"]
    for field in _FIELDS:
        args += ["-e", field]
    args += ["-E", "separator=|", "-E", "occurrence=f"]
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def build_rule(args) -> "callable":
    if args.redact_index:
        lo, hi = (int(x) for x in args.redact_index.split(":"))
        return lambda t, i: lo <= i < hi
    threshold = args.redact_min_bytes
    return lambda t, i: t["dir"] == "OUT" and len(t["data"]) > threshold


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("capture", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--device", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--redact-min-bytes", type=int, default=256)
    p.add_argument("--redact-index", default=None, help="LO:HI transfer index range to redact")
    args = p.parse_args()

    transfers = parse_tshark_fields(run_tshark(args.capture))
    scrubbed = scrub_transfers(transfers, is_firmware=build_rule(args))
    trace = GoldenTrace(device=args.device, description=args.description, transfers=tuple(scrubbed))
    dump_golden_trace(trace, args.out)
    redacted = sum(t.firmware_chunk.length for t in scrubbed if t.firmware_chunk)
    print(f"wrote {args.out}: {len(scrubbed)} transfers, {redacted} firmware bytes redacted")


if __name__ == "__main__":
    main()
