# Contributor Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `razerfw contribute` turns a stranger's unindexed Razer device into a verified, ready-to-PR index entry (recognition → provenance → deterministically drafted blobs), `razerfw index verify` re-checks entries (schema / live device / network), and a CI job verifies changed index entries at PR time.

**Architecture:** Three new focused modules (`index/emit.py`, `index/verify.py`, `fetch/draft.py`) plus a thin orchestrator (`core/contribute.py`), all reusing the existing detect/driver/transport/fetch stacks. The drafter is deterministic-or-refuses and is gated by a reproduction oracle against the hand-RE'd Ornata blob entry. No new device-write paths anywhere — everything in this plan is read-only on hardware.

**Tech Stack:** Python ≥3.11, PyYAML, pytest, existing razerfw internals, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-08-08-contributor-pipeline-design.md`
**Repo:** `/home/buga/Dev/razerfw-updater` (moved 2026-08-08; the old `openrazer-firmware-updater` path is an empty leftover). All commands below run from the repo root. The venv python is `.venv/bin/python`.

**Commit style (project convention):** imperative subject, body explaining *why*. End every commit body with:

```
Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_015LRiF7ZxVyBhUXYEA7BN91
```

**Codebase facts you need (verified 2026-08-08):**
- `IndexEntry` fields: `name, usb_id, driver, trust, bootloader_usb_id, notes, firmware, flash_usb_id=None, transaction_id=None` (`src/razerfw/index/schema.py:296`). `Blob` fields: `role, sha256, source, transport, path, encoding, start_address, size_key, sector_key, line_key, count_key, key` (`schema.py:268`).
- YAML types matter: `transaction_id` and `start_address` are **quoted hex strings** in the file (`"0xff"`, `"0x00002000"`); unquoted, PyYAML 1.1 reloads them as integers and `Index.load` rejects them.
- `read_version_over_hidraw(device, entry) -> Version` (`core/session.py:46`) — the direct read; `read_version_layered` consults OpenRazer first and MUST NOT be used to verify a contributed driver/tid pairing.
- `DetectedDevice`: `vendor_id, product_id, name, hidraw_path (Path|None), control_verified`; `.usb_id` property (`core/device.py`).
- `driver_for(name)` / `UnknownDriverError`, names `kraken|ornata|standard` (`drivers/registry.py`).
- `download_firmware(url, expected_sha256, cache_dir=DEFAULT_CACHE, opener=_default_opener)` (`fetch/download.py:36`); `_sha256(path)` helper exists in the same file. `Opener = Callable[[str], IO[bytes]]`.
- `extract_firmware(exe_path, dest_dir, blobs, runner=_default_runner)` (`fetch/extract.py:126`); `_default_runner` shells out to 7z.
- `read_resources(path) -> dict[str, object]` (`fetch/dotnet_resources.py:113`) — values are `str` (hex lines, metadata), `int` (counts), or `bytes` (sectors).
- `assemble.py`: `_assemble_intel_hex(resources, blob) -> bytes` validates count/keys/record checksums/contiguity via `_validate_hex_records` and `_write_padded_image(lines) -> (bytes, start, end)`; `find_resources_files(root, blob) -> list[Path]` (every candidate; the caller decides what none and several mean -- do **not** fold them together, see Task 8); `required_keys(blob)`; `ambiguous_resources_message(blob, matches)`; `assemble_from_file(path, blob)`; `AssembleError`.
- Updater metadata scheme (CustomerFWU2Point5, `docs/re/ornata-v3-x-updater.md`): resources `DeviceNum`, and per device N: `PID<N>`, `VID<N>`, `DevFWVer<N>`, `DevFWUpdate<N>`, `ExtraFWUpdate<N>`, `FlashFWUpdate<N>`, image lines `Dev<N>FWLine0..` with count `Dev<N>FWLineNum`. Ornata: `DeviceNum=2`, `PID1=0294`, `PID2=02A2`, `DevFWVer2=2.01.00`.
- Ornata shipped blob (the drafter's oracle): `line_key="Dev2FWLine"`, `count_key="Dev2FWLineNum"`, `start_address=0x00002000`, `sha256="abb2f88b97d1bc964c37e50b5af36e16084a0b85d5fe723372286ba4dfffc00a"`, encoding `intel_hex_lines`, source `resource`, transport `usb`.
- `select_usb_blob(entry, blobs)` raises `PayloadError` on zero USB blobs (`core/payload.py:25`).
- CLI: every subparser gets `allow_abbrev=False` via `parser_class` (`cli/main.py`, `main()` around line 430); commands dispatch through `_check()/_update(args)/...` functions; tests monkeypatch `razerfw.cli.main.detect_devices` etc. and call `main([...])`.
- Exit codes: `EXIT_OK=0, EXIT_OUTDATED=1, EXIT_NO_DEVICES=2, EXIT_ERROR=3, EXIT_ATTENTION=4`.
- `cache_root() -> Path` resolves `~/.cache/razerfw` through sudo (`fetch/cache.py:54`).
- Oracle test: `tests/fetch/test_shipped_index_hashes.py` iterates RESOURCE blobs, searches `CACHE_ROOTS` (`~/.cache/razerfw/{updater,ornata,deathadder}-extracted`), asserts reproduced sha256; **skips without the cache**.
- `Trust` enum values: `untested|community-tested|maintainer-verified`. `Status.UNKNOWN_DEVICE` exists in `core/session.py`.

---

### Task 1: Provenance-only refusal message in `select_usb_blob`

An entry contributed at the provenance tier has a release with `blobs: []`. Today `update` on it says "no blob in this release is writable over usb (found: none)" — true but unhelpful. Say why.

**Files:**
- Test: `tests/core/test_payload.py`
- Modify: `src/razerfw/core/payload.py:33-38`

- [ ] **Step 1: Write the failing test** (append to `tests/core/test_payload.py`; check its existing imports — it already imports `select_usb_blob`, `PayloadError`, and builds entries/blobs; follow its local helper style):

```python
def test_empty_blobs_refusal_names_the_provenance_tier():
    """A release with no blobs at all is the contributor provenance tier, not a
    data error -- the refusal should say so instead of the generic transport
    message."""
    entry = IndexEntry(
        name="Razer Test", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=(), transaction_id=0x1F,
    )
    with pytest.raises(PayloadError) as excinfo:
        select_usb_blob(entry, ())
    assert "provenance" in str(excinfo.value)
    assert "no flashable image is indexed" in str(excinfo.value)
```

Add whichever of `pytest`, `IndexEntry`, `Trust` the file does not already import (`from razerfw.index.schema import IndexEntry, Trust`).

- [ ] **Step 2: Run it to verify it fails**

Run: `cd /home/buga/Dev/razerfw-updater && .venv/bin/python -m pytest tests/core/test_payload.py -v`
Expected: the new test FAILS (message lacks "provenance").

- [ ] **Step 3: Implement** — in `src/razerfw/core/payload.py`, insert before the existing `if not usb:` check:

```python
    if not blobs:
        raise PayloadError(
            f"{entry.usb_id}: this release pins provenance only (the updater "
            "URL and its hash); no flashable image is indexed. Filling in the "
            "blobs is reverse-engineering work -- see CONTRIBUTING.md."
        )
```

- [ ] **Step 4: Run the test file again** — Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add tests/core/test_payload.py src/razerfw/core/payload.py
git commit  # subject: "Name the provenance tier in the empty-release refusal"
```

---

### Task 2: `index/emit.py` — serialize an entry back to YAML

**Files:**
- Create: `src/razerfw/index/emit.py`
- Test: `tests/index/test_emit.py`

- [ ] **Step 1: Write the failing tests** (`tests/index/test_emit.py`):

```python
"""entry_to_yaml must round-trip through Index.load for every shipped entry.

The quoting matters more than it looks: PyYAML resolves an unquoted `0xff` to
the integer 255 and the schema (correctly) rejects a non-string
transaction_id, so the emitter must force-quote every scalar that YAML 1.1
could reinterpret."""

from pathlib import Path

import yaml

from razerfw.cli.main import load_shipped_index
from razerfw.index.emit import entry_to_yaml
from razerfw.index.schema import Index


def roundtrip(entry, tmp_path: Path):
    text = "schema_version: 1\ndevices:\n" + entry_to_yaml(entry)
    path = tmp_path / "devices.yaml"
    path.write_text(text)
    loaded = Index.load(path)
    assert len(loaded.devices) == 1
    return loaded.devices[0]


def test_every_shipped_entry_roundtrips(tmp_path):
    for entry in load_shipped_index().devices:
        assert roundtrip(entry, tmp_path) == entry


def test_emitted_yaml_is_a_list_item():
    entry = load_shipped_index().devices[0]
    text = entry_to_yaml(entry)
    assert text.startswith("  - ")


def test_hex_scalars_stay_strings(tmp_path):
    ornata = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:02a2"
    )
    raw = yaml.safe_load("devices:\n" + entry_to_yaml(ornata))["devices"][0]
    assert raw["transaction_id"] == "0xff"
    assert raw["firmware"][0]["blobs"][0]["start_address"] == "0x00002000"
```

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/index/test_emit.py -v`
Expected: FAIL — `ModuleNotFoundError: razerfw.index.emit`.

- [ ] **Step 3: Implement** (`src/razerfw/index/emit.py`):

```python
"""Serialize an IndexEntry back into devices.yaml-shaped YAML.

The inverse of `Index.load` for a single entry, used by `razerfw contribute`
to print a ready-to-paste entry. Field order follows the shipped file's
convention. Scalars that YAML 1.1 would reinterpret (hex strings, versions,
IDs) are emitted double-quoted -- an unquoted `0xff` reloads as the integer
255 and the schema rejects it.
"""

from __future__ import annotations

import yaml

from razerfw.index.schema import Blob, FirmwareRelease, IndexEntry


class _Quoted(str):
    """A str that the dumper below always double-quotes."""


def _quoted_representer(dumper: yaml.Dumper, data: _Quoted):
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style='"')


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(_Quoted, _quoted_representer)


