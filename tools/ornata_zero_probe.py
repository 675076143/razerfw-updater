#!/usr/bin/env python3
"""Discriminate the cause of OpenRazer's bogus `v0.0` reads on the Ornata V3 X.

READ-ONLY. The only command this script can emit is the firmware-version query,
`command_class 0x00` / `command_id 0x81`, transaction id `0xff` -- the same one
OpenRazer's `razer_attr_read_firmware_version` sends. That is asserted below so
the restriction is auditable rather than merely intended. It sends no
bootloader-entry, erase, write or reset command (CLAUDE.md constraint 7).

Needs root only because the Ornata's hidraw nodes are `root:root 0600` -- a
keyboard gets no uaccess ACL. Run it as:

    sudo ./.venv/bin/python tools/ornata_zero_probe.py

Background: OpenRazer's `firmware_version` returns `v0.0` on roughly a quarter
of reads while razerfw's own direct read was 20/20 clean (docs/known-issues.md).
The two paths differ in two ways, and this is a 2x2 factorial over exactly those
two variables:

  * interface -- OpenRazer's `razer_get_report_params` has no case for
    `0x02a2`, so it takes `default:` and addresses **interface 1**; razerfw's
    descriptor-based detection picks **interface 2**.
  * wait -- OpenRazer waits `RAZER_BLACKWIDOW_CHROMA_WAIT_US` (600 us) between
    the SET and the GET; `StandardDriver._DELAY_S` waits 31 ms.

It also dumps the *raw* response header rather than a rendered version string,
which OpenRazer never does. That matters: `razer_send_payload` treats
`RAZER_CMD_BUSY` (0x01) as success and never inspects `data_size`, so a
well-formed reply carrying no payload renders as `v0.0` with no warning
anywhere. razerfw's `StandardDriver` rejects both, which may be the whole story.
"""

from __future__ import annotations

import argparse
import collections
import re
import subprocess
import sys
import time
from pathlib import Path

# Allow running from a checkout without installing.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from razerfw.transport.hidraw import HidrawTransport  # noqa: E402
from razerfw.transport.report import RazerReport  # noqa: E402

COMMAND_CLASS = 0x00
COMMAND_ID = 0x81
DATA_SIZE = 0x02
TRANSACTION_ID = 0xFF

#: Every condition this script may exercise, as (label, hidraw node, wait
#: seconds). Interface numbers are checked against sysfs at runtime rather than
#: assumed from the node number, which moves on re-enumeration.
CONDITIONS = [
    ("if2 @ 31ms   (razerfw)", "/dev/hidraw9", 0.031),
    ("if2 @ 600us", "/dev/hidraw9", 0.0006),
    ("if1 @ 31ms", "/dev/hidraw8", 0.031),
    ("if1 @ 600us  (OpenRazer)", "/dev/hidraw8", 0.0006),
]


#: A USB interface directory, e.g. `1-8:1.2` -- bus-port:config.interface. The
#: pattern has to be this specific: a plain "contains a colon and one dot" test
#: also matches the PCI component `0000:00:14.0` earlier in the same path, and
#: silently reports every node as interface 0.
_USB_INTERFACE = re.compile(r"^\d+-[\d.]+:\d+\.(\d+)$")


def interface_of(node: str) -> str:
    """Return the USB interface number backing a hidraw node, from sysfs."""
    target = Path(f"/sys/class/hidraw/{Path(node).name}/device").resolve()
    for part in target.parts:
        match = _USB_INTERFACE.match(part)
        if match:
            return match.group(1)
    return "?"


def probe_once(node: str, wait_s: float) -> tuple[int, int, int, int, int, int] | None:
    """Send one version query and return the raw response header fields."""
    request = RazerReport(
        command_class=COMMAND_CLASS,
        command_id=COMMAND_ID,
        data_size=DATA_SIZE,
        transaction_id=TRANSACTION_ID,
    )
    # Auditable guarantee: this script cannot emit anything but the read.
    assert (request.command_class, request.command_id) == (0x00, 0x81)

    try:
        with HidrawTransport(Path(node)) as transport:
            transport.send_feature_report(request.pack())
            time.sleep(wait_s)
            raw = transport.get_feature_report()
    except Exception as exc:  # noqa: BLE001 - a failure is data, not a crash
        print(f"    transport error: {exc}", file=sys.stderr)
        return None

    response = RazerReport.unpack(raw)
    return (
        response.status,
        response.transaction_id,
        response.remaining_packets,
        response.data_size,
        response.arguments[0],
        response.arguments[1],
    )


def daemon_state() -> str:
    # Not `pgrep -x`: the kernel truncates comm to 15 characters, so the
    # process shows up as "openrazer-daemo" and an exact-name match misses it.
    running = subprocess.run(
        ["pgrep", "-f", "openrazer-daemon"], capture_output=True, text=True
    )
    return "running" if running.returncode == 0 else "stopped"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-n", "--samples", type=int, default=40)
    args = parser.parse_args()

    print(f"openrazer-daemon: {daemon_state()}")
    for label, node, _ in CONDITIONS:
        print(f"{label:26s} -> {node} = interface {interface_of(node)}")
    print()

    # Round-robin rather than block-by-block, so any drift over the run
    # (thermal, daemon polling phase) hits every condition equally.
    tallies: dict[str, collections.Counter] = {
        label: collections.Counter() for label, _, _ in CONDITIONS
    }
    errors: dict[str, int] = {label: 0 for label, _, _ in CONDITIONS}

    for _ in range(args.samples):
        for label, node, wait_s in CONDITIONS:
            result = probe_once(node, wait_s)
            if result is None:
                errors[label] += 1
                continue
            status, tid, remaining, data_size, arg0, arg1 = result
            key = (
                f"status={status:#04x} tid={tid:#04x} remaining={remaining} "
                f"data_size={data_size} args[0:2]={arg0:02x} {arg1:02x} "
                f"-> v{arg0}.{arg1}"
            )
            tallies[label][key] += 1

    print(f"n = {args.samples} per condition, round-robin\n")
    for label, _, _ in CONDITIONS:
        print(f"--- {label} ---")
        if errors[label]:
            print(f"    {errors[label]:3d}x transport error")
        for key, count in tallies[label].most_common():
            print(f"    {count:3d}x {key}")
        print()

    return 0


if __name__ == "__main__":
    sys.exit(main())
