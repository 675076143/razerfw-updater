# razerfw Phase 1 — Read-Only `check` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship `razerfw check` — a read-only CLI that detects connected Razer devices, reads their current firmware version over hidraw, compares it against a bundled metadata index, and prints a status table.

**Architecture:** A Python package in six isolated layers — `transport` (byte-level hidraw I/O and Razer's 90-byte report framing), `drivers` (one module per device family behind a `RazerDriver` ABC), `index` (schema-validated YAML of known firmware), `core` (device model, detection, version comparison, orchestration), and `cli` (thin layer over the above). Phase 1 implements only `read_version()`; the flashing methods on `RazerDriver` exist but raise `NotImplementedError`.

**Tech Stack:** Python 3.11+, `pytest`, `PyYAML`, stdlib `fcntl`/`ioctl` for hidraw feature reports (no `hidapi` dependency), `argparse` for the CLI.

**Spec:** `docs/superpowers/specs/2026-07-24-razer-firmware-updater-design.md`

---

## Safety notes for the implementing engineer

Read these before running anything against hardware.

1. **Everything in this plan is read-only.** No task writes firmware. If you find yourself writing a flash routine, you are outside this plan's scope — stop.
2. The test device is a **Razer BlackShark V3 Pro (`1532:0576`)** at `/dev/hidraw6`, and it is **the maintainer's daily-driver headset.** Do not run anything against it that isn't in this plan.
3. Sending a HID *feature report* requires opening the hidraw node **read-write**, even to read a version. Task 11 installs a udev rule for this. Until then, hardware steps need `sudo`.
4. OpenRazer's `razerkraken` driver is bound to this device and its daemon polls it. For read-only version queries this is tolerable. Do not stop the daemon for this plan.

---

## File Structure

| Path | Responsibility |
|---|---|
| `pyproject.toml` | Package metadata, deps, pytest config |
| `src/razerfw/__init__.py` | Version constant only |
| `src/razerfw/core/version.py` | `Version` value type: parse, compare, render |
| `src/razerfw/core/device.py` | `DetectedDevice` value type |
| `src/razerfw/core/detect.py` | Scan sysfs for Razer hidraw nodes |
| `src/razerfw/core/session.py` | Orchestrate detect → resolve → read version |
| `src/razerfw/transport/base.py` | `Transport` protocol + `FakeTransport` for tests |
| `src/razerfw/transport/report.py` | Razer 90-byte report pack/unpack + checksum |
| `src/razerfw/transport/hidraw.py` | Real hidraw feature-report I/O via ioctl |
| `src/razerfw/drivers/base.py` | `RazerDriver` ABC |
| `src/razerfw/drivers/kraken.py` | Headset family driver (`read_version` only) |
| `src/razerfw/drivers/registry.py` | USB PID → driver class |
| `src/razerfw/index/schema.py` | Index dataclasses + YAML loader + validation |
| `src/razerfw/index/devices.yaml` | The metadata index (data, ships with package) |
| `src/razerfw/index/resolver.py` | `DetectedDevice` → `IndexEntry` lookup |
| `src/razerfw/cli/main.py` | `check` command, table rendering, exit codes |
| `packaging/udev/99-razerfw.rules` | Grants `razerfw` group access to Razer hidraw |
| `tests/…` | Mirrors `src/` layout |

Dependency direction is strictly one-way: `cli` → `core` → {`drivers`, `index`} → `transport`. Nothing in `transport` imports from `drivers` or above.

---

### Task 1: Project scaffolding

**Files:**
- Create: `pyproject.toml`
- Create: `src/razerfw/__init__.py`
- Create: `tests/test_smoke.py`
- Create: `.gitignore`

- [ ] **Step 1: Create `.gitignore`**

```gitignore
__pycache__/
*.py[cod]
.pytest_cache/
.venv/
venv/
*.egg-info/
dist/
build/

# Never commit firmware or extracted vendor binaries — see CLAUDE.md
*.exe
*.bin
*.img
firmware-cache/
```

- [ ] **Step 2: Create `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[project]
name = "razerfw"
version = "0.1.0"
description = "Linux firmware updater for Razer peripherals"
requires-python = ">=3.11"
dependencies = ["PyYAML>=6.0"]

[project.scripts]
razerfw = "razerfw.cli.main:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.setuptools.package-data]
razerfw = ["index/*.yaml"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-v"
```

- [ ] **Step 3: Create `src/razerfw/__init__.py`**

```python
__version__ = "0.1.0"
```

- [ ] **Step 4: Create `tests/test_smoke.py`**

```python
import razerfw


def test_package_imports():
    assert razerfw.__version__ == "0.1.0"
```

- [ ] **Step 5: Create venv and install**

Run:
```bash
python3 -m venv .venv
.venv/bin/pip install -q -e .
.venv/bin/pip install -q pytest
```
Expected: each command completes without error.

- [ ] **Step 6: Run the test**

Run: `.venv/bin/pytest tests/test_smoke.py -v`
Expected: `1 passed`

- [ ] **Step 7: Commit**

```bash
git add pyproject.toml src/razerfw/__init__.py tests/test_smoke.py .gitignore
git commit -m "chore: scaffold razerfw package"
```

---

### Task 2: Version parsing and comparison

Dotted-numeric versions (`1.02.00`). An unparseable version must report as unknown, never as "up to date" — that failure mode would tell a user their firmware is current when we have no idea.

**Files:**
- Create: `src/razerfw/core/__init__.py`
- Create: `src/razerfw/core/version.py`
- Test: `tests/core/test_version.py`

- [ ] **Step 1: Write the failing test**

Create `tests/core/__init__.py` (empty) and `tests/core/test_version.py`:

```python
import pytest

from razerfw.core.version import Version


def test_parses_dotted_numeric():
    v = Version.parse("1.02.00")
    assert v is not None
    assert v.components == (1, 2, 0)


def test_str_returns_original_text():
    assert str(Version.parse("1.02.00")) == "1.02.00"


def test_unparseable_returns_none():
    assert Version.parse("") is None
    assert Version.parse("nonsense") is None
    assert Version.parse("1.x.0") is None


def test_compares_component_wise_not_lexically():
    # Lexical comparison would wrongly say "1.10" < "1.9"
    assert Version.parse("1.9") < Version.parse("1.10")


def test_missing_components_treated_as_zero():
    assert Version.parse("1.2") == Version.parse("1.2.0")
    assert Version.parse("2") > Version.parse("1.9.9")


def test_equality_ignores_zero_padding_differences():
    assert Version.parse("1.02.00") == Version.parse("1.2.0")


@pytest.mark.parametrize("older,newer", [("1.0.0", "1.0.1"), ("1.0.9", "1.1.0"), ("0.9", "1.0")])
def test_ordering(older, newer):
    assert Version.parse(older) < Version.parse(newer)


def test_equal_versions_have_equal_hash():
    assert hash(Version.parse("1.2")) == hash(Version.parse("1.2.0")) == hash(Version.parse("1.2.0.0"))


def test_version_usable_as_set_member():
    assert len({Version.parse("1.2"), Version.parse("1.2.0")}) == 1


def test_version_usable_as_dict_key():
    lookup = {Version.parse("1.2.0"): "found"}
    assert lookup[Version.parse("1.2")] == "found"


def test_parse_none_returns_none():
    assert Version.parse(None) is None


def test_absurdly_long_input_returns_none_rather_than_raising():
    """parse() must never raise. Python's int() rejects >4300-digit strings."""
    assert Version.parse("9" * 5000) is None
```

The last five tests pin the properties this module exists to guarantee. `__hash__` is
hand-written, so without them a later "simplification" to `hash(self.components)` would
silently break dict/set lookups with no failing test. And `parse()` returning `Optional`
is the module's whole contract — the index loader in Task 4 feeds it values straight from
a YAML file, so an exception escaping from `int()` is a real crash path, not a hypothetical.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/core/test_version.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.core'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/core/__init__.py` (empty), then `src/razerfw/core/version.py`:

```python
"""Dotted-numeric firmware versions (e.g. "1.02.00")."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import total_ordering

_PATTERN = re.compile(r"^\d+(\.\d+)*$", re.ASCII)


def _pad(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Right-pad the shorter tuple with zeros so both compare component-wise."""
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)), b + (0,) * (width - len(b))


@total_ordering
@dataclass(frozen=True)
class Version:
    components: tuple[int, ...]
    raw: str

    @classmethod
    def parse(cls, text: str | None) -> Version | None:
        """Parse a dotted-numeric version. Returns None if unparseable.

        Callers MUST treat None as "unknown" and never as "up to date".
        """
        if text is None:
            return None
        text = text.strip()
        if not _PATTERN.match(text):
            return None
        try:
            components = tuple(int(p) for p in text.split("."))
        except ValueError:
            # Backstop, not a replacement for the regex gate above: int()
            # rejects absurdly long digit strings (Python's integer-string
            # conversion limit). parse() must never raise.
            return None
        return cls(components=components, raw=text)

    def __str__(self) -> str:
        return self.raw

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        left, right = _pad(self.components, other.components)
        return left == right

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        left, right = _pad(self.components, other.components)
        return left < right

    def __hash__(self) -> int:
        stripped = list(self.components)
        while stripped and stripped[-1] == 0:
            stripped.pop()
        return hash(tuple(stripped))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/core/test_version.py -v`
Expected: `14 passed` (11 plain tests + 1 parametrized test with 3 cases)

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core tests/core
git commit -m "feat: add Version value type with component-wise comparison"
```

---

### Task 3: Razer report framing

The 90-byte report structure and its XOR checksum, taken from OpenRazer's `razer_report` struct and `razer_calculate_crc()`.

Layout: `[0]` status, `[1]` transaction_id, `[2:4]` remaining_packets (big-endian), `[4]` protocol_type, `[5]` data_size, `[6]` command_class, `[7]` command_id, `[8:88]` arguments, `[88]` crc, `[89]` reserved. The checksum is the XOR of bytes at indices 2 through 87 inclusive.

**Files:**
- Create: `src/razerfw/transport/__init__.py`
- Create: `src/razerfw/transport/report.py`
- Test: `tests/transport/test_report.py`

- [ ] **Step 1: Write the failing test**

Create `tests/transport/__init__.py` (empty) and `tests/transport/test_report.py`:

```python
import pytest

from razerfw.transport.report import ARGUMENTS_SIZE, REPORT_SIZE, RazerReport, checksum


def test_packed_report_is_90_bytes():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02)
    assert len(report.pack()) == REPORT_SIZE


def test_field_offsets():
    report = RazerReport(
        command_class=0x03,
        command_id=0x0A,
        data_size=0x02,
        transaction_id=0x1F,
        arguments=bytes([0xAA, 0xBB]),
    )
    raw = report.pack()
    assert raw[0] == 0x00      # status
    assert raw[1] == 0x1F      # transaction_id
    assert raw[2:4] == b"\x00\x00"  # remaining_packets
    assert raw[4] == 0x00      # protocol_type
    assert raw[5] == 0x02      # data_size
    assert raw[6] == 0x03      # command_class
    assert raw[7] == 0x0A      # command_id
    assert raw[8] == 0xAA
    assert raw[9] == 0xBB
    assert raw[89] == 0x00     # reserved