def _blob_mapping(blob: Blob) -> dict:
    out: dict = {
        "role": blob.role,
        "source": blob.source.value,
        "transport": blob.transport.value,
    }
    if blob.path is not None:
        out["path"] = blob.path
    if blob.encoding is not None:
        out["encoding"] = blob.encoding.value
    if blob.start_address is not None:
        out["start_address"] = _Quoted(f"0x{blob.start_address:08x}")
    if blob.size_key is not None:
        out["size_key"] = _Quoted(blob.size_key)
    if blob.sector_key is not None:
        out["sector_key"] = _Quoted(blob.sector_key)
    if blob.line_key is not None:
        out["line_key"] = _Quoted(blob.line_key)
    if blob.count_key is not None:
        out["count_key"] = _Quoted(blob.count_key)
    if blob.key is not None:
        out["key"] = _Quoted(blob.key)
    out["sha256"] = _Quoted(blob.sha256)
    return out


def _release_mapping(release: FirmwareRelease) -> dict:
    return {
        "version": _Quoted(str(release.version)),
        "url": _Quoted(release.url),
        "sha256": _Quoted(release.sha256),
        "blobs": [_blob_mapping(b) for b in release.blobs],
    }


def entry_to_yaml(entry: IndexEntry) -> str:
    """One entry as a `devices:` list item (2-space indented, `- ` prefixed)."""
    mapping: dict = {
        "name": entry.name,
        "usb_id": _Quoted(entry.usb_id),
        "driver": entry.driver,
    }
    if entry.transaction_id is not None:
        mapping["transaction_id"] = _Quoted(f"0x{entry.transaction_id:02x}")
    mapping["trust"] = entry.trust.value
    if entry.bootloader_usb_id is not None:
        mapping["bootloader_usb_id"] = _Quoted(entry.bootloader_usb_id)
    if entry.flash_usb_id is not None:
        mapping["flash_usb_id"] = _Quoted(entry.flash_usb_id)
    if entry.notes:
        mapping["notes"] = entry.notes
    mapping["firmware"] = [_release_mapping(r) for r in entry.firmware]
    text = yaml.dump(
        [mapping], Dumper=_Dumper, sort_keys=False, default_flow_style=False,
        width=88, allow_unicode=True,
    )
    # yaml.dump emits a top-level list ("- name: ..."); indent it under
    # `devices:` (two spaces, matching the shipped file).
    return "".join(f"  {line}\n" if line else "\n" for line in text.splitlines())
```

- [ ] **Step 4: Run to verify pass**

Run: `.venv/bin/python -m pytest tests/index/test_emit.py -v`
Expected: PASS. If `test_every_shipped_entry_roundtrips` fails on a field, fix the emitter (not the test) — equality against the loaded dataclass is the contract.

- [ ] **Step 5: Run the full suite** (`.venv/bin/python -m pytest`) — Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/index/emit.py tests/index/test_emit.py
git commit  # subject: "Add YAML emitter that round-trips index entries"
```

---

### Task 3: `download_unpinned` — first-time provenance pinning

`download_firmware` demands the expected sha256 up front; a contributor pinning an updater for the first time has none. Trust-on-first-use is the design: the hash is computed, printed, and CI later re-downloads from the same URL and compares.

**Files:**
- Modify: `src/razerfw/fetch/download.py`
- Test: `tests/fetch/test_download.py` (append; it already fakes `opener` with `io.BytesIO` — follow its style)

- [ ] **Step 1: Write the failing test** (append to `tests/fetch/test_download.py`):

```python
def test_download_unpinned_returns_path_and_hash(tmp_path):
    payload = b"exe bytes"
    expected = hashlib.sha256(payload).hexdigest()
    path, digest = download_unpinned(
        "https://example.invalid/u.exe", cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
    )
    assert digest == expected
    assert path == tmp_path / f"{expected}.exe"
    assert path.read_bytes() == payload


def test_download_unpinned_reuses_existing_file(tmp_path):
    payload = b"exe bytes"
    expected = hashlib.sha256(payload).hexdigest()
    (tmp_path / f"{expected}.exe").write_bytes(payload)

    def explode(url):
        raise AssertionError("network touched despite cache hit")

    # A second call cannot know the hash beforehand -- so unpinned always
    # downloads unless the caller passes the hash it learned last time.
    path, digest = download_unpinned(
        "https://example.invalid/u.exe", cache_dir=tmp_path,
        opener=explode, known_sha256=expected,
    )
    assert digest == expected
```

Add `download_unpinned` to the test file's imports from `razerfw.fetch.download`, and `hashlib`/`io` if missing.

- [ ] **Step 2: Run to verify failure**

Run: `.venv/bin/python -m pytest tests/fetch/test_download.py -v`
Expected: FAIL — `ImportError: cannot import name 'download_unpinned'`.

- [ ] **Step 3: Implement** — append to `src/razerfw/fetch/download.py` (reuse the module's existing `_CHUNK`, `_sha256`, `check_owner`, `restore_owner`, `Opener`, `_default_opener`; mirror `download_firmware`'s temp-file pattern):

```python
def download_unpinned(
    url: str,
    cache_dir: Path = DEFAULT_CACHE,
    opener: Opener = _default_opener,
    known_sha256: str | None = None,
) -> tuple[Path, str]:
    """Download without a pinned hash and return (path, computed sha256).

    Trust-on-first-use for `razerfw contribute`: the very first pinning of a
    vendor updater has no expected hash yet. The computed digest is returned
    for the contributor to publish; CI re-downloads from the same URL later
    and compares. `known_sha256` short-circuits to the pinned path when the
    caller already learned the hash (e.g. re-running contribute).
    """
    if known_sha256 is not None:
        cached = cache_dir / f"{known_sha256.lower()}.exe"
        if cached.exists() and _sha256(cached) == known_sha256.lower():
            return cached, known_sha256.lower()

    check_owner(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    restore_owner(cache_dir)

    tmp = cache_dir / ".unpinned.part"
    digest = hashlib.sha256()
    with opener(url) as stream, open(tmp, "wb") as out:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
            out.write(chunk)
    final = cache_dir / f"{digest.hexdigest()}.exe"
    tmp.replace(final)
    restore_owner(final)
    return final, digest.hexdigest()
```

(If `restore_owner(final)` on a file rather than a directory raises in this codebase, check how `download_firmware` finalizes its file and do the same.)

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/fetch/test_download.py -v` → PASS.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/fetch/download.py tests/fetch/test_download.py
git commit  # subject: "Add unpinned download for first-time provenance pinning"
```

---

### Task 4: `unpack_updater` — extraction without blob claims

**Files:**
- Modify: `src/razerfw/fetch/extract.py`
- Test: `tests/fetch/test_extract.py` (append; it already fakes `runner` — follow its style)

- [ ] **Step 1: Write the failing test** (append to `tests/fetch/test_extract.py`):

```python
def test_unpack_updater_runs_runner_without_blob_claims(tmp_path):
    calls = []

    def runner(exe_path, dest_dir):
        calls.append((exe_path, dest_dir))
        (dest_dir / "some.file").write_bytes(b"x")

    dest = tmp_path / "out"
    dest.mkdir()
    unpack_updater(tmp_path / "u.exe", dest, runner=runner)
    assert calls == [(tmp_path / "u.exe", dest)]
    assert (dest / "some.file").exists()
```

Add `unpack_updater` to the imports from `razerfw.fetch.extract`.

- [ ] **Step 2: Run to verify failure** — `.venv/bin/python -m pytest tests/fetch/test_extract.py -v` → ImportError.

- [ ] **Step 3: Implement** — in `src/razerfw/fetch/extract.py`, add above `extract_firmware`:

```python
def unpack_updater(
    exe_path: Path,
    dest_dir: Path,
    runner: Runner = _default_runner,
) -> None:
    """Unpack the updater with no blob expectations.

    `extract_firmware` verifies declared blobs as it goes; `contribute` has no
    blobs yet -- it unpacks to inventory what is there.
    """
    check_owner(dest_dir)
    runner(exe_path, dest_dir)
    restore_owner(dest_dir)
```

Then refactor `extract_firmware` to call it (replace its first three statements):

```python
def extract_firmware(
    exe_path: Path,
    dest_dir: Path,
    blobs: list[Blob],
    runner: Runner = _default_runner,
) -> list[tuple[Blob, Path]]:
    """Unpack exe_path into dest_dir and return each (blob, verified path)."""
    unpack_updater(exe_path, dest_dir, runner)
    return [(blob, verify_blob(dest_dir, blob)) for blob in blobs]
```

(Keep the original comment about handing the tree back before writing into it — move it into `unpack_updater`.)

- [ ] **Step 4: Run the fetch tests** — `.venv/bin/python -m pytest tests/fetch/ -v` → all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/fetch/extract.py tests/fetch/test_extract.py
git commit  # subject: "Factor blob-free unpacking out of extract_firmware"
```

---

### Task 5: expose the Intel-HEX span from the assembler

The drafter needs `(image, start, end)` — the assembler computes all three but returns only the image.

**Files:**
- Modify: `src/razerfw/fetch/assemble.py:190-236` (`_assemble_intel_hex`)
- Test: `tests/fetch/test_assemble.py` (append)

- [ ] **Step 1: Write the failing test** (append to `tests/fetch/test_assemble.py` — it already builds synthetic Intel-HEX resource tables; reuse its helper for a valid family, whatever it is named; the code below assumes a helper `intel_hex_resources()` returning a valid `(resources, blob)` pair — adapt to the file's actual helpers when writing):

```python
def test_intel_hex_image_and_span_returns_start_and_end():
    resources, blob = intel_hex_resources()
    image, start, end = intel_hex_image_and_span(resources, blob)
    assert image == _assemble_intel_hex(resources, blob)
    assert end - start == len(image)
