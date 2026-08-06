# Phase 3a′ — Mouse Family Support + Static Flash-Protocol RE — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `razerfw check` fully support the Razer DeathAdder V2 X HyperSpeed (`1532:009c`) through a new standard-protocol driver, and reverse-engineer Razer's flash protocol statically from `FWUpdaterDLL.dll` — with razerfw writing nothing to hardware.

**Architecture:** A single `StandardDriver` serves every device family that speaks Razer's 90-byte report; families differ only by transaction ID, which becomes index data rather than code, so the next such device is an index entry with zero code changes. Device detection gains a report-descriptor parser that picks the real control interface out of a mouse's five HID nodes. The RE half downloads and decompiles the mouse updater, then reverses the native `FWUpdaterDLL.dll` in Ghidra using the open-source `ViperV2ProFWU` C# as a map of its exports.

**Tech Stack:** Python 3.14 + pytest (existing), PyYAML, `7z`/`innoextract`, `ilspycmd` (dotnet 10), Ghidra + JDK (to be installed).

**Spec:** `docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`

**Safety boundary for the whole plan:** read-only device I/O only. No task may send a bootloader-entry, erase, write, or reset command. Task 1 pins that structurally with a test. There is no Windows machine and therefore **no recovery path** for a device stranded in bootloader mode.

---

## File Structure

| File | Responsibility | Task |
|---|---|---|
| `src/razerfw/drivers/standard.py` (create) | Firmware read over the standard 90-byte report, transaction ID injected | 1 |
| `src/razerfw/drivers/base.py` (modify) | `__init__` accepts an optional transaction ID | 1 |
| `src/razerfw/drivers/kraken.py` (modify) | Constructor keeps the new base signature | 1 |
| `src/razerfw/index/schema.py` (modify) | Parse + validate the `transaction_id` field | 2 |
| `src/razerfw/drivers/registry.py` (modify) | Map `standard` → `StandardDriver` | 3 |
| `src/razerfw/core/session.py` (modify) | Pass the entry's transaction ID into the driver | 3 |
| `src/razerfw/transport/report_descriptor.py` (create) | Decide whether a HID report descriptor is Razer's control interface | 4 |
| `src/razerfw/core/detect.py` (modify) | Pick the control node out of a device's several hidraw nodes | 4 |
| `src/razerfw/index/devices.yaml` (modify) | The `1532:009c` entry, then its firmware release | 5, 8 |
| `docs/re/deathadder-v2-x-updater.md` (create) | Managed-layer RE findings for the mouse updater | 7 |
| `docs/re/razer-mouse-flash-protocol.md` (create) | The on-wire flash protocol from Ghidra | 9 |
| `docs/hardware-notes.md`, `docs/known-issues.md`, `CLAUDE.md` (modify) | Close-out | 6, 10 |

---

### Task 1: `StandardDriver` — firmware read over the standard 90-byte report

The existing `KrakenDriver` speaks the Kraken-specific output/input report protocol. Mice, keyboards, and most other Razer devices instead answer `command_class 0x00` / `command 0x81` on a **feature** report. This driver is that protocol, with the transaction ID supplied per device.

Background facts (measured, do not re-derive): the DeathAdder V2 X HyperSpeed uses **transaction ID `0x1f`**, and OpenRazer's `razermouse` waits **31 ms** between the SET_FEATURE and GET_FEATURE for this receiver class (`RAZER_NEW_MOUSE_RECEIVER_WAIT_MIN_US = 31000`). A success response has `status == 0x02` and echoes back the request's `command_class`/`command_id`.

**Files:**
- Create: `src/razerfw/drivers/standard.py`
- Modify: `src/razerfw/drivers/base.py:27-28`
- Modify: `src/razerfw/drivers/kraken.py:28-30`
- Test: `tests/drivers/test_standard.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/drivers/test_standard.py`:

```python
import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.standard import StandardDriver
from razerfw.transport.base import FakeTransport
from razerfw.transport.report import RazerReport


def response(major, minor, *, status=0x02, command_class=0x00, command_id=0x81):
    return RazerReport(
        command_class=command_class,
        command_id=command_id,
        data_size=0x02,
        arguments=bytes([major, minor]),
        status=status,
        transaction_id=0x1F,
    ).pack()


def driver(transport, transaction_id=0x1F):
    # inject a no-op sleep so tests do not actually wait 31ms
    return StandardDriver(transport, transaction_id, sleep=lambda _seconds: None)


def test_reads_version_from_response_arguments():
    transport = FakeTransport(responses=[response(1, 2)])
    assert driver(transport).read_version() == Version.parse("1.2")


def test_renders_argument_bytes_as_decimal_like_openrazer():
    # OpenRazer's razermouse prints "v%d.%d" -- decimal, unlike the Kraken's hex
    transport = FakeTransport(responses=[response(0x10, 0x00)])
    assert str(driver(transport).read_version()) == "16.0"


def test_sends_the_firmware_request_with_the_given_transaction_id():
    transport = FakeTransport(responses=[response(1, 0)])
    driver(transport, transaction_id=0x3F).read_version()
    assert len(transport.sent) == 1
    sent = RazerReport.unpack(transport.sent[0])
    assert sent.transaction_id == 0x3F
    assert (sent.command_class, sent.command_id, sent.data_size) == (0x00, 0x81, 0x02)


def test_waits_between_send_and_read():
    delays = []
    transport = FakeTransport(responses=[response(1, 0)])
    StandardDriver(transport, 0x1F, sleep=delays.append).read_version()
    assert delays == [StandardDriver._DELAY_S]


def test_rejects_an_unsuccessful_status():
    transport = FakeTransport(responses=[response(1, 0, status=0x00)])
    with pytest.raises(DriverError, match="status 0x00"):
        driver(transport).read_version()


def test_rejects_a_response_that_does_not_echo_the_command():
    transport = FakeTransport(responses=[response(1, 0, command_id=0x82)])
    with pytest.raises(DriverError, match="does not echo"):
        driver(transport).read_version()


def test_wraps_a_transport_failure_as_a_driver_error():
    transport = FakeTransport(responses=[])  # get_feature_report raises TransportError
    with pytest.raises(DriverError, match="no queued response"):
        driver(transport).read_version()


def test_falls_back_to_the_class_transaction_id_when_none_given():
    transport = FakeTransport(responses=[response(1, 0)])
    StandardDriver(transport, sleep=lambda _s: None).read_version()
    assert RazerReport.unpack(transport.sent[0]).transaction_id == 0xFF


@pytest.mark.parametrize("method,args", [
    ("enter_bootloader", ()),
    ("flash", (b"", lambda _done, _total: None)),
    ("verify", (b"",)),
    ("reset", ()),
])
def test_flash_methods_are_not_implemented(method, args):
    # The safety pin: this cycle ships no code capable of writing to a device.
    transport = FakeTransport()
    with pytest.raises(NotImplementedError):
        getattr(driver(transport), method)(*args)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/drivers/test_standard.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.drivers.standard'`

- [ ] **Step 3: Widen the base constructor**