def test_checksum_is_xor_of_bytes_2_through_87():
    body = bytes(range(90))
    expected = 0
    for i in range(2, 88):
        expected ^= body[i]
    assert checksum(body) == expected


def test_pack_sets_checksum_byte():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02)
    raw = report.pack()
    assert raw[88] == checksum(raw)


def test_checksum_rejects_wrong_length():
    with pytest.raises(ValueError, match="90"):
        checksum(bytes(50))


def test_arguments_are_zero_padded_to_80_bytes():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=b"\x01")
    raw = report.pack()
    assert raw[8] == 0x01
    assert raw[9:88] == bytes(79)


def test_arguments_normalised_to_80_bytes_on_construction():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=b"\x01")
    assert len(report.arguments) == ARGUMENTS_SIZE


def test_exactly_80_bytes_of_arguments_accepted():
    report = RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=bytes(80))
    assert len(report.pack()) == REPORT_SIZE


def test_arguments_longer_than_80_bytes_rejected():
    with pytest.raises(ValueError, match="80"):
        RazerReport(command_class=0x00, command_id=0x81, data_size=0x02, arguments=bytes(81)).pack()


def test_unpack_roundtrips():
    original = RazerReport(
        command_class=0x00, command_id=0x81, data_size=0x02,
        transaction_id=0x1F, arguments=bytes([0x01, 0x02]),
    )
    restored = RazerReport.unpack(original.pack())
    assert restored.command_class == 0x00
    assert restored.command_id == 0x81
    assert restored.data_size == 0x02
    assert restored.transaction_id == 0x1F
    assert restored.arguments[:2] == bytes([0x01, 0x02])


def test_unpack_preserves_every_field():
    original = RazerReport(
        command_class=0x03, command_id=0x0A, data_size=0x05,
        arguments=bytes(range(80)), transaction_id=0x1F,
        status=0x01, remaining_packets=0xBEEF, protocol_type=0x02,
    )
    assert RazerReport.unpack(original.pack()) == original


def test_unpack_rejects_wrong_length():
    with pytest.raises(ValueError, match="90"):
        RazerReport.unpack(bytes(50))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/transport/test_report.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.transport'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/transport/__init__.py` (empty), then `src/razerfw/transport/report.py`:

```python
"""Razer's 90-byte HID feature report.

Layout mirrors OpenRazer's `struct razer_report`:

    [0]     status
    [1]     transaction_id
    [2:4]   remaining_packets (big-endian)
    [4]     protocol_type
    [5]     data_size
    [6]     command_class
    [7]     command_id
    [8:88]  arguments (80 bytes, zero-padded)
    [88]    checksum
    [89]    reserved
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

REPORT_SIZE = 90
ARGUMENTS_SIZE = 80
_STRUCT = struct.Struct(">BBHBBBB80sBB")

# Checksum covers these byte indices, inclusive of start, exclusive of stop.
_CHECKSUM_START, _CHECKSUM_STOP = 2, 88


def checksum(raw: bytes) -> int:
    """XOR of report bytes 2..87. Matches OpenRazer's razer_calculate_crc()."""
    if len(raw) != REPORT_SIZE:
        raise ValueError(f"report must be exactly {REPORT_SIZE} bytes, got {len(raw)}")
    result = 0
    for byte in raw[_CHECKSUM_START:_CHECKSUM_STOP]:
        result ^= byte
    return result


@dataclass(frozen=True)
class RazerReport:
    command_class: int
    command_id: int
    data_size: int
    arguments: bytes = b""
    transaction_id: int = 0xFF
    status: int = 0x00
    remaining_packets: int = 0x0000
    protocol_type: int = 0x00

    def __post_init__(self) -> None:
        if len(self.arguments) > ARGUMENTS_SIZE:
            raise ValueError(
                f"arguments must be at most {ARGUMENTS_SIZE} bytes, got {len(self.arguments)}"
            )
        object.__setattr__(self, "arguments", self.arguments.ljust(ARGUMENTS_SIZE, b"\x00"))

    def pack(self) -> bytes:
        raw = _STRUCT.pack(
            self.status,
            self.transaction_id,
            self.remaining_packets,
            self.protocol_type,
            self.data_size,
            self.command_class,
            self.command_id,
            self.arguments,
            0x00,  # checksum placeholder
            0x00,  # reserved
        )
        return raw[:_CHECKSUM_STOP] + bytes([checksum(raw)]) + raw[_CHECKSUM_STOP + 1 :]

    @classmethod
    def unpack(cls, raw: bytes) -> RazerReport:
        if len(raw) != REPORT_SIZE:
            raise ValueError(f"report must be exactly {REPORT_SIZE} bytes, got {len(raw)}")
        (status, transaction_id, remaining, protocol, size,
         cmd_class, cmd_id, arguments, _crc, _reserved) = _STRUCT.unpack(raw)
        return cls(
            command_class=cmd_class,
            command_id=cmd_id,
            data_size=size,
            arguments=arguments,
            transaction_id=transaction_id,
            status=status,
            remaining_packets=remaining,
            protocol_type=protocol,
        )
```

Note there is deliberately no `checksum_valid()` helper. Validating a *received*
report is the driver's concern (Task 10 does it with the module-level `checksum()`),
and an instance method that ignores `self` to validate someone else's bytes would be
a confused API. Keep this module to framing only.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/transport/test_report.py -v`
Expected: `12 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/transport tests/transport
git commit -m "feat: add Razer 90-byte report framing and XOR checksum"
```

---

### Task 4: Index schema and loader

**Files:**
- Create: `src/razerfw/index/__init__.py`
- Create: `src/razerfw/index/schema.py`
- Test: `tests/index/test_schema.py`

- [ ] **Step 1: Write the failing test**

Create `tests/index/__init__.py` (empty) and `tests/index/test_schema.py`:

```python
import pytest

from razerfw.core.version import Version
from razerfw.index.schema import Index, IndexError_, Trust

VALID = """
schema_version: 1
devices:
  - name: "Razer Test Mouse"
    usb_id: "1532:0001"
    driver: mouse
    trust: untested
    bootloader_usb_id: null
    notes: "fixture"
    firmware:
      - version: "1.02.00"
        url: "https://example.invalid/a.exe"
        sha256: "aa"
        blobs:
          - role: main
            path: "Resources/fw.bin"
            sha256: "bb"
      - version: "1.04.00"
        url: "https://example.invalid/b.exe"
        sha256: "cc"
        blobs:
          - role: main
            path: "Resources/fw.bin"
            sha256: "dd"
"""