```

Import `intel_hex_image_and_span` from `razerfw.fetch.assemble`. If the test file has no reusable valid-family helper, build the minimal one inline exactly as the file's existing happy-path test does (copy its resource dict).

- [ ] **Step 2: Run to verify failure** — ImportError.

- [ ] **Step 3: Implement** — in `src/razerfw/fetch/assemble.py`, split `_assemble_intel_hex`: everything through `image, start, end = _write_padded_image(lines)` and the `len(image) != end - start` check moves into a new function; the blob-start check stays in the wrapper:

```python
def intel_hex_image_and_span(
    resources: dict[str, object], blob: Blob
) -> tuple[bytes, int, int]:
    """Assemble an INTEL_HEX_LINES blob and return (image, start, end).

    Public because the contribute drafter needs the span: a drafted blob's
    `start_address` is *derived* from the records, not declared by anyone.
    All validation (`count`, per-record checksums, contiguity, span == length)
    happens here; the `blob.start_address` cross-check stays in
    `_assemble_intel_hex`, which is the index-driven path.
    """
    _require(blob, line_key=blob.line_key, count_key=blob.count_key)
    count = resources.get(blob.count_key)
    if not isinstance(count, int):
        raise AssembleError(
            f"blob {blob.role!r}: count resource {blob.count_key!r} is "
            f"{type(count).__name__}, expected an integer"
        )

    lines = []
    for index in range(count):
        line = resources.get(f"{blob.line_key}{index}")
        if not isinstance(line, str):
            raise AssembleError(
                f"blob {blob.role!r}: resource {blob.line_key}{index} is missing "
                f"or not a string ({blob.count_key} says there are {count})"
            )
        lines.append(line)

    present = 0
    while f"{blob.line_key}{present}" in resources:
        present += 1
    if present != count:
        raise AssembleError(
            f"blob {blob.role!r}: {blob.count_key} says {count} lines but "
            f"{present} are present"
        )

    _validate_hex_records(lines, blob)
    image, start, end = _write_padded_image(lines)
    if len(image) != end - start:
        raise AssembleError(
            f"blob {blob.role!r}: assembled {len(image)} bytes but the records "
            f"span {end - start} ({start:#010x}..{end:#010x})"
        )
    return image, start, end


def _assemble_intel_hex(resources: dict[str, object], blob: Blob) -> bytes:
    image, start, end = intel_hex_image_and_span(resources, blob)
    if blob.start_address is not None and start != blob.start_address:
        raise AssembleError(
            f"blob {blob.role!r}: records start at {start:#010x} but the index "
            f"says the image loads at {blob.start_address:#010x}"
        )
    return image
```

The body is the existing code moved verbatim — no behavior change on the index-driven path.

- [ ] **Step 4: Run assemble tests + the full suite** — `.venv/bin/python -m pytest tests/fetch/test_assemble.py -v && .venv/bin/python -m pytest` → all PASS (the oracle test skips without cache; if this machine has `~/.cache/razerfw`, it must PASS, not skip).

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/fetch/assemble.py tests/fetch/test_assemble.py
git commit  # subject: "Expose the Intel-HEX image span for the drafter"
```

---

### Task 6: `fetch/draft.py` — the deterministic drafter

**Files:**
- Create: `src/razerfw/fetch/draft.py`
- Test: `tests/fetch/test_draft.py`
- Test: `tests/fetch/test_draft_oracle.py`

- [ ] **Step 1: Write the failing unit tests** (`tests/fetch/test_draft.py`):

```python
"""One test per refusal rule; drafting is deterministic or it does not happen."""

import hashlib

import pytest

from razerfw.fetch.draft import DraftRefusal, draft_blobs, parse_family
from razerfw.index.schema import BlobEncoding, BlobSource, BlobTransport


def hex_line(address: int, data: bytes) -> str:
    record = bytes([len(data), (address >> 8) & 0xFF, address & 0xFF, 0x00]) + data
    checksum = (-sum(record)) & 0xFF
    return ":" + (record + bytes([checksum])).hex().upper()


def family(pid="02A2", n=2, device_num=2, lines=None, **overrides):
    if lines is None:
        lines = [hex_line(0x2000, b"\x01\x02"), hex_line(0x2002, b"\x03\x04")]
    resources = {
        "DeviceNum": device_num,
        f"PID{n}": pid,
        f"VID{n}": "1532",
        f"DevFWVer{n}": "2.01.00",
        f"DevFWUpdate{n}": 1,
        f"ExtraFWUpdate{n}": 0,
        f"FlashFWUpdate{n}": 0,
        f"Dev{n}FWLineNum": len(lines),
    }
    for i, line in enumerate(lines):
        resources[f"Dev{n}FWLine{i}"] = line
    # A sibling device so DeviceNum=2 is honest.
    other = 1 if n != 1 else 2
    resources.update({
        f"PID{other}": "0294", f"VID{other}": "1532",
        f"DevFWVer{other}": "2.01.00", f"DevFWUpdate{other}": 1,
        f"ExtraFWUpdate{other}": 0, f"FlashFWUpdate{other}": 0,
        f"Dev{other}FWLineNum": len(lines),
    })
    for i, line in enumerate(lines):
        resources[f"Dev{other}FWLine{i}"] = line
    resources.update(overrides)
    return resources


def test_drafts_the_matching_device():
    result = draft_blobs(family(), device_pid="02a2")
    assert not isinstance(result, DraftRefusal)
    (blob,) = result.blobs
    assert blob.line_key == "Dev2FWLine"
    assert blob.count_key == "Dev2FWLineNum"
    assert blob.start_address == 0x2000
    assert blob.encoding is BlobEncoding.INTEL_HEX_LINES
    assert blob.source is BlobSource.RESOURCE
    assert blob.transport is BlobTransport.USB
    assert str(result.version) == "2.01.00"
    assert blob.sha256 == hashlib.sha256(b"\x01\x02\x03\x04").hexdigest()


def test_refuses_when_family_metadata_is_absent():
    result = draft_blobs({"SomethingElse": 1}, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "family" in result.reason


def test_refuses_when_no_declared_pid_matches():
    result = draft_blobs(family(), device_pid="beef")
    assert isinstance(result, DraftRefusal)
    assert "PID" in result.reason


def test_refuses_when_two_declared_pids_match():
    resources = family()
    resources["PID1"] = "02A2"  # now both devices declare the same PID
    result = draft_blobs(resources, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "ambiguous" in result.reason.lower()


def test_refuses_multi_image_devices():
    result = draft_blobs(family(**{"ExtraFWUpdate2": 1}), device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "multi-image" in result.reason


def test_refuses_when_assembly_fails():
    bad = family(lines=[hex_line(0x2000, b"\x01\x02"), hex_line(0x3000, b"\x03")])
    result = draft_blobs(bad, device_pid="02a2")
    assert isinstance(result, DraftRefusal)
    assert "assembl" in result.reason.lower()


def test_parse_family_reports_declared_version():
    info = parse_family(family(), device_pid="02a2")
    assert not isinstance(info, DraftRefusal)
    assert str(info.version) == "2.01.00"
    assert info.device_index == 2
```

- [ ] **Step 2: Run to verify failure** — `ModuleNotFoundError: razerfw.fetch.draft`.

- [ ] **Step 3: Implement** (`src/razerfw/fetch/draft.py`):

```python
"""Deterministic blob drafting for updater families razerfw fully understands.

Today that is exactly one family: the CustomerFWU2Point5 framework
(`docs/re/ornata-v3-x-updater.md`), whose `DeviceUpdater.resources` declares
per-device metadata (`PID<N>`, `DevFWVer<N>`, image flags) and per-device
Intel-HEX line families (`Dev<N>FWLine*` / `Dev<N>FWLineNum`).

A drafted blob is a **write authorization** (CLAUDE.md constraint 3), so this
module never guesses: the image is selected by matching the *connected
device's* PID against the updater's *own declared* PIDs, assembled with the
validated Intel-HEX assembler, and every rule that cannot be met
deterministically is a named refusal, not a fallback. The gating oracle
(`tests/fetch/test_draft_oracle.py`) requires this module to re-derive the
hand-RE'd Ornata blob entry exactly or the feature does not ship.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from razerfw.core.version import Version
from razerfw.fetch.assemble import AssembleError, intel_hex_image_and_span
from razerfw.index.schema import Blob, BlobEncoding, BlobSource, BlobTransport


@dataclass(frozen=True)
class DraftRefusal:
    reason: str


@dataclass(frozen=True)
class FamilyInfo:
    device_index: int
    version: Version


@dataclass(frozen=True)
class DraftResult:
    blobs: tuple[Blob, ...]
    version: Version


def _as_int(value: object) -> int | None:
    """Metadata ints arrive as int or decimal string depending on the build."""
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def parse_family(
    resources: dict[str, object], device_pid: str
) -> FamilyInfo | DraftRefusal:
    """Identify the CustomerFWU2Point5 metadata and the device it names.

    Refuses (never guesses) when the metadata is absent or incomplete, when no
    declared PID matches the connected device, or when more than one does.
    """
    device_num = _as_int(resources.get("DeviceNum"))
    if device_num is None or device_num < 1:
        return DraftRefusal(
            "updater family unknown: no CustomerFWU2Point5 'DeviceNum' "
            "metadata in the resources; the inventory report is the starting "
            "point for a manual RE pass"
        )

    matches: list[int] = []
    for n in range(1, device_num + 1):
        pid = resources.get(f"PID{n}")
        if not isinstance(pid, str):
            return DraftRefusal(
                f"updater family incomplete: PID{n} missing or not a string"
            )
        if pid.lower() == device_pid.lower():
            matches.append(n)

    if not matches:
        declared = ", ".join(
            str(resources.get(f"PID{n}")) for n in range(1, device_num + 1)
        )
        return DraftRefusal(
            f"no declared PID matches the connected device ({device_pid}); "
            f"the updater declares: {declared}. Drafting only ever selects "
            "the image for the device actually on the bus."
        )
    if len(matches) > 1:
        return DraftRefusal(
            f"ambiguous: {len(matches)} declared devices carry PID "
            f"{device_pid}; a deterministic selection is impossible"
        )

    n = matches[0]
    version_raw = resources.get(f"DevFWVer{n}")
    version = Version.parse(version_raw) if isinstance(version_raw, str) else None
    if version is None:
        return DraftRefusal(
            f"updater family incomplete: DevFWVer{n} missing or unparseable "
            f"({version_raw!r})"
        )
    return FamilyInfo(device_index=n, version=version)


def draft_blobs(
    resources: dict[str, object], device_pid: str
) -> DraftResult | DraftRefusal:
    info = parse_family(resources, device_pid)
    if isinstance(info, DraftRefusal):
        return info
    n = info.device_index

    flags = {
        name: _as_int(resources.get(f"{name}{n}"))
        for name in ("DevFWUpdate", "ExtraFWUpdate", "FlashFWUpdate")
    }
    if flags["DevFWUpdate"] != 1 or flags["ExtraFWUpdate"] != 0 or flags["FlashFWUpdate"] != 0:
        return DraftRefusal(
            f"multi-image or unusual device: DevFWUpdate{n}="
            f"{flags['DevFWUpdate']}, ExtraFWUpdate{n}={flags['ExtraFWUpdate']}, "
            f"FlashFWUpdate{n}={flags['FlashFWUpdate']} (need 1/0/0). "
            "Image roles and transports for multi-image devices are exactly "
            "the part that needs human RE."
        )

    candidate = Blob(
        role="device",
        sha256="",
        source=BlobSource.RESOURCE,
        transport=BlobTransport.USB,
        encoding=BlobEncoding.INTEL_HEX_LINES,
        line_key=f"Dev{n}FWLine",
        count_key=f"Dev{n}FWLineNum",
    )
    try:
        image, start, _end = intel_hex_image_and_span(resources, candidate)
    except AssembleError as exc:
        return DraftRefusal(f"assembly/validation failed: {exc}")

    blob = Blob(
        role="device",
        sha256=hashlib.sha256(image).hexdigest(),
        source=BlobSource.RESOURCE,
        transport=BlobTransport.USB,
        encoding=BlobEncoding.INTEL_HEX_LINES,
        start_address=start,
        line_key=f"Dev{n}FWLine",
        count_key=f"Dev{n}FWLineNum",
    )
    return DraftResult(blobs=(blob,), version=info.version)
```

