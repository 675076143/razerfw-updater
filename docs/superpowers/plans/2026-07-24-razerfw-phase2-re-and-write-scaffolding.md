# razerfw Phase 2 — RE Loop, Read-Path Completion, and No-Write Flash Scaffolding

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Finish the read path, build the firmware-acquisition path (`fetch`/`extract`), build every protocol-independent piece of the write path (safety gates, daemon lifecycle, `update`/`recover` as `--dry-run` only), reverse-engineer the flash protocol statically, and land a real BlackShark index entry — all without ever writing firmware to hardware.

**Architecture:** Extends the phase-1 six-layer package. Reads become a three-source cascade (D-Bus → OpenRazer sysfs → direct device read) ordered by CLAUDE.md constraint 6. A new `fetch/` layer downloads and verifies firmware. `core/preflight.py`, `openrazer/daemon.py`, and a lockfile express the write-path safety machinery. Every external process (`busctl`, `7z`, `systemctl`) goes through an injectable runner so no test spawns a process, mirroring how `FakeTransport` isolates the driver layer.

**Tech Stack:** Python 3.11+, `pytest`, `PyYAML`, stdlib only for new code (`json`, `subprocess`, `urllib.request`, `hashlib`, `select`, `os`, `fcntl`). External CLI tools shelled out to: `busctl` (systemd), `7z`/`innoextract`, `systemctl`. Decompilation tools (`dotnet`/`ilspycmd`) for the RE task only.

**Spec:** `docs/superpowers/specs/2026-07-24-razerfw-phase2-design.md`

---

## Safety notes for the implementing engineer

Read these before running anything against hardware.

1. **No task in this plan writes firmware.** The flash methods stay `NotImplementedError` and a test pins that. If you find yourself writing a flash routine, you are outside this plan — stop.
2. The test device is a **Razer BlackShark V3 Pro** (`1532:0576` on the USB cable, `1532:0577` on the wireless dongle) at `/dev/hidraw6`, and it is **the maintainer's daily-driver headset.** The only hardware action in this plan is Task 4's **read-only** firmware read. Do not run anything else against it.
3. Task 4's direct read opens the hidraw node read-write to send an output report (a HID quirk — even a read needs it). It is the same read OpenRazer performs routinely; it does not write firmware. Until the udev rule ships (phase 3), it needs `sudo` or `openrazer` group membership.
4. The OpenRazer daemon is currently `inactive` on the dev machine. If it is running when you validate Task 4, its polling can race your read; that only affects Task 4's manual step, not the deterministic tests.

---

## File Structure