def test_loads_devices(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(VALID)
    index = Index.load(path)
    assert len(index.devices) == 1
    assert index.devices[0].name == "Razer Test Mouse"
    assert index.devices[0].driver == "mouse"
    assert index.devices[0].trust is Trust.UNTESTED


def test_latest_returns_highest_version_not_last_listed(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(VALID)
    entry = Index.load(path).devices[0]
    assert entry.latest.version == Version.parse("1.04.00")


def test_rejects_unknown_schema_version(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 99\ndevices: []\n")
    with pytest.raises(IndexError_, match="unsupported schema_version"):
        Index.load(path)


def test_rejects_malformed_usb_id(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "nope"\n'
        "    driver: mouse\n    trust: untested\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="malformed usb_id"):
        Index.load(path)


def test_rejects_unknown_trust_value(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: totally-fine\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="unknown trust"):
        Index.load(path)


def test_rejects_unparseable_firmware_version(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "not-a-version"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aa"\n        blobs: []\n'
    )
    with pytest.raises(IndexError_, match="unparseable firmware version"):
        Index.load(path)


def test_entry_with_no_firmware_has_no_latest(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: []\n"
    )
    assert Index.load(path).devices[0].latest is None


def test_missing_required_field_names_the_field(tmp_path):
    """A contributor who omits a key must get an actionable error, not a KeyError."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="missing required field 'name'"):
        Index.load(path)


def test_rejects_non_mapping_document(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("- just\n- a\n- list\n")
    with pytest.raises(IndexError_, match="top-level document must be a mapping"):
        Index.load(path)


def test_rejects_non_mapping_device_entry(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\ndevices:\n  - just-a-string\n")
    with pytest.raises(IndexError_, match="each device entry must be a mapping"):
        Index.load(path)


def test_rejects_missing_devices_key(tmp_path):
    """A missing `devices:` key is an editing mistake, not an empty index."""
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\n")
    with pytest.raises(IndexError_, match="missing required top-level"):
        Index.load(path)


def test_rejects_non_list_devices(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\ndevices: not-a-list\n")
    with pytest.raises(IndexError_, match="'devices' must be a list"):
        Index.load(path)


def test_rejects_non_list_firmware(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: not-a-list\n"
    )
    with pytest.raises(IndexError_, match="'firmware' must be a list"):
        Index.load(path)


def test_rejects_non_list_blobs(tmp_path):
    """Forgetting the '- ' on a single blob is a plausible hand-editing slip."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aa"\n        blobs:\n'
        '          role: main\n          path: "x"\n          sha256: "bb"\n'
    )
    with pytest.raises(IndexError_, match="'blobs' must be a list"):
        Index.load(path)


def test_rejects_non_mapping_blob(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aa"\n        blobs:\n          - "path role sha256"\n'
    )
    with pytest.raises(IndexError_, match="each blob must be a mapping"):
        Index.load(path)


def test_require_str_rejects_non_mapping_directly(tmp_path):
    """_require_str must not rely on callers having type-checked for it."""
    from razerfw.index.schema import _require_str

    with pytest.raises(IndexError_, match="expected a mapping"):
        _require_str("not-a-dict", "role", tmp_path / "devices.yaml", "ctx")


def test_rejects_empty_mapping_firmware(tmp_path):
    """`or []` would coerce a wrong-type falsy value before the list check runs."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: {}\n"
    )
    with pytest.raises(IndexError_, match="'firmware' must be a list"):
        Index.load(path)


def test_rejects_empty_mapping_blobs(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aa"\n        blobs: {}\n'
    )
    with pytest.raises(IndexError_, match="'blobs' must be a list"):
        Index.load(path)


def test_rejects_non_scalar_field_value(tmp_path):
    """A list where a string belongs must not silently stringify."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aa"\n        blobs:\n'
        '          - role: [a, b]\n            path: "x"\n            sha256: "bb"\n'
    )
    with pytest.raises(IndexError_, match="must be a scalar"):
        Index.load(path)


def test_rejects_non_string_version(tmp_path):
    """An unquoted YAML version parses as a float and must not crash the loader."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        "      - version: 1.0\n"  # deliberately unquoted
        '        url: "https://example.invalid/a.exe"\n        sha256: "aa"\n        blobs: []\n'
    )
    with pytest.raises(IndexError_, match="unparseable firmware version"):
        Index.load(path)


def test_rejects_non_scalar_optional_field(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    notes: [a, b]\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="must be a scalar"):
        Index.load(path)
```

Every `match=` above names a distinctive fragment of the real message rather than a
bare keyword. That is deliberate: `pytest.raises(match=...)` regex-searches the whole
stringified exception, which includes the file path, and pytest names the `tmp_path`
directory after the test function. A bare `match="trust"` therefore matches
`.../test_rejects_unknown_trust_val0/` and passes even if the loader raises a totally
wrong message. Each replacement contains a space or a quote so it cannot match a path.

The last three tests exist because `devices.yaml` is edited by hand by contributors
adding hardware. Every malformed-input path must surface as `IndexError_`, because
that is the only exception the CLI catches — anything else reaches the user as an
unhandled traceback.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/index/test_schema.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.index'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/index/__init__.py` (empty), then `src/razerfw/index/schema.py`:

```python
"""Metadata index: what firmware exists, for which device.

The index ships inside the installed package and is never fetched over the
network. Updating it means updating razerfw.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import yaml

from razerfw.core.version import Version

SCHEMA_VERSION = 1
_USB_ID = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{4}$")


class IndexError_(Exception):
    """Raised when the index file is malformed. Named with a trailing underscore
    to avoid shadowing the builtin IndexError."""


def _require_str(raw: object, key: str, path: Path, context: str) -> str:
    """Fetch a required string field, naming what is missing and where.

    devices.yaml is community-maintained, so a contributor who omits a field
    must get an actionable message. Direct indexing would raise a bare
    KeyError, which the CLI does not catch — it only handles IndexError_.

    Takes `object` rather than `dict` deliberately: `key not in raw` is generic
    containment and can spuriously succeed on a string, so this must reject
    non-mappings itself rather than trusting callers to have checked.
    """
    if not isinstance(raw, dict):
        raise IndexError_(
            f"{path}: {context}: expected a mapping, got {type(raw).__name__}"
        )
    if key not in raw:
        raise IndexError_(f"{path}: {context}: missing required field {key!r}")
    value = raw[key]
    if isinstance(value, (list, dict)):
        raise IndexError_(
            f"{path}: {context}: field {key!r} must be a scalar, "
            f"got {type(value).__name__}"
        )
    return str(value)


def _optional_str(
    raw: dict, key: str, path: Path, context: str, default: str | None
) -> str | None:
    """Like _require_str but the field may be absent. A present container value
    is still rejected — a list where a string belongs is a mistake, not a default."""
    if key not in raw or raw[key] is None:
        return default
    value = raw[key]
    if isinstance(value, (list, dict)):
        raise IndexError_(
            f"{path}: {context}: field {key!r} must be a scalar, got {type(value).__name__}"
        )
    return str(value)


def _require_list(raw: dict, key: str, path: Path, context: str) -> list:
    """Fetch a field that must be a list, defaulting an absent (None) value to [].

    Deliberately checks `is None` rather than falsiness: `{}` is falsy but not a
    list, and must still be rejected rather than silently coerced to [].
    """
    value = raw.get(key)
    if value is None:
        value = []
    if not isinstance(value, list):
        raise IndexError_(
            f"{path}: {context}: {key!r} must be a list, got {type(value).__name__}"
        )
    return value


class Trust(Enum):
    UNTESTED = "untested"
    COMMUNITY_TESTED = "community-tested"
    MAINTAINER_VERIFIED = "maintainer-verified"


@dataclass(frozen=True)
class Blob:
    role: str
    path: str
    sha256: str


@dataclass(frozen=True)
class FirmwareRelease:
    version: Version
    url: str
    sha256: str
    blobs: tuple[Blob, ...]


@dataclass(frozen=True)
class IndexEntry:
    name: str
    usb_id: str          # normalised lowercase "1532:0576"
    driver: str
    trust: Trust
    bootloader_usb_id: str | None
    notes: str
    firmware: tuple[FirmwareRelease, ...]

    @property
    def latest(self) -> FirmwareRelease | None:
        """Highest version, not last listed — ordering in the file is not trusted."""
        if not self.firmware:
            return None
        return max(self.firmware, key=lambda release: release.version)


@dataclass(frozen=True)
class Index:
    devices: tuple[IndexEntry, ...]

    @classmethod
    def load(cls, path: Path) -> Index:
        try:
            data = yaml.safe_load(path.read_text()) or {}
        except yaml.YAMLError as exc:
            raise IndexError_(f"{path}: invalid YAML: {exc}") from exc

        if not isinstance(data, dict):
            raise IndexError_(
                f"{path}: top-level document must be a mapping, got {type(data).__name__}"
            )

        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise IndexError_(
                f"{path}: unsupported schema_version {version!r}, expected {SCHEMA_VERSION}"
            )

        devices = data.get("devices")
        if devices is None:
            raise IndexError_(f"{path}: missing required top-level 'devices' key")
        if not isinstance(devices, list):
            raise IndexError_(
                f"{path}: 'devices' must be a list, got {type(devices).__name__}"
            )

        return cls(devices=tuple(cls._entry(raw, path) for raw in devices))

    @staticmethod
    def _entry(raw: object, path: Path) -> IndexEntry:
        if not isinstance(raw, dict):
            raise IndexError_(
                f"{path}: each device entry must be a mapping, got {type(raw).__name__}"
            )

        usb_id = str(raw.get("usb_id", ""))
        if not _USB_ID.match(usb_id):
            raise IndexError_(f"{path}: malformed usb_id {usb_id!r}, expected 'vvvv:pppp'")

        try:
            trust = Trust(raw.get("trust"))
        except ValueError as exc:
            valid = ", ".join(t.value for t in Trust)
            raise IndexError_(
                f"{path}: {usb_id}: unknown trust {raw.get('trust')!r}, expected one of: {valid}"
            ) from exc

        firmware_raw = _require_list(raw, "firmware", path, usb_id)
        releases = tuple(Index._firmware(entry, path, usb_id) for entry in firmware_raw)

        return IndexEntry(
            name=_require_str(raw, "name", path, usb_id),
            usb_id=usb_id.lower(),
            driver=_require_str(raw, "driver", path, usb_id),
            trust=trust,
            bootloader_usb_id=_optional_str(raw, "bootloader_usb_id", path, usb_id, default=None),
            notes=_optional_str(raw, "notes", path, usb_id, default=""),
            firmware=releases,
        )

    @staticmethod
    def _firmware(entry: object, path: Path, usb_id: str) -> FirmwareRelease:
        if not isinstance(entry, dict):
            raise IndexError_(
                f"{path}: {usb_id}: each firmware entry must be a mapping, "
                f"got {type(entry).__name__}"
            )

        # `version` is the one required field that bypasses _require_str and goes
        # straight to Version.parse, which assumes str | None. An unquoted YAML
        # version (e.g. `version: 1.0`) parses as a float, so the type must be
        # checked here rather than trusting parse() to reject it gracefully.
        version_value = entry.get("version")
        parsed = Version.parse(version_value) if isinstance(version_value, str) else None
        if parsed is None:
            raise IndexError_(
                f"{path}: {usb_id}: unparseable firmware version {version_value!r}"
            )
        where = f"{usb_id} firmware {parsed}"

        blobs_raw = _require_list(entry, "blobs", path, where)
        blobs = tuple(Index._blob(b, path, where) for b in blobs_raw)

        return FirmwareRelease(
            version=parsed,
            url=_require_str(entry, "url", path, where),
            sha256=_require_str(entry, "sha256", path, where),
            blobs=blobs,
        )

    @staticmethod
    def _blob(b: object, path: Path, where: str) -> Blob:
        if not isinstance(b, dict):
            raise IndexError_(
                f"{path}: {where}: each blob must be a mapping, got {type(b).__name__}"
            )
        return Blob(
            role=_require_str(b, "role", path, where),
            path=_require_str(b, "path", path, where),
            sha256=_require_str(b, "sha256", path, where),
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/index/test_schema.py -v`
Expected: `21 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/index tests/index
git commit -m "feat: add metadata index schema with validation"
```

---

### Task 5: Seed the shipped index

The BlackShark is seeded with **two** entries — `1532:0576` (USB-cable mode) and `1532:0577` (2.4 GHz wireless dongle) — the same physical headset under two USB product IDs, discovered on real hardware during implementation. Both carry an **empty** `firmware` list. We do not yet know a real download URL or checksum, and inventing one would be worse than admitting we don't know — `check` will report `no firmware known` rather than a fabricated "up to date".

**Files:**
- Create: `src/razerfw/index/devices.yaml`
- Test: `tests/index/test_shipped_index.py`

- [ ] **Step 1: Write the failing test**

Create `tests/index/test_shipped_index.py`:

```python
from importlib.resources import files

from razerfw.index.schema import Index, Trust


def shipped_path():
    return files("razerfw.index").joinpath("devices.yaml")


def test_shipped_index_is_valid():
    index = Index.load(shipped_path())
    assert len(index.devices) >= 1


def test_blackshark_v3_pro_present():
    index = Index.load(shipped_path())
    entry = next(d for d in index.devices if d.usb_id == "1532:0576")
    assert entry.driver == "kraken"
    assert entry.trust is Trust.UNTESTED


def test_blackshark_recognised_in_both_usb_and_wireless_modes():
    """The BlackShark V3 Pro presents 1532:0576 on its USB cable and 1532:0577
    on the wireless dongle. Both must be recognised so `check` never reports the
    headset as unknown just because it is on the dongle."""
    by_id = {d.usb_id: d for d in Index.load(shipped_path()).devices}
    assert "1532:0576" in by_id, "USB-cable PID missing"
    assert "1532:0577" in by_id, "wireless-dongle PID missing"
    assert by_id["1532:0576"].driver == by_id["1532:0577"].driver == "kraken"


def test_no_device_claims_verified_without_firmware():
    """A trust tier above untested is a claim someone flashed it successfully."""
    for device in Index.load(shipped_path()).devices:
        if device.trust is not Trust.UNTESTED:
            assert device.firmware, f"{device.usb_id} claims {device.trust} but lists no firmware"


def test_usb_ids_are_unique():
    ids = [d.usb_id for d in Index.load(shipped_path()).devices]
    assert len(ids) == len(set(ids))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/index/test_shipped_index.py -v`
Expected: FAIL — file `devices.yaml` does not exist

- [ ] **Step 3: Create the index**

Create `src/razerfw/index/devices.yaml`:

```yaml
# razerfw device index.
#
# trust:
#   untested            - nobody has flashed this successfully with razerfw
#   community-tested    - a user reported a successful flash
#   maintainer-verified - a maintainer flashed it and confirmed the result
#
# Never raise a trust tier without evidence. Never commit firmware blobs.
#
# Some Razer devices present different USB product IDs depending on how they
# are connected. The BlackShark V3 Pro enumerates as 1532:0576 over its USB
# cable ("BlackShark V3 Pro USB") and 1532:0577 on the 2.4 GHz wireless dongle
# ("BlackShark V3 Pro"). Both are the same headset and both must be recognised
# by `check`, but firmware is flashed over the USB cable only (the 0576 PID).
schema_version: 1
devices:
  - name: "Razer BlackShark V3 Pro (USB)"
    usb_id: "1532:0576"
    driver: kraken
    trust: untested
    bootloader_usb_id: null   # unknown until observed in bootloader mode
    notes: >-
      Wireless headset in USB-cable mode. Interfaces 0-4 are USB Audio Class;
      interface 5 is the HID control channel. Two firmware images expected
      (headset + dongle). This is the PID to flash over — flash via USB cable only.
    firmware: []              # no verified download URL or checksum yet

  - name: "Razer BlackShark V3 Pro (Wireless)"
    usb_id: "1532:0577"
    driver: kraken
    trust: untested
    bootloader_usb_id: null
    notes: >-
      Same headset as 1532:0576, enumerated on the 2.4 GHz wireless dongle.
      Recognised by `check` so the device is not reported as unknown when on
      the dongle, but firmware must be flashed in USB-cable mode (1532:0576).
    firmware: []              # flash over the USB PID, not this one
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/index/test_shipped_index.py -v`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/index/devices.yaml tests/index/test_shipped_index.py
git commit -m "feat: seed device index with BlackShark V3 Pro entry"
```

---

### Task 6: Device model and index resolver

**Files:**
- Create: `src/razerfw/core/device.py`
- Create: `src/razerfw/index/resolver.py`
- Test: `tests/core/test_device.py`
- Test: `tests/index/test_resolver.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/core/test_device.py`:

```python
from pathlib import Path

from razerfw.core.device import DetectedDevice


def make(vid=0x1532, pid=0x0576):
    return DetectedDevice(
        vendor_id=vid, product_id=pid, name="Razer Test", hidraw_path=Path("/dev/hidraw6")
    )


def test_usb_id_is_lowercase_zero_padded():
    assert make().usb_id == "1532:0576"


def test_usb_id_pads_small_product_ids():
    assert make(pid=0x0001).usb_id == "1532:0001"
```

Create `tests/index/test_resolver.py`:

```python
from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.index.schema import Index
from razerfw.index.resolver import resolve

YAML = """
schema_version: 1
devices:
  - name: "Razer Test Mouse"
    usb_id: "1532:0001"
    driver: mouse
    trust: untested
    firmware: []
  - name: "Razer Test Keyboard"
    usb_id: "1532:0002"
    driver: keyboard
    trust: untested
    firmware: []
"""


def build_index(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(YAML)
    return Index.load(path)


def device(pid):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="x", hidraw_path=Path("/dev/hidraw0")
    )


def test_resolves_known_device(tmp_path):
    entry = resolve(build_index(tmp_path), device(0x0001))
    assert entry is not None
    assert entry.name == "Razer Test Mouse"


def test_resolves_correct_entry_among_several(tmp_path):
    """A multi-device index must return the matching entry, not just the first."""
    entry = resolve(build_index(tmp_path), device(0x0002))
    assert entry is not None
    assert entry.name == "Razer Test Keyboard"


def test_unknown_device_resolves_to_none(tmp_path):
    assert resolve(build_index(tmp_path), device(0xFFFF)) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/core/test_device.py tests/index/test_resolver.py -v`
Expected: FAIL — `ModuleNotFoundError` for `razerfw.core.device`

- [ ] **Step 3: Write the implementations**

Create `src/razerfw/core/device.py`:

```python
"""A Razer device found on the system."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

RAZER_VENDOR_ID = 0x1532


@dataclass(frozen=True)
class DetectedDevice:
    vendor_id: int
    product_id: int
    name: str
    hidraw_path: Path

    @property
    def usb_id(self) -> str:
        return f"{self.vendor_id:04x}:{self.product_id:04x}"
```

Create `src/razerfw/index/resolver.py`:

```python
"""Map a detected device to its index entry."""

from __future__ import annotations

from razerfw.core.device import DetectedDevice
from razerfw.index.schema import Index, IndexEntry


def resolve(index: Index, device: DetectedDevice) -> IndexEntry | None:
    """Return the index entry for `device`, or None if it isn't known."""
    for entry in index.devices:
        if entry.usb_id == device.usb_id:
            return entry
    return None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/core/test_device.py tests/index/test_resolver.py -v`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/device.py src/razerfw/index/resolver.py tests/core/test_device.py tests/index/test_resolver.py
git commit -m "feat: add DetectedDevice model and index resolver"
```

---

### Task 7: Device detection from sysfs

Scans `/sys/class/hidraw/hidraw*/device/uevent` for `HID_ID=0003:00001532:XXXXXXXX`. Root is passed in as a parameter so tests can use a fake tree — no mocking library needed.

A device may expose several hidraw nodes; we keep the first per USB ID so `check` prints one row per physical device.

**Files:**
- Create: `src/razerfw/core/detect.py`
- Test: `tests/core/test_detect.py`

- [ ] **Step 1: Write the failing test**

Create `tests/core/test_detect.py`:

```python
from razerfw.core.detect import detect_devices


def make_node(root, node, hid_id, name):
    device_dir = root / node / "device"
    device_dir.mkdir(parents=True)
    (device_dir / "uevent").write_text(
        f"DRIVER=razerkraken\nHID_ID={hid_id}\nHID_NAME={name}\n"
    )


def test_finds_razer_device(tmp_path):
    make_node(tmp_path, "hidraw6", "0003:00001532:00000576", "Razer Inc BlackShark V3 Pro USB")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert len(found) == 1
    assert found[0].usb_id == "1532:0576"
    assert found[0].name == "Razer Inc BlackShark V3 Pro USB"
    assert found[0].hidraw_path.name == "hidraw6"


def test_ignores_non_razer_devices(tmp_path):
    make_node(tmp_path, "hidraw0", "0003:0000046D:0000C33F", "Logitech G815")
    assert detect_devices(sysfs_root=tmp_path, dev_root=tmp_path) == []


def test_deduplicates_multiple_nodes_for_one_device(tmp_path):
    make_node(tmp_path, "hidraw6", "0003:00001532:00000576", "Razer BlackShark")
    make_node(tmp_path, "hidraw7", "0003:00001532:00000576", "Razer BlackShark")
    assert len(detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)) == 1


def test_tolerates_unreadable_uevent(tmp_path):
    (tmp_path / "hidraw9").mkdir(parents=True)  # no device/uevent at all
    make_node(tmp_path, "hidraw6", "0003:00001532:00000576", "Razer BlackShark")
    assert len(detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)) == 1


def test_missing_sysfs_root_returns_empty(tmp_path):
    assert detect_devices(sysfs_root=tmp_path / "nope", dev_root=tmp_path) == []


def test_results_sorted_by_usb_id(tmp_path):
    make_node(tmp_path, "hidraw1", "0003:00001532:00000999", "Razer B")
    make_node(tmp_path, "hidraw0", "0003:00001532:00000111", "Razer A")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert [d.usb_id for d in found] == ["1532:0111", "1532:0999"]


def test_tolerates_undecodable_uevent(tmp_path):
    """A uevent with invalid UTF-8 must skip that node, not crash the whole scan."""
    good = tmp_path / "hidraw6" / "device"
    good.mkdir(parents=True)
    (good / "uevent").write_text("HID_ID=0003:00001532:00000576\nHID_NAME=Razer X\n")
    bad = tmp_path / "hidraw7" / "device"
    bad.mkdir(parents=True)
    (bad / "uevent").write_bytes(b"\xff\xfe not valid utf-8")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert len(found) == 1
    assert found[0].usb_id == "1532:0576"


def test_skips_device_with_malformed_hid_id(tmp_path):
    make_node(tmp_path, "hidraw6", "not-a-valid-hid-id", "Razer X")
    make_node(tmp_path, "hidraw7", "0003:00001532:00000576", "Razer Y")
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert [d.usb_id for d in found] == ["1532:0576"]


def test_uevent_value_containing_equals_is_preserved(tmp_path):
    """MODALIAS lines contain '='/':'; splitting on the first '=' must not drop the device."""
    d = tmp_path / "hidraw6" / "device"
    d.mkdir(parents=True)
    (d / "uevent").write_text(
        "DRIVER=razerkraken\n"
        "HID_ID=0003:00001532:00000576\n"
        "MODALIAS=hid:b0003g0001v00001532p00000576\n"
        "HID_NAME=Razer X\n"
    )
    found = detect_devices(sysfs_root=tmp_path, dev_root=tmp_path)
    assert len(found) == 1
    assert found[0].usb_id == "1532:0576"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/core/test_detect.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.core.detect'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/core/detect.py`:

```python
"""Find Razer devices by scanning sysfs for hidraw nodes.

Deliberately does not use OpenRazer's sysfs attributes: they are 0440
root:openrazer and unreadable by a normal user. See CLAUDE.md.
"""

from __future__ import annotations

from pathlib import Path

from razerfw.core.device import RAZER_VENDOR_ID, DetectedDevice

DEFAULT_SYSFS_ROOT = Path("/sys/class/hidraw")
DEFAULT_DEV_ROOT = Path("/dev")


def _parse_uevent(text: str) -> dict[str, str]:
    fields = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if value:
            fields[key] = value
    return fields


def _parse_hid_id(hid_id: str) -> tuple[int, int] | None:
    """Parse 'HID_ID=0003:00001532:00000576' into (vendor, product)."""
    parts = hid_id.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[1], 16), int(parts[2], 16)
    except ValueError:
        return None


def detect_devices(
    sysfs_root: Path = DEFAULT_SYSFS_ROOT,
    dev_root: Path = DEFAULT_DEV_ROOT,
) -> list[DetectedDevice]:
    """Return one DetectedDevice per distinct Razer USB ID, sorted by USB ID."""
    if not sysfs_root.is_dir():
        return []

    seen: dict[str, DetectedDevice] = {}
    for node in sorted(sysfs_root.glob("hidraw*")):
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
        seen.setdefault(device.usb_id, device)

    return [seen[key] for key in sorted(seen)]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/core/test_detect.py -v`
Expected: `9 passed`

- [ ] **Step 5: Verify against real hardware (read-only, no device I/O)**

Run: `.venv/bin/python -c "from razerfw.core.detect import detect_devices; print(detect_devices())"`
Expected: exactly one `DetectedDevice` for the BlackShark V3 Pro. Its `usb_id` is
**either `1532:0576` (USB-cable mode) or `1532:0577` (wireless dongle mode)** —
the same headset presents different PIDs by connection mode and switches live, so
do not assert a specific one. Cross-check the printed `usb_id` against
`lsusb -d 1532:`; they must agree. The `hidraw_path` is typically
`/dev/hidraw6` but the number moves on re-enumeration.

Record the actual `usb_id` and `hidraw_path` you observe — Task 12's probe targets
this same device.

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/core/detect.py tests/core/test_detect.py
git commit -m "feat: detect Razer devices by scanning sysfs hidraw nodes"
```

---

### Task 8: Transport protocol and fake transport

`FakeTransport` is what lets every later task be tested without hardware. It records what was sent and replays canned responses.

**Files:**
- Create: `src/razerfw/transport/base.py`
- Test: `tests/transport/test_base.py`

- [ ] **Step 1: Write the failing test**

Create `tests/transport/test_base.py`:

```python
import pytest

from razerfw.transport.base import FakeTransport, Transport, TransportError


def test_fake_transport_satisfies_transport_protocol():
    """FakeTransport must be a structural Transport, or drivers tested against it
    would pass while diverging from the real HidrawTransport interface."""
    assert isinstance(FakeTransport(responses=[]), Transport)


def test_records_sent_reports():
    transport = FakeTransport(responses=[bytes(90)])
    transport.send_feature_report(bytes(90))
    assert len(transport.sent) == 1


def test_returns_queued_responses_in_order():
    first, second = bytes([1]) + bytes(89), bytes([2]) + bytes(89)
    transport = FakeTransport(responses=[first, second])
    assert transport.get_feature_report() == first
    assert transport.get_feature_report() == second


def test_raises_when_responses_exhausted():
    transport = FakeTransport(responses=[])
    with pytest.raises(TransportError, match="no queued response"):
        transport.get_feature_report()


def test_context_manager_marks_closed():
    with FakeTransport(responses=[]) as transport:
        assert not transport.closed
    assert transport.closed
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/transport/test_base.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.transport.base'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/transport/base.py`:

```python
"""Transport abstraction: how reports get to and from a device."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


class TransportError(Exception):
    """Raised when a device cannot be reached or does not respond."""


@runtime_checkable
class Transport(Protocol):
    def send_feature_report(self, payload: bytes) -> None: ...
    def get_feature_report(self) -> bytes: ...
    def close(self) -> None: ...


class FakeTransport:
    """In-memory transport for tests. Records sends, replays queued responses."""

    def __init__(self, responses: list[bytes]) -> None:
        self.sent: list[bytes] = []
        self._responses = list(responses)
        self.closed = False

    def send_feature_report(self, payload: bytes) -> None:
        self.sent.append(payload)

    def get_feature_report(self) -> bytes:
        if not self._responses:
            raise TransportError("no queued response")
        return self._responses.pop(0)

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> FakeTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/transport/test_base.py -v`
Expected: `5 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/transport/base.py tests/transport/test_base.py
git commit -m "feat: add Transport protocol and FakeTransport for hardware-free tests"
```

---

### Task 9: Driver ABC

Phase 1 implements `read_version()` only. The flashing methods exist on the ABC so the interface is stable, but raise `NotImplementedError` — no flashing code ships in this phase, and a test pins that.

**Files:**
- Create: `src/razerfw/drivers/__init__.py`
- Create: `src/razerfw/drivers/base.py`
- Test: `tests/drivers/test_base.py`

- [ ] **Step 1: Write the failing test**

Create `tests/drivers/__init__.py` (empty) and `tests/drivers/test_base.py`:

```python
import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import RazerDriver
from razerfw.transport.base import FakeTransport


class StubDriver(RazerDriver):
    def read_version(self) -> Version:
        return Version.parse("1.00")


def make():
    return StubDriver(FakeTransport(responses=[]))


def test_subclass_must_implement_read_version():
    with pytest.raises(TypeError, match="read_version"):
        RazerDriver(FakeTransport(responses=[]))  # abstract


def test_default_transaction_id_is_0xff():
    assert RazerDriver.transaction_id == 0xFF


def test_driver_holds_its_transport():
    transport = FakeTransport(responses=[])
    assert StubDriver(transport).transport is transport


@pytest.mark.parametrize("method,args", [
    ("enter_bootloader", ()),
    ("flash", (b"", lambda done, total: None)),
    ("verify", (b"",)),
    ("reset", ()),
])
def test_flashing_methods_are_not_implemented_in_phase_1(method, args):
    """Phase 1 ships no flashing code. If this test starts failing, someone
    implemented flashing outside its phase."""
    with pytest.raises(NotImplementedError, match="phase 3"):
        getattr(make(), method)(*args)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/drivers/test_base.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.drivers'`

- [ ] **Step 3: Write the ABC**

Create `src/razerfw/drivers/__init__.py` (empty), then `src/razerfw/drivers/base.py`:

```python
"""Device-family driver interface.

Adding hardware support should mean one new module here plus one index entry,
and no other code changes. If it doesn't, the abstraction is wrong.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable

from razerfw.core.version import Version
from razerfw.transport.base import Transport


class DriverError(Exception):
    """Raised when a device responds in a way the driver cannot interpret."""


class RazerDriver(ABC):
    #: Razer transaction ID this device family expects. Varies per family;
    #: determined empirically per device. See docs/hardware-notes.md.
    transaction_id: int = 0xFF

    def __init__(self, transport: Transport) -> None:
        self.transport = transport

    @abstractmethod
    def read_version(self) -> Version:
        """Read the running firmware version. Read-only."""

    # --- Phase 3. Deliberately unimplemented; do not fill these in here. ---

    def enter_bootloader(self) -> None:
        raise NotImplementedError("flashing arrives in phase 3")

    def flash(self, image: bytes, progress: Callable[[int, int], None]) -> None:
        raise NotImplementedError("flashing arrives in phase 3")

    def verify(self, image: bytes) -> bool:
        raise NotImplementedError("flashing arrives in phase 3")

    def reset(self) -> None:
        raise NotImplementedError("flashing arrives in phase 3")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/drivers/test_base.py -v`
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/drivers/__init__.py src/razerfw/drivers/base.py tests/drivers
git commit -m "feat: add RazerDriver ABC with phase-3 methods stubbed"
```

---

### Task 10: Kraken driver and registry

Uses `command_class=0x00`, `command_id=0x81`, `data_size=0x02`. The response carries the major version in `arguments[0]` and minor in `arguments[1]`.

**Files:**
- Create: `src/razerfw/drivers/kraken.py`
- Create: `src/razerfw/drivers/registry.py`
- Test: `tests/drivers/test_kraken.py`
- Test: `tests/drivers/test_registry.py`

- [ ] **Step 1: Write the failing test**

Create `tests/drivers/test_kraken.py`:

```python
import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.kraken import KrakenDriver
from razerfw.transport.base import FakeTransport
from razerfw.transport.report import RazerReport


def response(major, minor, status=0x02):
    return RazerReport(
        command_class=0x00, command_id=0x81, data_size=0x02,
        arguments=bytes([major, minor]), status=status,
    ).pack()


def test_reads_version():
    transport = FakeTransport(responses=[response(1, 2)])
    assert KrakenDriver(transport).read_version() == Version.parse("1.02")


def test_renders_minor_zero_padded():
    transport = FakeTransport(responses=[response(1, 2)])
    assert str(KrakenDriver(transport).read_version()) == "1.02"


def test_sends_correct_command():
    transport = FakeTransport(responses=[response(1, 2)])
    KrakenDriver(transport).read_version()
    sent = RazerReport.unpack(transport.sent[0])
    assert sent.command_class == 0x00
    assert sent.command_id == 0x81
    assert sent.data_size == 0x02


def test_sends_drivers_transaction_id():
    transport = FakeTransport(responses=[response(1, 2)])
    driver = KrakenDriver(transport)
    driver.read_version()
    assert RazerReport.unpack(transport.sent[0]).transaction_id == driver.transaction_id


def test_rejects_response_with_bad_checksum():
    corrupt = bytearray(response(1, 2))
    corrupt[88] ^= 0xFF
    transport = FakeTransport(responses=[bytes(corrupt)])
    with pytest.raises(DriverError, match="checksum"):
        KrakenDriver(transport).read_version()


def test_rejects_device_failure_status():
    transport = FakeTransport(responses=[response(1, 2, status=0x03)])
    with pytest.raises(DriverError, match="status"):
        KrakenDriver(transport).read_version()


@pytest.mark.parametrize("raw", [bytes(0), bytes(50), bytes(89), bytes(91), bytes(200)])
def test_rejects_wrong_length_response_without_crashing(raw):
    """A truncated or over-long hidraw read must raise DriverError, never
    IndexError (raw[88]) or ValueError (checksum() on a non-90-byte buffer)."""
    transport = FakeTransport(responses=[raw])
    with pytest.raises(DriverError, match="90-byte response"):
        KrakenDriver(transport).read_version()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/drivers/test_kraken.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.drivers.kraken'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/drivers/kraken.py`:

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/drivers/test_kraken.py -v`
Expected: `11 passed`

- [ ] **Step 5: Write the failing registry test**

Create `tests/drivers/test_registry.py`:

```python
import pytest

from importlib.resources import files

from razerfw.drivers.kraken import KrakenDriver
from razerfw.drivers.registry import UnknownDriverError, driver_for
from razerfw.index.schema import Index


def test_resolves_kraken_by_name():
    assert driver_for("kraken") is KrakenDriver


def test_unknown_driver_name_raises():
    with pytest.raises(UnknownDriverError, match="nosuchdriver"):
        driver_for("nosuchdriver")


def test_error_lists_available_drivers():
    with pytest.raises(UnknownDriverError, match="available drivers"):
        driver_for("nosuchdriver")


def test_every_shipped_driver_name_resolves():
    """Every `driver:` in the shipped index must map to a real driver, or `check`
    would raise UnknownDriverError at runtime instead of at test time. Catches a
    typo like `driver: krakn` in devices.yaml."""
    index = Index.load(files("razerfw.index").joinpath("devices.yaml"))
    for entry in index.devices:
        assert driver_for(entry.driver) is not None
```

- [ ] **Step 6: Run it to verify it fails**

Run: `.venv/bin/pytest tests/drivers/test_registry.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.drivers.registry'`

- [ ] **Step 7: Write the registry**

Create `src/razerfw/drivers/registry.py`:

```python
"""Map an index entry's `driver` name to its implementing class."""

from __future__ import annotations

from razerfw.drivers.base import RazerDriver
from razerfw.drivers.kraken import KrakenDriver


class UnknownDriverError(Exception):
    """Raised when the index names a driver that does not exist."""


_DRIVERS: dict[str, type[RazerDriver]] = {
    "kraken": KrakenDriver,
}


def driver_for(name: str) -> type[RazerDriver]:
    try:
        return _DRIVERS[name]
    except KeyError as exc:
        available = ", ".join(sorted(_DRIVERS))
        raise UnknownDriverError(
            f"unknown driver {name!r}; available drivers: {available}"
        ) from exc
```

- [ ] **Step 8: Run all driver tests to verify they pass**

Run: `.venv/bin/pytest tests/drivers/ -v`
Expected: `22 passed` (7 base + 11 kraken + 4 registry)

- [ ] **Step 9: Commit**

```bash
git add src/razerfw/drivers/kraken.py src/razerfw/drivers/registry.py tests/drivers/test_kraken.py tests/drivers/test_registry.py
git commit -m "feat: add Kraken driver firmware version read and driver registry"
```

---

### Task 11: hidraw transport and udev rule

Real device I/O via `HIDIOCSFEATURE`/`HIDIOCGFEATURE` ioctls. The buffer is 91 bytes: a leading report-ID byte of `0x00` followed by the 90-byte report.

**Files:**
- Create: `src/razerfw/transport/hidraw.py`
- Create: `packaging/udev/99-razerfw.rules`
- Test: `tests/transport/test_hidraw.py`

(`docs/hardware-notes.md` is created by Task 12, not here.)

The ioctl request numbers this task computes have been verified on Python 3.14:
`hidiocsfeature(91) == 0xC05B4806` and `hidiocgfeature(91) == 0xC05B4807`. Both have
the high bit set, but `fcntl.ioctl` accepts them (the syscall reaches the kernel and
returns `ENOTTY` on a non-hidraw fd rather than raising `OverflowError`) — so the real
I/O in Task 12 will not trip over the historical large-request-number limitation.

- [ ] **Step 1: Write the failing test**

Only the pure ioctl-number arithmetic is unit-testable; actual I/O is covered by the hardware step. Create `tests/transport/test_hidraw.py`:

```python
import pytest

from razerfw.transport.base import TransportError
from razerfw.transport.hidraw import BUFFER_SIZE, HidrawTransport, _ioc, hidiocgfeature, hidiocsfeature


def test_ioc_packs_fields():
    # dir=3 (READ|WRITE), type='H', nr=0x06, size=91
    assert _ioc(3, ord("H"), 0x06, 91) == (3 << 30) | (91 << 16) | (ord("H") << 8) | 0x06


def test_set_feature_ioctl_number():
    assert hidiocsfeature(91) == _ioc(3, ord("H"), 0x06, 91)


def test_get_feature_ioctl_number():
    assert hidiocgfeature(91) == _ioc(3, ord("H"), 0x07, 91)


def test_buffer_is_report_plus_report_id_byte():
    assert BUFFER_SIZE == 91


def test_opening_missing_device_raises_transport_error(tmp_path):
    with pytest.raises(TransportError, match="cannot open"):
        HidrawTransport(tmp_path / "hidraw404")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/transport/test_hidraw.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.transport.hidraw'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/transport/hidraw.py`:

```python
"""Real device I/O over /dev/hidrawN using HID feature reports.

Sending a feature report requires opening the node read-write, even for a
read-only version query. See packaging/udev/99-razerfw.rules.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

from razerfw.transport.base import TransportError
from razerfw.transport.report import REPORT_SIZE

#: Leading report-ID byte (0x00) plus the 90-byte report.
BUFFER_SIZE = REPORT_SIZE + 1

_IOC_WRITE, _IOC_READ = 1, 2
_HID_IOC_MAGIC = ord("H")
_NR_SET_FEATURE, _NR_GET_FEATURE = 0x06, 0x07


def _ioc(direction: int, type_: int, nr: int, size: int) -> int:
    return (direction << 30) | (size << 16) | (type_ << 8) | nr


def hidiocsfeature(size: int) -> int:
    return _ioc(_IOC_WRITE | _IOC_READ, _HID_IOC_MAGIC, _NR_SET_FEATURE, size)


def hidiocgfeature(size: int) -> int:
    return _ioc(_IOC_WRITE | _IOC_READ, _HID_IOC_MAGIC, _NR_GET_FEATURE, size)


class HidrawTransport:
    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self._fd = os.open(path, os.O_RDWR)
        except OSError as exc:
            raise TransportError(
                f"cannot open {path}: {exc.strerror}. "
                "Install packaging/udev/99-razerfw.rules and join the 'razerfw' group, "
                "or run with sudo."
            ) from exc

    def send_feature_report(self, payload: bytes) -> None:
        if len(payload) != REPORT_SIZE:
            raise TransportError(f"payload must be {REPORT_SIZE} bytes, got {len(payload)}")
        buffer = bytearray([0x00]) + payload
        try:
            fcntl.ioctl(self._fd, hidiocsfeature(BUFFER_SIZE), buffer)
        except OSError as exc:
            raise TransportError(f"SET_FEATURE failed on {self.path}: {exc.strerror}") from exc

    def get_feature_report(self) -> bytes:
        buffer = bytearray(BUFFER_SIZE)
        buffer[0] = 0x00
        try:
            fcntl.ioctl(self._fd, hidiocgfeature(BUFFER_SIZE), buffer)
        except OSError as exc:
            raise TransportError(f"GET_FEATURE failed on {self.path}: {exc.strerror}") from exc
        return bytes(buffer[1:])

    def close(self) -> None:
        if getattr(self, "_fd", None) is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> HidrawTransport:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
```

- [ ] **Step 4: Create the udev rule**

Create `packaging/udev/99-razerfw.rules`:

```
# Grant the 'razerfw' group read-write access to Razer HID devices.
# Feature reports require O_RDWR even for read-only version queries.
#
# Install:
#   sudo groupadd -f razerfw && sudo usermod -aG razerfw "$USER"
#   sudo cp packaging/udev/99-razerfw.rules /etc/udev/rules.d/
#   sudo udevadm control --reload-rules && sudo udevadm trigger
#   # log out and back in for the group change to take effect
KERNEL=="hidraw*", ATTRS{idVendor}=="1532", MODE="0660", GROUP="razerfw"
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/pytest tests/transport/test_hidraw.py -v`
Expected: `5 passed`

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/transport/hidraw.py packaging/udev/99-razerfw.rules tests/transport/test_hidraw.py
git commit -m "feat: add hidraw feature-report transport and udev rule"
```

---

### Task 12: Confirm the transaction ID against real hardware

`KrakenDriver.transaction_id = 0x1F` is a guess. This task determines it empirically. **Read-only** — it sends only firmware-version queries.

**Files:**
- Create: `tools/probe_transaction_id.py`
- Create: `docs/hardware-notes.md`
- Modify: `src/razerfw/drivers/kraken.py` (only if the probe disagrees with `0x1F`)

- [ ] **Step 1: Write the probe script**

Create `tools/probe_transaction_id.py`:

```python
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
```

- [ ] **Step 2: Run the probe**

Run: `.venv/bin/python tools/probe_transaction_id.py`

If it fails with a permissions error, either complete the udev install from Task 11 or run `sudo .venv/bin/python tools/probe_transaction_id.py`.

Expected: one or more candidates print `OK` with a plausible version (e.g. `1.02`). A version of `0.00` or `255.255` means the device echoed garbage — treat that as a failure, not a success.

- [ ] **Step 3: Record the finding**

Create `docs/hardware-notes.md`:

```markdown
# Hardware notes

Empirical findings from real devices. Update when new hardware is tested.

## Razer BlackShark V3 Pro

Presents two USB product IDs for the same physical headset, switching live with
connection mode:

- `1532:0576` — "BlackShark V3 Pro USB", USB-cable mode. **Flash target.**
- `1532:0577` — "BlackShark V3 Pro", 2.4 GHz wireless dongle mode.

- hidraw node: typically `/dev/hidraw6` (varies with re-enumeration).
- Interfaces 0–4: USB Audio Class. Interface 5: HID control channel.
- OpenRazer binds `razerkraken` to this device.

### Transaction ID

Probed with `tools/probe_transaction_id.py` on 2026-07-24.

**PID probed:** _fill in — 0576 or 0577, whichever was connected_
**hidraw node:** _fill in_

| Candidate | Result |
|---|---|
| 0x1F | _fill in_ |
| 0xFF | _fill in_ |
| 0x3F | _fill in_ |
| 0x08 | _fill in_ |

**Confirmed transaction ID:** _fill in_
**Firmware version read:** _fill in_

If the confirmed ID differs between the USB and wireless PIDs, record both.

### Bootloader

Unknown. Requires observing the device in bootloader mode (`lsusb -v`) to
determine its PID and whether it presents a standard USB DFU interface
(class 0xFE, subclass 0x01). See CLAUDE.md open questions.
```

Replace each `_fill in_` with the actual probe output. Record which PID was
connected when you probed (the headset may be on either 0576 or 0577). Leave the
bootloader section as-is; it is phase 2 work.

- [ ] **Step 4: Update the driver if needed**

If the probe shows a working ID other than `0x1F`, edit `src/razerfw/drivers/kraken.py` and change `transaction_id = 0x1F` to the confirmed value, updating the comment from "Provisional" to "Confirmed on BlackShark V3 Pro, see docs/hardware-notes.md".

If **no** candidate works, do not guess further. Stop and report — this means the headset uses a different command or report structure than assumed, which is phase 2 reverse-engineering work, not phase 1.

- [ ] **Step 5: Run the full suite to confirm nothing regressed**

Run: `.venv/bin/pytest -v`
Expected: all tests pass.

- [ ] **Step 6: Commit**

```bash
git add tools/probe_transaction_id.py docs/hardware-notes.md src/razerfw/drivers/kraken.py
git commit -m "feat: add read-only transaction ID probe and record hardware findings"
```

---

### Task 13: Check orchestration

Produces one `CheckResult` per detected device. Every failure mode maps to a status — nothing raises out of `run_check()`, because one unreadable device must not hide the others.

**Files:**
- Create: `src/razerfw/core/session.py`
- Test: `tests/core/test_session.py`

- [ ] **Step 1: Write the failing test**

Create `tests/core/test_session.py`:

```python
from pathlib import Path

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.session import Status, run_check
from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.index.schema import Index

YAML_WITH_FIRMWARE = """
schema_version: 1
devices:
  - name: "Razer Test Headset"
    usb_id: "1532:0576"
    driver: kraken
    trust: untested
    firmware:
      - version: "1.04.00"
        url: "https://example.invalid/a.exe"
        sha256: "aa"
        blobs: []
"""

YAML_NO_FIRMWARE = """
schema_version: 1
devices:
  - name: "Razer Test Headset"
    usb_id: "1532:0576"
    driver: kraken
    trust: untested
    firmware: []
"""


def index_from(tmp_path, text):
    path = tmp_path / "devices.yaml"
    path.write_text(text)
    return Index.load(path)


def device(pid=0x0576):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Test Headset",
        hidraw_path=Path("/dev/hidraw6"),
    )