Check `Version.parse`'s import path (`razerfw.core.version`) and `Version.parse` returning `None` on garbage — both facts already used elsewhere (`schema.py:_firmware`). If `Blob` has extra required fields this misses, the type checker in step 4 will say so — fix the constructor calls, not the schema.

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/fetch/test_draft.py -v` → PASS.

- [ ] **Step 5: Write the gating oracle** (`tests/fetch/test_draft_oracle.py`):

```python
"""The drafter's oracle: re-derive the hand-RE'd Ornata blob entry exactly.

Same cache-dependency model as test_shipped_index_hashes.py: needs the real
extracted updater, skips without it. On a machine with the cache this MUST
pass -- if the drafter cannot reproduce the one entry known to be correct,
the feature does not ship.
"""

from pathlib import Path

import pytest

from razerfw.cli.main import load_shipped_index
from razerfw.fetch.dotnet_resources import read_resources
from razerfw.fetch.draft import DraftResult, draft_blobs

ORNATA_RESOURCES = (
    Path.home() / ".cache/razerfw/ornata-extracted/DeviceUpdater.resources"
)


@pytest.mark.skipif(
    not ORNATA_RESOURCES.exists(), reason="needs the cached Ornata updater"
)
def test_drafter_reproduces_the_ornata_entry():
    resources = read_resources(ORNATA_RESOURCES)
    result = draft_blobs(resources, device_pid="02a2")
    assert isinstance(result, DraftResult), getattr(result, "reason", None)

    shipped_entry = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:02a2"
    )
    shipped = shipped_entry.latest.blobs[0]
    (drafted,) = result.blobs

    assert drafted.line_key == shipped.line_key          # "Dev2FWLine"
    assert drafted.count_key == shipped.count_key        # "Dev2FWLineNum"
    assert drafted.start_address == shipped.start_address  # 0x00002000
    assert drafted.sha256 == shipped.sha256
    assert drafted.encoding is shipped.encoding
    assert drafted.source is shipped.source
    assert drafted.transport is shipped.transport
    assert str(result.version) == str(shipped_entry.latest.version)  # 2.01.00

    # `role` is deliberately not compared: it is human semantics ("keyboard")
    # the metadata does not encode; the drafter emits the neutral "device".
```

- [ ] **Step 6: Run the oracle on this machine** (it has the cache):

Run: `.venv/bin/python -m pytest tests/fetch/test_draft_oracle.py -v`
Expected: **PASS, not skip.** If the metadata key naming differs from the plan's assumption (`PID2` etc.), inspect the real keys with:
`.venv/bin/python -c "from razerfw.fetch.dotnet_resources import read_resources; from pathlib import Path; r = read_resources(Path.home()/'.cache/razerfw/ornata-extracted/DeviceUpdater.resources'); print(sorted(k for k in r if 'Line' not in k)[:40])"`
and correct `draft.py`'s key strings (and the unit-test `family()` helper) to the real scheme. The oracle is the authority; the RE doc's table (`docs/re/ornata-v3-x-updater.md:64-72`) is the reference.

- [ ] **Step 7: Run the full suite** — all PASS.

- [ ] **Step 8: Commit**

```bash
git add src/razerfw/fetch/draft.py tests/fetch/test_draft.py tests/fetch/test_draft_oracle.py
git commit  # subject: "Add the deterministic blob drafter, gated by the Ornata oracle"
```

---

### Task 7: `fetch/inventory.py` — the RE head-start report

**Files:**
- Create: `src/razerfw/fetch/inventory.py`
- Test: `tests/fetch/test_inventory.py`

- [ ] **Step 1: Write the failing test** (`tests/fetch/test_inventory.py`):

```python
"""The inventory groups resource-key families so a 2,519-entry resource table
reads as a dozen lines, and hashes every extracted file."""

import hashlib

from razerfw.fetch.inventory import group_key_families, inventory_markdown


def test_group_key_families_collapses_numbered_runs():
    keys = ["Dev2FWLine0", "Dev2FWLine1", "Dev2FWLine2", "DeviceNum", "PID2"]
    groups = group_key_families(keys)
    assert groups["Dev2FWLine"] == 3
    assert groups["DeviceNum"] == 1
    assert groups["PID"] == 1  # trailing digits stripped: PID2 -> PID


def test_inventory_lists_files_and_resource_families(tmp_path):
    exe_dir = tmp_path / "extracted"
    exe_dir.mkdir()
    payload = b"binary"
    (exe_dir / "FWUpdaterDLL.dll").write_bytes(payload)

    text = inventory_markdown(
        exe_dir,
        resources_by_file={
            "DeviceUpdater.resources": {
                "DeviceNum": 2, "PID2": "02A2", "Dev2FWLine0": ":00",
            },
        },
    )
    assert "FWUpdaterDLL.dll" in text
    assert hashlib.sha256(payload).hexdigest() in text
    assert "Dev2FWLine" in text
    assert "PID2 = '02A2'" in text or "PID2 = \"02A2\"" in text
```

- [ ] **Step 2: Run to verify failure** — ModuleNotFoundError.

- [ ] **Step 3: Implement** (`src/razerfw/fetch/inventory.py`):

```python
"""Build the markdown inventory that accompanies a provenance contribution.

The report is the head start for a later RE pass: which files the updater
unpacks to (with hashes, so nobody has to re-download to compare), and which
resource-key families its .NET resources carry (so a reader recognises a
known encoding at a glance). Scalar metadata values are printed verbatim --
they are exactly the `PID<N>`/`DevFWVer<N>` facts a reviewer needs."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

_TRAILING_DIGITS = re.compile(r"\d+$")


def group_key_families(keys: list[str]) -> dict[str, int]:
    """Collapse `FooLine0..FooLine1236` into {"FooLine": 1237}."""
    groups: dict[str, int] = {}
    for key in keys:
        family = _TRAILING_DIGITS.sub("", key) or key
        groups[family] = groups.get(family, 0) + 1
    return dict(sorted(groups.items()))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def inventory_markdown(
    extracted_dir: Path,
    resources_by_file: dict[str, dict[str, object]],
) -> str:
    lines = ["# Updater inventory", ""]

    lines.append("## Extracted files")
    lines.append("")
    for path in sorted(extracted_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(extracted_dir)
        lines.append(f"- `{rel}` — {path.stat().st_size} bytes, sha256 `{_sha256(path)}`")
    lines.append("")

    for name, resources in sorted(resources_by_file.items()):
        lines.append(f"## Resource key families in `{name}`")
        lines.append("")
        for family, count in group_key_families(list(resources)).items():
            lines.append(f"- `{family}` × {count}")
        lines.append("")
        lines.append("### Scalar metadata (non-line values)")
        lines.append("")
        for key in sorted(resources):
            value = resources[key]
            if isinstance(value, (int, str)) and len(str(value)) <= 40:
                lines.append(f"- {key} = {value!r}")
        lines.append("")

    return "\n".join(lines)
```

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/fetch/test_inventory.py -v` → PASS.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/fetch/inventory.py tests/fetch/test_inventory.py
git commit  # subject: "Add the updater inventory report"
```

---

### Task 8: `index/verify.py` — the shared verification core

**Files:**
- Create: `src/razerfw/index/verify.py`
- Test: `tests/index/test_verify.py`
- Modify: `tests/fetch/test_shipped_index_hashes.py` (use the moved logic)

- [ ] **Step 1: Write the failing tests** (`tests/index/test_verify.py`):

```python
"""verify_entry produces Findings, never exceptions, for expected failures."""

import hashlib
import io
from pathlib import Path

from razerfw.index.schema import (
    Blob, BlobEncoding, BlobSource, BlobTransport, FirmwareRelease, IndexEntry, Trust,
)
from razerfw.core.version import Version
from razerfw.index.verify import (
    Finding, changed_entries, verify_network_entry, verify_release_from_roots,
)


def entry_with(release=None):
    return IndexEntry(
        name="Razer Test", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=(release,) if release else (), transaction_id=0x1F,
    )


def release(url="https://example.invalid/u.exe", sha256="00" * 32, blobs=()):
    return FirmwareRelease(
        version=Version.parse("1.00.00"), url=url, sha256=sha256, blobs=blobs,
    )


def test_network_verify_flags_a_hash_mismatch(tmp_path):
    payload = b"not what was pinned"
    rel = release(sha256="11" * 32)
    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
        runner=lambda exe, dest: None,
    )
    assert findings and "sha256" in findings[0].message


def test_network_verify_passes_a_correct_provenance_pin(tmp_path):
    payload = b"the real exe"
    rel = release(sha256=hashlib.sha256(payload).hexdigest())
    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
        runner=lambda exe, dest: None,
    )
    assert findings == []


def test_release_blob_verify_from_roots_flags_wrong_hash(tmp_path):
    # A resources file carrying a tiny valid intel-hex family whose image
    # hash will NOT match the blob's pinned sha256.
    blob = Blob(
        role="device", sha256="22" * 32, source=BlobSource.RESOURCE,
        transport=BlobTransport.USB, encoding=BlobEncoding.INTEL_HEX_LINES,
        start_address=0x2000, line_key="DevXFWLine", count_key="DevXFWLineNum",
    )
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert findings and ("no root" in findings[0].message or "sha256" in findings[0].message)


def test_changed_entries_reports_new_and_modified():
    old = entry_with()
    new_same = entry_with()
    modified = IndexEntry(
        name="Razer Test", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="changed",
        firmware=(), transaction_id=0x1F,
    )
    brand_new = IndexEntry(
        name="Razer New", usb_id="1532:bbbb", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=(), transaction_id=0x1F,
    )
    assert changed_entries([old], [new_same]) == []
    assert changed_entries([old], [modified]) == [modified]
    assert changed_entries([old], [new_same, brand_new]) == [brand_new]
```

- [ ] **Step 2: Run to verify failure** — ModuleNotFoundError.

- [ ] **Step 3: Implement** (`src/razerfw/index/verify.py`):

> ⚠ **Superseded — Task 8 is merged; read `src/razerfw/index/verify.py` instead.**
> The sketch below is kept for the reasoning in its prose, but it is not the
> shipped design and copying from it reintroduces fixed bugs. What changed:
> `Finding` carries a required third field `kind: FindingKind`
> (`MISMATCH`/`UNREBUILDABLE`/`UNAVAILABLE`/`NOT_CHECKED`) and consumers branch
> on that, never on message text; the unpack destination is keyed by the
> updater's sha256, not by `(usb_id, version)`, because `7z x -y` merges into
> an existing tree and a version-keyed name verified a new installer against
> the previous one's leftovers; `find_resources_files` returns a list so that
> "no file carries these keys" (try the next root) stays distinct from
> "several do, refusing to guess" (a hard failure); `CacheError` is not a
> `FetchError` and must be caught alongside it; and a not-found on the network
> path is `UNREBUILDABLE`, not `NOT_CHECKED`, because the only root there is
> the tree unpacked from the pinned updater itself.

```python
"""The shared verification core behind `razerfw index verify` and the PR CI job.