In `src/razerfw/drivers/base.py`, replace the `__init__`:

```python
    def __init__(self, transport: Transport, transaction_id: int | None = None) -> None:
        self.transport = transport
        if transaction_id is not None:
            self.transaction_id = transaction_id
```

- [ ] **Step 4: Keep `KrakenDriver` on the new signature**

In `src/razerfw/drivers/kraken.py`, replace the `__init__`:

```python
    def __init__(
        self,
        transport: Transport,
        transaction_id: int | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(transport, transaction_id)
        self._sleep = sleep
```

- [ ] **Step 5: Write the driver**

Create `src/razerfw/drivers/standard.py`:

```python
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
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest tests/drivers/test_standard.py -v`
Expected: PASS (10 tests)

- [ ] **Step 7: Run the whole suite for regressions**

Run: `python -m pytest -q`
Expected: `221 passed` or more — in particular `tests/drivers/test_kraken.py` must still pass, since its constructor changed.

- [ ] **Step 8: Commit**

```bash
git add src/razerfw/drivers/standard.py src/razerfw/drivers/base.py src/razerfw/drivers/kraken.py tests/drivers/test_standard.py
git commit -m "feat(drivers): StandardDriver for the 90-byte report protocol

Mice and keyboards answer command_class 0x00/0x81 on a feature report, not
the Kraken's output/input pair. Families differ only by transaction ID, so it
is a constructor argument fed from the index rather than a per-model driver.

Flash methods stay NotImplementedError with a test pinning that: this cycle
ships no code capable of writing to a device."
```

---

### Task 2: Index schema — the `transaction_id` field

The transaction ID is device data, not code. It must be present whenever an entry names the `standard` driver, and absent-or-optional otherwise.

YAML makes this fiddly: `transaction_id: 0x1f` loads as the **int** 31, while `transaction_id: "0x1f"` loads as a **string**. Both must mean the same byte, so the field is parsed from the raw value rather than through `_optional_str` (which would stringify int 31 to `"31"` and then re-parse it as hex `0x31` — a silent wrong answer).

**Files:**
- Modify: `src/razerfw/index/schema.py:113-197`
- Test: `tests/index/test_schema.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/index/test_schema.py`. If that file already defines a `_write`
helper (or an equivalent tmp-file writer), reuse it instead of redefining it —
a duplicate definition silently shadows the first and the earlier tests start
exercising the wrong helper.

```python
def _write(tmp_path, body):
    path = tmp_path / "devices.yaml"
    path.write_text(body)
    return path


_MINIMAL = """
schema_version: 1
devices:
  - name: "Test Mouse"
    usb_id: "1532:009c"
    driver: standard
    trust: untested
    transaction_id: {tid}
    firmware: []
"""


def test_transaction_id_parses_a_quoted_hex_string(tmp_path):
    index = Index.load(_write(tmp_path, _MINIMAL.format(tid='"0x1f"')))
    assert index.devices[0].transaction_id == 0x1F


def test_transaction_id_parses_an_unquoted_yaml_hex_int(tmp_path):
    index = Index.load(_write(tmp_path, _MINIMAL.format(tid="0x1f")))
    assert index.devices[0].transaction_id == 0x1F


def test_transaction_id_parses_a_bare_hex_string(tmp_path):
    index = Index.load(_write(tmp_path, _MINIMAL.format(tid='"1f"')))
    assert index.devices[0].transaction_id == 0x1F


def test_standard_driver_requires_a_transaction_id(tmp_path):
    body = _MINIMAL.format(tid='"0x1f"').replace('    transaction_id: "0x1f"\n', "")
    with pytest.raises(IndexError_, match="requires a transaction_id"):
        Index.load(_write(tmp_path, body))


def test_transaction_id_is_optional_for_other_drivers(tmp_path):
    body = _MINIMAL.format(tid='"0x1f"').replace("driver: standard", "driver: kraken")
    body = body.replace('    transaction_id: "0x1f"\n', "")
    assert Index.load(_write(tmp_path, body)).devices[0].transaction_id is None


def test_rejects_an_out_of_range_transaction_id(tmp_path):
    with pytest.raises(IndexError_, match="out of range"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid='"0x1ff"')))


def test_rejects_a_malformed_transaction_id(tmp_path):
    with pytest.raises(IndexError_, match="malformed transaction_id"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid='"zz"')))
```

If `Index`, `IndexError_`, or `pytest` are not already imported at the top of that file, add them:

```python
import pytest

from razerfw.index.schema import Index, IndexError_
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/index/test_schema.py -k transaction -v`
Expected: FAIL — `AttributeError: 'IndexEntry' object has no attribute 'transaction_id'`

- [ ] **Step 3: Add the field to `IndexEntry`**

In `src/razerfw/index/schema.py`, add to the `IndexEntry` dataclass, after `flash_usb_id`:

```python
    transaction_id: int | None = None   # required when driver == "standard"
```

- [ ] **Step 4: Add the parser**

In `src/razerfw/index/schema.py`, add this static method to `Index` (next to `_blob`):

```python
    #: Drivers that cannot talk to a device without knowing its transaction ID.
    _TRANSACTION_ID_REQUIRED = frozenset({"standard"})

    @staticmethod
    def _transaction_id(raw: dict, path: Path, usb_id: str, driver: str) -> int | None:
        """Parse the per-device Razer transaction ID.

        Accepts both YAML forms: an unquoted `0x1f` (PyYAML gives int 31) and a
        quoted `"0x1f"` / `"1f"`. Deliberately does not go through
        _optional_str, which would stringify int 31 to "31" and then re-parse it
        as hex 0x31 -- a silently wrong byte.
        """
        value = raw.get("transaction_id")
        if value is None:
            if driver in Index._TRANSACTION_ID_REQUIRED:
                raise IndexError_(
                    f"{path}: {usb_id}: driver {driver!r} requires a transaction_id"
                )
            return None
        if isinstance(value, bool) or isinstance(value, (list, dict)):
            raise IndexError_(
                f"{path}: {usb_id}: transaction_id must be a hex byte, "
                f"got {type(value).__name__}"
            )
        if isinstance(value, int):
            parsed = value
        else:
            try:
                parsed = int(str(value), 16)
            except ValueError as exc:
                raise IndexError_(
                    f"{path}: {usb_id}: malformed transaction_id {value!r}, "
                    "expected a hex byte like '0x1f'"
                ) from exc
        if not 0x00 <= parsed <= 0xFF:
            raise IndexError_(
                f"{path}: {usb_id}: transaction_id {value!r} out of range 0x00-0xff"
            )
        return parsed
```

- [ ] **Step 5: Wire it into `_entry`**

In `src/razerfw/index/schema.py`, inside `_entry`, replace the `return IndexEntry(...)` block with one that resolves the driver first and passes the parsed ID:

```python
        driver = _require_str(raw, "driver", path, usb_id)

        return IndexEntry(
            name=_require_str(raw, "name", path, usb_id),
            usb_id=usb_id.lower(),
            driver=driver,
            trust=trust,
            bootloader_usb_id=bootloader.lower() if bootloader else None,
            notes=_optional_str(raw, "notes", path, usb_id, default=""),
            firmware=releases,
            flash_usb_id=_optional_str(raw, "flash_usb_id", path, usb_id, default=None),
            transaction_id=Index._transaction_id(raw, path, usb_id, driver),
        )
```

- [ ] **Step 6: Run the tests to verify they pass**

Run: `python -m pytest tests/index/test_schema.py -v`
Expected: PASS

- [ ] **Step 7: Run the whole suite**

Run: `python -m pytest -q`
Expected: all pass — the shipped index still loads (its two kraken entries have no `transaction_id`, which stays legal).

- [ ] **Step 8: Commit**

```bash
git add src/razerfw/index/schema.py tests/index/test_schema.py
git commit -m "feat(index): per-device transaction_id, required for the standard driver

Standard-protocol families differ only by transaction ID, so it belongs in the
index rather than in a driver subclass per model. Parsed from the raw YAML
value because both 0x1f and \"0x1f\" are valid YAML and must mean the same byte."
```

---

### Task 3: Registry and session wiring

The driver class is chosen by name from the index; now the entry's transaction ID has to reach the constructor.

**Files:**
- Modify: `src/razerfw/drivers/registry.py:14-16`
- Modify: `src/razerfw/core/session.py:48-58`
- Test: `tests/drivers/test_registry.py`, `tests/core/test_session.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/drivers/test_registry.py`:

```python
def test_standard_driver_is_registered():
    from razerfw.drivers.standard import StandardDriver

    assert driver_for("standard") is StandardDriver
```

Append to `tests/core/test_session.py`:

```python
def test_hidraw_read_passes_the_entrys_transaction_id_to_the_driver(monkeypatch):
    """The transaction ID is index data; it must reach the driver constructor."""
    from razerfw.core import session
    from razerfw.core.device import DetectedDevice
    from razerfw.core.version import Version
    from razerfw.index.schema import IndexEntry, Trust
    from razerfw.transport.base import FakeTransport
    from pathlib import Path

    seen = {}

    class RecordingDriver:
        def __init__(self, transport, transaction_id=None):
            seen["transaction_id"] = transaction_id

        def read_version(self):
            return Version.parse("1.0")

    monkeypatch.setattr(session, "driver_for", lambda _name: RecordingDriver)
    monkeypatch.setattr(session, "HidrawTransport", lambda _path: FakeTransport())

    entry = IndexEntry(
        name="Test Mouse",
        usb_id="1532:009c",
        driver="standard",
        trust=Trust.UNTESTED,
        bootloader_usb_id=None,
        notes="",
        firmware=(),
        transaction_id=0x1F,
    )
    device = DetectedDevice(0x1532, 0x009C, "Test Mouse", Path("/dev/hidraw6"))

    assert session.read_version_over_hidraw(device, entry) == Version.parse("1.0")
    assert seen["transaction_id"] == 0x1F
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `python -m pytest tests/drivers/test_registry.py::test_standard_driver_is_registered tests/core/test_session.py -k transaction -v`
Expected: FAIL — `UnknownDriverError: unknown driver 'standard'` and a `KeyError: 'transaction_id'`

- [ ] **Step 3: Register the driver**

In `src/razerfw/drivers/registry.py`, add the import and the map entry:

```python
from razerfw.drivers.standard import StandardDriver

_DRIVERS: dict[str, type[RazerDriver]] = {
    "kraken": KrakenDriver,
    "standard": StandardDriver,
}
```

- [ ] **Step 4: Pass the ID through in the session**

In `src/razerfw/core/session.py`, replace the body of `read_version_over_hidraw`:

```python
    driver_class = driver_for(entry.driver)
    with HidrawTransport(device.hidraw_path) as transport:
        return driver_class(transport, entry.transaction_id).read_version()
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python -m pytest tests/drivers/test_registry.py tests/core/test_session.py -v`
Expected: PASS

- [ ] **Step 6: Run the whole suite**

Run: `python -m pytest -q`
Expected: all pass

- [ ] **Step 7: Commit**

```bash
git add src/razerfw/drivers/registry.py src/razerfw/core/session.py tests/drivers/test_registry.py tests/core/test_session.py
git commit -m "feat(drivers): register the standard driver and feed it the index transaction_id"
```

---

### Task 4: Pick the control interface out of a device's hidraw nodes

`detect_devices` currently keeps the **first** hidraw node it sees per USB ID, sorted lexicographically. On the DeathAdder that is a real bug: the device exposes five nodes (`hidraw6`, `hidraw8`–`hidraw11`) and lexicographic order puts `hidraw10` first — an interface that does **not** accept the 90-byte control report. The headset only ever had one node, which is why this never surfaced.

The fix is protocol-level, not a guess about interface numbers: parse each node's report descriptor and pick the one declaring a **Feature item of exactly 90 bytes on a vendor-defined usage page (≥ 0xff00)**. Verified against the live device — `hidraw6`'s descriptor ends `06 00ff 09 02 15 00 25 01 75 08 95 5a b1 01`, i.e. usage page `0xff00`, report size 8, report count 90, Feature. The other four declare 63-byte or generic-desktop feature reports and are correctly rejected.

**Files:**
- Create: `src/razerfw/transport/report_descriptor.py`
- Modify: `src/razerfw/core/detect.py:37-68`
- Test: `tests/transport/test_report_descriptor.py`, `tests/core/test_detect.py`

- [ ] **Step 1: Write the failing descriptor tests**

Create `tests/transport/test_report_descriptor.py`:

```python
from razerfw.transport.report_descriptor import is_control_descriptor

# Usage Page (Vendor 0xff00), Usage 0x02, Logical Min 0, Max 1, Report Size 8,
# Report Count 90 (0x5a), Feature -- copied from the tail of the real
# DeathAdder V2 X HyperSpeed control interface's descriptor (hidraw6).
CONTROL = bytes.fromhex("0600ff0902150025017508955ab101")
# Same shape but report count 0x3f (63 bytes) -- the device's other interfaces.
NOT_CONTROL = bytes.fromhex("0600ff0902150026ff007508953fb102")
# Generic desktop mouse collection, no vendor feature report at all.
MOUSE_ONLY = bytes.fromhex("05010902a1010901a1008102c0c0")


def test_accepts_a_90_byte_vendor_feature_report():
    assert is_control_descriptor(CONTROL) is True


def test_rejects_a_vendor_feature_report_of_the_wrong_size():
    assert is_control_descriptor(NOT_CONTROL) is False


def test_rejects_a_descriptor_with_no_vendor_feature_report():
    assert is_control_descriptor(MOUSE_ONLY) is False


def test_rejects_an_empty_descriptor():
    assert is_control_descriptor(b"") is False


def test_finds_the_control_report_when_it_is_not_the_first_collection():
    assert is_control_descriptor(MOUSE_ONLY + CONTROL) is True