def reader(version):
    return lambda _device, _entry: version


def failing_reader(_device, _entry):
    raise DriverError("device did not respond")


def exploding_reader(_device, _entry):
    raise ValueError("a bug, not a device-failure mode")


def test_reports_outdated(tmp_path):
    results = run_check(
        devices=[device()],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=reader(Version.parse("1.02.00")),
    )
    assert results[0].status is Status.OUTDATED
    assert results[0].latest == Version.parse("1.04.00")


def test_reports_up_to_date(tmp_path):
    results = run_check(
        devices=[device()],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=reader(Version.parse("1.04.00")),
    )
    assert results[0].status is Status.UP_TO_DATE


def test_newer_than_index_is_up_to_date(tmp_path):
    results = run_check(
        devices=[device()],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=reader(Version.parse("2.00.00")),
    )
    assert results[0].status is Status.UP_TO_DATE


def test_no_index_entry(tmp_path):
    results = run_check(
        devices=[device(pid=0xFFFF)],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=reader(Version.parse("1.02.00")),
    )
    assert results[0].status is Status.UNKNOWN_DEVICE


def test_entry_without_firmware_reports_no_firmware_known(tmp_path):
    results = run_check(
        devices=[device()],
        index=index_from(tmp_path, YAML_NO_FIRMWARE),
        read_version=reader(Version.parse("1.02.00")),
    )
    assert results[0].status is Status.NO_FIRMWARE_KNOWN