Expected failures become `Finding`s rather than exceptions so one bad entry
cannot hide the others -- the same isolation rule `run_check` follows for
devices. Network verification is the oracle's logic made callable outside
pytest: download the pinned URL, compare the updater hash, rebuild every
resource blob and compare its hash."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from razerfw.fetch.assemble import (
    AssembleError, ambiguous_resources_message, assemble_from_file,
    find_resources_files, required_keys,
)
from razerfw.fetch.download import _default_opener, download_firmware
from razerfw.fetch.errors import FetchError
from razerfw.fetch.extract import _default_runner, unpack_updater, verify_blob
from razerfw.index.schema import BlobSource, FirmwareRelease, IndexEntry


@dataclass(frozen=True)
class Finding:
    usb_id: str
    message: str


def verify_release_from_roots(
    entry: IndexEntry,
    release: FirmwareRelease,
    roots: Sequence[Path],
) -> list[Finding]:
    """Check every blob hash against already-extracted trees (oracle logic)."""
    findings: list[Finding] = []
    for blob in release.blobs:
        if blob.source is not BlobSource.RESOURCE:
            continue  # SFX blobs are file-hash checks, done by verify_blob at
                      # extraction time; none are indexed today.
        reproduced = None
        for root in roots:
            if not root.is_dir():
                continue
            matches = find_resources_files(root, blob)  # a list; see the note above
            if not matches:
                continue          # this tree does not carry the keys
            if len(matches) > 1:  # a refusal, NOT an absence -- do not `continue`
                ...
            try:
                image = assemble_from_file(matches[0], blob)
            except AssembleError:
                ...               # UNREBUILDABLE, never a not-found
            reproduced = hashlib.sha256(image).hexdigest()
            break
        if reproduced is None:
            findings.append(Finding(
                entry.usb_id,
                f"blob {blob.role!r}: no root contains its resource keys "
                f"({blob.line_key or blob.sector_key or blob.key})",
            ))
        elif reproduced != blob.sha256:
            findings.append(Finding(
                entry.usb_id,
                f"blob {blob.role!r}: rebuilt sha256 {reproduced} does not "
                f"match the indexed {blob.sha256}",
            ))
    return findings


def verify_network_entry(
    entry: IndexEntry,
    cache_dir: Path,
    opener: Callable = _default_opener,
    runner: Callable = _default_runner,
) -> list[Finding]:
    """Download each pinned release and verify updater + blob hashes."""
    findings: list[Finding] = []
    for release in entry.firmware:
        try:
            exe = download_firmware(
                release.url, release.sha256, cache_dir=cache_dir, opener=opener
            )
        except FetchError as exc:
            findings.append(Finding(
                entry.usb_id, f"release {release.version}: updater sha256/download failed: {exc}"
            ))
            continue
        except OSError as exc:
            findings.append(Finding(
                entry.usb_id, f"release {release.version}: download failed: {exc}"
            ))
            continue
        if not release.blobs:
            continue  # provenance tier: the pinned hash was the whole claim
        dest = cache_dir / f"verify-{entry.usb_id.replace(':', '')}-{release.version}"
        dest.mkdir(parents=True, exist_ok=True)
        try:
            unpack_updater(exe, dest, runner)
        except FetchError as exc:
            findings.append(Finding(
                entry.usb_id, f"release {release.version}: unpack failed: {exc}"
            ))
            continue
        findings.extend(verify_release_from_roots(entry, release, roots=[dest]))
    return findings


def changed_entries(
    old: Sequence[IndexEntry], new: Sequence[IndexEntry]
) -> list[IndexEntry]:
    """Entries in `new` that are absent from or different in `old`."""
    before = {entry.usb_id: entry for entry in old}
    return [e for e in new if before.get(e.usb_id) != e]
```

Check the real exception surface of `download_firmware` (it raises `ChecksumMismatch`, a `FetchError` subclass, on a bad hash) and of `unpack_updater`'s runner (7z failure — see what `_default_runner` raises, likely `ExtractError`, also a `FetchError`). Adjust the `except` clauses to the real types — never a bare `except Exception`.

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/index/test_verify.py -v` → PASS.

- [ ] **Step 5: Point the oracle test at the shared core** — in `tests/fetch/test_shipped_index_hashes.py`, replace the body of `test_the_shipped_hash_is_reproducible_from_the_real_updater` so the reproduction goes through `verify_release_from_roots`:

```python
@pytest.mark.parametrize("blob_entry", list(resource_blob_entries()))
def test_the_shipped_hash_is_reproducible_from_the_real_updater(blob_entry):
    entry, release = blob_entry
    available = [root for root in CACHE_ROOTS if root.is_dir()]
    if not available:
        pytest.skip("no cached updaters")
    findings = verify_release_from_roots(entry, release, roots=available)
    not_found = [f for f in findings if "no root contains" in f.message]
    if not_found and len(not_found) == len(findings):
        pytest.skip("cached updaters do not cover this blob")
    assert findings == []
```

and change the collector to yield `(entry, release)` pairs:

```python
def resource_blob_entries():
    for entry in load_shipped_index().devices:
        for release in entry.firmware:
            if any(b.source is BlobSource.RESOURCE for b in release.blobs):
                yield pytest.param((entry, release), id=f"{entry.usb_id}-{release.version}")
```

Update the imports (`from razerfw.index.verify import verify_release_from_roots`). Keep the module docstring and `CACHE_ROOTS` unchanged — the skip semantics must be preserved exactly (skip without cache, never silently pass).

- [ ] **Step 6: Run the oracle + the full suite on this machine** —
`.venv/bin/python -m pytest tests/fetch/test_shipped_index_hashes.py -v && .venv/bin/python -m pytest`
Expected: oracle PASSES (this machine has the cache — 7/7 blobs, same as before the refactor), full suite green.

- [ ] **Step 7: Commit**

```bash
git add src/razerfw/index/verify.py tests/index/test_verify.py tests/fetch/test_shipped_index_hashes.py
git commit  # subject: "Factor the oracle into a shared index verification core"
```

---

### Task 9: CLI `index verify`

**Files:**
- Modify: `src/razerfw/cli/main.py`
- Test: `tests/cli/test_main.py` (append)

- [ ] **Step 1: Write the failing tests** (append to `tests/cli/test_main.py`):

```python
def test_index_verify_reports_clean_index(capsys):
    assert main(["index", "verify"]) == EXIT_OK
    assert "0 finding" in capsys.readouterr().out


def test_index_verify_network_prints_findings(monkeypatch, capsys):
    from razerfw.index.verify import Finding

    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [Finding("1532:aaaa", "boom")],
    )
    assert main(["index", "verify", "--network"]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "1532:aaaa" in out and "boom" in out


def test_index_verify_device_reads_the_selected_device(monkeypatch, capsys):
    from razerfw.core.version import Version

    ornata = DetectedDevice(
        vendor_id=0x1532, product_id=0x02A2, name="Razer Ornata V3 X",
        hidraw_path=Path("/dev/hidraw9"),
    )
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [ornata])
    monkeypatch.setattr(
        "razerfw.cli.main.read_version_over_hidraw",
        lambda device, entry: Version.parse("2.01.00"),
    )
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_OK
    assert "2.01.00" in capsys.readouterr().out


def test_index_verify_device_read_failure_is_a_finding(monkeypatch, capsys):
    from razerfw.drivers.base import DriverError

    ornata = DetectedDevice(
        vendor_id=0x1532, product_id=0x02A2, name="Razer Ornata V3 X",
        hidraw_path=Path("/dev/hidraw9"),
    )
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [ornata])

    def read_fail(device, entry):
        raise DriverError("no reply")

    monkeypatch.setattr("razerfw.cli.main.read_version_over_hidraw", read_fail)
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_ERROR
    assert "no reply" in capsys.readouterr().out
```

