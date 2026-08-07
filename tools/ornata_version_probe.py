#!/usr/bin/env python3
"""Do razerfw and Razer's own updater read the same firmware version field?

READ-ONLY. Settles **R3** in `docs/re/ornata-conformance-review.md`.

    sudo ./.venv/bin/python tools/ornata_version_probe.py

## Why this matters

`razerfw update` decides whether to flash by comparing the version it reads off
the device against the index. Three different readers read this keyboard's
version three different ways, and **razerfw uses none of the ones Razer uses**:

| reader | class/id | `data_size` | transaction id |
|---|:--:|:--:|:--:|
| Razer's keyboard updater (`GetFWVersion`, devtype 2) | `0x00`/**`0x87`** | 8 | `0x00` |
| Razer's mouse updater (devtype 4) | `0x00`/`0x93` | 8 | `0x00` |
| OpenRazer, and razerfw's `StandardDriver` | `0x00`/`0x81` | **2** | `0xff` |

The device reads **`2.0`** over `0x81`. The index's target is **`2.01.00`**. So
`check` says "outdated" and `update` would flash.

⚠ **But `0x81` returns only two bytes.** If `0x87` returns `02 01 00`, this
keyboard is *already* on 2.01.00 and the two-byte read has been silently
dropping the patch byte — in which case `update` would erase and rewrite a
device that needed nothing, which is the unsafe direction and completely silent.

The equivalent probe on the DeathAdder receiver came out the reassuring way:
`0x93` returned `01 00 07` and `0x81` returned `01 00`, so the shared bytes
agreed and the 2-byte read was the same field with the patch byte dropped
(`docs/known-issues.md`). This checks whether the keyboard behaves the same. The
analogy is strong but it is an analogy: different command id, different device
family, different firmware.

## Why this is safe

Both commands are **reads**. They send no arguments and only fetch bytes.

- `0x87` is confirmed in the disassembly as `GetFWVersion`'s non-devtype-4
  branch: `data_size 8`, **no arguments populated**, and the response handler
  copies `arguments[0..7]` into the caller's buffer
  (`docs/re/razer-mouse-flash-protocol.md`, "Command reference").
- Structurally too: Razer sets the high bit on "get" command ids (`0x81`,
  `0x83`, `0x87`, `0x93`) and leaves it clear on "set" ones (`0x04` enter
  bootloader, `0x0b` reset). `0x87` has it set.

This script cannot emit anything else — `_check_read_only` asserts it per
report, so the restriction is auditable rather than merely intended. It sends no
bootloader-entry, erase, write or reset command, and therefore does not touch
CLAUDE.md constraint 7.

Root is needed only because the Ornata's hidraw nodes are `root:root 0600` — a
keyboard gets no uaccess ACL.
"""

from __future__ import annotations

import argparse
import collections
import subprocess
import sys
import time
from pathlib import Path

# Allow running from a checkout without installing.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from razerfw.core.detect import detect_devices  # noqa: E402
from razerfw.transport.hidraw import HidrawTransport  # noqa: E402
from razerfw.transport.report import RazerReport, describe_status  # noqa: E402

#: The only two command ids this script may emit. Both are reads.
_ALLOWED_READS = {0x81, 0x87}

#: 31 ms, razerfw's `StandardDriver._DELAY_S`, for every condition. The vendor
#: asks for 20 ms on `0x87` and OpenRazer uses 600 us on `0x81`; using the
#: longest for both keeps `RAZER_CMD_BUSY` out of the comparison. This probe is
#: about *which field*, not about timing -- that was settled separately by
#: `ornata_zero_probe.py`, which found this device needs >= 2 ms.
WAIT_S = 0.031

#: (label, command_id, data_size, transaction_id)
CONDITIONS = [
    ("0x81 ds2 tid ff  (razerfw, OpenRazer)", 0x81, 0x02, 0xFF),
    ("0x87 ds8 tid 00  (Razer's updater)", 0x87, 0x08, 0x00),
    # The mouse probe found 0x93 answered identically at tid 0x00 and 0x1f, so
    # that firmware seems not to validate the transaction id. Worth one column
    # here: it is free, and it is weak evidence toward R4.
    ("0x87 ds8 tid ff  (tid sensitivity)", 0x87, 0x08, 0xFF),
]