def test_unreadable_version_is_unreadable_not_up_to_date(tmp_path):
    """A device we cannot talk to must never be reported as current."""
    results = run_check(
        devices=[device()],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=failing_reader,
    )
    assert results[0].status is Status.UNREADABLE
    assert results[0].current is None


def test_unexpected_exception_propagates_not_swallowed(tmp_path):
    """run_check isolates the *expected* device-failure modes only. An unexpected
    exception is a bug and must propagate to the CLI's top-level handler, not be
    hidden as UNREADABLE. If someone broadens the except to bare Exception, this
    fails — and the CLI's error path would silently become dead code."""
    with pytest.raises(ValueError, match="a bug"):
        run_check(
            devices=[device()],
            index=index_from(tmp_path, YAML_WITH_FIRMWARE),
            read_version=exploding_reader,
        )


def test_one_failing_device_does_not_hide_others(tmp_path):
    def flaky(dev, _entry):
        if dev.product_id == 0x0576:
            raise DriverError("nope")
        return Version.parse("1.04.00")

    results = run_check(
        devices=[device(), device(pid=0x0001)],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=flaky,
    )
    assert len(results) == 2
    assert {r.status for r in results} == {Status.UNREADABLE, Status.UNKNOWN_DEVICE}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/core/test_session.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.core.session'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/core/session.py`:

```python
"""Orchestrate the read-only check pipeline: detect -> resolve -> read version."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.registry import UnknownDriverError, driver_for
from razerfw.index.resolver import resolve
from razerfw.index.schema import Index, IndexEntry
from razerfw.transport.base import TransportError
from razerfw.transport.hidraw import HidrawTransport


class Status(Enum):
    UP_TO_DATE = "up-to-date"
    OUTDATED = "outdated"
    UNKNOWN_DEVICE = "unknown device"
    NO_FIRMWARE_KNOWN = "no firmware known"
    UNREADABLE = "unreadable"
    IN_BOOTLOADER = "IN BOOTLOADER"


@dataclass(frozen=True)
class CheckResult:
    device: DetectedDevice
    entry: IndexEntry | None
    current: Version | None
    latest: Version | None
    status: Status
    detail: str = ""


VersionReader = Callable[[DetectedDevice, IndexEntry], Version]


def read_version_over_hidraw(device: DetectedDevice, entry: IndexEntry) -> Version:
    """Default reader: open the real device and ask its driver for the version."""
    driver_class = driver_for(entry.driver)
    with HidrawTransport(device.hidraw_path) as transport:
        return driver_class(transport).read_version()


def run_check(
    devices: Sequence[DetectedDevice],
    index: Index,
    read_version: VersionReader = read_version_over_hidraw,
) -> list[CheckResult]:
    """Check every device, isolating per-device failures.

    Every *expected* device-failure mode — a driver error, a transport/permission
    error, or an unknown driver — becomes an UNREADABLE status row rather than
    aborting the whole check, so one bad device can't hide the others. An
    unexpected exception (a genuine bug) is deliberately NOT swallowed: it
    propagates, and the CLI's top-level handler turns it into an error exit rather
    than this function hiding it as "unreadable"."""
    results = []
    for device in devices:
        entry = resolve(index, device)
        if entry is None:
            results.append(
                CheckResult(device, None, None, None, Status.UNKNOWN_DEVICE)
            )
            continue

        latest_release = entry.latest
        latest = latest_release.version if latest_release else None

        try:
            current = read_version(device, entry)
        except (DriverError, TransportError, UnknownDriverError) as exc:
            results.append(
                CheckResult(device, entry, None, latest, Status.UNREADABLE, str(exc))
            )
            continue

        if latest is None:
            status = Status.NO_FIRMWARE_KNOWN
        elif current < latest:
            status = Status.OUTDATED
        else:
            status = Status.UP_TO_DATE

        results.append(CheckResult(device, entry, current, latest, status))

    return results
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/core/test_session.py -v`
Expected: `8 passed`

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/session.py tests/core/test_session.py
git commit -m "feat: add check orchestration with per-device failure isolation"
```

---

### Task 14: CLI

**Files:**
- Create: `src/razerfw/cli/__init__.py`
- Create: `src/razerfw/cli/main.py`
- Test: `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing test**