(`DetectedDevice` needs importing in the test file if it is not already: `from razerfw.core.device import DetectedDevice`. The `read_version_over_hidraw` name must be imported into `razerfw.cli.main`'s namespace by the implementation below, or the monkeypatch target adjusted to where it is looked up.)

- [ ] **Step 2: Run to verify failure** — argparse error (`invalid choice: 'index'`), SystemExit 2 ≠ EXIT_OK.

- [ ] **Step 3: Implement** — in `src/razerfw/cli/main.py`:

Add a dispatch function near the other `_command` functions:

```python
def _network_findings(entries):
    """Seam for tests: network-verify these entries against the live CDN."""
    from razerfw.fetch.cache import cache_root
    from razerfw.index.verify import verify_network_entry

    findings = []
    for entry in entries:
        findings.extend(verify_network_entry(entry, cache_dir=cache_root()))
    return findings


def _index_verify(args) -> int:
    """Verify index entries: schema always, device/network on request.

    Schema validity is free -- `load_shipped_index()` either parses or raises.
    `--changed-since REF` reads the index as of REF via `git show` and
    restricts device/network checks to entries that differ; CI uses it so an
    unrelated PR never touches Razer's CDN.
    """
    import subprocess
    import tempfile

    from razerfw.index.verify import changed_entries

    try:
        index = load_shipped_index()
    except IndexError_ as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    entries = list(index.devices)
    if args.changed_since:
        show = subprocess.run(
            ["git", "show", f"{args.changed_since}:src/razerfw/index/devices.yaml"],
            capture_output=True, text=True,
        )
        if show.returncode != 0:
            print(
                f"error: git show {args.changed_since!r} failed: {show.stderr.strip()}",
                file=sys.stderr,
            )
            return EXIT_ERROR
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tmp:
            tmp.write(show.stdout)
        old = Index.load(Path(tmp.name))
        entries = changed_entries(list(old.devices), entries)
        print(f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'} changed since {args.changed_since}")

    findings = []
    if args.device:
        from razerfw.index.resolver import resolve
        from razerfw.index.verify import Finding

        devices = detect_devices()
        try:
            device = select_device(devices, args.device)
        except SelectionError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_ERROR
        entry = resolve(index, device)
        if entry is None:
            print(f"error: {device.usb_id} is not in the index", file=sys.stderr)
            return EXIT_ERROR
        try:
            version = read_version_over_hidraw(device, entry)
            print(f"{device.usb_id}: live read OK, version {version}")
        except (DriverError, TransportError, UnknownDriverError) as exc:
            findings.append(Finding(device.usb_id, f"live read failed: {exc}"))

    if args.network:
        findings.extend(_network_findings(entries))

    for finding in findings:
        print(f"{finding.usb_id}: {finding.message}")
    print(f"{len(findings)} finding(s) in {len(entries)} entr{'y' if len(entries) == 1 else 'ies'} checked")
    return EXIT_ERROR if findings else EXIT_OK
```

Add the imports the function needs at the top of the file (`Path` is already imported? check — `from pathlib import Path` may need adding; `Index` needs `from razerfw.index.schema import Index, IndexError_` — `IndexError_` is already imported).

Wire the subparser inside `main()` next to the existing ones:

```python
    index_parser = subparsers.add_parser(
        "index", help="work with the device index (verify entries)"
    )
    index_sub = index_parser.add_subparsers(
        dest="index_command", required=True,
        parser_class=functools.partial(
            argparse.ArgumentParser, allow_abbrev=False,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        ),
    )
    verify_parser = index_sub.add_parser(
        "verify", help="verify index entries (schema; optionally network hashes)"
    )
    verify_parser.add_argument(
        "--network", action="store_true",
        help="download each pinned updater and re-check every hash "
             "(nothing is redistributed; downloads stay in the local cache)",
    )
    verify_parser.add_argument(
        "--changed-since", metavar="REF", default=None,
        help="only verify entries that differ from REF's devices.yaml (used by CI)",
    )
    verify_parser.add_argument(
        "--device", default=None, metavar="SELECTOR",
        help=f"also live-read a connected device against its entry: {SELECTOR_FORMS}",
    )
```

The `--device` branch needs these names importable in `cli/main.py`: add `read_version_over_hidraw` to the existing `from razerfw.core.session import ...` import, and `DriverError` / `TransportError` / `UnknownDriverError` via `from razerfw.drivers.base import DriverError`, `from razerfw.transport.base import TransportError`, `from razerfw.drivers.registry import UnknownDriverError` (check which of these `cli/main.py` already imports before adding duplicates).

and add the dispatch case where the other commands dispatch (match the existing pattern — there is a chain mapping `args.command` to the `_command` functions):

```python
    if args.command == "index":
        return _index_verify(args)
```

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/cli/test_main.py -v` → PASS.

- [ ] **Step 5: Rehearse against the real CDN once** (this is the manual rehearsal the spec demands):

Run: `.venv/bin/razerfw index verify --network`
Expected: downloads the pinned updaters (or reuses the cache), rebuilds all 7 resource blobs, prints `0 finding(s)`. This is the oracle's green reproduced through the CLI.

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/cli/main.py tests/cli/test_main.py
git commit  # subject: "Add razerfw index verify"
```

---

### Task 10: `core/contribute.py` + CLI `contribute`

**Files:**
- Create: `src/razerfw/core/contribute.py`
- Modify: `src/razerfw/cli/main.py`
- Test: `tests/core/test_contribute.py`
- Test: `tests/cli/test_main.py` (append)

- [ ] **Step 1: Write the failing core tests** (`tests/core/test_contribute.py`):

```python
"""run_contribute: verify-by-read is the recognition tier's whole proof, so the
reader must be the DIRECT hidraw reader -- the layered reader consults
OpenRazer first and can 'succeed' without ever exercising the contributed
driver/transaction-id pairing."""

import hashlib
import io
from pathlib import Path

import pytest

from razerfw.core.contribute import ContributeError, run_contribute
from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.index.schema import Index


def device(pid=0xAAAA):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Test Thing",
        hidraw_path=Path("/dev/hidraw9"),
    )


def empty_index(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\ndevices: []\n")
    return Index.load(path)


def read_ok(dev, entry):
    assert entry.driver == "standard"
    assert entry.transaction_id == 0x1F
    return Version.parse("1.00.00")


def test_recognition_tier_emits_a_loadable_entry(tmp_path):
    result = run_contribute(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=None, updater_url=None, updater_version=None, draft=False,
        read_version=read_ok, cache_dir=tmp_path,
    )
    text = "schema_version: 1\ndevices:\n" + result.entry_yaml
    check = tmp_path / "out.yaml"
    check.write_text(text)
    loaded = Index.load(check).devices[0]
    assert loaded.usb_id == "1532:aaaa"
    assert loaded.driver == "standard"
    assert loaded.trust.value == "untested"
    assert loaded.firmware == ()
    assert result.report_path is None
    assert "1.00.00" in result.messages_text  # the verified read is reported


def test_wrong_tid_refuses_and_emits_nothing(tmp_path):
    from razerfw.drivers.base import DriverError

    def read_fail(dev, entry):
        raise DriverError("no clean reply")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x55,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_fail, cache_dir=tmp_path,
        )
    assert "transaction id" in str(excinfo.value)


def test_already_indexed_device_refuses(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        "schema_version: 1\n"
        "devices:\n"
        "  - name: Razer Test Thing\n"
        "    usb_id: \"1532:aaaa\"\n"
        "    driver: standard\n"
        "    transaction_id: \"0x1f\"\n"
        "    trust: untested\n"
        "    firmware: []\n"
    )
    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=Index.load(path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
        )
    assert "already indexed" in str(excinfo.value)


def test_provenance_tier_pins_and_reports(tmp_path):
    payload = b"fake exe"

    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "Something.dll").write_bytes(b"dll")

    result = run_contribute(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version="1.02.00", draft=False,
        read_version=read_ok, cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload), unpack=unpack,
    )
    text = "schema_version: 1\ndevices:\n" + result.entry_yaml
    check = tmp_path / "out.yaml"
    check.write_text(text)
    loaded = Index.load(check).devices[0]
    assert str(loaded.latest.version) == "1.02.00"
    assert loaded.latest.sha256 == hashlib.sha256(payload).hexdigest()
    assert loaded.latest.blobs == ()
    assert result.report_path is not None and result.report_path.exists()
    assert "Something.dll" in result.report_path.read_text()


def test_updater_without_version_or_family_metadata_errors(tmp_path):
    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "Something.dll").write_bytes(b"dll")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url="https://example.invalid/u.exe",
            updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
            opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
        )
    assert "--updater-version" in str(excinfo.value)
```

- [ ] **Step 2: Run to verify failure** — ModuleNotFoundError.

- [ ] **Step 3: Implement** (`src/razerfw/core/contribute.py`):

```python
"""Orchestrate `razerfw contribute`: detect, verify by reading, pin, draft, emit.

Strictly read-only on hardware. The recognition tier's proof is one direct
version read with the contributed driver/transaction-id -- deliberately
`read_version_over_hidraw`, never the layered reader, because OpenRazer's
D-Bus/sysfs sources answer without exercising the contributed pairing at all
(and lie besides; see docs/known-issues.md)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from razerfw.core.device import DetectedDevice
from razerfw.core.select import SelectionError, select_device
from razerfw.core.session import read_version_over_hidraw
from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.registry import UnknownDriverError, driver_for
from razerfw.fetch.dotnet_resources import ResourceError, read_resources
from razerfw.fetch.download import download_unpinned
from razerfw.fetch.draft import DraftRefusal, draft_blobs, parse_family
from razerfw.fetch.extract import unpack_updater
from razerfw.fetch.inventory import inventory_markdown
from razerfw.index.emit import entry_to_yaml
from razerfw.index.resolver import resolve
from razerfw.index.schema import FirmwareRelease, Index, IndexEntry, Trust
from razerfw.transport.base import TransportError


class ContributeError(Exception):
    pass


@dataclass
class ContributeResult:
    entry_yaml: str
    report_path: Path | None
    messages: list[str] = field(default_factory=list)

    @property
    def messages_text(self) -> str:
        return "\n".join(self.messages)


def _candidate_entry(
    device: DetectedDevice, driver: str, transaction_id: int, name: str | None
) -> IndexEntry:
    return IndexEntry(
        name=name or device.name,
        usb_id=device.usb_id,
        driver=driver,
        trust=Trust.UNTESTED,
        bootloader_usb_id=None,
        notes=(
            "Contributed via razerfw contribute; the driver/transaction-id "
            "pairing was verified by reading the version off the device."
        ),
        firmware=(),
        transaction_id=transaction_id,
    )


def run_contribute(
    *,
    devices: Sequence[DetectedDevice],
    index: Index,
    selector: str,
    driver: str,
    transaction_id: int,
    name: str | None,
    updater_url: str | None,
    updater_version: str | None,
    draft: bool,
    cache_dir: Path,
    read_version: Callable = read_version_over_hidraw,
    opener: Callable | None = None,
    unpack: Callable = unpack_updater,
) -> ContributeResult:
    if not devices:
        raise ContributeError("no Razer devices detected")
    try:
        device = select_device(devices, selector)
    except SelectionError as exc:
        raise ContributeError(str(exc)) from exc

    if resolve(index, device) is not None:
        raise ContributeError(
            f"{device.usb_id} is already indexed; contribute is for devices "
            "the index does not know"
        )
    if device.hidraw_path is None:
        raise ContributeError(
            f"{device.usb_id} has no hidraw node; contribute cannot verify a "
            "read against it"
        )
    try:
        driver_for(driver)
    except UnknownDriverError as exc:
        raise ContributeError(str(exc)) from exc

    entry = _candidate_entry(device, driver, transaction_id, name)
    messages: list[str] = []

    try:
        version = read_version(device, entry)
    except (DriverError, TransportError) as exc:
        raise ContributeError(
            f"version read failed -- the driver or transaction id is likely "
            f"wrong for this device: {exc}"
        ) from exc
    messages.append(
        f"verified: {device.usb_id} answered a {driver} read "
        f"(transaction id 0x{transaction_id:02x}) with version {version}"
    )

    report_path: Path | None = None
    if updater_url is not None:
        entry, report_path = _pin_provenance(
            entry, device, updater_url, updater_version, draft,
            cache_dir, opener, unpack, messages,
        )
    elif draft:
        raise ContributeError("--draft-blobs requires --updater-url")

    return ContributeResult(
        entry_yaml=entry_to_yaml(entry), report_path=report_path, messages=messages,
    )


def _pin_provenance(
    entry: IndexEntry,
    device: DetectedDevice,
    updater_url: str,
    updater_version: str | None,
    draft: bool,
    cache_dir: Path,
    opener: Callable | None,
    unpack: Callable,
    messages: list[str],
) -> tuple[IndexEntry, Path]:
    kwargs = {"cache_dir": cache_dir}
    if opener is not None:
        kwargs["opener"] = opener
    exe_path, exe_sha256 = download_unpinned(updater_url, **kwargs)
    messages.append(f"updater pinned: sha256 {exe_sha256}")

    dest = cache_dir / f"contribute-extracted-{device.usb_id.replace(':', '')}"
    dest.mkdir(parents=True, exist_ok=True)
    unpack(exe_path, dest)

    resources_by_file: dict[str, dict[str, object]] = {}
    for path in sorted(dest.rglob("*.resources")):
        try:
            resources_by_file[str(path.relative_to(dest))] = read_resources(path)
        except ResourceError:
            continue

    pid = f"{device.product_id:04x}"
    family = None
    for parsed in resources_by_file.values():
        candidate = parse_family(parsed, device_pid=pid)
        if not isinstance(candidate, DraftRefusal):
            family = (parsed, candidate)
            break

    if family is not None:
        metadata_version = str(family[1].version)
        if updater_version is not None and updater_version != metadata_version:
            raise ContributeError(
                f"--updater-version {updater_version} disagrees with the "
                f"updater's own metadata ({metadata_version}); nothing emitted"
            )
        version = Version.parse(metadata_version)
        messages.append(f"release version from updater metadata: {metadata_version}")
    else:
        if updater_version is None:
            raise ContributeError(
                "the updater's metadata layout is unknown, so the release "
                "version cannot be derived; pass --updater-version"
            )
        version = Version.parse(updater_version)
        if version is None:
            raise ContributeError(f"unparseable --updater-version {updater_version!r}")

    blobs = ()
    if draft:
        if family is None:
            messages.append(
                "draft refused: updater family unknown; inventory written, RE needed"
            )
        else:
            result = draft_blobs(family[0], device_pid=pid)
            if isinstance(result, DraftRefusal):
                messages.append(f"draft refused: {result.reason}")
            else:
                blobs = result.blobs
                messages.append(
                    "DRAFT blobs emitted (not flash-tested); a reviewer must "
                    "treat them as write authorizations"
                )

    release = FirmwareRelease(
        version=version, url=updater_url, sha256=exe_sha256, blobs=blobs,
    )
    entry = IndexEntry(
        name=entry.name, usb_id=entry.usb_id, driver=entry.driver,
        trust=entry.trust, bootloader_usb_id=entry.bootloader_usb_id,
        notes=entry.notes, firmware=(release,),
        flash_usb_id=entry.flash_usb_id, transaction_id=entry.transaction_id,
    )

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    report_path = cache_dir / f"contribute-{device.usb_id.replace(':', '')}-{stamp}.md"
    report_path.write_text(
        f"# razerfw contribute report — {device.usb_id}\n\n"
        + "\n".join(f"- {m}" for m in messages)
        + "\n\n"
        + inventory_markdown(dest, resources_by_file)
    )
    return entry, report_path
```

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/core/test_contribute.py -v` → PASS.

- [ ] **Step 5: Write the failing CLI tests** (append to `tests/cli/test_main.py`):

```python
def test_contribute_requires_device_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["contribute", "--driver", "standard", "--transaction-id", "0x1f"])
    assert excinfo.value.code == 2  # argparse: --device is required