| Path | Responsibility |
|---|---|
| `src/razerfw/transport/kraken_report.py` | **New.** Framing for OpenRazer's `razer_kraken_request_report` |
| `src/razerfw/transport/base.py` | Add `send_output_report`/`read_input_report` to `Transport` + `FakeTransport` |
| `src/razerfw/transport/hidraw.py` | Add output-write + timed input-read |
| `src/razerfw/drivers/kraken.py` | Rewrite `read_version()` to the real Kraken protocol |
| `src/razerfw/openrazer/version.py` | **New.** Shared `parse_openrazer_version` (strip `v`, parse) |
| `src/razerfw/openrazer/sysfs.py` | Use the shared parser; add `battery_from_sysfs` |
| `src/razerfw/openrazer/dbus.py` | **New.** `getFirmware` via `busctl --json=short`, best-effort |
| `src/razerfw/openrazer/daemon.py` | **New.** Daemon stop/start/status via `systemctl` |
| `src/razerfw/index/schema.py` | Fix known-issue #1; add optional `flash_usb_id` field |
| `src/razerfw/index/devices.yaml` | Set `flash_usb_id`; Task 17 adds a real firmware release |
| `src/razerfw/core/version.py` | Add `Version.padded()` for consistent rendering (known-issue #2) |
| `src/razerfw/core/detect.py` | (unchanged) |
| `src/razerfw/core/session.py` | Three-source `read_version_layered`; `run_extract`; `run_update` |
| `src/razerfw/core/preflight.py` | **New.** Pure safety-gate predicates |
| `src/razerfw/core/lock.py` | **New.** Single-process lockfile |
| `src/razerfw/fetch/download.py` | **New.** Stream `.exe`, incremental sha256, cache |
| `src/razerfw/fetch/extract.py` | **New.** 7z/innoextract unpack + blob verify |
| `src/razerfw/fetch/errors.py` | **New.** `FetchError`/`ChecksumMismatch`/`ExtractError` |
| `src/razerfw/cli/main.py` | Add `extract` (real) and `update`/`recover` (`--dry-run`) |
| `docs/re/blackshark-v3-updater.md` | **New.** Static-RE findings (Task 17) |
| `tests/…` | Mirrors `src/` |

Dependency direction stays one-way: `cli → core → {drivers, index, fetch} → transport`; `openrazer/` is consulted by `core`.

---

### Task 1: Fix known-issue #1 — present-but-null coerces to `"None"`

`index/schema.py`'s `_require_str` treats a key present with a `None` value as present, coercing it to the string `"None"`. Phase 2 verifies blob checksums against the index, so a `sha256: null` that becomes `"None"` would fail every comparison with a message far from the cause. Fix it before any checksum work.

**Files:**
- Modify: `src/razerfw/index/schema.py`
- Test: `tests/index/test_schema.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/index/test_schema.py`:

```python
def test_present_but_null_required_field_is_missing_not_none(tmp_path):
    """`sha256:` with no value must raise 'missing', not coerce to the string 'None'."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        "        sha256:\n        blobs: []\n"
    )
    with pytest.raises(IndexError_, match="missing required field 'sha256'"):
        Index.load(path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/index/test_schema.py::test_present_but_null_required_field_is_missing_not_none -v`
Expected: FAIL — no exception raised, or `sha256` becomes `"None"`.

- [ ] **Step 3: Implement the fix**

In `src/razerfw/index/schema.py`, change `_require_str`'s missing-key guard from:

```python
    if key not in raw:
        raise IndexError_(f"{path}: {context}: missing required field {key!r}")
```

to:

```python
    if key not in raw or raw[key] is None:
        raise IndexError_(f"{path}: {context}: missing required field {key!r}")
```

- [ ] **Step 4: Run the full schema suite**

Run: `.venv/bin/pytest tests/index/test_schema.py -v`
Expected: all pass, including the new test.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/index/schema.py tests/index/test_schema.py
git commit -m "fix: treat present-but-null required index field as missing

A field written as 'sha256:' (null) coerced to the string 'None' instead of
raising 'missing required field'. Phase 2 verifies blob checksums against these
values, so a 'None' checksum would fail every comparison far from its cause.
Resolves known-issue #1."
```

---

### Task 2: Kraken request/response report framing

OpenRazer's `razer_kraken_request_report` (verified against `driver/razerkraken_driver.h` / `.c`): a 37-byte struct `{report_id, destination, length, addr_h, addr_l, arguments[32]}`. The firmware read is `report_id=0x04, destination=0x20, length=0x02, address=0x0030`; the response arrives as an input report whose bytes `[1]`/`[2]` are the 2-byte BCD version.

**Files:**
- Create: `src/razerfw/transport/kraken_report.py`
- Test: `tests/transport/test_kraken_report.py`

- [ ] **Step 1: Write the failing test**

Create `tests/transport/test_kraken_report.py`:

```python
import pytest

from razerfw.transport.kraken_report import (
    REQUEST_SIZE,
    build_firmware_request,
    firmware_bytes,
)


def test_request_is_37_bytes():
    assert len(build_firmware_request()) == REQUEST_SIZE == 37


def test_request_header_matches_openrazer_firmware_read():
    raw = build_firmware_request()
    assert raw[0] == 0x04   # report_id
    assert raw[1] == 0x20   # destination
    assert raw[2] == 0x02   # length
    assert raw[3] == 0x00   # addr_h (0x0030 >> 8)
    assert raw[4] == 0x30   # addr_l (0x0030 & 0xFF)


def test_request_arguments_are_zero_padded():
    assert build_firmware_request()[5:] == bytes(32)


def test_firmware_bytes_reads_indices_1_and_2():
    response = bytes([0x04, 0x01, 0x00]) + bytes(34)
    assert firmware_bytes(response) == (0x01, 0x00)


def test_firmware_bytes_preserves_non_zero_minor():
    response = bytes([0x04, 0x02, 0x05]) + bytes(34)
    assert firmware_bytes(response) == (0x02, 0x05)


@pytest.mark.parametrize("raw", [b"", bytes(1), bytes(2)])
def test_firmware_bytes_rejects_short_response(raw):
    with pytest.raises(ValueError, match="at least 3 bytes"):
        firmware_bytes(raw)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/transport/test_kraken_report.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.transport.kraken_report'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/transport/kraken_report.py`:

```python
"""Framing for OpenRazer's razer_kraken_request_report.

The Kraken / BlackShark family does not use the standard 90-byte command report;
it reads EEPROM addresses with a 37-byte request whose response is pushed back as
an input report. Layout mirrors OpenRazer's `struct razer_kraken_request_report`:

    [0]      report_id
    [1]      destination
    [2]      length
    [3]      addr_h
    [4]      addr_l
    [5:37]   arguments (32 bytes, zero-padded)

Firmware lives at EEPROM address 0x0030 (2 bytes, BCD). See docs/hardware-notes.md.
"""

from __future__ import annotations

REQUEST_SIZE = 37
_ARGUMENTS_SIZE = 32

_REPORT_ID = 0x04
_DESTINATION = 0x20
_FIRMWARE_LENGTH = 0x02
_FIRMWARE_ADDRESS = 0x0030


def build_firmware_request() -> bytes:
    """The 37-byte output report that asks the device for its firmware version."""
    return bytes(
        [
            _REPORT_ID,
            _DESTINATION,
            _FIRMWARE_LENGTH,
            (_FIRMWARE_ADDRESS >> 8) & 0xFF,
            _FIRMWARE_ADDRESS & 0xFF,
        ]
    ) + bytes(_ARGUMENTS_SIZE)


def firmware_bytes(response: bytes) -> tuple[int, int]:
    """Extract (major, minor) from a Kraken firmware response report.

    OpenRazer reads response bytes [1] and [2] (the report id is at [0]).
    """
    if len(response) < 3:
        raise ValueError(f"kraken response must be at least 3 bytes, got {len(response)}")
    return response[1], response[2]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/transport/test_kraken_report.py -v`
Expected: `8 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/transport/kraken_report.py tests/transport/test_kraken_report.py
git commit -m "feat: add Kraken firmware request/response report framing"
```

---

### Task 3: Transport — output report send and timed input read

The Kraken read is an output report (not a feature report), and its response is an input report. Add both to the `Transport` protocol and to `FakeTransport` and `HidrawTransport`.

**Files:**
- Modify: `src/razerfw/transport/base.py`
- Modify: `src/razerfw/transport/hidraw.py`
- Test: `tests/transport/test_base.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/transport/test_base.py`:

```python
def test_records_sent_output_reports():
    transport = FakeTransport(input_reports=[bytes(37)])
    transport.send_output_report(bytes([0x04, 0x20]))
    assert transport.sent_output == [bytes([0x04, 0x20])]


def test_replays_input_reports_in_order():
    first, second = bytes([1]) + bytes(36), bytes([2]) + bytes(36)
    transport = FakeTransport(input_reports=[first, second])
    assert transport.read_input_report(37, 1.0) == first
    assert transport.read_input_report(37, 1.0) == second


def test_read_input_report_raises_when_exhausted():
    transport = FakeTransport(input_reports=[])
    with pytest.raises(TransportError, match="no queued input report"):
        transport.read_input_report(37, 1.0)


def test_fake_transport_still_satisfies_transport_protocol_with_new_methods():
    assert isinstance(FakeTransport(), Transport)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/transport/test_base.py -v`
Expected: FAIL — `FakeTransport` has no `send_output_report` / `input_reports` kwarg.

- [ ] **Step 3: Update `Transport` and `FakeTransport`**

In `src/razerfw/transport/base.py`, extend the protocol:

```python
@runtime_checkable
class Transport(Protocol):
    def send_feature_report(self, payload: bytes) -> None: ...
    def get_feature_report(self) -> bytes: ...
    def send_output_report(self, payload: bytes) -> None: ...
    def read_input_report(self, max_size: int, timeout_s: float) -> bytes: ...
    def close(self) -> None: ...
```

Replace `FakeTransport` with (note `responses` is now optional so existing callers keep working, and `input_reports` is new):

```python
class FakeTransport:
    """In-memory transport for tests. Records sends, replays queued responses."""

    def __init__(
        self,
        responses: list[bytes] | None = None,
        input_reports: list[bytes] | None = None,
    ) -> None:
        self.sent: list[bytes] = []
        self.sent_output: list[bytes] = []
        self._responses = list(responses or [])
        self._input_reports = list(input_reports or [])
        self.closed = False

    def send_feature_report(self, payload: bytes) -> None:
        self.sent.append(payload)

    def get_feature_report(self) -> bytes:
        if not self._responses:
            raise TransportError("no queued response")
        return self._responses.pop(0)

    def send_output_report(self, payload: bytes) -> None:
        self.sent_output.append(payload)

    def read_input_report(self, max_size: int, timeout_s: float) -> bytes:
        if not self._input_reports:
            raise TransportError("no queued input report")
        return self._input_reports.pop(0)

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> FakeTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
```

- [ ] **Step 4: Add the methods to `HidrawTransport`**

In `src/razerfw/transport/hidraw.py`, add `import select` at the top with the other stdlib imports, then add these two methods to `HidrawTransport` (after `get_feature_report`):

```python
    def send_output_report(self, payload: bytes) -> None:
        """Write an OUTPUT report. payload[0] is the report id (e.g. 0x04)."""
        try:
            os.write(self._fd, payload)
        except OSError as exc:
            raise TransportError(f"output write failed on {self.path}: {exc.strerror}") from exc

    def read_input_report(self, max_size: int, timeout_s: float) -> bytes:
        """Read one INPUT report, waiting up to timeout_s for it to arrive."""
        ready, _, _ = select.select([self._fd], [], [], timeout_s)
        if not ready:
            raise TransportError(f"no input report from {self.path} within {timeout_s}s")
        try:
            return os.read(self._fd, max_size)
        except OSError as exc:
            raise TransportError(f"input read failed on {self.path}: {exc.strerror}") from exc
```

- [ ] **Step 5: Run the transport suite**

Run: `.venv/bin/pytest tests/transport/ -v`
Expected: all pass. (Existing `FakeTransport(responses=[...])` calls still work; `test_fake_transport_satisfies_transport_protocol` still passes.)

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/transport/base.py src/razerfw/transport/hidraw.py tests/transport/test_base.py
git commit -m "feat: add output-report send and timed input-report read to transport"
```

---

### Task 4: KrakenDriver — direct Kraken firmware read

Rewrite `KrakenDriver.read_version()` from the standard protocol (which is the wrong protocol for this family and returns `status 0x00`) to the real `razer_kraken_request_report`: send the output report, wait 25 ms, read the input report, render the two BCD bytes as `f"{major:x}.{minor:x}"` (matching OpenRazer's `"v%x.%x"`; valid BCD never yields a hex letter).

**Files:**
- Rewrite: `src/razerfw/drivers/kraken.py`
- Rewrite: `tests/drivers/test_kraken.py`

- [ ] **Step 1: Replace the Kraken tests**

Replace the entire contents of `tests/drivers/test_kraken.py` with:

```python
import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.kraken import KrakenDriver
from razerfw.transport.base import FakeTransport


def response(major, minor):
    return bytes([0x04, major, minor]) + bytes(34)


def driver(transport):
    # inject a no-op sleep so tests do not actually wait 25ms
    return KrakenDriver(transport, sleep=lambda _seconds: None)


def test_reads_version_from_bcd_bytes():
    transport = FakeTransport(input_reports=[response(0x01, 0x00)])
    assert driver(transport).read_version() == Version.parse("1.0")


def test_renders_bytes_as_hex_like_openrazer():
    transport = FakeTransport(input_reports=[response(0x02, 0x05)])
    assert str(driver(transport).read_version()) == "2.5"


def test_sends_the_firmware_request_output_report():
    transport = FakeTransport(input_reports=[response(0x01, 0x00)])
    driver(transport).read_version()
    assert len(transport.sent_output) == 1
    sent = transport.sent_output[0]
    assert sent[0] == 0x04 and sent[1] == 0x20 and sent[3] == 0x00 and sent[4] == 0x30


def test_waits_between_send_and_read():
    delays = []
    transport = FakeTransport(input_reports=[response(0x01, 0x00)])
    KrakenDriver(transport, sleep=delays.append).read_version()
    assert delays == [KrakenDriver._DELAY_S]


def test_rejects_short_response():
    transport = FakeTransport(input_reports=[bytes([0x04])])
    with pytest.raises(DriverError, match="at least 3 bytes"):
        driver(transport).read_version()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/drivers/test_kraken.py -v`
Expected: FAIL — `KrakenDriver` has no `sleep` parameter / still uses feature reports.

- [ ] **Step 3: Rewrite the driver**

Replace the entire contents of `src/razerfw/drivers/kraken.py` with:

```python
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

    def __init__(self, transport: Transport, sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(transport)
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/drivers/test_kraken.py -v`
Expected: `5 passed`

- [ ] **Step 5: Run the whole suite**

Run: `.venv/bin/pytest -q`
Expected: all pass (no other module imported the removed Kraken constants).

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/drivers/kraken.py tests/drivers/test_kraken.py
git commit -m "feat: read Kraken firmware via razer_kraken_request_report

Replaces the standard-protocol read (wrong protocol for this family; returned
status 0x00) with the real output-report + 25ms + input-report sequence,
rendering the BCD bytes as OpenRazer does."
```

- [ ] **Step 7: Validate against real hardware (READ-ONLY, manual)**

> This is the one on-hardware action in the plan. It reads firmware; it does not write.

Find the headset's hidraw node (`ls /sys/class/hidraw/*/device/firmware_version` → the `hidrawN` with a `firmware_version` sibling; on the dev machine `hidraw6`). Then:

```bash
sudo .venv/bin/python -c "
from pathlib import Path
from razerfw.drivers.kraken import KrakenDriver
from razerfw.transport.hidraw import HidrawTransport
with HidrawTransport(Path('/dev/hidraw6')) as t:
    print('firmware:', KrakenDriver(t).read_version())
"
```

Expected: `firmware: 1.0`, agreeing with phase 1's sysfs read.

**If it does not read** (timeout, or bytes that don't match): the input-report mechanism may need tuning on this device (kernel-driver interaction, timing, or the response arriving on a different report). Record the observation in `docs/hardware-notes.md` under a "Direct Kraken read" heading — the raw bytes seen, the exact command, and whether the daemon was active. Do **not** block the plan: the layered reader (Task 8) puts this source last, after D-Bus and sysfs, so a tuning gap here causes no functional regression. Note it as a follow-up.

---

### Task 5: Shared OpenRazer version parser

Both the sysfs source and the new D-Bus source get the same `"v1.0"`-style string (D-Bus `getFirmware` just re-reads the `firmware_version` node). Factor the strip-`v`-and-parse into one helper.

**Files:**
- Create: `src/razerfw/openrazer/version.py`
- Modify: `src/razerfw/openrazer/sysfs.py`
- Test: `tests/openrazer/test_version.py`

- [ ] **Step 1: Write the failing test**

Create `tests/openrazer/test_version.py`:

```python
from razerfw.core.version import Version
from razerfw.openrazer.version import parse_openrazer_version


def test_strips_leading_v():
    assert parse_openrazer_version("v1.0") == Version.parse("1.0")


def test_accepts_uppercase_v():
    assert parse_openrazer_version("V2.5") == Version.parse("2.5")


def test_accepts_no_prefix():
    assert parse_openrazer_version("1.0") == Version.parse("1.0")


def test_unparseable_returns_none():
    assert parse_openrazer_version("garbage") is None
    assert parse_openrazer_version("") is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/openrazer/test_version.py -v`
Expected: FAIL — module does not exist.

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/openrazer/version.py`:

```python
"""Parse OpenRazer firmware strings like "v1.0" into a Version.

OpenRazer renders firmware as "v%x.%x" (a leading 'v', hex/BCD components). Used
by both the sysfs and D-Bus read sources, which return the same string.
"""

from __future__ import annotations

from razerfw.core.version import Version


def parse_openrazer_version(raw: str) -> Version | None:
    text = raw.strip()
    text = text[1:] if text[:1] in ("v", "V") else text
    return Version.parse(text)
```

- [ ] **Step 4: Refactor `sysfs.py` to use it**

In `src/razerfw/openrazer/sysfs.py`, add the import:

```python
from razerfw.openrazer.version import parse_openrazer_version
```

and replace the final two lines of `firmware_from_sysfs`:

```python
    text = raw[1:] if raw[:1] in ("v", "V") else raw
    return Version.parse(text)
```

with:

```python
    return parse_openrazer_version(raw)
```

- [ ] **Step 5: Run the openrazer suite**

Run: `.venv/bin/pytest tests/openrazer/ -v`
Expected: all pass (existing sysfs tests unchanged in behavior).

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/openrazer/version.py src/razerfw/openrazer/sysfs.py tests/openrazer/test_version.py
git commit -m "refactor: share OpenRazer version parsing between sysfs and dbus sources"
```

---

### Task 6: Battery level from OpenRazer sysfs

The battery preflight gate needs a level. OpenRazer's kernel driver exposes `charge_level` (a 0–255 raw value) next to `firmware_version`. Add a best-effort reader scaled to a percentage.

**Files:**
- Modify: `src/razerfw/openrazer/sysfs.py`
- Test: `tests/openrazer/test_sysfs.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/openrazer/test_sysfs.py`:

```python
from razerfw.openrazer.sysfs import battery_from_sysfs


def _make_node(tmp_path, hidraw, attr, value):
    d = tmp_path / hidraw / "device"
    d.mkdir(parents=True, exist_ok=True)
    (d / attr).write_text(value)


def _device(tmp_path, hidraw="hidraw6"):
    from razerfw.core.device import DetectedDevice
    from pathlib import Path
    return DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev") / hidraw)


def test_battery_scales_255_to_100(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "255\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) == 100


def test_battery_scales_half(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "128\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) == 50


def test_battery_missing_node_returns_none(tmp_path):
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) is None


def test_battery_non_numeric_returns_none(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "n/a\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) is None


def test_battery_out_of_range_returns_none(tmp_path):
    _make_node(tmp_path, "hidraw6", "charge_level", "999\n")
    assert battery_from_sysfs(_device(tmp_path), sysfs_root=tmp_path) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/openrazer/test_sysfs.py -k battery -v`
Expected: FAIL — `battery_from_sysfs` does not exist.

- [ ] **Step 3: Write the implementation**

Add to `src/razerfw/openrazer/sysfs.py`:

```python
def battery_from_sysfs(
    device: DetectedDevice,
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
) -> int | None:
    """Return the battery charge as a percentage 0–100, or None if unavailable.

    OpenRazer's `charge_level` is a 0–255 raw value; the daemon's own client
    scales it as round(raw / 255 * 100). Best-effort: any failure returns None.
    """
    node = sysfs_root / device.hidraw_path.name / "device" / "charge_level"
    try:
        raw = node.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    if not 0 <= value <= 255:
        return None
    return round(value / 255 * 100)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/openrazer/test_sysfs.py -v`
Expected: all pass.

- [ ] **Step 5: Verify the scaling assumption against real hardware (READ-ONLY, manual)**

Confirm `charge_level` really is 0–255 on this device, not 0–100:

```bash
sudo cat /sys/class/hidraw/hidraw6/device/charge_level
```

Compare the printed number to the headset's actual battery. If it reads e.g. `~200` at a ~78% charge, the 0–255 scaling is right. If it already reads `0–100`, change the implementation to return `value` directly (and drop the `> 100` half of the range check) and update the tests. Record the finding in `docs/hardware-notes.md`.

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/openrazer/sysfs.py tests/openrazer/test_sysfs.py
git commit -m "feat: read battery charge level from OpenRazer sysfs (best-effort)"
```

---

### Task 7: D-Bus `getFirmware` source via `busctl`

Read firmware over OpenRazer's D-Bus API without any Python D-Bus binding, by shelling out to `busctl --json=short`. Best-effort; used only when exactly one device is registered (OpenRazer exposes no VID/PID over D-Bus, so multi-device correlation isn't unprivileged-safe).

**Files:**
- Create: `src/razerfw/openrazer/dbus.py`
- Test: `tests/openrazer/test_dbus.py`

- [ ] **Step 1: Write the failing test**

Create `tests/openrazer/test_dbus.py`:

```python
from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.openrazer.dbus import firmware_from_dbus

DEVICE = DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev/hidraw6"))

GET_DEVICES_ONE = '{"type":"as","data":[["ABC123"]]}'
GET_DEVICES_TWO = '{"type":"as","data":[["ABC123","DEF456"]]}'
GET_DEVICES_NONE = '{"type":"as","data":[[]]}'
GET_FIRMWARE = '{"type":"s","data":["v1.0"]}'


def fake_runner(responses):
    """responses: dict mapping the D-Bus method name (last arg) -> stdout string."""
    def run(args):
        method = args[-1]
        if method not in responses:
            raise FileNotFoundError("unexpected call")
        return responses[method]
    return run


def test_reads_firmware_for_single_device():
    run = fake_runner({"getDevices": GET_DEVICES_ONE, "getFirmware": GET_FIRMWARE})
    assert firmware_from_dbus(DEVICE, run=run) == Version.parse("1.0")


def test_calls_getfirmware_on_the_reported_serial():
    calls = []
    def run(args):
        calls.append(args)
        return GET_DEVICES_ONE if args[-1] == "getDevices" else GET_FIRMWARE
    firmware_from_dbus(DEVICE, run=run)
    firmware_call = next(c for c in calls if c[-1] == "getFirmware")
    assert "/org/razer/device/ABC123" in firmware_call
    assert "razer.device.misc" in firmware_call


def test_ambiguous_multiple_devices_returns_none():
    run = fake_runner({"getDevices": GET_DEVICES_TWO, "getFirmware": GET_FIRMWARE})
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_no_devices_returns_none():
    run = fake_runner({"getDevices": GET_DEVICES_NONE})
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_busctl_missing_returns_none():
    def run(args):
        raise FileNotFoundError("busctl")
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_unparseable_json_returns_none():
    run = fake_runner({"getDevices": "not json"})
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_unparseable_firmware_string_returns_none():
    run = fake_runner({"getDevices": GET_DEVICES_ONE, "getFirmware": '{"type":"s","data":["garbage"]}'})
    assert firmware_from_dbus(DEVICE, run=run) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/openrazer/test_dbus.py -v`
Expected: FAIL — module does not exist.

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/openrazer/dbus.py`:

```python
"""Read firmware over OpenRazer's D-Bus API by shelling out to busctl.

Avoids a Python D-Bus binding: `busctl --json=short` returns structured JSON we
parse with the stdlib. OpenRazer registers `org.razer` on the session bus, with
`getDevices` (razer.devices) returning serials at /org/razer and `getFirmware`
(razer.device.misc) at /org/razer/device/<serial>.

Best-effort, like the sysfs source: any failure returns None so the caller falls
through. Because OpenRazer exposes no VID/PID over D-Bus, and getFirmware merely
re-reads the same root-gated firmware_version node the daemon can see, we only
trust the D-Bus firmware when exactly one device is registered. With several we
return None and let the (per-node-precise) sysfs source handle it.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.openrazer.version import parse_openrazer_version

#: A runner takes a busctl argv and returns its stdout, or raises on any failure.
Runner = Callable[[list[str]], str]

_BUS = "org.razer"
_ROOT_PATH = "/org/razer"
_DEVICES_IFACE = "razer.devices"
_MISC_IFACE = "razer.device.misc"
_BUSCTL = ["busctl", "--user", "--json=short", "call"]


def _default_run(args: list[str]) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=5
    ).stdout


def _call(run: Runner, path: str, iface: str, method: str) -> object:
    """Run one busctl call and return the decoded single return value."""
    stdout = run(_BUSCTL + [_BUS, path, iface, method])
    payload = json.loads(stdout)
    return payload["data"][0]


def firmware_from_dbus(device: DetectedDevice, run: Runner = _default_run) -> Version | None:
    """Return the firmware version via OpenRazer D-Bus, or None if unavailable."""
    try:
        serials = _call(run, _ROOT_PATH, _DEVICES_IFACE, "getDevices")
        if not isinstance(serials, list) or len(serials) != 1:
            return None
        serial = serials[0]
        firmware = _call(run, f"{_ROOT_PATH}/device/{serial}", _MISC_IFACE, "getFirmware")
    except (
        subprocess.SubprocessError,
        FileNotFoundError,
        OSError,
        json.JSONDecodeError,
        KeyError,
        IndexError,
        TypeError,
    ):
        return None
    if not isinstance(firmware, str):
        return None
    return parse_openrazer_version(firmware)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/openrazer/test_dbus.py -v`
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/openrazer/dbus.py tests/openrazer/test_dbus.py
git commit -m "feat: add best-effort OpenRazer D-Bus firmware source via busctl"
```

---

### Task 8: Three-source layered reader

Wire the cascade `D-Bus → OpenRazer sysfs → direct device read`, the order mandated by constraint 6.

**Files:**
- Modify: `src/razerfw/core/session.py`
- Test: `tests/core/test_session.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/core/test_session.py`:

```python
from razerfw.core import session as session_module


def test_layered_reader_prefers_dbus(monkeypatch):
    monkeypatch.setattr(session_module, "firmware_from_dbus", lambda d: Version.parse("3.0"))
    monkeypatch.setattr(session_module, "firmware_from_sysfs", lambda d: Version.parse("2.0"))
    monkeypatch.setattr(session_module, "read_version_over_hidraw", lambda d, e: Version.parse("1.0"))
    assert session_module.read_version_layered(DEVICE, ENTRY) == Version.parse("3.0")


def test_layered_reader_falls_to_sysfs_when_dbus_absent(monkeypatch):
    monkeypatch.setattr(session_module, "firmware_from_dbus", lambda d: None)
    monkeypatch.setattr(session_module, "firmware_from_sysfs", lambda d: Version.parse("2.0"))
    monkeypatch.setattr(session_module, "read_version_over_hidraw", lambda d, e: Version.parse("1.0"))
    assert session_module.read_version_layered(DEVICE, ENTRY) == Version.parse("2.0")


def test_layered_reader_falls_to_direct_when_openrazer_absent(monkeypatch):
    monkeypatch.setattr(session_module, "firmware_from_dbus", lambda d: None)
    monkeypatch.setattr(session_module, "firmware_from_sysfs", lambda d: None)
    monkeypatch.setattr(session_module, "read_version_over_hidraw", lambda d, e: Version.parse("1.0"))
    assert session_module.read_version_layered(DEVICE, ENTRY) == Version.parse("1.0")
```

Add the fixtures `DEVICE` and `ENTRY` near the top of the file if not already present (check the existing imports first; reuse what's there):

```python
from pathlib import Path
from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.index.schema import IndexEntry, Trust

DEVICE = DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev/hidraw6"))
ENTRY = IndexEntry(
    name="Razer", usb_id="1532:0576", driver="kraken", trust=Trust.UNTESTED,
    bootloader_usb_id=None, notes="", firmware=(),
)
```

> Note: this fixture deliberately omits `flash_usb_id` — that field is added in Task 12 with a default of `None`, so this construction keeps working unchanged after Task 12. Do not add it here.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/core/test_session.py -k layered -v`
Expected: FAIL — `read_version_layered` still only tries sysfs then hidraw; `firmware_from_dbus` not imported.

- [ ] **Step 3: Update `read_version_layered`**

In `src/razerfw/core/session.py`, add the import:

```python
from razerfw.openrazer.dbus import firmware_from_dbus
```

and replace the body of `read_version_layered` with:

```python
def read_version_layered(device: DetectedDevice, entry: IndexEntry) -> Version:
    """Default reader: cooperate with OpenRazer first, then read the device directly.

    Order is fixed by CLAUDE.md constraint 6: OpenRazer's D-Bus API, then its
    kernel firmware_version sysfs node, *before* any direct hidraw read. Each
    source is best-effort; the direct read (KrakenDriver now speaks the real
    Kraken protocol) runs only when OpenRazer cannot help, so we never *require*
    OpenRazer to read a device we can talk to directly.
    """
    version = firmware_from_dbus(device)
    if version is not None:
        return version
    version = firmware_from_sysfs(device)
    if version is not None:
        return version
    return read_version_over_hidraw(device, entry)
```

Keep the existing module docstring on `read_version_layered` accurate (the above replaces it).

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/core/test_session.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/session.py tests/core/test_session.py
git commit -m "feat: layer firmware reads D-Bus -> sysfs -> direct (constraint 6)"
```

---

### Task 9: `fetch/download` — stream, hash, verify, cache

Download the official `.exe` over HTTPS, hashing as it streams, into `~/.cache/razerfw/<sha256>.exe`. Hard-fail on checksum mismatch — no override.

**Files:**
- Create: `src/razerfw/fetch/__init__.py` (empty)
- Create: `src/razerfw/fetch/errors.py`
- Create: `src/razerfw/fetch/download.py`
- Test: `tests/fetch/__init__.py` (empty), `tests/fetch/test_download.py`

- [ ] **Step 1: Write the failing test**

Create `tests/fetch/__init__.py` (empty) and `tests/fetch/test_download.py`:

```python
import hashlib
import io

import pytest

from razerfw.fetch.download import download_firmware
from razerfw.fetch.errors import ChecksumMismatch

PAYLOAD = b"fake installer bytes"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


def opener_for(data):
    return lambda url: io.BytesIO(data)


def test_downloads_and_returns_cached_path(tmp_path):
    path = download_firmware("https://x.invalid/a.exe", DIGEST, tmp_path, opener=opener_for(PAYLOAD))
    assert path.exists()
    assert path.read_bytes() == PAYLOAD
    assert DIGEST in path.name


def test_rejects_checksum_mismatch(tmp_path):
    with pytest.raises(ChecksumMismatch):
        download_firmware("https://x.invalid/a.exe", "00" * 32, tmp_path, opener=opener_for(PAYLOAD))


def test_mismatch_leaves_no_partial_file(tmp_path):
    with pytest.raises(ChecksumMismatch):
        download_firmware("https://x.invalid/a.exe", "00" * 32, tmp_path, opener=opener_for(PAYLOAD))
    assert list(tmp_path.iterdir()) == []


def test_cache_hit_skips_download(tmp_path):
    download_firmware("https://x.invalid/a.exe", DIGEST, tmp_path, opener=opener_for(PAYLOAD))

    def exploding_opener(url):
        raise AssertionError("should not re-download on cache hit")

    path = download_firmware("https://x.invalid/a.exe", DIGEST, tmp_path, opener=exploding_opener)
    assert path.read_bytes() == PAYLOAD


def test_case_insensitive_checksum(tmp_path):
    path = download_firmware("https://x.invalid/a.exe", DIGEST.upper(), tmp_path, opener=opener_for(PAYLOAD))
    assert path.exists()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/fetch/test_download.py -v`
Expected: FAIL — `razerfw.fetch` does not exist.

- [ ] **Step 3: Write the implementations**

Create `src/razerfw/fetch/__init__.py` (empty). Create `src/razerfw/fetch/errors.py`:

```python
"""Errors raised by the fetch layer."""

from __future__ import annotations


class FetchError(Exception):
    """Base class for download/extract failures."""


class ChecksumMismatch(FetchError):
    """A downloaded file or extracted blob did not match its expected sha256.

    There is deliberately no flag anywhere that bypasses this. See CLAUDE.md.
    """


class ExtractError(FetchError):
    """The SFX could not be unpacked, or an expected blob was absent."""
```

Create `src/razerfw/fetch/download.py`:

```python
"""Download an official Razer updater .exe, verifying its sha256 as it streams.

Firmware is cached outside the repo (default ~/.cache/razerfw) and never
committed. A checksum mismatch is a hard failure with no override (CLAUDE.md).
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO

DEFAULT_CACHE = Path.home() / ".cache" / "razerfw"
_CHUNK = 65536

#: An opener takes a URL and returns a readable binary stream.
Opener = Callable[[str], IO[bytes]]


def _default_opener(url: str) -> IO[bytes]:
    return urllib.request.urlopen(url)  # noqa: S310 - https-only URLs from the index


def download_firmware(
    url: str,
    expected_sha256: str,
    cache_dir: Path = DEFAULT_CACHE,
    opener: Opener = _default_opener,
) -> Path:
    """Return the path to the cached, checksum-verified .exe, downloading if needed."""
    expected = expected_sha256.lower()
    cache_dir.mkdir(parents=True, exist_ok=True)
    final = cache_dir / f"{expected}.exe"

    if final.exists() and _sha256(final) == expected:
        return final

    tmp = cache_dir / f".{expected}.part"
    digest = hashlib.sha256()
    with opener(url) as stream, open(tmp, "wb") as out:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
            out.write(chunk)

    if digest.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise ChecksumMismatch(
            f"downloaded {url} sha256 {digest.hexdigest()} != expected {expected}"
        )

    os.replace(tmp, final)
    return final


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
```

Add the missing import at the top of `download.py`:

```python
from razerfw.fetch.errors import ChecksumMismatch
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/fetch/test_download.py -v`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/fetch/__init__.py src/razerfw/fetch/errors.py src/razerfw/fetch/download.py tests/fetch/
git commit -m "feat: stream-download firmware with hard sha256 verification"
```

---

### Task 10: `fetch/extract` — unpack SFX and verify blobs

Unpack the cached `.exe` by shelling out to `7z` (`innoextract` fallback), locate each index blob, and verify its sha256. Refuse any blob whose sha256 is absent from the index.

**Files:**
- Create: `src/razerfw/fetch/extract.py`
- Test: `tests/fetch/test_extract.py`

- [ ] **Step 1: Write the failing test**

Create `tests/fetch/test_extract.py`:

```python
import hashlib
import shutil
import subprocess

import pytest

from razerfw.fetch.errors import ChecksumMismatch, ExtractError
from razerfw.fetch.extract import extract_firmware, verify_blob
from razerfw.index.schema import Blob

BLOB_BYTES = b"headset firmware image"
BLOB_DIGEST = hashlib.sha256(BLOB_BYTES).hexdigest()


def _write_blob(dest, rel, data):
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def test_verify_blob_returns_path_on_match(tmp_path):
    _write_blob(tmp_path, "Resources/headset.bin", BLOB_BYTES)
    blob = Blob(role="headset", path="Resources/headset.bin", sha256=BLOB_DIGEST)
    assert verify_blob(tmp_path, blob) == tmp_path / "Resources/headset.bin"


def test_verify_blob_rejects_wrong_checksum(tmp_path):
    _write_blob(tmp_path, "Resources/headset.bin", BLOB_BYTES)
    blob = Blob(role="headset", path="Resources/headset.bin", sha256="00" * 32)
    with pytest.raises(ChecksumMismatch):
        verify_blob(tmp_path, blob)


def test_verify_blob_missing_file_raises(tmp_path):
    blob = Blob(role="headset", path="Resources/absent.bin", sha256=BLOB_DIGEST)
    with pytest.raises(ExtractError, match="not found"):
        verify_blob(tmp_path, blob)


def test_extract_uses_injected_runner_then_verifies(tmp_path):
    exe = tmp_path / "installer.exe"
    exe.write_bytes(b"sfx")
    dest = tmp_path / "out"

    def fake_runner(exe_path, dest_dir):
        _write_blob(dest_dir, "Resources/headset.bin", BLOB_BYTES)

    blob = Blob(role="headset", path="Resources/headset.bin", sha256=BLOB_DIGEST)
    result = extract_firmware(exe, dest, [blob], runner=fake_runner)
    assert result == [(blob, dest / "Resources/headset.bin")]


@pytest.mark.skipif(not shutil.which("7z"), reason="7z not installed")
def test_real_7z_roundtrip(tmp_path):
    """Prove the default 7z runner actually unpacks an archive."""
    src = tmp_path / "src"
    _write_blob(src, "Resources/headset.bin", BLOB_BYTES)
    archive = tmp_path / "installer.7z"
    # Build with cwd=src so the archive stores "Resources/headset.bin" (a stable
    # relative path), matching the blob's index `path`.
    subprocess.run(["7z", "a", str(archive), "Resources"], cwd=src, check=True, capture_output=True)
    dest = tmp_path / "out"
    blob = Blob(role="headset", path="Resources/headset.bin", sha256=BLOB_DIGEST)
    result = extract_firmware(archive, dest, [blob])
    assert result[0][1].read_bytes() == BLOB_BYTES
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/fetch/test_extract.py -v`
Expected: FAIL — module does not exist.

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/fetch/extract.py`:

```python
"""Unpack a Razer updater SFX and verify each firmware blob against the index.

Shells out to 7z (innoextract fallback) through an injectable runner so tests
never depend on a real archive. A blob whose sha256 is absent from the index can
never be produced here — verification is against the index value (CLAUDE.md).
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from razerfw.fetch.errors import ChecksumMismatch, ExtractError
from razerfw.index.schema import Blob

#: A runner unpacks exe_path into dest_dir (or raises ExtractError).
Runner = Callable[[Path, Path], None]
_CHUNK = 65536


def _default_runner(exe_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for tool, args in (
        ("7z", ["7z", "x", "-y", f"-o{dest_dir}", str(exe_path)]),
        ("innoextract", ["innoextract", "-s", "-d", str(dest_dir), str(exe_path)]),
    ):
        if shutil.which(tool) is None:
            continue
        try:
            subprocess.run(args, check=True, capture_output=True)
            return
        except subprocess.CalledProcessError:
            continue
    raise ExtractError(f"could not unpack {exe_path} with 7z or innoextract")


def verify_blob(dest_dir: Path, blob: Blob) -> Path:
    """Return the verified path of one blob, or raise on mismatch/absence."""
    path = dest_dir / blob.path
    if not path.is_file():
        raise ExtractError(f"blob {blob.role!r} not found at {blob.path!r} under {dest_dir}")
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    if digest.hexdigest() != blob.sha256.lower():
        raise ChecksumMismatch(
            f"blob {blob.role!r} sha256 {digest.hexdigest()} != expected {blob.sha256.lower()}"
        )
    return path


def extract_firmware(
    exe_path: Path,
    dest_dir: Path,
    blobs: list[Blob],
    runner: Runner = _default_runner,
) -> list[tuple[Blob, Path]]:
    """Unpack exe_path into dest_dir and return each (blob, verified path)."""
    runner(exe_path, dest_dir)
    return [(blob, verify_blob(dest_dir, blob)) for blob in blobs]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/fetch/test_extract.py -v`
Expected: `5 passed` (the real-7z test runs since `7z` is installed).

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/fetch/extract.py tests/fetch/test_extract.py
git commit -m "feat: unpack updater SFX and verify each blob against the index"
```

---

### Task 11: `extract` command wiring

Add `core.session.run_extract` (orchestration, injectable) and a thin `razerfw extract <selector>` CLI command.

**Files:**
- Modify: `src/razerfw/core/session.py`
- Modify: `src/razerfw/cli/main.py`
- Test: `tests/core/test_session.py`, `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/core/test_session.py`:

```python
def test_run_extract_downloads_then_extracts(tmp_path):
    from razerfw.core.session import run_extract
    from razerfw.index.schema import Blob, FirmwareRelease

    release = FirmwareRelease(
        version=Version.parse("1.0.0"),
        url="https://x.invalid/a.exe",
        sha256="aa",
        blobs=(Blob(role="headset", path="Resources/h.bin", sha256="bb"),),
    )
    calls = {}

    def fake_download(url, sha, cache_dir):
        calls["download"] = (url, sha)
        return tmp_path / "a.exe"

    def fake_extract(exe, dest, blobs):
        calls["extract"] = (exe, [b.role for b in blobs])
        return [(blobs[0], dest / "Resources/h.bin")]

    result = run_extract(
        release, cache_dir=tmp_path, download=fake_download, extract=fake_extract
    )
    assert calls["download"] == ("https://x.invalid/a.exe", "aa")
    assert calls["extract"][1] == ["headset"]
    assert result[0][0].role == "headset"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/core/test_session.py -k run_extract -v`
Expected: FAIL — `run_extract` does not exist.

- [ ] **Step 3: Implement `run_extract`**

Add to `src/razerfw/core/session.py` (with the other imports, add `from pathlib import Path`, `from razerfw.fetch.download import DEFAULT_CACHE, download_firmware`, `from razerfw.fetch.extract import extract_firmware`, `from razerfw.index.schema import Blob, FirmwareRelease`):

```python
def run_extract(
    release: FirmwareRelease,
    cache_dir: Path = DEFAULT_CACHE,
    download=download_firmware,
    extract=extract_firmware,
) -> list[tuple[Blob, Path]]:
    """Download the release's .exe (verified) and extract+verify its blobs.

    Injectable `download`/`extract` keep this testable without network or 7z.
    """
    exe = download(release.url, release.sha256, cache_dir)
    dest = cache_dir / f"{release.sha256.lower()}.extracted"
    return extract(exe, dest, list(release.blobs))
```

- [ ] **Step 4: Wire the CLI command**

In `src/razerfw/cli/main.py`, register the subcommand in `main()` (next to `check`):

```python
    extract_parser = subparsers.add_parser(
        "extract", help="download and unpack a device's firmware blob (no device I/O)"
    )
    extract_parser.add_argument("selector", nargs="?", help="USB id (1532:0576) or /dev/hidrawN")
```

Add the dispatch branch in `main()`'s try-block:

```python
        if args.command == "extract":
            return _extract(args.selector)
```

Add the `_extract` function (import `from razerfw.core.session import run_extract` and reuse `detect_devices`, `resolve`, `load_shipped_index`):

```python
def _select_device(selector, devices):
    """Pick one device by USB id or hidraw path. Returns None (after printing an
    error to stderr) if the selector is ambiguous or matches nothing, so callers
    keep the int-return exit-code contract."""
    if selector is None:
        if len(devices) == 1:
            return devices[0]
        print("error: multiple devices present; pass a USB id or /dev/hidrawN", file=sys.stderr)
        return None
    for device in devices:
        if selector in (device.usb_id, str(device.hidraw_path)):
            return device
    print(f"error: no connected device matches {selector!r}", file=sys.stderr)
    return None


def _extract(selector: str | None) -> int:
    from razerfw.core.session import run_extract
    from razerfw.index.resolver import resolve

    index = load_shipped_index()
    devices = detect_devices()
    if not devices:
        print("No Razer devices found.")
        return EXIT_NO_DEVICES
    device = _select_device(selector, devices)
    if device is None:
        return EXIT_ERROR
    entry = resolve(index, device)
    if entry is None or entry.latest is None:
        print(f"{device.usb_id}: no firmware known in the index; nothing to extract.")
        return EXIT_ERROR
    results = run_extract(entry.latest)
    print(f"Extracted {len(results)} blob(s) for {entry.name}:")
    for blob, path in results:
        print(f"  {blob.role}: {path}")
    return EXIT_OK
```

- [ ] **Step 5: Write the CLI test**

Add to `tests/cli/test_main.py`:

```python
def test_extract_reports_when_no_firmware_known(monkeypatch, capsys):
    """Use a PID absent from the shipped index so this stays stable after Task 17
    lands a real firmware release for 1532:0576."""
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x0999, "Unknown Razer", Path("/dev/hidraw6"))
    ])
    code = cli.main(["extract"])
    assert code == cli.EXIT_ERROR
    assert "no firmware known" in capsys.readouterr().out
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/core/test_session.py tests/cli/test_main.py -v`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/razerfw/core/session.py src/razerfw/cli/main.py tests/core/test_session.py tests/cli/test_main.py
git commit -m "feat: add extract command (download + unpack, no device I/O)"
```

---

### Task 12: Preflight safety gates + `flash_usb_id` index field

Express the master-spec §Safety gates as pure predicates: each returns a block reason string or `None`. Add an optional `flash_usb_id` to the index so the USB-cable gate is data-driven.

**Files:**
- Modify: `src/razerfw/index/schema.py`
- Create: `src/razerfw/core/preflight.py`
- Test: `tests/core/test_preflight.py`, `tests/index/test_schema.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/core/test_preflight.py`:

```python
from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.core.preflight import battery_block, trust_block, usb_cable_block, gather_blocks
from razerfw.index.schema import IndexEntry, Trust


def entry(flash_usb_id=None, trust=Trust.UNTESTED):
    return IndexEntry(
        name="Razer", usb_id="1532:0577", driver="kraken", trust=trust,
        bootloader_usb_id=None, notes="", firmware=(), flash_usb_id=flash_usb_id,
    )


def device(pid=0x0577):
    return DetectedDevice(0x1532, pid, "Razer", Path("/dev/hidraw6"))


def test_battery_below_threshold_blocks():
    assert "battery" in battery_block(30).lower()


def test_battery_at_threshold_passes():
    assert battery_block(50) is None


def test_battery_unknown_is_not_applicable():
    assert battery_block(None) is None


def test_untested_trust_blocks_without_flag():
    assert "untested" in trust_block(Trust.UNTESTED, allow_untested=False).lower()


def test_untested_trust_allowed_with_flag():
    assert trust_block(Trust.UNTESTED, allow_untested=True) is None


def test_verified_trust_never_blocks():
    assert trust_block(Trust.MAINTAINER_VERIFIED, allow_untested=False) is None


def test_usb_cable_gate_blocks_when_on_wrong_pid():
    reason = usb_cable_block(entry(flash_usb_id="1532:0576"), device(pid=0x0577))
    assert "usb cable" in reason.lower()


def test_usb_cable_gate_passes_on_correct_pid():
    assert usb_cable_block(entry(flash_usb_id="1532:0576"), device(pid=0x0576)) is None


def test_usb_cable_gate_not_applicable_without_flash_usb_id():
    assert usb_cable_block(entry(flash_usb_id=None), device(pid=0x0577)) is None


def test_gather_blocks_collects_every_reason():
    blocks = gather_blocks(
        entry(flash_usb_id="1532:0576", trust=Trust.UNTESTED),
        device(pid=0x0577),
        battery_percent=10,
        allow_untested=False,
    )
    assert len(blocks) == 3  # battery + trust + usb cable
```

Add to `tests/index/test_schema.py`:

```python
def test_flash_usb_id_defaults_to_none_and_parses(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0577"\n'
        '    driver: kraken\n    trust: untested\n    flash_usb_id: "1532:0576"\n'
        "    firmware: []\n"
    )
    assert Index.load(path).devices[0].flash_usb_id == "1532:0576"


def test_flash_usb_id_absent_is_none(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0577"\n'
        "    driver: kraken\n    trust: untested\n    firmware: []\n"
    )
    assert Index.load(path).devices[0].flash_usb_id is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/core/test_preflight.py tests/index/test_schema.py -k "preflight or flash_usb_id or battery or trust or usb_cable" -v`
Expected: FAIL — `preflight` module and `flash_usb_id` field do not exist.

- [ ] **Step 3: Add `flash_usb_id` to the index schema**

In `src/razerfw/index/schema.py`, add the field to `IndexEntry` **as the last field, with a default** (so existing `IndexEntry(...)` constructions in tests keep working without it):

```python
    flash_usb_id: str | None = None
```

Place it after `firmware: tuple[FirmwareRelease, ...]`. The `latest` property is unaffected. Then, in `Index._entry(...)`, pass it explicitly in the `IndexEntry(...)` construction (after `firmware=releases,`):

```python
        flash_usb_id=_optional_str(raw, "flash_usb_id", path, usb_id, default=None),
```

- [ ] **Step 4: Write the preflight predicates**

Create `src/razerfw/core/preflight.py`:

```python
"""Preflight safety gates for a flash, as pure predicates.

Each gate returns a human-readable block reason, or None to pass. These are the
master-spec §Safety gates that are protocol-independent; checksum verification
lives in the fetch layer (hard failure there), and the lockfile / confirmation
are I/O handled by the caller. No gate reads global state — everything is passed
in, so each is unit-testable.
"""

from __future__ import annotations

from razerfw.core.device import DetectedDevice
from razerfw.index.schema import IndexEntry, Trust

BATTERY_MINIMUM = 50


def battery_block(percent: int | None, minimum: int = BATTERY_MINIMUM) -> str | None:
    """Block a flash on low battery. Not applicable when the level is unknown."""
    if percent is None:
        return None
    if percent < minimum:
        return f"battery is {percent}%, below the {minimum}% required to flash safely"
    return None


def trust_block(trust: Trust, allow_untested: bool) -> str | None:
    """Untested index entries require an explicit opt-in. Never relaxes checksums."""
    if trust is Trust.UNTESTED and not allow_untested:
        return "index entry is 'untested'; re-run with --allow-untested to proceed"
    return None


def usb_cable_block(entry: IndexEntry, device: DetectedDevice) -> str | None:
    """Wireless devices must be flashed over the USB cable (a specific PID)."""
    if entry.flash_usb_id is None:
        return None
    if device.usb_id != entry.flash_usb_id:
        return (
            f"device is on {device.usb_id}; connect the USB cable and flash over "
            f"{entry.flash_usb_id}"
        )
    return None


def gather_blocks(
    entry: IndexEntry,
    device: DetectedDevice,
    battery_percent: int | None,
    allow_untested: bool,
) -> list[str]:
    """All blocking reasons, in a stable order. Empty means every gate passed."""
    reasons = [
        battery_block(battery_percent),
        trust_block(entry.trust, allow_untested),
        usb_cable_block(entry, device),
    ]
    return [reason for reason in reasons if reason is not None]
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/core/test_preflight.py tests/index/test_schema.py tests/core/test_session.py -v`
Expected: all pass. (Because `flash_usb_id` has a default, Task 8's `ENTRY` fixture and every other existing `IndexEntry(...)` still construct unchanged.)

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/index/schema.py src/razerfw/core/preflight.py tests/core/test_preflight.py tests/index/test_schema.py
git commit -m "feat: add preflight safety gates and index flash_usb_id field"
```

---

### Task 13: OpenRazer daemon lifecycle

Stop/start/status the OpenRazer daemon via `systemctl`, through an injectable runner. Phase 3's `update` will `stop → flash → start`; this phase builds and tests the manager.

**Files:**
- Create: `src/razerfw/openrazer/daemon.py`
- Test: `tests/openrazer/test_daemon.py`

- [ ] **Step 1: Write the failing test**

Create `tests/openrazer/test_daemon.py`:

```python
import pytest

from razerfw.openrazer.daemon import DaemonError, daemon_status, start_daemon, stop_daemon


def recorder(status_output="active", fail_on=None):
    """Fake runner. Real argv is ['systemctl', '--user', <verb>, 'openrazer-daemon']."""
    calls = []

    def run(args):
        calls.append(args)
        verb = args[2]  # after 'systemctl', '--user'
        if fail_on and verb == fail_on:
            raise RuntimeError("systemctl failed")
        if verb == "is-active":
            return status_output
        return ""

    run.calls = calls
    return run


def test_status_returns_daemon_state():
    run = recorder(status_output="inactive")
    assert daemon_status(run=run) == "inactive"


def test_stop_calls_systemctl_stop():
    run = recorder()
    stop_daemon(run=run)
    assert "stop" in run.calls[0] and "openrazer-daemon" in run.calls[0]


def test_start_calls_systemctl_start():
    run = recorder()
    start_daemon(run=run)
    assert any("start" in c for c in run.calls)


def test_stop_failure_raises_daemon_error():
    run = recorder(fail_on="stop")
    with pytest.raises(DaemonError):
        stop_daemon(run=run)


def test_status_failure_returns_unknown():
    def run(args):
        raise FileNotFoundError("systemctl")
    assert daemon_status(run=run) == "unknown"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/openrazer/test_daemon.py -v`
Expected: FAIL — module does not exist.

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/openrazer/daemon.py`:

```python
"""Manage the OpenRazer daemon lifecycle for flashing.

A daemon polling the device mid-flash can corrupt the write, so phase-3 `update`
stops it, flashes with exclusive access, and restarts it. This module builds that
control through an injectable runner (the user unit `openrazer-daemon`). Stopping
the daemon affects lighting/DPI, not the USB-Audio path, so audio is unaffected.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable

#: A runner takes a systemctl argv and returns its stdout, or raises on failure.
Runner = Callable[[list[str]], str]

_UNIT = "openrazer-daemon"


class DaemonError(Exception):
    """Raised when a daemon lifecycle operation fails."""


def _default_run(args: list[str]) -> str:
    return subprocess.run(
        args, capture_output=True, text=True, check=True, timeout=10
    ).stdout


def daemon_status(run: Runner = _default_run) -> str:
    """Return 'active', 'inactive', or 'unknown' (systemctl absent/errored)."""
    try:
        return run(["systemctl", "--user", "is-active", _UNIT]).strip() or "unknown"
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return "unknown"


def stop_daemon(run: Runner = _default_run) -> None:
    """Stop the daemon, raising DaemonError on failure."""
    try:
        run(["systemctl", "--user", "stop", _UNIT])
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        raise DaemonError(f"failed to stop {_UNIT}: {exc}") from exc


def start_daemon(run: Runner = _default_run) -> None:
    """Start the daemon, raising DaemonError on failure."""
    try:
        run(["systemctl", "--user", "start", _UNIT])
    except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
        raise DaemonError(f"failed to start {_UNIT}: {exc}") from exc
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/openrazer/test_daemon.py -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/openrazer/daemon.py tests/openrazer/test_daemon.py
git commit -m "feat: manage OpenRazer daemon lifecycle via systemctl (injectable)"
```

---

### Task 14: Single-process lockfile

Refuse a second concurrent razerfw process during a flash.

**Files:**
- Create: `src/razerfw/core/lock.py`
- Test: `tests/core/test_lock.py`

- [ ] **Step 1: Write the failing test**

Create `tests/core/test_lock.py`:

```python
import pytest

from razerfw.core.lock import LockHeld, process_lock


def test_lock_acquires_and_releases(tmp_path):
    lockfile = tmp_path / "razerfw.lock"
    with process_lock(lockfile):
        assert lockfile.exists()
    # released; a second acquisition succeeds
    with process_lock(lockfile):
        pass


def test_second_lock_while_held_raises(tmp_path):
    lockfile = tmp_path / "razerfw.lock"
    with process_lock(lockfile):
        with pytest.raises(LockHeld):
            with process_lock(lockfile):
                pass
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/core/test_lock.py -v`
Expected: FAIL — module does not exist.

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/core/lock.py`:

```python
"""A single-process advisory lock so two flashes can't run at once."""

from __future__ import annotations

import contextlib
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path

DEFAULT_LOCK = Path.home() / ".local" / "state" / "razerfw" / "razerfw.lock"


class LockHeld(Exception):
    """Raised when another razerfw process already holds the lock."""


@contextlib.contextmanager
def process_lock(path: Path = DEFAULT_LOCK) -> Iterator[None]:
    """Hold an exclusive flock for the duration of the block."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LockHeld(f"another razerfw process holds {path}") from exc
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/core/test_lock.py -v`
Expected: `2 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/lock.py tests/core/test_lock.py
git commit -m "feat: add single-process flock to prevent concurrent flashes"
```

---

### Task 15: `update`/`recover` dry-run orchestration

Wire the whole pipeline except the write. `run_update` runs gates → fetch → extract → (optional real daemon stop/restart) → stops at the flash boundary. The CLI requires `--dry-run` this phase; without it, both commands refuse without side effects. A test pins that the flash methods stay unimplemented.

**Files:**
- Modify: `src/razerfw/core/session.py`
- Modify: `src/razerfw/cli/main.py`
- Test: `tests/core/test_session.py`, `tests/cli/test_main.py`, `tests/drivers/test_base.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/core/test_session.py`:

```python
def test_run_update_dry_run_stops_before_flash(tmp_path):
    from razerfw.core.session import run_update
    from razerfw.index.schema import Blob, FirmwareRelease

    release = FirmwareRelease(
        version=Version.parse("1.0.0"), url="https://x.invalid/a.exe", sha256="aa",
        blobs=(Blob(role="headset", path="Resources/h.bin", sha256="bb"),),
    )
    entry = IndexEntry(
        name="Razer", usb_id="1532:0576", driver="kraken", trust=Trust.UNTESTED,
        bootloader_usb_id=None, notes="", firmware=(release,), flash_usb_id="1532:0576",
    )
    events = []
    result = run_update(
        DEVICE, entry, release, cache_dir=tmp_path, allow_untested=True,
        battery_percent=80, exercise_daemon=False,
        download=lambda u, s, c: tmp_path / "a.exe",
        extract=lambda e, d, b: [(b[0], d / "Resources/h.bin")],
        stop=lambda: events.append("stop"), start=lambda: events.append("start"),
    )
    assert result.reached_flash_boundary is True
    assert result.blocks == []
    assert "stop" not in events  # exercise_daemon=False -> daemon untouched


def test_run_update_blocks_stop_the_pipeline(tmp_path):
    from razerfw.core.session import run_update
    from razerfw.index.schema import Blob, FirmwareRelease

    release = FirmwareRelease(
        version=Version.parse("1.0.0"), url="https://x.invalid/a.exe", sha256="aa",
        blobs=(Blob(role="headset", path="Resources/h.bin", sha256="bb"),),
    )
    entry = IndexEntry(
        name="Razer", usb_id="1532:0577", driver="kraken", trust=Trust.UNTESTED,
        bootloader_usb_id=None, notes="", firmware=(release,), flash_usb_id="1532:0576",
    )
    def exploding_download(*a):
        raise AssertionError("must not download when a gate blocks")
    result = run_update(
        DEVICE, entry, release, cache_dir=tmp_path, allow_untested=True,
        battery_percent=10, exercise_daemon=False, download=exploding_download,
        extract=lambda *a: [], stop=lambda: None, start=lambda: None,
    )
    assert result.reached_flash_boundary is False
    assert any("battery" in b for b in result.blocks)
```

Add to `tests/drivers/test_base.py` (create if absent — check first):

```python
import pytest

from razerfw.drivers.kraken import KrakenDriver
from razerfw.transport.base import FakeTransport


def test_flash_methods_remain_unimplemented():
    """Phase 2 must not grow a flash path. Pin every write method as NotImplemented."""
    driver = KrakenDriver(FakeTransport())
    for call in (
        lambda: driver.enter_bootloader(),
        lambda: driver.flash(b"", lambda a, b: None),
        lambda: driver.verify(b""),
        lambda: driver.reset(),
    ):
        with pytest.raises(NotImplementedError):
            call()
```

Add to `tests/cli/test_main.py`:

```python
def test_update_without_dry_run_refuses(monkeypatch, capsys):
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x0576, "Razer BlackShark", Path("/dev/hidraw6"))
    ])
    code = cli.main(["update"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert "--dry-run" in captured.out + captured.err
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/core/test_session.py tests/drivers/test_base.py tests/cli/test_main.py -k "update or flash_methods" -v`
Expected: FAIL — `run_update` and the CLI branch do not exist.

- [ ] **Step 3: Implement `run_update`**

Add to `src/razerfw/core/session.py` (import `from dataclasses import dataclass` if not present, and `from razerfw.core.preflight import gather_blocks`):

```python
@dataclass(frozen=True)
class UpdateResult:
    blocks: list[str]
    reached_flash_boundary: bool
    message: str


def run_update(
    device: DetectedDevice,
    entry: IndexEntry,
    release: FirmwareRelease,
    cache_dir: Path = DEFAULT_CACHE,
    *,
    allow_untested: bool,
    battery_percent: int | None,
    exercise_daemon: bool,
    download=download_firmware,
    extract=extract_firmware,
    stop=None,
    start=None,
) -> UpdateResult:
    """Run the full non-writing update pipeline, stopping at the flash boundary.

    No code path here writes firmware. It runs the preflight gates; if any block,
    it stops before touching the network. Otherwise it downloads + extracts
    (checksums enforced in the fetch layer), optionally exercises the real daemon
    stop/restart, and returns having reached — but not crossed — the flash step.
    """
    blocks = gather_blocks(entry, device, battery_percent, allow_untested)
    if blocks:
        return UpdateResult(blocks, reached_flash_boundary=False,
                            message="preflight gates blocked the update")

    exe = download(release.url, release.sha256, cache_dir)
    dest = cache_dir / f"{release.sha256.lower()}.extracted"
    extract(exe, dest, list(release.blobs))

    if exercise_daemon:
        (stop or stop_daemon)()
        try:
            pass  # the flash would happen here in phase 3
        finally:
            (start or start_daemon)()

    return UpdateResult(
        blocks=[], reached_flash_boundary=True,
        message="all preflight gates passed; firmware flashing arrives in phase 3",
    )
```

Add the daemon imports at the top of `session.py`:

```python
from razerfw.openrazer.daemon import start_daemon, stop_daemon
```

- [ ] **Step 4: Wire the CLI commands**

In `src/razerfw/cli/main.py`, register `update` and `recover` in `main()`:

```python
    for name, helptext in (
        ("update", "flash a device's firmware (phase 2: --dry-run pipeline only)"),
        ("recover", "re-drive a flash on a bootloader-mode device (phase 2: --dry-run only)"),
    ):
        p = subparsers.add_parser(name, help=helptext)
        p.add_argument("selector", nargs="?", help="USB id or /dev/hidrawN")
        p.add_argument("--dry-run", action="store_true", help="run the safety pipeline without flashing")
        p.add_argument("--allow-untested", action="store_true", help="permit an 'untested' index entry")
        p.add_argument("--exercise-daemon", action="store_true",
                       help="actually stop/restart the OpenRazer daemon during the dry run")
```

Add the dispatch in the try-block:

```python
        if args.command in ("update", "recover"):
            return _update(args)
```

Add `_update` (reuse `_select_device`, `resolve`, `load_shipped_index`, `detect_devices`; import `run_update`, `gather-less` helpers, `battery_from_sysfs`):

```python
def _update(args) -> int:
    from razerfw.core.session import run_update
    from razerfw.index.resolver import resolve
    from razerfw.openrazer.sysfs import battery_from_sysfs

    if not args.dry_run:
        print(
            "razerfw update/recover does not flash in phase 2. Re-run with --dry-run "
            "to exercise the full safety pipeline (no device is written).",
            file=sys.stderr,
        )
        return EXIT_ERROR

    index = load_shipped_index()
    devices = detect_devices()
    if not devices:
        print("No Razer devices found.")
        return EXIT_NO_DEVICES
    device = _select_device(args.selector, devices)
    if device is None:
        return EXIT_ERROR
    entry = resolve(index, device)
    if entry is None or entry.latest is None:
        print(f"{device.usb_id}: no firmware known in the index; nothing to flash.")
        return EXIT_ERROR

    result = run_update(
        device, entry, entry.latest,
        allow_untested=args.allow_untested,
        battery_percent=battery_from_sysfs(device),
        exercise_daemon=args.exercise_daemon,
    )
    if result.blocks:
        print("Preflight blocked the update:")
        for reason in result.blocks:
            print(f"  - {reason}")
        return EXIT_ATTENTION
    # Surface the safety messaging the phase-3 interactive confirmation will gate on.
    print(f"{entry.name}: firmware {entry.latest.padded()} is available to flash.")
    print("WARNING: flashing firmware can brick your device. No write is performed in phase 2.")
    print(result.message)
    return EXIT_OK
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/core/test_session.py tests/drivers/test_base.py tests/cli/test_main.py -v`
Expected: all pass.

> The `run_update` extract call above passes the `.exe` path derived from the sha256; simplify if your `download` stub returns a path you'd rather thread through. Keep the behavior: gates first, then download+extract, then the daemon dance, then the boundary. If you refactor the extract-path derivation, keep `test_run_update_dry_run_stops_before_flash` green.

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/core/session.py src/razerfw/cli/main.py tests/core/test_session.py tests/cli/test_main.py tests/drivers/test_base.py
git commit -m "feat: add update/recover dry-run pipeline; pin flash methods unimplemented"
```

- [ ] **Step 7: Exercise the pipeline against real hardware (optional, no firmware write)**

Once Task 17 lands a real index entry, you can run the whole safety pipeline read-only:

```bash
sudo .venv/bin/razerfw update --dry-run --allow-untested
```

Expected: gates evaluated, `.exe` downloaded + verified, blobs extracted + verified, then `all preflight gates passed; firmware flashing arrives in phase 3`. Add `--exercise-daemon` only if you accept a brief OpenRazer stop/restart (does not touch firmware or audio).

---

### Task 16: Consistent version rendering (known-issue #2)

A 2-component hardware read (`1.0`) beside a 3-component index entry (`1.0.0`) reads as a mismatch though they compare equal. Render both through one padded formatter.

**Files:**
- Modify: `src/razerfw/core/version.py`
- Modify: `src/razerfw/cli/main.py`
- Test: `tests/core/test_version.py`, `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/core/test_version.py`:

```python
def test_padded_renders_to_width():
    assert Version.parse("1.0").padded(3) == "1.0.0"
    assert Version.parse("1.0.0").padded(3) == "1.0.0"


def test_padded_does_not_truncate_longer_versions():
    assert Version.parse("1.2.3.4").padded(3) == "1.2.3.4"
```

Add to `tests/cli/test_main.py`:

```python
def test_table_renders_current_and_latest_at_same_width():
    from razerfw.cli.main import format_table
    from razerfw.core.session import CheckResult, Status
    from razerfw.core.device import DetectedDevice
    from razerfw.core.version import Version
    from pathlib import Path

    result = CheckResult(
        device=DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev/hidraw6")),
        entry=None, current=Version.parse("1.0"), latest=Version.parse("1.0.0"),
        status=Status.UP_TO_DATE,
    )
    table = format_table([result])
    assert "1.0.0" in table
    assert "1.0 " not in table.replace("1.0.0", "")  # no bare 2-component render
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/core/test_version.py tests/cli/test_main.py -k "padded or same_width" -v`
Expected: FAIL — `Version.padded` does not exist.

- [ ] **Step 3: Add `Version.padded`**

Add to `src/razerfw/core/version.py`, inside the `Version` class:

```python
    def padded(self, width: int = 3) -> str:
        """Render zero-padded to at least `width` components (e.g. '1.0' -> '1.0.0').

        Never truncates: a longer version renders all of its components. Used for
        display so a 2-component hardware read and a 3-component index entry that
        compare equal also *look* equal.
        """
        components = list(self.components)
        while len(components) < width:
            components.append(0)
        return ".".join(str(c) for c in components)
```

- [ ] **Step 4: Use it in the table**

In `src/razerfw/cli/main.py`, in `format_table`, replace the current/latest cells:

```python
            str(result.current) if result.current else "-",
            str(result.latest) if result.latest else "-",
```

with:

```python
            result.current.padded() if result.current else "-",
            result.latest.padded() if result.latest else "-",
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/core/test_version.py tests/cli/test_main.py -v`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/core/version.py src/razerfw/cli/main.py tests/core/test_version.py tests/cli/test_main.py
git commit -m "fix: render firmware versions padded so equal versions look equal

Resolves known-issue #2."
```

---

### Task 17: Static reverse engineering + real BlackShark index entry

Decompile Razer's official BlackShark V3 Pro updater, document the flash protocol, and — as an output of that work — land a real firmware release in the index. This task is exploratory; its deterministic deliverable is the findings doc and a valid index entry (or a documented fallback).

**Files:**
- Create: `docs/re/blackshark-v3-updater.md`
- Modify: `src/razerfw/index/devices.yaml`
- Modify: `tests/index/test_shipped_index.py`

- [ ] **Step 1: Install the decompiler**

```bash
# .NET SDK provides ilspycmd (a global tool). On Arch:
#   sudo pacman -S dotnet-sdk
# then:
dotnet tool install -g ilspycmd
export PATH="$PATH:$HOME/.dotnet/tools"
ilspycmd --version
```

Expected: a version prints. If `dotnet` is unavailable, record that and fall back to `7z`-only static inspection (`file`, strings) plus Ghidra if the binary is native.

- [ ] **Step 2: Locate and download the official updater**

Find Razer's BlackShark V3 Pro firmware updater (model family RZ04-05410x) from `https://mysupport.razer.com/` (support → BlackShark V3 Pro → firmware updater/downloads). Record the exact URL. Download it and compute its sha256:

```bash
mkdir -p ~/.cache/razerfw
curl -L -o ~/.cache/razerfw/blackshark-v3-pro-updater.exe "<OFFICIAL_URL>"
sha256sum ~/.cache/razerfw/blackshark-v3-pro-updater.exe
```

Record the URL and sha256. **Do not commit the .exe.** (`.gitignore` already excludes `*.exe`.)

- [ ] **Step 3: Unpack and classify**

```bash
7z x -y -o/tmp/bsupd ~/.cache/razerfw/blackshark-v3-pro-updater.exe
file /tmp/bsupd/**/*   # managed .NET vs native
find /tmp/bsupd -type f -iname '*.bin' -o -iname '*.img' | xargs -r sha256sum
```

Record the blob paths (relative to the extraction root), their roles (headset/dongle), and their sha256s.

- [ ] **Step 4: Decompile the flash state machine**

If managed:

```bash
ilspycmd -p -o /tmp/bsupd-src /tmp/bsupd/<the-updater>.exe
```

Read the flashing code. Capture in `docs/re/blackshark-v3-updater.md`:

- managed vs native;
- the exact report/command sequence used to flash (report ids, opcodes, chunking);
- **whether the bootloader presents standard USB DFU (class 0xFE, subclass 0x01) or proprietary HID** — the master-spec highest-leverage open question;
- the bootloader-mode PID (to fill `bootloader_usb_id`);
- the two-image (headset + dongle) split and flash ordering;
- how the updater verifies a flash.

- [ ] **Step 5: Write `docs/re/blackshark-v3-updater.md`**

Create the document with the findings from Steps 2–4. Structure: Source (URL, sha256), Packaging, Blobs (role/path/sha256), Flash protocol (command sequence), Bootloader (DFU vs HID, PID), Verify, and Open questions for phase 3. This document is the phase-3 flash plan's primary input.

- [ ] **Step 6: Add the real firmware release to the index**

Edit `src/razerfw/index/devices.yaml`. Set `flash_usb_id: "1532:0576"` on **both** BlackShark entries, and add the real release to the `1532:0576` entry (leave `1532:0577`'s `firmware: []`). Fill from Steps 2–3:

```yaml
    flash_usb_id: "1532:0576"
    firmware:
      - version: "<version from the updater>"
        url: "<OFFICIAL_URL>"
        sha256: "<.exe sha256 from Step 2>"
        blobs:
          - role: headset
            path: "<relative path from Step 3>"
            sha256: "<blob sha256 from Step 3>"
          - role: dongle
            path: "<relative path from Step 3>"
            sha256: "<blob sha256 from Step 3>"
```

Keep `trust: untested` — nobody has flashed with razerfw.

**Fallback if the updater cannot be located or verified:** leave both `firmware: []`, set only `flash_usb_id`, and record in `docs/known-issues.md` that the real entry is blocked on obtaining the official download. `extract` remains validated by its synthetic-fixture tests (Task 10). Skip Steps 7's firmware assertions in that case.

- [ ] **Step 7: Update the shipped-index test**

Add to `tests/index/test_shipped_index.py`:

```python
def test_blackshark_usb_entry_has_flash_usb_id():
    index = Index.load(shipped_path())
    by_id = {d.usb_id: d for d in index.devices}
    assert by_id["1532:0576"].flash_usb_id == "1532:0576"
    assert by_id["1532:0577"].flash_usb_id == "1532:0576"
```

If the real release landed (not the fallback), also add:

```python
def test_blackshark_usb_entry_has_a_real_release():
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:0576")
    assert entry.latest is not None
    assert entry.latest.blobs  # at least one verified blob path
```

- [ ] **Step 8: Run the index tests**

Run: `.venv/bin/pytest tests/index/ -v`
Expected: all pass (the shipped index still validates, now with `flash_usb_id` and — unless fallback — a real release).

- [ ] **Step 9: Commit**

```bash
git add docs/re/blackshark-v3-updater.md src/razerfw/index/devices.yaml tests/index/test_shipped_index.py
git commit -m "docs: record BlackShark V3 updater RE; seed real index release

Static decompilation of Razer's official updater. Documents the flash protocol
and bootloader nature as the phase-3 input, and lands a real firmware release
(url + .exe sha256 + verified blob sha256s) for 1532:0576. No firmware blob is
committed."
```

---

### Task 18: Update project docs to phase-2 state

**Files:**
- Modify: `CLAUDE.md`
- Modify: `docs/hardware-notes.md`
- Modify: `docs/known-issues.md`

- [ ] **Step 1: Update `CLAUDE.md` "Current state"**

Rewrite the "Current state" section to reflect: phase 2 complete; the three-source layered reader (D-Bus → sysfs → direct Kraken); `extract` shipped; `update`/`recover` as `--dry-run` only with the flash still `NotImplementedError`; the RE findings doc; the real index entry (or fallback). Move any now-answered items out of "Open questions" (e.g. bootloader DFU-vs-HID if Task 17 answered it). Update the test count to the new total (`.venv/bin/pytest -q | tail -1`).

- [ ] **Step 2: Update `docs/hardware-notes.md`**

Add a "Direct Kraken read" section recording Task 4's result (the bytes read, whether it agreed with sysfs `v1.0`, daemon state), and Task 6's `charge_level` range finding.

- [ ] **Step 3: Update `docs/known-issues.md`**

Mark known-issue #1 and #2 as resolved (with the resolving commit/task), or remove them.

- [ ] **Step 4: Run the whole suite one last time**

Run: `.venv/bin/pytest -q`
Expected: all pass. Record the count for CLAUDE.md.

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md docs/hardware-notes.md docs/known-issues.md
git commit -m "docs: update project state to phase 2 complete"
```

---

## Self-review notes (for the executing engineer)

- **Read order fixed by constraint 6:** D-Bus → sysfs → direct. Do not reorder.
- **No task writes firmware.** Task 15 pins the flash methods as `NotImplementedError`; Task 4 and Task 7 are read-only.
- **Every external process is injectable** (`opener`, `runner`, `run`, `download`, `extract`, `stop`, `start`). No test should spawn `busctl`/`7z`/`systemctl` except the guarded real-`7z` round-trip in Task 10.
- **Type consistency:** `Blob(role, path, sha256)`, `FirmwareRelease(version, url, sha256, blobs)`, `IndexEntry(..., flash_usb_id)`, `Transport` has 5 methods, `KrakenDriver(transport, sleep=time.sleep)`, `UpdateResult(blocks, reached_flash_boundary, message)`.
- If you reorder tasks, note that Task 8's session fixture and Task 12's `flash_usb_id` field are coupled — the field has a default, so the fixture (which omits it) is safe either way.

**Two safety gates are intentionally partial this phase (they guard the write, which does not exist yet):**

- **Interactive confirmation prompt.** The master spec lists an interactive "version delta + brick warning" confirmation. Phase 2's dry-run *prints* the brick warning and available version (Task 15 `_update`) but does **not** block on stdin — guarding a no-op with a blocking prompt adds test friction for zero safety value. The real interactive gate lands in phase 3 with the actual flash. This is a deliberate scoping, not an omission.
- **Lockfile wiring.** Task 14 builds and unit-tests the `process_lock` mechanism, but it is **not** wrapped around the `update`/`recover` command yet — mutual exclusion matters when a real flash is writing, which is phase 3. If you want belt-and-braces, wrapping the `--exercise-daemon` path of `_update` in `process_lock()` is reasonable, but not required by this plan.