Create `tests/cli/__init__.py` (empty) and `tests/cli/test_main.py`:

```python
from pathlib import Path

from razerfw.cli.main import (
    EXIT_ERROR,
    EXIT_NO_DEVICES,
    EXIT_OK,
    EXIT_OUTDATED,
    format_table,
    main,
)
from razerfw.core.device import DetectedDevice
from razerfw.core.session import CheckResult, Status
from razerfw.core.version import Version


def result(status, current="1.02.00", latest="1.04.00"):
    return CheckResult(
        device=DetectedDevice(0x1532, 0x0576, "Razer Test Headset", Path("/dev/hidraw6")),
        entry=None,
        current=Version.parse(current) if current else None,
        latest=Version.parse(latest) if latest else None,
        status=status,
    )


def test_table_includes_device_name_and_versions():
    out = format_table([result(Status.OUTDATED)])
    assert "Razer Test Headset" in out
    assert "1.02.00" in out
    assert "1.04.00" in out
    assert "outdated" in out


def test_table_renders_missing_version_as_dash():
    out = format_table([result(Status.UNREADABLE, current=None)])
    assert "-" in out
    assert "unreadable" in out


def test_empty_results_says_no_devices():
    assert "No Razer devices found" in format_table([])


def test_exit_ok_when_all_current(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.UP_TO_DATE).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.UP_TO_DATE)])
    assert main(["check"]) == EXIT_OK


def test_exit_code_signals_outdated(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.OUTDATED).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.OUTDATED)])
    assert main(["check"]) == EXIT_OUTDATED


def test_exit_code_when_no_devices(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [])
    assert main(["check"]) == EXIT_NO_DEVICES


def test_unexpected_error_becomes_clean_exit(monkeypatch, capsys):
    """An unexpected exception (which run_check deliberately lets propagate) must
    surface as a clean error exit, never a raw traceback dumped at the user."""
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.OUTDATED).device])

    def boom(**_):
        raise RuntimeError("kaboom")

    monkeypatch.setattr("razerfw.cli.main.run_check", boom)
    assert main(["check"]) == EXIT_ERROR
    assert "kaboom" in capsys.readouterr().err
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/cli/test_main.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.cli'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/cli/__init__.py` (empty), then `src/razerfw/cli/main.py`:

```python
"""razerfw command line interface.

Phase 1 provides `check` only. It is strictly read-only and performs no
network I/O — the index ships with the package.
"""

from __future__ import annotations

import argparse
import os
import sys
from importlib.resources import files

from razerfw.core.detect import detect_devices
from razerfw.core.session import CheckResult, Status, run_check
from razerfw.index.schema import Index, IndexError_

EXIT_OK = 0
EXIT_OUTDATED = 1
EXIT_NO_DEVICES = 2
EXIT_ERROR = 3

_HEADERS = ("DEVICE", "USB ID", "CURRENT", "LATEST", "STATUS")


def load_shipped_index() -> Index:
    return Index.load(files("razerfw.index").joinpath("devices.yaml"))


def format_table(results: list[CheckResult]) -> str:
    if not results:
        return "No Razer devices found."

    rows = [
        (
            result.device.name,
            result.device.usb_id,
            str(result.current) if result.current else "-",
            str(result.latest) if result.latest else "-",
            result.status.value,
        )
        for result in results
    ]

    widths = [max(len(row[i]) for row in (_HEADERS, *rows)) for i in range(len(_HEADERS))]
    lines = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(_HEADERS)).rstrip()]
    lines.append("  ".join("-" * w for w in widths))
    lines.extend("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows)

    notes = [
        f"\n{r.device.usb_id}: {r.detail}" for r in results if r.status is Status.UNREADABLE and r.detail
    ]
    return "\n".join(lines) + "".join(notes)


def _check() -> int:
    try:
        index = load_shipped_index()
    except IndexError_ as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    results = run_check(devices=detect_devices(), index=index)
    print(format_table(results))

    if not results:
        return EXIT_NO_DEVICES
    if any(r.status is Status.IN_BOOTLOADER for r in results):
        print(
            "\nA device is in bootloader mode — a previous flash may have been "
            "interrupted. Recovery arrives in phase 3.",
            file=sys.stderr,
        )
    if any(r.status is Status.OUTDATED for r in results):
        return EXIT_OUTDATED
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="razerfw", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("check", help="list Razer devices and their firmware status")

    args = parser.parse_args(argv)  # argparse exits on bad args; let that through
    try:
        if args.command == "check":
            return _check()
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 - top-level guard: never dump a traceback at a user
        # run_check deliberately lets unexpected exceptions propagate; this is
        # where they stop. Set RAZERFW_DEBUG=1 to get the traceback for a bug report.
        if os.environ.get("RAZERFW_DEBUG"):
            raise
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/cli/test_main.py -v`
Expected: `7 passed`

- [ ] **Step 5: Run the whole suite**

Run: `.venv/bin/pytest -v`
Expected: all tests pass (114 at this point).

- [ ] **Step 6: Run against real hardware**

Run: `.venv/bin/razerfw check`

Expected output shape (one row for whichever PID is connected — `1532:0576`
USB-cable mode or `1532:0577` wireless dongle mode):
```
DEVICE                       USB ID     CURRENT  LATEST  STATUS
---------------------------  ---------  -------  ------  -----------------
Razer Inc BlackShark V3 Pro  1532:0577  2.05     -       no firmware known
```

`LATEST` is `-` and the status is `no firmware known` because the index carries no
firmware entries yet. That is correct behaviour for phase 1, not a bug.

`CURRENT` only shows a real version if Task 12 has confirmed the driver's
`transaction_id` against the hardware. Until then — or if the wrong id is set —
`CURRENT` is `-` and the status is `unreadable`; that is expected and points back at
Task 12, not a defect in this task. Needs `sudo` or the udev rule (Task 11) to reach
the device.

- [ ] **Step 7: Commit**

```bash
git add src/razerfw/cli tests/cli
git commit -m "feat: add razerfw check command"
```