def test_contribute_prints_entry_yaml(monkeypatch, capsys):
    from razerfw.core.contribute import ContributeResult

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    monkeypatch.setattr(
        "razerfw.cli.main._run_contribute",
        lambda args, devices: ContributeResult(
            entry_yaml="  - name: Fake\n", report_path=None,
            messages=["verified: fake"],
        ),
    )
    assert main([
        "contribute", "--device", "1532:aaaa",
        "--driver", "standard", "--transaction-id", "0x1f",
    ]) == EXIT_OK
    out = capsys.readouterr().out
    assert "- name: Fake" in out
    assert "verified: fake" in out
```

- [ ] **Step 6: Implement the CLI wiring** — in `src/razerfw/cli/main.py`:

```python
def _run_contribute(args, devices):
    """Seam for tests; builds run_contribute's inputs from parsed args."""
    from razerfw.core.contribute import run_contribute
    from razerfw.fetch.cache import cache_root

    tid = int(args.transaction_id, 16) if args.transaction_id.lower().startswith("0x") else None
    if tid is None or not 0x00 <= tid <= 0xFF:
        raise ValueError(
            f"--transaction-id must be 0x00..0xff, got {args.transaction_id!r}"
        )
    return run_contribute(
        devices=devices, index=load_shipped_index(), selector=args.device,
        driver=args.driver, transaction_id=tid, name=args.name,
        updater_url=args.updater_url, updater_version=args.updater_version,
        draft=args.draft_blobs, cache_dir=cache_root(),
    )


def _contribute(args) -> int:
    from razerfw.core.contribute import ContributeError

    devices = detect_devices()
    if not devices:
        print("No Razer devices found.")
        return EXIT_NO_DEVICES
    try:
        result = _run_contribute(args, devices)
    except (ContributeError, ValueError) as exc:
        print(f"contribute: {exc}", file=sys.stderr)
        return EXIT_ERROR

    for message in result.messages:
        print(f"# {message}")
    if args.output:
        Path(args.output).write_text(result.entry_yaml)
        print(f"# entry written to {args.output}")
    else:
        print(result.entry_yaml, end="")
    if result.report_path is not None:
        print(f"# inventory report: {result.report_path}")
    print(
        "# Next: paste the entry into src/razerfw/index/devices.yaml, run\n"
        "#   razerfw index verify --network\n"
        "# and open a PR (see CONTRIBUTING.md). Leave trust: untested."
    )
    return EXIT_OK
```

Subparser (inside `main()`, following the house style):

```python
    contribute_parser = subparsers.add_parser(
        "contribute",
        help="generate a verified index entry for an unindexed device",
        description=(
            "Reads the connected device with the driver/transaction-id you\n"
            "supply -- that read is the verification -- and emits a\n"
            "ready-to-PR index entry. Strictly read-only on the device.\n"
            "With --updater-url it also pins the vendor updater's hash and\n"
            "writes an inventory report; --draft-blobs additionally drafts\n"
            "blob entries when (and only when) the updater's own metadata\n"
            "makes that deterministic."
        ),
    )
    contribute_parser.add_argument(
        "--device", required=True, help=f"device to describe: {SELECTOR_FORMS}"
    )
    contribute_parser.add_argument(
        "--driver", required=True,
        help="family driver name (kraken, ornata, standard); see CONTRIBUTING.md",
    )
    contribute_parser.add_argument(
        "--transaction-id", required=True, metavar="0xNN",
        help="the family's transaction id, from OpenRazer's source; see CONTRIBUTING.md",
    )
    contribute_parser.add_argument("--name", default=None, help="override the USB product string")
    contribute_parser.add_argument("--updater-url", default=None, help="Razer's updater .exe for this device")
    contribute_parser.add_argument(
        "--updater-version", default=None, metavar="X.YY.ZZ",
        help="release version; only needed when the updater's metadata cannot declare it",
    )
    contribute_parser.add_argument(
        "--draft-blobs", action="store_true",
        help="draft blob entries when the updater family makes it deterministic (opt-in)",
    )
    contribute_parser.add_argument("-o", "--output", default=None, help="write the entry YAML here instead of stdout")
```

and the dispatch case: `if args.command == "contribute": return _contribute(args)`.

- [ ] **Step 7: Run to verify pass** — `.venv/bin/python -m pytest tests/cli/test_main.py tests/core/test_contribute.py -v` → PASS.

- [ ] **Step 8: Run the full suite** — all PASS.

- [ ] **Step 9: Commit**

```bash
git add src/razerfw/core/contribute.py src/razerfw/cli/main.py tests/core/test_contribute.py tests/cli/test_main.py
git commit  # subject: "Add razerfw contribute"
```

---

### Task 11: `check` hints at contribute for unknown devices

**Files:**
- Modify: `src/razerfw/cli/main.py` (`_check`)
- Test: `tests/cli/test_main.py` (append)

- [ ] **Step 1: Write the failing test** (append to `tests/cli/test_main.py`; the file's `result()` helper builds a `CheckResult` — make one with `Status.UNKNOWN_DEVICE` and `entry=None`):

```python
def test_check_hints_contribute_for_unknown_devices(monkeypatch, capsys):
    unknown = result(Status.UNKNOWN_DEVICE, current=None, latest=None)
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [unknown.device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [unknown])
    main(["check"])
    err = capsys.readouterr().err
    assert "razerfw contribute" in err
    assert unknown.device.usb_id in err