def _check_read_only(request: RazerReport) -> None:
    """Auditable guarantee: this script can only ever emit a version read."""
    assert request.command_class == 0x00, "only application-class reads"
    assert request.command_id in _ALLOWED_READS, (
        f"command id {request.command_id:#04x} is not one of the two reads this "
        "script is permitted to send"
    )
    assert not any(request.arguments), "a version read populates no arguments"


def probe_once(node: Path, command_id: int, data_size: int, transaction_id: int):
    """Send one version read and return the raw response, or None."""
    request = RazerReport(
        command_class=0x00,
        command_id=command_id,
        data_size=data_size,
        transaction_id=transaction_id,
    )
    _check_read_only(request)

    try:
        with HidrawTransport(node) as transport:
            transport.send_feature_report(request.pack())
            time.sleep(WAIT_S)
            raw = transport.get_feature_report()
    except Exception as exc:  # noqa: BLE001 - a failure is data, not a crash
        print(f"    transport error: {exc}", file=sys.stderr)
        return None
    return RazerReport.unpack(raw)


def daemon_state() -> str:
    # Not `pgrep -x`: the kernel truncates comm to 15 characters, so the process
    # shows up as "openrazer-daemo" and an exact-name match misses it.
    result = subprocess.run(
        ["pgrep", "-f", "openrazer-daemon"], capture_output=True, text=True
    )
    return "running" if result.returncode == 0 else "stopped"


def find_keyboard(override: str | None) -> Path | None:
    """Locate the Ornata's control interface, by descriptor and not by node number."""
    if override:
        return Path(override)
    for device in detect_devices():
        if device.usb_id == "1532:02a2":
            if not device.control_verified:
                print(
                    f"refusing {device.hidraw_path}: the control interface was "
                    "guessed, not identified from its report descriptor",
                    file=sys.stderr,
                )
                return None
            return device.hidraw_path
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-n", "--samples", type=int, default=20)
    parser.add_argument("--node", help="override the hidraw node (normally detected)")
    args = parser.parse_args()

    node = find_keyboard(args.node)
    if node is None:
        print("no Ornata V3 X (1532:02a2) with a verified control interface found",
              file=sys.stderr)
        return 1

    print(f"node: {node}    openrazer-daemon: {daemon_state()}    wait: {WAIT_S * 1e3:g} ms")
    print(f"n = {args.samples} per condition, round-robin\n")

    # Round-robin rather than block-by-block, so any drift over the run hits
    # every condition equally.
    seen: dict[str, collections.Counter] = {label: collections.Counter() for label, *_ in CONDITIONS}
    for _ in range(args.samples):
        for label, command_id, data_size, transaction_id in CONDITIONS:
            response = probe_once(node, command_id, data_size, transaction_id)
            if response is None:
                seen[label]["transport error"] += 1
                continue
            if response.status != 0x02:
                seen[label][f"status {response.status:#04x} "
                            f"({describe_status(response.status)})"] += 1
                continue
            payload = response.arguments[:8].hex(" ")
            seen[label][f"ds={response.data_size} args={payload}"] += 1

    for label, *_ in CONDITIONS:
        print(label)
        for answer, count in seen[label].most_common():
            print(f"    {count:>4}x  {answer}")
        print()

    print("What to look for:")
    print("  * do 0x87's first two argument bytes match 0x81's two?")
    print("      same    -> same field, 0x81 just drops the tail. 2.0 < 2.01.00")
    print("                 stands, and `update` is right to want to flash.")
    print("      differ  -> razerfw is reading a different field from the one")
    print("                 Razer's updater compares against. Stop; the version")
    print("                 gate is wrong and the index target may be too.")
    print("  * if 0x87 returns `02 01 00`, this keyboard is ALREADY on 2.01.00")
    print("    and `update` would flash a device that needs nothing.")
    print("  * do the two tid columns agree? If so this firmware does not")
    print("    validate the transaction id on reads (weak evidence for R4).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