---

### Task 15: Bootloader-mode detection

The spec requires `check` to surface a device stranded in bootloader mode — that's exactly when the tool matters most. A device in bootloader mode presents a **different USB PID** and will not answer normal firmware-version queries, so it must be identified before we try to read a version.

Two detection routes: the per-device `bootloader_usb_id` from the index, and the generic `1532:110D` "Razer Bootloader" ID that Razer uses across several devices.

This won't trigger for the BlackShark V3 Pro yet — its `bootloader_usb_id` is `null` until someone observes it. The mechanism still ships, and the generic ID works today.

**Files:**
- Modify: `src/razerfw/index/resolver.py`
- Modify: `src/razerfw/core/session.py`
- Test: `tests/index/test_resolver.py` (append)
- Test: `tests/core/test_session.py` (append)

- [ ] **Step 1: Write the failing resolver test**

Append to `tests/index/test_resolver.py`:

```python
from razerfw.index.resolver import resolve_bootloader

YAML_WITH_BOOTLOADER = """
schema_version: 1
devices:
  - name: "Razer Test Mouse"
    usb_id: "1532:0001"
    driver: mouse
    trust: untested
    bootloader_usb_id: "1532:0002"
    firmware: []
"""


def test_resolves_device_by_its_bootloader_id(tmp_path):
    path = tmp_path / "bl.yaml"
    path.write_text(YAML_WITH_BOOTLOADER)
    entry = resolve_bootloader(Index.load(path), device(0x0002))
    assert entry is not None
    assert entry.name == "Razer Test Mouse"


def test_normal_id_is_not_a_bootloader_match(tmp_path):
    path = tmp_path / "bl.yaml"
    path.write_text(YAML_WITH_BOOTLOADER)
    assert resolve_bootloader(Index.load(path), device(0x0001)) is None


def test_null_bootloader_id_never_matches(tmp_path):
    assert resolve_bootloader(build_index(tmp_path), device(0x0001)) is None
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/index/test_resolver.py -v`
Expected: FAIL — `ImportError: cannot import name 'resolve_bootloader'`

- [ ] **Step 3: Add the resolver function**

Append to `src/razerfw/index/resolver.py`:

```python
#: Generic "Razer Bootloader" USB ID, used across several device families.
GENERIC_BOOTLOADER_IDS = frozenset({"1532:110d"})


def is_bootloader_id(usb_id: str) -> bool:
    """True if this USB ID is a known generic Razer bootloader."""
    return usb_id.lower() in GENERIC_BOOTLOADER_IDS


def resolve_bootloader(index: Index, device: DetectedDevice) -> IndexEntry | None:
    """Return the entry whose bootloader USB ID matches `device`, if any.

    A device in bootloader mode presents a different PID from its normal one and
    will not answer standard firmware-version queries.
    """
    for entry in index.devices:
        if entry.bootloader_usb_id and entry.bootloader_usb_id.lower() == device.usb_id:
            return entry
    return None
```

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/index/test_resolver.py -v`
Expected: `6 passed` (3 from Task 6 + 3 here)

- [ ] **Step 5: Write the failing session test**

Append to `tests/core/test_session.py`:

```python
YAML_WITH_BOOTLOADER_ID = """
schema_version: 1
devices:
  - name: "Razer Test Headset"
    usb_id: "1532:0576"
    driver: kraken
    trust: untested
    bootloader_usb_id: "1532:0577"
    firmware: []
"""


def reader_must_not_run(_device, _entry):
    # Named distinctly from exploding_reader (already defined for the propagation
    # test) to avoid silently redefining it in this same module.
    raise AssertionError("must not query a device that is in bootloader mode")


def test_device_matching_bootloader_id_reports_in_bootloader(tmp_path):
    results = run_check(
        devices=[device(pid=0x0577)],
        index=index_from(tmp_path, YAML_WITH_BOOTLOADER_ID),
        read_version=reader_must_not_run,
    )
    assert results[0].status is Status.IN_BOOTLOADER
    assert results[0].entry.name == "Razer Test Headset"


def test_generic_razer_bootloader_id_detected_without_index_entry(tmp_path):
    results = run_check(
        devices=[device(pid=0x110D)],
        index=index_from(tmp_path, YAML_WITH_FIRMWARE),
        read_version=reader_must_not_run,
    )
    assert results[0].status is Status.IN_BOOTLOADER
```

- [ ] **Step 6: Run it to verify it fails**

Run: `.venv/bin/pytest tests/core/test_session.py -v`
Expected: FAIL — the bootloader cases report `UNKNOWN_DEVICE`, or `exploding_reader` raises `AssertionError`.

- [ ] **Step 7: Update `run_check`**

In `src/razerfw/core/session.py`, change the import line:

```python
from razerfw.index.resolver import is_bootloader_id, resolve, resolve_bootloader
```

Then replace the body of `run_check`'s loop so bootloader detection runs *before* any attempt to read a version:

```python
    results = []
    for device in devices:
        # Bootloader mode first: the device presents a different PID and will
        # not answer standard queries, so never try to read a version from it.
        bootloader_entry = resolve_bootloader(index, device)
        if bootloader_entry is not None or is_bootloader_id(device.usb_id):
            results.append(
                CheckResult(
                    device,
                    bootloader_entry,
                    None,
                    None,
                    Status.IN_BOOTLOADER,
                    "device is in bootloader mode; a previous flash may have been interrupted",
                )
            )
            continue

        entry = resolve(index, device)
        if entry is None:
            results.append(
                CheckResult(device, None, None, None, Status.UNKNOWN_DEVICE)
            )
            continue

        latest_release = entry.latest
        latest = latest_release.version if latest_release else None

        try:
            current = read_version(device, entry)
        except (DriverError, TransportError, UnknownDriverError) as exc:
            results.append(
                CheckResult(device, entry, None, latest, Status.UNREADABLE, str(exc))
            )
            continue

        if latest is None:
            status = Status.NO_FIRMWARE_KNOWN
        elif current < latest:
            status = Status.OUTDATED
        else:
            status = Status.UP_TO_DATE

        results.append(CheckResult(device, entry, current, latest, status))

    return results
```

- [ ] **Step 8: Run the full suite**

Run: `.venv/bin/pytest -v`
Expected: all pass, including the two new session tests.

- [ ] **Step 9: Commit**

```bash
git add src/razerfw/index/resolver.py src/razerfw/core/session.py tests/index/test_resolver.py tests/core/test_session.py
git commit -m "feat: detect devices stranded in bootloader mode"
```

---

### Task 16: README and CLAUDE.md update

**Files:**
- Create: `README.md`
- Modify: `CLAUDE.md` (the "Current state" section)

- [ ] **Step 1: Write the README**

Create `README.md`:

```markdown
# razerfw

Linux firmware tooling for Razer peripherals.

Razer ships Windows-only firmware updaters, is absent from LVFS/fwupd, and
OpenRazer has no firmware write path. `razerfw` aims to close that gap.

**Status: phase 1.** `razerfw check` works — it detects Razer devices and reads
their firmware version. **Flashing is not implemented yet.**

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

Grant device access (feature reports need read-write on the hidraw node):

```bash
sudo groupadd -f razerfw && sudo usermod -aG razerfw "$USER"
sudo cp packaging/udev/99-razerfw.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
# log out and back in
```

## Usage

```bash
razerfw check
```

Exit codes: `0` all current, `1` something outdated, `2` no devices found,
`3` error.

## Design

See `docs/superpowers/specs/2026-07-24-razer-firmware-updater-design.md`.

`razerfw check` is read-only and makes no network requests — the device index
ships with the package.

## Contributing a device

Add an entry to `src/razerfw/index/devices.yaml`. Leave `trust: untested` unless
you have actually flashed the device successfully. Never commit firmware blobs.
```

- [ ] **Step 2: Update CLAUDE.md**

Replace the **Current state** section of `CLAUDE.md` with:

```markdown
## Current state

**Phase 1 complete.** `razerfw check` detects Razer devices, reads firmware
versions over hidraw, compares against the bundled index, and flags devices
stranded in bootloader mode. Read-only.

Implemented: `transport/` (report framing, hidraw ioctls), `drivers/` (ABC,
registry, `kraken.read_version()`), `index/` (schema, resolver, `devices.yaml`),
`core/` (version, device, detect, session), `cli/` (`check`).

Not implemented: everything in `fetch/`, and every `RazerDriver` method except
`read_version()` — those raise `NotImplementedError` and belong to phases 2-3.

Next: phase 2 (`extract`, decompilation, VM capture, golden traces).
```

- [ ] **Step 3: Verify the full suite still passes**

Run: `.venv/bin/pytest -v`
Expected: all pass.

- [ ] **Step 4: Commit**

```bash
git add README.md CLAUDE.md
git commit -m "docs: add README and mark phase 1 complete"
```

---

## Definition of done

- [x] `.venv/bin/pytest` passes with no hardware attached — **133 passing**
- [x] `razerfw check` prints a row for the BlackShark V3 Pro with a real firmware version — **confirmed 2026-07-24: `1532:0577  1.0  no firmware known`, read via OpenRazer cooperation** (the standard-protocol transaction-ID probe failed; the Kraken family uses a non-standard report — see hardware-notes)
- [x] `docs/hardware-notes.md` records the outcome — the standard protocol doesn't apply to this family; firmware read via OpenRazer sysfs (`v1.0`) is recorded instead
- [x] No firmware blobs, `.exe` files, or vendor binaries are tracked in git (`git ls-files | grep -Ei '\.(exe|bin|img)$'` returns nothing)
- [x] No `RazerDriver` method other than `read_version()` has an implementation (all four flashing methods raise `NotImplementedError`, pinned by a test)

## Post-review hardening (after the 16 tasks)

A final holistic review rated the phase READY TO MERGE. These follow-ups were applied on top; the per-task code blocks above predate them, so the committed source is authoritative where they differ.

- **Exit-code contract** (`cli/main.py`): added `EXIT_ATTENTION = 4`. A run where a
  device is `UNREADABLE` or `IN_BOOTLOADER` (and nothing is outdated) now returns 4
  instead of 0, so `razerfw check && …` can't read "couldn't check" as success.
  Precedence: `NO_DEVICES` / `OUTDATED` / `ATTENTION` / `OK`.
- **Production-wiring coverage** (`tests/core/test_session.py`): added a test for
  `read_version_over_hidraw` — the real `driver_for` → `HidrawTransport` → driver
  glue — which every other test had bypassed via an injected reader.
- **`bootloader_usb_id` normalisation** (`index/schema.py`): now lowercased at load,
  matching `usb_id`, so a caller reading it directly can't silently fail to match.
- **Doc corrections**: the "one module + one index entry" reusability claim now names
  the one-line registry edit; the README sample output is marked illustrative and
  documents exit code 4; `docs/known-issues.md` records the 2-vs-3-component version
  rendering asymmetry that surfaces once phase 2 adds real firmware entries.