```

(If `result()` hard-codes a status-independent entry, follow how the existing unknown/`UNKNOWN_DEVICE` rows are built elsewhere in the file; check `Status` import.)

- [ ] **Step 2: Run to verify failure** — assertion on missing hint.

- [ ] **Step 3: Implement** — in `_check()` in `src/razerfw/cli/main.py`, after the stranded-bootloader hint block:

```python
    unknown = [r for r in results if r.status is Status.UNKNOWN_DEVICE]
    if unknown:
        ids = ", ".join(r.device.usb_id for r in unknown)
        print(
            f"\n{ids}: not in the device index. `razerfw contribute` can "
            "generate a verified entry -- see CONTRIBUTING.md.",
            file=sys.stderr,
        )
```

- [ ] **Step 4: Run to verify pass** — `.venv/bin/python -m pytest tests/cli/test_main.py -v` → PASS.

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/cli/main.py tests/cli/test_main.py
git commit  # subject: "Point unknown devices at razerfw contribute"
```

---

### Task 12: CI job — verify changed index entries on PRs

**Files:**
- Create: `.github/workflows/verify-index.yml`

- [ ] **Step 1: Create `.github/workflows/verify-index.yml`:**

```yaml
name: Verify index entries

on:
  pull_request:
    paths:
      - "src/razerfw/index/devices.yaml"

jobs:
  verify:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0   # --changed-since needs the base branch's history
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: sudo apt-get update && sudo apt-get install -y p7zip-full
      - run: pip install -e .
      # Downloads come from Razer's own CDN, are verified against the PR's
      # pinned hashes, and are never uploaded or cached as artifacts. A CDN
      # flake shows as a download failure (not a hash mismatch) -- re-run the
      # job. Only entries that differ from the base branch are checked, so an
      # unrelated index reformat costs nothing.
      - run: |
          git fetch origin "${{ github.base_ref }}"
          razerfw index verify --network --changed-since "origin/${{ github.base_ref }}"
```

Check what Python version the existing `.github/workflows/ci.yml` matrix uses and match its newest entry (the executed release plan used 3.11/3.14; if 3.14 is there, use it here instead of 3.12).

- [ ] **Step 2: Validate the YAML parses**

Run: `.venv/bin/python -c "import yaml; yaml.safe_load(open('.github/workflows/verify-index.yml')); print('ok')"`
Expected: `ok`

- [ ] **Step 3: Rehearse the command locally**

```bash
.venv/bin/razerfw index verify --network --changed-since HEAD~5
```

Expected: prints how many entries changed (possibly 0 → "0 finding(s) in 0 entries checked") and exits 0.

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/verify-index.yml
git commit  # subject: "Verify changed index entries against Razer's CDN in PR CI"
```

---

### Task 13: CONTRIBUTING.md, PR template, README pointer

**Files:**
- Create: `CONTRIBUTING.md`
- Create: `.github/PULL_REQUEST_TEMPLATE.md`
- Modify: `README.md` (the "Contributing a device" section)

- [ ] **Step 1: Create `CONTRIBUTING.md`:**

```markdown
# Contributing to razerfw

The most valuable contribution is a device the index does not know. This
page explains what a contribution enables — honestly — and exactly how to
make one.

## The path from "indexed" to "updatable"

An index entry and a working `update` are separated by two gaps, and they
close differently depending on your device:

1. **The bytes** (blob entries): which image inside Razer's updater belongs
   to your device. For updaters razerfw fully understands
   (`--draft-blobs` below), this is derived automatically from the
   updater's own metadata. For anything else it is reverse-engineering
   work — your contribution's *inventory report* is the head start for
   whoever does it, and they don't need to own your device.
2. **The protocol** (family flash support): how razerfw talks to your
   device during a flash. This is per-family, not per-device: **keyboards**
   already have a wire-proven flash path; the mouse-receiver path is
   written but unproven; Airoha headsets have none yet. No contribution
   closes this gap — it takes a maintainer decision and hardware testing.

Once both gaps are closed, *you* (the device owner) flash first, with
`--allow-untested` — it is your hardware and your call — and file a
[successful flash report]. That report is the evidence that promotes the
entry to `community-tested`, which unlocks flashing for everyone else.

So for a keyboard, the funnel is short: contribute with `--draft-blobs` →
review → you flash → everyone benefits. For other device classes your
contribution still gives every user `check` coverage (including
outdated-firmware detection) and gives the RE effort everything it needs
to proceed without your hardware.

## Contributing your device

You need: the device plugged in, device access (see the README's udev
section, or run under `sudo`), and two facts from OpenRazer's source:

- **`--driver`** — the family driver: `standard` for mice and most devices
  speaking the standard 90-byte protocol, `ornata` for keyboards (it adds
  the flash commands; reads are identical), `kraken` for headsets.
- **`--transaction-id`** — keyboards: always `0xff`
  (`razerkbd_driver.c` hardcodes it family-wide). Mice: find your device's
  line in `razermouse_driver.c`'s version-read function. Headsets: `0x1f`.

Then:

```bash
razerfw contribute --device 1532:XXXX --driver standard --transaction-id 0x1f
```

The tool reads the firmware version off your device using exactly the
driver and transaction id you supplied — that read *is* the verification.
If it fails, the pairing is wrong; do not guess flags until one works
without understanding why (ask in an issue instead).

### Pinning the updater (strongly encouraged)

Find your device's firmware updater on Razer's support site and add:

```bash
razerfw contribute --device 1532:XXXX --driver standard --transaction-id 0x1f \
    --updater-url "https://dl.razerzone.com/.../YourDevice_FirmwareUpdater.exe" \
    --draft-blobs
```

This downloads the updater, pins its sha256, writes an inventory report
(`~/.cache/razerfw/contribute-*.md`), and — when the updater's own
metadata makes it deterministic — drafts the blob entries. If drafting is
refused you'll see the exact reason; the entry is still emitted with
`blobs: []` and is still valuable.

### Opening the PR

1. Paste the emitted entry into `src/razerfw/index/devices.yaml`.
2. Run `razerfw index verify --network` and include its output in the PR.
3. Attach the inventory report if one was written.
4. Leave `trust: untested` exactly as emitted — trust tiers are only ever
   raised with flash evidence, never in the contributing PR.
5. Never commit firmware blobs or updater binaries. The index carries
   URLs and hashes; the bytes stay on Razer's CDN and in local caches.

CI will re-download your pinned updater and re-check every hash. A
maintainer reviews drafted blobs as what they are: write authorizations.

[successful flash report]: https://github.com/rashidmya/razerfw-updater/issues/new?template=flash-report.yml
```

Check the actual GitHub repo slug before writing the link (the repo was renamed around 2026-08-08 — run `git remote get-url origin` and use that path in both files).

- [ ] **Step 2: Create `.github/PULL_REQUEST_TEMPLATE.md`:**

```markdown
<!-- For device contributions. Delete for other PRs. -->

## Device contribution checklist

- [ ] Entry generated by `razerfw contribute` (not hand-written)
- [ ] `razerfw index verify --network` output included below
- [ ] Inventory report attached (if `--updater-url` was used)
- [ ] `trust: untested` untouched
- [ ] No binaries committed — URLs and hashes only
- [ ] Drafted blobs (if any) are marked DRAFT and I understand a reviewer
      treats them as write authorizations

### `index verify` output

```text
(paste here)
```
```

- [ ] **Step 3: Update `README.md`** — replace the "Contributing a device" section body with:

```markdown
## Contributing a device

Plug it in and run `razerfw contribute` — it verifies your device against
your own hardware and emits a ready-to-PR index entry; with
`--updater-url` it also pins Razer's updater and can draft the firmware
image entries automatically. See [CONTRIBUTING.md](CONTRIBUTING.md) for
the full guide, including what your contribution enables and what still
needs maintainer work. **Never commit firmware blobs.**
```

- [ ] **Step 4: Sanity-check claims** — `.venv/bin/razerfw contribute --help` and confirm every flag CONTRIBUTING.md names exists with that spelling.

- [ ] **Step 5: Commit**

```bash
git add CONTRIBUTING.md .github/PULL_REQUEST_TEMPLATE.md README.md
git commit  # subject: "Document the contribution funnel and PR checklist"
```

---

### Task 14: Wrap-up — full verification and CLAUDE.md

**Files:**
- Modify: `CLAUDE.md` (Current state / Next sections)

- [ ] **Step 1: Full local verification**

```bash
.venv/bin/python -m pytest                       # all pass, incl. both oracles
.venv/bin/razerfw index verify --network         # 0 findings against the live CDN
.venv/bin/razerfw --help                         # contribute + index listed
```

- [ ] **Step 2: Update `CLAUDE.md`** — in the Current state section, record: the contributor pipeline landed (contribute / index verify / PR CI job / CONTRIBUTING.md); the drafter exists for the CustomerFWU2Point5 family and is gated by the Ornata reproduction oracle; provenance releases (`blobs: []`) are legal and refused by `update` with the provenance message; the "Next" candidates are unchanged (receiver/BlackShark under constraint 7) plus "first external contribution dry-run". Follow the file's existing prose style; do not delete history it keeps.

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit  # subject: "Record the contributor pipeline in CLAUDE.md"
```

---

## Success criteria (from the spec)

1. `contribute` with correct driver/tid emits an entry that pastes into `devices.yaml` and passes `index verify` (Tasks 2, 10; criterion test: Task 10 step 1).
2. Wrong tid → refusal, nothing emitted (Task 10).
3. `--updater-url` → pinned url+sha256, `blobs: []`, inventory report (Tasks 3, 7, 10).
   3a. `--draft-blobs` on the Ornata updater reproduces the shipped blob entry (Task 6 oracle).
   3b. Non-matching PID → named refusal, entry still emitted with `blobs: []` (Tasks 6, 10).
4. PR changing one entry triggers CI that downloads only that entry's updater (Tasks 9, 12).
5. `check` hints at contribute for unindexed Razer devices (Task 11).
6. `update` on a provenance-only entry refuses with the provenance message (Task 1).