def test_does_not_crash_on_a_truncated_item():
    # a Report Count item claiming two data bytes with only one present
    assert is_control_descriptor(bytes.fromhex("0600ff9601")) is False


def test_skips_long_items_without_misreading_their_payload():
    # 0xfe long item: [prefix][data size][tag][data...]; its payload must not be
    # parsed as short items, or a stray 0xb1 inside it reads as a Feature.
    long_item = bytes([0xFE, 0x02, 0x00, 0x95, 0x5A])
    assert is_control_descriptor(long_item) is False
```

Note: delete the unused `RAZER_CONTROL_TAIL` line if your linter objects; it is documentation of provenance only.

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest tests/transport/test_report_descriptor.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.transport.report_descriptor'`

- [ ] **Step 3: Write the descriptor parser**

Create `src/razerfw/transport/report_descriptor.py`:

```python
"""Decide whether a HID interface is Razer's control channel.

A Razer mouse presents several HID interfaces -- the DeathAdder V2 X HyperSpeed
presents five -- and only one of them accepts the 90-byte control report that
carries firmware queries. Which one it is varies by device and by kernel
enumeration order, so we identify it from the interface's own report
descriptor rather than guessing an interface number: the control interface
declares a Feature item of exactly REPORT_SIZE bytes on a vendor-defined usage
page.

Parses only what that decision needs (usage page, report size, report count,
Feature main items) and ignores everything else, including collection
structure.
"""

from __future__ import annotations

from razerfw.transport.report import REPORT_SIZE

#: HID usage pages at or above 0xff00 are vendor-defined.
_VENDOR_USAGE_PAGE_MIN = 0xFF00
_CONTROL_REPORT_BITS = REPORT_SIZE * 8

# Short-item prefixes with the 2-bit size field masked off.
_TAG_USAGE_PAGE = 0x04    # global
_TAG_REPORT_SIZE = 0x74   # global
_TAG_REPORT_COUNT = 0x94  # global
_TAG_FEATURE = 0xB0       # main
_LONG_ITEM_PREFIX = 0xFE


def is_control_descriptor(descriptor: bytes) -> bool:
    usage_page = report_size = report_count = 0
    index = 0
    while index < len(descriptor):
        prefix = descriptor[index]

        if prefix == _LONG_ITEM_PREFIX:
            # [prefix][data size][tag][data...]; skip it whole, never parse the
            # payload as short items.
            if index + 1 >= len(descriptor):
                return False
            index += 3 + descriptor[index + 1]
            continue

        length = prefix & 0x03
        if length == 3:  # the 2-bit size field encodes 4 bytes as 3
            length = 4
        data = descriptor[index + 1 : index + 1 + length]
        if len(data) != length:
            return False  # truncated descriptor; refuse rather than guess
        value = int.from_bytes(data, "little")

        tag = prefix & 0xFC
        if tag == _TAG_USAGE_PAGE:
            usage_page = value
        elif tag == _TAG_REPORT_SIZE:
            report_size = value
        elif tag == _TAG_REPORT_COUNT:
            report_count = value
        elif tag == _TAG_FEATURE:
            if (
                usage_page >= _VENDOR_USAGE_PAGE_MIN
                and report_size * report_count == _CONTROL_REPORT_BITS
            ):
                return True

        index += 1 + length
    return False
```

- [ ] **Step 4: Run to verify it passes**

Run: `python -m pytest tests/transport/test_report_descriptor.py -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Write the failing detect tests**

Append to `tests/core/test_detect.py`:

```python
CONTROL_DESCRIPTOR = bytes.fromhex("0600ff0902150025017508955ab101")
OTHER_DESCRIPTOR = bytes.fromhex("0600ff0902150026ff007508953fb102")


def _node(root, name, hid_id, descriptor=OTHER_DESCRIPTOR, hid_name="Razer Test"):
    device = root / name / "device"
    device.mkdir(parents=True)
    (device / "uevent").write_text(f"HID_ID={hid_id}\nHID_NAME={hid_name}\n")
    (device / "report_descriptor").write_bytes(descriptor)


def test_prefers_the_node_whose_descriptor_declares_the_control_report(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:0000009C", CONTROL_DESCRIPTOR)
    _node(root, "hidraw10", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    _node(root, "hidraw11", "0003:00001532:0000009C", OTHER_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert len(devices) == 1
    assert devices[0].hidraw_path.name == "hidraw6"


def test_falls_back_to_the_lowest_numbered_node_when_none_match(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw10", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    _node(root, "hidraw6", "0003:00001532:0000009C", OTHER_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert devices[0].hidraw_path.name == "hidraw6"


def test_tolerates_an_unreadable_report_descriptor(tmp_path):
    root = tmp_path / "hidraw"
    root.mkdir()
    _node(root, "hidraw6", "0003:00001532:0000009C", OTHER_DESCRIPTOR)
    (root / "hidraw6" / "device" / "report_descriptor").unlink()
    _node(root, "hidraw8", "0003:00001532:0000009C", CONTROL_DESCRIPTOR)

    devices = detect_devices(root, tmp_path / "dev")
    assert devices[0].hidraw_path.name == "hidraw8"
```

- [ ] **Step 6: Run to verify they fail**

Run: `python -m pytest tests/core/test_detect.py -v`
Expected: FAIL — the first test returns `hidraw10` (lexicographic order)

- [ ] **Step 7: Rewrite `detect_devices` to choose the control node**

In `src/razerfw/core/detect.py`, add the import:

```python
from razerfw.transport.report_descriptor import is_control_descriptor
```

then replace `detect_devices` and add the two helpers:

```python
def _node_number(node: Path) -> tuple[int, str]:
    """Sort key: hidraw9 before hidraw10, which plain string sorting reverses."""
    suffix = node.name.removeprefix("hidraw")
    return (int(suffix), node.name) if suffix.isdigit() else (1 << 31, node.name)


def _pick_control_node(
    candidates: list[tuple[Path, DetectedDevice]],
) -> DetectedDevice:
    """Choose the interface that speaks Razer's control protocol.

    A device can expose several hidraw nodes and only one accepts the 90-byte
    control report. Fall back to the lowest-numbered node when no descriptor
    matches, so a device we can at least see is never dropped entirely.
    """
    for node, device in candidates:
        try:
            descriptor = (node / "device" / "report_descriptor").read_bytes()
        except OSError:
            continue
        if is_control_descriptor(descriptor):
            return device
    return candidates[0][1]


def detect_devices(
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
    dev_root: Path = DEFAULT_DEV_ROOT,
) -> list[DetectedDevice]:
    """Return one DetectedDevice per distinct Razer USB ID, sorted by USB ID."""
    if not sysfs_root.is_dir():
        return []

    candidates: dict[str, list[tuple[Path, DetectedDevice]]] = {}
    for node in sorted(sysfs_root.glob("hidraw*"), key=_node_number):
        uevent = node / "device" / "uevent"
        try:
            fields = _parse_uevent(uevent.read_text())
        except (OSError, UnicodeDecodeError):
            continue

        ids = _parse_hid_id(fields.get("HID_ID", ""))
        if ids is None:
            continue
        vendor_id, product_id = ids
        if vendor_id != RAZER_VENDOR_ID:
            continue

        device = DetectedDevice(
            vendor_id=vendor_id,
            product_id=product_id,
            name=fields.get("HID_NAME", "Unknown Razer device"),
            hidraw_path=dev_root / node.name,
        )
        candidates.setdefault(device.usb_id, []).append((node, device))

    return [_pick_control_node(candidates[key]) for key in sorted(candidates)]
```

- [ ] **Step 8: Run to verify they pass**

Run: `python -m pytest tests/core/test_detect.py -v`
Expected: PASS — including the pre-existing tests

- [ ] **Step 9: Verify against the real device**

Run:

```bash
python -c "
from razerfw.core.detect import detect_devices
for d in detect_devices(): print(d.usb_id, d.hidraw_path, d.name)
"
```

Expected: `1532:009c /dev/hidraw6 Razer Razer DeathAdder V2 X HyperSpeed`

If it prints a different node, stop and investigate before continuing — every later hardware step depends on this being the control interface. (The node number can move across re-enumeration; what matters is that it matches the node whose `device` symlink resolves to `0003:1532:009C.000F`.)

- [ ] **Step 10: Run the whole suite and commit**

Run: `python -m pytest -q`
Expected: all pass

```bash
git add src/razerfw/transport/report_descriptor.py src/razerfw/core/detect.py tests/transport/test_report_descriptor.py tests/core/test_detect.py
git commit -m "fix(detect): choose the control interface by report descriptor

A mouse exposes several hidraw nodes and only one accepts the 90-byte control
report. Detection kept the lexicographically first node, which on the
DeathAdder V2 X HyperSpeed is hidraw10 -- an interface that cannot answer a
firmware query. Identify the control interface from its report descriptor (a
90-byte Feature item on a vendor usage page) instead of guessing, and sort
nodes numerically so the fallback is hidraw6 rather than hidraw10.

Latent since phase 1; the BlackShark only ever exposed one hidraw node."
```

---

### Task 5: Index entry for `1532:009c` (no firmware release yet)

Landing the entry without a firmware release lets `check` exercise the new driver on real hardware **before** any download work. `firmware: []` is legal and reports `no firmware known`; Task 8 fills it in.

**Files:**
- Modify: `src/razerfw/index/devices.yaml`
- Test: `tests/index/test_shipped_index.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/index/test_shipped_index.py`:

```python
def test_deathadder_v2_x_hyperspeed_is_indexed():
    entry = next(d for d in shipped_index().devices if d.usb_id == "1532:009c")
    assert entry.driver == "standard"
    assert entry.transaction_id == 0x1F
    assert entry.trust is Trust.UNTESTED
    assert entry.bootloader_usb_id is None
```

Match the file's existing helper for loading the shipped index — if it uses a different name than `shipped_index()`, use that one, and import `Trust` from `razerfw.index.schema` if it is not already imported.

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest tests/index/test_shipped_index.py -v`
Expected: FAIL — `StopIteration`

- [ ] **Step 3: Add the entry**

Append to `src/razerfw/index/devices.yaml`:

```yaml
  - name: "Razer DeathAdder V2 X HyperSpeed"
    usb_id: "1532:009c"
    driver: standard
    transaction_id: "0x1f"     # from OpenRazer's razermouse_driver.c
    trust: untested
    bootloader_usb_id: null    # unknown until observed in bootloader mode
    flash_usb_id: null         # no proven flash path; see notes
    notes: >-
      The 2.4 GHz HyperSpeed receiver. The mouse itself is AA-powered and has no
      USB port, so this PID is the dongle. Speaks Razer's standard 90-byte report
      at transaction id 0x1f; the control channel is the HID interface whose
      report descriptor declares a 90-byte vendor feature report (typically
      /dev/hidraw6). Razer's updater covers PIDs 009C and 009D and flashes in two
      stages -- the dongle over USB, then the mouse over Bluetooth -- so no single
      flash PID can be claimed. The version this reads (v1.0) may not be
      comparable to the updater's 3-part version; see docs/known-issues.md.
    firmware: []               # populated once the updater is acquired and hashed
```

- [ ] **Step 4: Run to verify it passes**

Run: `python -m pytest tests/index/test_shipped_index.py -v`
Expected: PASS

- [ ] **Step 5: Verify `check` against the real device**

Run: `razerfw check`

Expected: a row for `1532:009c` showing CURRENT `1.0` and STATUS `no firmware known` — no longer `unknown device`. The version comes from the layered reader (D-Bus first).

- [ ] **Step 6: Run the whole suite and commit**

Run: `python -m pytest -q`
Expected: all pass

```bash
git add src/razerfw/index/devices.yaml tests/index/test_shipped_index.py
git commit -m "feat(index): add the DeathAdder V2 X HyperSpeed receiver (1532:009c)

Entry only, no firmware release yet: this makes check exercise the standard
driver on real hardware before any download work. flash_usb_id stays null
because the vendor flashes the dongle over USB and the mouse over Bluetooth --
claiming one flash PID would be a lie the preflight gate would later act on."
```

---

### Task 6: Hardware checkpoint A — validate all three read sources (read-only)

The constraint-6 cascade (D-Bus → sysfs → direct hidraw) has never been fully validated: the BlackShark fails two of its three sources. This device should satisfy all three, and they should agree.

**This task writes nothing to the device.** Every command below is a firmware-version query.

**Files:**
- Modify: `docs/hardware-notes.md`

- [ ] **Step 1: Read via OpenRazer D-Bus**

Run:

```bash
busctl --user --json=short call org.razer /org/razer/device/632533H22502848 razer.device.misc getFirmware
```

Expected: `{"type":"s","data":["v1.0"]}`

(If the serial differs, list devices first: `busctl --user --json=short call org.razer /org/razer razer.devices getDevices`.)

- [ ] **Step 2: Read via the OpenRazer sysfs node**

Run:

```bash
cat /sys/bus/hid/devices/0003:1532:009C.000F/firmware_version
```

Expected: `v1.0`

- [ ] **Step 3: Read directly over hidraw, bypassing OpenRazer**

Run:

```bash
python -c "
from pathlib import Path
from razerfw.core.detect import detect_devices
from razerfw.core.session import read_version_over_hidraw
from razerfw.index.resolver import resolve
from razerfw.index.schema import Index
index = Index.load(Path('src/razerfw/index/devices.yaml'))
device = next(d for d in detect_devices() if d.usb_id == '1532:009c')
entry = resolve(index, device)
print('node:', device.hidraw_path, 'tid:', hex(entry.transaction_id))
print('direct read:', read_version_over_hidraw(device, entry))
"
```

Expected: `direct read: 1.0`, matching both OpenRazer sources.

If it raises `DriverError: device returned status 0x00`, the transaction ID or the control node is wrong — do **not** start guessing transaction IDs against the device. Re-check the node choice from Task 4 Step 9 first, then re-read the case block in `/usr/src/openrazer-driver-3.12.2/driver/razermouse_driver.c` around `razer_attr_read_firmware_version`.

If it raises a timeout or `TransportError`, note whether the OpenRazer daemon is running; retry once with it stopped (`systemctl --user stop openrazer-daemon`) and **restart it afterwards**. Record whichever result you get — daemon contention on a feature-report read is itself a finding worth documenting.

- [ ] **Step 4: Record the results**

Add a section to `docs/hardware-notes.md`:

```markdown
## Razer DeathAdder V2 X HyperSpeed (2026-08-06)

The project's first dedicated test device (not a daily driver). `1532:009c` is
the **2.4 GHz HyperSpeed receiver** — the mouse is AA-powered and has no USB
port, so the dongle is what enumerates.

- Five HID interfaces; the control channel is the one whose report descriptor
  declares a 90-byte vendor Feature item (`0003:1532:009C.000F`, typically
  `/dev/hidraw6`). The other four decline the control report.
- `/dev/hidraw6` opens **read-write unprivileged** via a uaccess ACL — no sudo,
  no udev rule needed on this machine.
- OpenRazer `razermouse` (3.12.1) is bound and the daemon **registers it over
  D-Bus** (serial `632533H22502848`) — unlike the BlackShark, which never does.
- Protocol: standard 90-byte report, **transaction id `0x1f`**, 31 ms wait
  between SET_FEATURE and GET_FEATURE (`RAZER_NEW_MOUSE_RECEIVER_WAIT_*`).

### Read-path validation (all three cascade sources)

| Source | Result |
|---|---|
| OpenRazer D-Bus `getFirmware` | `v1.0` |
| OpenRazer sysfs `firmware_version` | `v1.0` |
| Direct hidraw (`StandardDriver`, tid `0x1f`) | *(record the result)* |

*(Record whether the daemon was running, and note the agreement or disagreement
between sources.)*

### Bootloader

Unknown, and deliberately not probed: entering bootloader mode is irreversible
without a working flasher, and with no Windows machine there is no vendor
updater to re-drive a stranded device. See the phase-3a′ spec.
```

Fill in the direct-read row with what you actually observed, including any daemon-contention finding.

- [ ] **Step 5: Commit**

```bash
git add docs/hardware-notes.md
git commit -m "docs(hardware): DeathAdder V2 X HyperSpeed read-path validation

First device on which all three constraint-6 cascade sources can be exercised;
the BlackShark fails two of the three."
```

---

### Task 7: Acquire and decompile the mouse updater (no device I/O)

Mirrors the phase-2 BlackShark work. Nothing here touches the device.

**Files:**
- Create: `docs/re/deathadder-v2-x-updater.md`

- [ ] **Step 1: Download the updater**

Run:

```bash
mkdir -p ~/.cache/razerfw
curl -L -o ~/.cache/razerfw/deathadder-updater.exe \
  "https://dl.razerzone.com/drivers/DeathAdderV2XHyperSpeed/win/D56D9059862EEB8B933A9483B9E21E76/DeathAdderV2XHyperSpeed_009C009D_FirmwareUpdater_v1.02.00_r2.exe"
sha256sum ~/.cache/razerfw/deathadder-updater.exe
ls -l ~/.cache/razerfw/deathadder-updater.exe
file ~/.cache/razerfw/deathadder-updater.exe
```

Record the sha256 and the byte size — the sha256 goes into the index in Task 8. This first download is trust-on-first-use, exactly as phase 2 did for the headset; every later fetch is verified against this hash.

**Never commit the `.exe` or anything extracted from it** (CLAUDE.md constraint 1).

- [ ] **Step 2: Unpack it**

Run:

```bash
7z x -o$HOME/.cache/razerfw/deathadder-extracted ~/.cache/razerfw/deathadder-updater.exe
ls -la ~/.cache/razerfw/deathadder-extracted
```

Expected: a `.NET` updater executable, native DLLs including **`FWUpdaterDLL.dll`**, and possibly a `FW/` directory and/or a `.resources` file.

If `7z` refuses the file, try `innoextract ~/.cache/razerfw/deathadder-updater.exe -d ~/.cache/razerfw/deathadder-extracted`.

- [ ] **Step 3: Compare `FWUpdaterDLL.dll` against the headset's copy**

Run:

```bash
sha256sum ~/.cache/razerfw/deathadder-extracted/FWUpdaterDLL.dll \
          ~/.cache/razerfw/updater-extracted/FWUpdaterDLL.dll
file ~/.cache/razerfw/deathadder-extracted/FWUpdaterDLL.dll
```

The headset's copy is `f344bcfa18871123fea9d9fb3cceb20ebca1eee4d9c551223183e18d6888d2f9`, 38,912 bytes, PE32+ x86-64. **Whether these match decides whether one Ghidra pass covers both families** — record it either way.

- [ ] **Step 4: Decompile the managed layer**

Run:

```bash
ILSPY_OUT=~/.cache/razerfw/deathadder-ilspy-out
mkdir -p "$ILSPY_OUT"
ls ~/.cache/razerfw/deathadder-extracted/*.exe
ilspycmd -o "$ILSPY_OUT" -p ~/.cache/razerfw/deathadder-extracted/<UpdaterName>.exe
grep -rn "ParseFWFile\|FW Size\|FW Sector\|\.bin" "$ILSPY_OUT" | head -40
```

Substitute the actual updater `.exe` name from the `ls`. The `grep` answers the key question: are the firmware images **shipped files** or **generated from `.resources`** the way the headset's are?

- [ ] **Step 5: Locate and hash the firmware images**

If the images are shipped files, hash them directly:

```bash
find ~/.cache/razerfw/deathadder-extracted -name '*.bin' -exec sha256sum {} \; -exec ls -l {} \;
```

If they are resource-generated, reproduce them with the existing extractor:

```bash
ls ~/.cache/razerfw/deathadder-extracted/*.resources
dotnet run --project tools/extract-resources -c Release -- \
  ~/.cache/razerfw/deathadder-extracted/<Name>.resources
```

Read `tools/extract-resources/Program.cs` first for its exact argument shape and adjust the invocation to match; extend it only if this updater's resource keys differ from the BlackShark's.

**Do not trust a shipped `.bin` that no size resource backs.** The BlackShark's shipped `FW/*.bin` files turned out to be stale leftovers that the updater overwrites at runtime — the same trap is assumed here until the size-consistency check disproves it (each sector family contiguous from `0` and summing byte-exact to its declared size).

- [ ] **Step 6: Write the RE document**

Create `docs/re/deathadder-v2-x-updater.md` covering:

- **Source** — support page `a_id/20121`, the `rzr.to/ksj3q1` redirect, the resolved URL, `.exe` size and sha256.
- **Packaging** — managed vs native, .NET framework version, the DLL inventory, and the `FWUpdaterDLL.dll` hash comparison from Step 3.
- **Target version** — the version string(s) the updater compares against, and where it reads them from.
- **Image set** — how many images, their roles (dongle / mouse), whether they are shipped or resource-generated, their sizes and sha256s, and which oracle validated them.
- **PIDs** — what `009D` is, and the bootloader PID if the managed code names one.
- **Version scheme** — how the updater reads the device version, and whether that can be reconciled with the `v1.0` this device reports.
- **Open questions** for the Ghidra task.

Hashes and structure only — no firmware bytes, no decompiled source pasted in.

- [ ] **Step 7: Commit**

```bash
git add docs/re/deathadder-v2-x-updater.md
git commit -m "docs(re): DeathAdder V2 X HyperSpeed updater, managed-layer RE

Records the .exe provenance and hash, the image set and its sha256s, and
whether FWUpdaterDLL.dll is shared byte-for-byte with the BlackShark updater --
which decides whether one Ghidra pass documents both families."
```

---

### Task 8: Complete the index entry with the firmware release

**Files:**
- Modify: `src/razerfw/index/devices.yaml`
- Test: `tests/index/test_shipped_index.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/index/test_shipped_index.py`:

```python
def test_deathadder_firmware_release_is_indexed():
    entry = next(d for d in shipped_index().devices if d.usb_id == "1532:009c")
    release = entry.latest
    assert release is not None
    assert str(release.version) == "1.02.00"
    assert release.url.endswith("_FirmwareUpdater_v1.02.00_r2.exe")
    assert len(release.sha256) == 64
    assert release.blobs, "at least one firmware image must be indexed"
    for blob in release.blobs:
        assert len(blob.sha256) == 64
```

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest tests/index/test_shipped_index.py -k firmware_release -v`
Expected: FAIL — `assert release is not None`

- [ ] **Step 3: Fill in the release**

In `src/razerfw/index/devices.yaml`, replace the `1532:009c` entry's `firmware: []` with the real release, using the values recorded in Task 7:

```yaml
    firmware:
      - version: "1.02.00"     # from the v1.02.00_r2 updater
        url: "https://dl.razerzone.com/drivers/DeathAdderV2XHyperSpeed/win/D56D9059862EEB8B933A9483B9E21E76/DeathAdderV2XHyperSpeed_009C009D_FirmwareUpdater_v1.02.00_r2.exe"
        sha256: "<the .exe sha256 from Task 7 Step 1>"
        blobs:
          - role: <dongle|mouse>
            source: <sfx|resource>
            # source: sfx     -> path: "<path inside the extracted SFX>"
            # source: resource -> size_key: "<...>" and sector_key: "<...>"
            sha256: "<image sha256 from Task 7 Step 5>"
```

Delete whichever commented key pair does not apply, and repeat the blob block per image. The schema requires `path` for `source: sfx` and both `size_key`/`sector_key` for `source: resource`; it rejects the entry otherwise, so a wrong choice fails loudly rather than silently.

- [ ] **Step 4: Run to verify it passes**

Run: `python -m pytest tests/index/test_shipped_index.py -v`
Expected: PASS

- [ ] **Step 5: Verify the acquisition path end to end**

Run: `razerfw extract 1532:009c`

Expected: it downloads (or reuses the cached `.exe`), verifies the `.exe` sha256, extracts, and verifies each blob's sha256. A mismatch is a hard failure with no override — that is the point of the exercise.

If the blobs are resource-generated, `extract` cannot materialise them yet (reproducing `ParseFWFile` inside razerfw is phase 3b). Record that outcome in the RE doc rather than weakening the check.

- [ ] **Step 6: Verify `check` now reports a comparison**

Run: `razerfw check`

Expected: `1532:009c` with CURRENT `1.0`, LATEST `1.02.00`, STATUS `outdated`. Outdated is the safe direction; whether the two version schemes are truly comparable is Task 10's known-issues entry.

- [ ] **Step 7: Run the whole suite and commit**

Run: `python -m pytest -q`
Expected: all pass

```bash
git add src/razerfw/index/devices.yaml tests/index/test_shipped_index.py
git commit -m "feat(index): DeathAdder V2 X HyperSpeed firmware v1.02.00

Adds the verified .exe hash and the firmware image hashes, so constraint 3 can
be honoured by a later flasher. No firmware bytes are committed."
```

---

### Task 9: Ghidra — reverse `FWUpdaterDLL.dll` into a protocol document

The deliverable is a document, and its honesty matters more than its completeness: **byte-level where the DLL proves it, an explicit gap where it does not.** Never write a guess as a fact.

The RE is not blind. `kleborgn/ViperV2ProFWU` is the open C# source of a Razer *mouse* updater that P/Invokes this same DLL, giving the exported signatures and the vendor's call order:

```
GetBootloaderHandle(vid, pid, bcdpid, blver)    EnterPS4Bootloader(handle, featurelen, protocolver)
GetDevPIDInBootloader(handle, blver)            DFUErase(handle, startaddr, endaddr)
GetFWVersion(handle, fwver, devtype)            DFUWrite(handle, datasize, startaddr, delaytime, data)
GetBLFWVERInBootloader(handle, blver, fwver)    DFUVerify(handle, datasize, startaddr, delaytime, data)
```

So each export reduces to one question: **what bytes does it put on the wire.**

**Files:**
- Create: `docs/re/razer-mouse-flash-protocol.md`

- [ ] **Step 1: Install Ghidra and a JDK**

Run:

```bash
sudo pacman -S --needed jdk-openjdk unzip
mkdir -p ~/.cache/razerfw/tools && cd ~/.cache/razerfw/tools
# Fetch the latest release asset (check the tag on the releases page first):
gh release download --repo NationalSecurityAgency/ghidra --pattern '*_PUBLIC_*.zip' --dir .
unzip -q ghidra_*_PUBLIC_*.zip
ls -d ghidra_*_PUBLIC/
```

Verify: `~/.cache/razerfw/tools/ghidra_*_PUBLIC/ghidraRun` exists. Tools live outside the repo.

- [ ] **Step 2: Import and analyse the DLL headlessly**

Run:

```bash
cd ~/.cache/razerfw/tools/ghidra_*_PUBLIC
mkdir -p ~/.cache/razerfw/ghidra-proj
./support/analyzeHeadless ~/.cache/razerfw/ghidra-proj razerfw \
  -import ~/.cache/razerfw/deathadder-extracted/FWUpdaterDLL.dll \
  -analysisTimeoutPerFile 600
```

Expected: analysis completes and reports the import. A 38 KB DLL analyses in well under a minute.

- [ ] **Step 3: Confirm the exports match the known signatures**

Run:

```bash
python -c "
import pefile, sys
pe = pefile.PE(sys.argv[1])
for e in pe.DIRECTORY_ENTRY_EXPORT.symbols:
    print(hex(e.address), e.name.decode() if e.name else '(ordinal)')
" ~/.cache/razerfw/deathadder-extracted/FWUpdaterDLL.dll
```

If `pefile` is missing: `pip install pefile` inside the project venv, or read the export table from Ghidra's Symbol Tree instead.

Checkpoint: the export list should contain `DFUErase`, `DFUWrite`, `DFUVerify`, and the bootloader helpers. If it does not, this DLL is not the flash core for this device — record that and re-scope before sinking time into Ghidra.

- [ ] **Step 4: Reverse each export, in dependency order**

Open the GUI (`./ghidraRun`), open the project, and work through the exports. Suggested order, cheapest and most informative first:

1. `GetFWVersion` — smallest, and it tells you the request/response framing and whether it uses HID feature reports or WinUSB control transfers.
2. `EnterPS4Bootloader` — the bootloader-entry command bytes; note the `featurelen`/`protocolver` arguments the C# passes (48 and 1 or 2).
3. `GetBootloaderHandle` / `GetDevPIDInBootloader` — how the bootloader device is opened and identified; this answers **DFU vs vendor-class WinUSB vs HID** and should name the bootloader PID or how it is derived.
4. `DFUErase` — address range semantics and the erase command.
5. `DFUWrite` — chunk size, address increment, the `delaytime` argument, and the per-chunk acknowledgement.
6. `DFUVerify` — the CRC or hash scheme and what the device returns.

For each: record the exact bytes, the transfer type (HID SET/GET_FEATURE vs control transfer with `bmRequestType`/`bRequest`/`wValue`/`wIndex`), and your confidence.

- [ ] **Step 5: Write the protocol document**

Create `docs/re/razer-mouse-flash-protocol.md` with a section per export, plus:

- a **confidence label** on every section — `confirmed` (the bytes are read directly out of the decompilation), `inferred` (deduced from surrounding code or the C# caller), or `unknown`;
- an explicit **Gaps** section listing what could not be determined and what would settle it;
- the **DFU-vs-proprietary verdict** and the **bootloader PID** (or a statement that it remains unknown);
- a **Reconstruction** section: the full flash sequence as a numbered list, the way a phase-3b implementer would follow it;
- a closing note that **none of this is validated against a capture**, since no capture is possible.

No firmware bytes; hashes and structure only.

- [ ] **Step 6: Commit**

```bash
git add docs/re/razer-mouse-flash-protocol.md
git commit -m "docs(re): Razer mouse flash protocol from static RE of FWUpdaterDLL.dll

Reversed with ViperV2ProFWU's open C# as a map of the exports, so each one
reduced to 'what bytes does it put on the wire'. Every section carries a
confidence label and the gaps are listed explicitly: with no dynamic capture
possible, this document is specified but unproven, and phase 3b must treat it
that way."
```

---

### Task 10: Close-out

**Files:**
- Modify: `CLAUDE.md`, `docs/known-issues.md`
- Modify: `docs/superpowers/specs/2026-07-25-razerfw-phase3a-flash-protocol-re-design.md` (status only)
- Modify: `docs/re/blackshark-v3-usb-capture.md` (status only)

- [ ] **Step 1: Add the version-scheme known issue**

Append to `docs/known-issues.md`:

```markdown
## DeathAdder V2 X HyperSpeed version scheme may not be comparable

**Where:** the `check` comparison for `1532:009c`.

**What:** OpenRazer's `razermouse` reads the firmware version as two bytes
rendered `v%d.%d` (decimal) → `1.0`. Razer's updater ships `v1.02.00_r2` and
compares against a 3-part string. As with the BlackShark, it is **not proven**
the two are the same field, so `check` reports **outdated**.

**Why deferred / safe:** "outdated" is the safe direction — it surfaces an
update and never hides one. No flash exists for this device, so a mislabelled
"outdated" has no dangerous consequence.

**What forces a fix:** implementing a flasher. The static RE of `GetFWVersion`
in `docs/re/razer-mouse-flash-protocol.md` is the best available evidence, since
no dynamic capture is possible.
```

- [ ] **Step 2: Mark the BlackShark capture blocked, not pending**

In `docs/re/blackshark-v3-usb-capture.md`, change the "Revised capture method" heading to record that the capture is **blocked indefinitely — no Windows machine is available**, and point to the phase-3a′ spec for what replaced it. Keep the runbook text below it; it stays valid if a Windows machine ever appears.

Add the same one-line status note near the top of `docs/superpowers/specs/2026-07-25-razerfw-phase3a-flash-protocol-re-design.md`, pointing at `2026-08-06-razerfw-phase3a-mouse-static-re-design.md`.

- [ ] **Step 3: Update `CLAUDE.md`**

Rewrite **Current state** and adjust **Hardware context**:

- **Hardware context** — the DeathAdder V2 X HyperSpeed is now a second device and the project's first *dedicated test unit*: `1532:009c` is the receiver, five HID interfaces, control node identified by report descriptor, `razermouse` bound, D-Bus registration works, standard protocol at tid `0x1f`, unprivileged hidraw access via ACL. Keep the BlackShark section — it is still the daily driver and still the flash-risk device.
- **Current state** — phase 3a′: `StandardDriver` and the transaction-ID index field; the detect control-node fix; the `1532:009c` entry with firmware `1.02.00`; the mouse updater RE doc; the flash-protocol doc from static RE. Record the new test count from `python -m pytest -q`.
- **A new constraint (7)** — with no Windows machine, there is **no recovery path** for a device stranded in bootloader mode. Do not send a bootloader-entry, erase, write, or reset command to any device until a flasher exists and has been reviewed. Give the reason, not just the rule.
- **Open questions** — remove the ones the RE answered; add the ones it raised (is the bootloader WinUSB vendor-class; can the mouse be flashed from Linux at all given the vendor uses Bluetooth for it; is `FWUpdaterDLL.dll` shared across families).
- **Environment notes** — Ghidra + JDK now installed under `~/.cache/razerfw/tools`; note that `~/.cache/razerfw/win10.qcow2` (23 GB) is a dead-VM leftover that can be deleted.
- Correct the stale "197 tests" figure.

- [ ] **Step 4: Verify the docs match reality**

Run:

```bash
python -m pytest -q
razerfw check
```

Expected: the test count in `CLAUDE.md` matches the suite output, and the `check` output matches what the Current state section claims.

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md docs/known-issues.md docs/re/blackshark-v3-usb-capture.md docs/superpowers/specs/2026-07-25-razerfw-phase3a-flash-protocol-re-design.md
git commit -m "docs: close out phase 3a' -- mouse support and static flash-protocol RE

Records the second device family, marks the BlackShark dynamic capture as
blocked rather than pending, and adds constraint 7: with no Windows machine
there is no recovery path for a device stranded in bootloader mode, so no
bootloader-entry, erase, write, or reset command may be sent until a reviewed
flasher exists."
```

---

## Definition of done

- `razerfw check` reports the DeathAdder with a current and latest version, and the direct hidraw read agrees with both OpenRazer sources.
- A new standard-protocol device requires only an index entry — no code.
- `docs/re/deathadder-v2-x-updater.md` and `docs/re/razer-mouse-flash-protocol.md` exist, with confidence labels and an explicit gaps list.
- No firmware bytes, `.exe` contents, or captures are committed.
- No code exists that can write to a device; the `NotImplementedError` test still passes.
- The full suite passes with no hardware attached.
