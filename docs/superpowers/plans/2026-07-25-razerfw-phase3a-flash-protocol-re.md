# razerfw Phase 3a — Flash-Protocol RE, Golden Traces, Index Completion — Implementation Plan

> **Status note (2026-08-06): Part 3 — the dynamic USB capture — is superseded.
> DO NOT EXECUTE THIS PLAN AS WRITTEN.**
> Part 3 is **blocked permanently**, not deferred: it requires bare-metal Windows,
> and no Windows machine is available (`docs/re/blackshark-v3-usb-capture.md`).
> Everything downstream of it — the golden-trace *fixture*, `ReplayTransport`
> byte-for-byte validation, and the version-scheme confirmation — has no oracle
> and does not exist.
>
> **The hardware-flash instructions below must not be followed.** Safety note 2,
> the goal statement, and Parts 3–4 direct you to run Razer's official updater in
> a Windows VM to take the headset `1.0 → 1.3.3`. That is now both impossible (no
> Windows machine; VM passthrough and Wine both failed) and forbidden by
> **CLAUDE.md constraint 7** — no bootloader-entry, erase, write, or reset command
> to any device until a reviewed flasher exists, because there is no recovery
> path for a device stranded in bootloader mode.
>
> Parts 1–2 landed and stand: the `1532:0576` index completion and the
> golden-trace **tooling** (which remains valid, unused, and ready if a capture
> ever becomes possible).
>
> The replacement is
> `docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`
> (phase 3a′), which pivots to a second device and **static-only** RE. Read that
> spec before acting on anything below.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **This plan mixes two task kinds — read "How this plan is organised" before starting.**

**Goal:** Reverse-engineer the BlackShark V3 Pro on-wire flash protocol (dynamic USB capture + Ghidra), commit firmware-scrubbed golden-trace fixtures, and complete the `1532:0576` device index by extracting + hashing the resource-embedded firmware images — **razerfw writes nothing to hardware this cycle**; the only hardware write is Razer's own official updater doing the `1.0 → 1.3.3` update.

**Architecture:** Two task kinds interleaved. **Runbook tasks** (VM build, USB passthrough, `usbmon`/`tshark` capture, the one-shot flash, `ilspycmd`/Ghidra reversing) are manual, done in-session, and gated by explicit verification checkpoints — never delegated to subagents and never "done" on assumption. **Code tasks** (index schema extension, index completion, the golden-trace scrubber/loader + firmware-free guard) are deterministic Python artifacts built subagent-TDD-style with the phase-1/2 rigor. The offline, low-risk code and resource-extraction work is front-loaded *before* the irreversible one-shot flash, so the scrubber is proven on synthetic data and the fixture can be distilled the moment the capture lands.

**Tech Stack:** Python 3.11+, `pytest`, `PyYAML`, stdlib only for new package code (`hashlib`, `json`, `dataclasses`, `enum`). External tooling driven from the runbook: `7z` (SFX unpack), `dotnet` 10 + `ilspycmd` (decompile + the C# resource-extraction harness), `qemu`/KVM + a Windows guest (flash host), `usbmon` + `tshark` (capture), Ghidra (native-DLL RE). Every process the *package* shells out to goes through an injectable runner so no test spawns a process — mirroring `fetch/extract.py`'s `Runner` and the `FakeTransport` pattern.

**Spec:** `docs/superpowers/specs/2026-07-25-razerfw-phase3a-flash-protocol-re-design.md`
**Builds on:** `docs/re/blackshark-v3-updater.md` (phase-2 static RE), `docs/superpowers/specs/2026-07-24-razer-firmware-updater-design.md` (master).

---

## Safety notes for the implementing engineer — READ FIRST

1. **razerfw writes nothing to hardware in this entire plan.** No task here calls a flash method; the driver's `enter_bootloader`/`flash`/`verify`/`reset` stay `NotImplementedError` (a test pins that — do not touch it). If you find yourself writing a flash routine, you are in phase 3b — stop.
2. **The one and only hardware write is Razer's official updater**, run inside a Windows VM, taking the headset `1.0 → 1.3.3` (Part 3). This is a sanctioned, safest-possible update the maintainer is due anyway.
3. **The device is the maintainer's daily-driver BlackShark V3 Pro** — `1532:0576` on the USB cable, `1532:0577` on the wireless dongle. **There is no sacrificial unit.** The capture is a **one-shot**: after `1.3.3` there is no downgrade, so there is no second attempt. Part 3 front-loads VM/passthrough/`usbmon` verification *before* the flash for exactly this reason. Do not start Part 3 until every checkpoint in Parts 1–2 is green.
4. **Never commit firmware.** Constraint 1 is extended to fixtures this cycle: the raw `capture.pcapng` *contains the firmware payload* and is kept **outside the repo**; the committed golden-trace fixture must have every firmware chunk replaced by an `{offset,length,sha256}` placeholder. The firmware-free guard test (Task 2.3) is what stops an accidental commit — it must be green before any fixture is committed.
5. **Never index a blob whose sha256 you have not computed** (constraint 3). This cycle *produces* the dongle + headset-master hashes; the oracle in Task 1.2 (reproducing the shipped `headsetslavefw.bin` hash `80894e7f…`) is what proves those computed hashes are trustworthy.
6. Extract firmware/updater contents only to `~/.cache/razerfw/…` (outside the repo). Never into the working tree.

---

## How this plan is organised

Each task is tagged **[Runbook]** or **[Code]**.

- **[Runbook]** tasks are manual and interactive. Their steps are concrete commands plus a **Checkpoint** — a verifiable condition you must confirm before proceeding. Do not check a step off on assumption; confirm the checkpoint. Some outputs (exact resource-key names, sha256 hashes, the bootloader PID, opcode structure) are **discovered** by these tasks and feed later tasks — those later tasks name where the value comes from rather than hardcoding a value that does not exist yet.
- **[Code]** tasks are deterministic and get the full TDD treatment (failing test → run → implement → run → commit) with complete code in every step. Their tests are the contract; they never depend on hardware. They can be handed to a fresh subagent.

**Dependency graph (recommended execution order):**

```
Part 0 (prereqs) ─┬─▶ 1.1 decompile ParseFWFile ─▶ 1.2 C# extraction harness (oracle) ─┐
                  │                                                                      ├─▶ 1.4 index completion [Code]
                  └─▶ 1.3 blob-source schema [Code] ─────────────────────────────────────┘
                  └─▶ Part 2 golden-trace tooling [Code]  (independent of Part 1) ─┐
                                                                                   ▼
                     Part 3 one-shot capture [Runbook] ─▶ Part 4 distill fixture ─▶ Part 5 Ghidra + protocol doc ─▶ Part 6 close-out
```

Parts 1 and 2 are fully offline (the cached updater is already at `~/.cache/razerfw/updater.exe`) and carry no hardware risk — do them first. Part 2 must be complete before Part 4 so the real capture can be distilled immediately. Part 3 is the one-shot; everything gating it is done and verified first.

---

## File Structure

| Path | Kind | Responsibility |
|---|---|---|
| `src/razerfw/index/schema.py` | modify | Add `BlobSource` enum; extend `Blob` with `source`/`size_key`/`sector_key`; branch `_blob` parsing (Task 1.3) |
| `src/razerfw/index/devices.yaml` | modify | Add dongle + headset-master **resource** blobs to the `1532:0576` v1.3.3 release; record `bootloader_usb_id` (Tasks 1.4, 6.1) |
| `src/razerfw/transport/golden_trace.py` | **new** | Golden-trace schema (`Transfer`/`FirmwareChunk`/`GoldenTrace`), `scrub_transfers`, load/dump, `assert_firmware_free` (Part 2). Phase-3b `ReplayTransport` consumes the loader. |
| `tools/extract-resources/Program.cs` + `.csproj` | **new** | C# harness reproducing `ParseFWFile`: enumerate `BSUpdater.resources`, materialise + hash the three images, oracle-check headset-slave (Task 1.2). Dev tool; phase 3b ports it to Python. |
| `tools/scrub_capture.py` | **new** | CLI: `tshark` a `capture.pcapng` into transfers, redact firmware, emit a scrubbed fixture (Task 2.4, run in Part 4). Thin wrapper over `golden_trace`. |
| `tests/index/test_schema.py` | modify | Blob-source parsing tests (Task 1.3) |
| `tests/index/test_shipped_index.py` | modify | Assert the completed `1532:0576` blob set (Task 1.4) |
| `tests/transport/test_golden_trace.py` | **new** | scrub/round-trip/guard unit tests (Part 2) |
| `tests/transport/test_scrub_capture.py` | **new** | `tshark`-line parser unit test on canned output (Task 2.4) |
| `tests/fixtures/__init__.py` | **new** | Make `tests/fixtures` a test package (matches repo layout) |
| `tests/fixtures/test_no_firmware_committed.py` | **new** | Firmware-free guard: walk `tests/fixtures/`, reject leaked firmware (Task 2.3) |
| `tests/fixtures/blackshark-v3-flash/flash-1.0-to-1.3.3.json` | **new** | The committed, scrubbed golden trace (produced in Part 4) |
| `docs/re/blackshark-v3-updater.md` | modify | Record the `ParseFWFile` algorithm + dongle/headset-master hashes + resource keys (Tasks 1.1, 1.2) |
| `docs/re/blackshark-v3-flash-protocol.md` | **new** | The on-wire flash protocol: bootloader entry + PID, per-image writes, verify/CRC, re-enumeration, DFU-vs-HID verdict, version scheme (Part 5) |
| `docs/re/blackshark-v3-usb-capture.md` | **new** | Capture runbook notes: VM/passthrough config, the observed bootloader PID, capture provenance (Part 3) |
| `docs/known-issues.md` | modify | Resolve/annotate the version-scheme question (Task 6.1) |
| `CLAUDE.md` | modify | Update Current state / Open questions (Task 6.2) |

Dependency direction is unchanged: `golden_trace.py` lives in `transport/` because phase-3b's `ReplayTransport` (a transport) consumes it; nothing in `cli/`/`core/` imports it at runtime.

---

## Part 0 — Prerequisites & environment  [Runbook]

### Task 0.1: Confirm the cached updater and unpack the SFX (outside the repo)

- [ ] **Step 1: Verify the cached updater is present and correct**

Run:
```bash
sha256sum ~/.cache/razerfw/updater.exe
```
Expected: `998f5f91764dbafa212ff4cfc2a4aebf80cc179042cc22ce2e05fff47e9080d4  …/updater.exe`
(size 33,860,848 bytes). If absent, re-download per `docs/re/blackshark-v3-updater.md`.

- [ ] **Step 2: Unpack the SFX to a cache dir outside the working tree**

Run:
```bash
rm -rf ~/.cache/razerfw/updater-extracted
7z x -y -o$HOME/.cache/razerfw/updater-extracted ~/.cache/razerfw/updater.exe >/dev/null
ls -la ~/.cache/razerfw/updater-extracted
```
**Checkpoint:** the listing contains `BSUpdater.resources` (~4.5 MB), `FWUpdaterDLL.dll`, `AirohaHidCoreDll.dll`, and `FW/headsetslavefw.bin`. Confirm the shipped headset-slave hash so later oracle comparisons rest on a verified baseline:
```bash
sha256sum ~/.cache/razerfw/updater-extracted/FW/headsetslavefw.bin
```
Expected: `80894e7f9ab4ba1b5dde5b888b4f1fcf1a303e48d18cd825e1a0cb0fc044017b`. **Do not proceed to Part 1 until this matches.** Nothing here is committed.

### Task 0.2: Confirm toolchain availability

- [ ] **Step 1: Check the offline-work tools (needed for Parts 1–2)**

Run:
```bash
for t in 7z dotnet ilspycmd tshark python3; do printf '%-12s ' "$t"; command -v "$t" || echo MISSING; done
.venv/bin/pytest -q 2>&1 | tail -1
```
**Checkpoint:** `7z`, `dotnet`, `ilspycmd`, `tshark`, `python3` all resolve; the baseline suite is green (≈199 tests). `qemu`/Ghidra are Part 3/5 concerns — Task 3.1 and 5.1 handle them.

---

## Part 1 — Resource-firmware extraction & index completion

The dongle + headset-master firmware images are **not files in the SFX** — the updater's `ParseFWFile(path, sizeKey, sectorKey)` generates them at runtime from `BSUpdater.resources`. To index them (constraint 3) we reproduce that extraction, hash the results, and record the hashes. Correctness is proven for free: the *same* mechanism generates the shipped `headsetslavefw.bin`, so our extraction of the headset-slave image must reproduce its known hash `80894e7f…`.

### Task 1.1: Decompile `ParseFWFile` and record the exact algorithm  [Runbook]

Managed .NET — `ilspycmd` (already used in phase 2), no Ghidra needed here.

- [ ] **Step 1: Decompile the .NET updater assembly**

Run:
```bash
ILSPY_OUT=~/.cache/razerfw/ilspy-out
rm -rf "$ILSPY_OUT" && mkdir -p "$ILSPY_OUT"
ilspycmd -o "$ILSPY_OUT" ~/.cache/razerfw/updater-extracted/RazerHeadsetFirmwareUpdater.exe
grep -rl "ParseFWFile" "$ILSPY_OUT"
```

- [ ] **Step 2: Read `ParseFWFile` and the `UpdateInfo` constructor; record the algorithm**

Open the file(s) grep found. Extract and write down, in `docs/re/blackshark-v3-updater.md` under a new **"### ParseFWFile — resource extraction algorithm"** heading, precisely:
  - For each of the three images used by PID `0576/0577` — **dongle**, **headset (master)**, **headset-slave** — the exact resource keys passed: the **payload key** (the `byte[]` resource name), the **size key** (e.g. `HS_SLV_FW_SIZE`), and the **sector key** (e.g. `HS_SLV_FW_SECTOR`), and the runtime output filename (`donglefw.bin` / `headsetfw.bin` / `headsetslavefw.bin`).
  - The **byte assembly**: does the written `.bin` equal the whole payload `byte[]`, or the first `size` bytes, or payload with a header/sector prefix? Note exactly how `size` and `sector` are used (is `sector` written into the file, or only used later during flashing?).
  - The resource **type** of each payload (`byte[]`/`Stream`) and of `size`/`sector` (`int`/`string`).

**Checkpoint:** `docs/re/blackshark-v3-updater.md` now documents, for all three images, `(payload_key, size_key, sector_key, output_name, assembly)`. This is the spec for Task 1.2's harness. Commit the doc update:
```bash
git add docs/re/blackshark-v3-updater.md
git commit -m "docs(re): record ParseFWFile resource-extraction algorithm

Decompiled ParseFWFile + the 0576/0577 UpdateInfo path so phase-3a can
reproduce the dongle/headset-master image generation and hash it. No
firmware content committed — key names and assembly only."
```

### Task 1.2: Reproduce the extraction in a C# harness, oracle-validated  [Runbook]

The reusable **Python** reproduction is deferred to phase 3b (spec §Component 5). This cycle only needs the hashes + representation, so we reproduce `ParseFWFile` with a small `dotnet` harness that reads the same resources the updater does — lowest-risk path, since `ParseFWFile` is managed .NET we just decompiled.

- [ ] **Step 1: Create the harness project**

Create `tools/extract-resources/extract-resources.csproj`:
```xml
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net10.0</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
  <ItemGroup>
    <!-- Reads .NET Framework-authored .resources, incl. BinaryFormatter-serialised
         objects if the payloads are stored that way rather than as raw ByteArray. -->
    <PackageReference Include="System.Resources.Extensions" Version="9.0.0" />
  </ItemGroup>
</Project>
```

Create `tools/extract-resources/Program.cs`. The enumeration + hashing is fully determined; **the `Materialise` assembly and the `Spec` key names come from Task 1.1** — fill them from the doc you just wrote, then let the oracle prove them:
```csharp
using System.Resources.Extensions;
using System.Security.Cryptography;

// usage: dotnet run --project tools/extract-resources -- <BSUpdater.resources> <out-dir>
var resourcesPath = args[0];
var outDir = args[1];
Directory.CreateDirectory(outDir);

var values = new Dictionary<string, object?>();
using (var reader = new DeserializingResourceReader(resourcesPath))
{
    foreach (System.Collections.DictionaryEntry e in reader)
    {
        var v = e.Value;
        values[(string)e.Key] = v;
        var kind = v is byte[] b ? $"byte[{b.Length}]" : v?.GetType().Name ?? "null";
        Console.WriteLine($"RES  {e.Key,-24} {kind}");
    }
}

static string Sha256(byte[] data)
{
    using var sha = SHA256.Create();
    return Convert.ToHexString(sha.ComputeHash(data)).ToLowerInvariant();
}

// Fill (payloadKey,sizeKey,sectorKey,outName) for each image from Task 1.1's doc.
var specs = new[]
{
    // ("<payloadKey>", "<SIZE_KEY>", "<SECTOR_KEY>", "donglefw.bin"),
    // ("<payloadKey>", "<SIZE_KEY>", "<SECTOR_KEY>", "headsetfw.bin"),
    // ("<payloadKey>", "HS_SLV_FW_SIZE", "HS_SLV_FW_SECTOR", "headsetslavefw.bin"),
};

byte[] Materialise(string payloadKey, string sizeKey, string sectorKey)
{
    // Reproduce ParseFWFile's assembly exactly as recorded in Task 1.1. Most
    // likely the file bytes ARE the payload byte[] (optionally first `size`
    // bytes). Adjust to match the decompile; the oracle below is the judge.
    var payload = (byte[])values[payloadKey]!;
    // Example if size-truncated: int size = Convert.ToInt32(values[sizeKey]);
    //                            payload = payload[..size];
    return payload;
}

foreach (var (payloadKey, sizeKey, sectorKey, outName) in specs)
{
    var img = Materialise(payloadKey, sizeKey, sectorKey);
    File.WriteAllBytes(Path.Combine(outDir, outName), img);
    Console.WriteLine($"IMG  {outName,-24} {img.Length,10} bytes  sha256={Sha256(img)}");
}
```

- [ ] **Step 2: Run the harness and verify the headset-slave oracle**

Run:
```bash
dotnet run --project tools/extract-resources -- \
  ~/.cache/razerfw/updater-extracted/BSUpdater.resources \
  ~/.cache/razerfw/fw-extracted
```
**Checkpoint — CORRECTED (2026-07-25):** the original oracle ("reproduce the shipped `80894e7f`") is **invalid** — the shipped `FW/*.bin` are stale leftovers (shipped slave 1,449,952 B vs the v1.3.3 resources' 1,260,208 B). The real oracle the harness prints is the **size-consistency invariant**: for all three images, the sector family is contiguous from `0`, sums **byte-exact** to its declared size, and is fully consumed (`boundaryClean=True`, `oracle ✓`, exit 0). If any image shows `ORACLE ✗`, the key labels or assembly are wrong — reconcile with the Task 1.1 decompile. See `docs/re/blackshark-v3-updater.md`.

Confirmed authoritative v1.3.3 hashes (resource-derived): `headset_slave` `93760262…` (1,260,208 B), `dongle` `82774c32…` (1,193,920 B), `headset_master` `1d19230b…` (1,849,696 B). The shipped `.bin` leftovers are **not** cross-checked (they do not match, by design).

- [ ] **Step 3: Record the dongle + headset-master hashes and sizes**

In `docs/re/blackshark-v3-updater.md`, under the algorithm heading, add a table: for `dongle` and `headset (master)`, the `output_name`, byte length, `size_key`, `sector_key`, and computed `sha256` (from the harness output). These feed Task 1.4. (`~/.cache/razerfw/fw-extracted/*.bin` are firmware — **do not commit them**; they stay in the cache.)

- [ ] **Step 4: Commit the harness + hashes (no firmware)**

Run:
```bash
git add tools/extract-resources/ docs/re/blackshark-v3-updater.md
git commit -m "tools: reproduce ParseFWFile resource extraction; record image hashes

C# harness reads BSUpdater.resources and materialises the three 0576/0577
firmware images. Validated by reproducing the shipped headsetslavefw.bin
hash (80894e7f) byte-for-byte, which certifies the newly-recorded dongle +
headset-master sha256s. Phase 3b ports this to Python for the flash path.
No firmware bytes committed — hashes and the algorithm only."
```

### Task 1.3: Extend the index schema with a blob source  [Code]

The current `Blob{role, path, sha256}` assumes a path inside the extracted SFX. Resource-generated images have no SFX path; they are identified by their resource `size_key`/`sector_key`. Add a `source` discriminator.

**Files:**
- Modify: `src/razerfw/index/schema.py`
- Test: `tests/index/test_schema.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/index/test_schema.py` (the module already imports `pytest` and `from razerfw.index.schema import Index, IndexError_, Trust` — add `BlobSource` to that import line; `tmp_path` is a pytest fixture, no `Path` import needed):

```python
def _index_with_blob(tmp_path, blob_yaml: str):
    path = tmp_path / "devices.yaml"
    path.write_text(
        "schema_version: 1\n"
        "devices:\n"
        '  - name: X\n    usb_id: "1532:0001"\n    driver: kraken\n'
        "    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "' + "aa" * 32 + '"\n'
        "        blobs:\n" + blob_yaml
    )
    return Index.load(path)


def test_sfx_blob_defaults_source_and_requires_path(tmp_path):
    index = _index_with_blob(
        tmp_path,
        '          - role: headset_slave\n'
        '            path: "FW/headsetslavefw.bin"\n'
        '            sha256: "' + "bb" * 32 + '"\n',
    )
    blob = index.devices[0].firmware[0].blobs[0]
    assert blob.source is BlobSource.SFX
    assert blob.path == "FW/headsetslavefw.bin"
    assert blob.size_key is None and blob.sector_key is None


def test_sfx_blob_missing_path_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'path'"):
        _index_with_blob(
            tmp_path,
            '          - role: headset_slave\n'
            '            sha256: "' + "bb" * 32 + '"\n',
        )


def test_resource_blob_parses_with_keys_and_no_path(tmp_path):
    index = _index_with_blob(
        tmp_path,
        '          - role: dongle\n'
        '            source: resource\n'
        '            size_key: "DGFWSIZE"\n'
        '            sector_key: "DGFWSECTOR"\n'
        '            sha256: "' + "cc" * 32 + '"\n',
    )
    blob = index.devices[0].firmware[0].blobs[0]
    assert blob.source is BlobSource.RESOURCE
    assert blob.path is None
    assert blob.size_key == "DGFWSIZE"
    assert blob.sector_key == "DGFWSECTOR"


def test_resource_blob_missing_size_key_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'size_key'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: resource\n'
            '            sector_key: "DGFWSECTOR"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_unknown_blob_source_raises(tmp_path):
    with pytest.raises(IndexError_, match="unknown blob source 'nope'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: nope\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/index/test_schema.py -k "blob_source or blob or source" -v`
Expected: FAIL — `ImportError: cannot import name 'BlobSource'` (and the new assertions error).

- [ ] **Step 3: Implement the schema change**

In `src/razerfw/index/schema.py`, add the enum (below the existing `Trust` enum):

```python
class BlobSource(Enum):
    SFX = "sfx"           # a file inside the extracted updater SFX (has a path)
    RESOURCE = "resource" # generated at runtime from the .NET updater resources
```

Replace the `Blob` dataclass with:

```python
@dataclass(frozen=True)
class Blob:
    role: str
    sha256: str
    source: BlobSource = BlobSource.SFX
    path: str | None = None          # required when source is SFX
    size_key: str | None = None      # required when source is RESOURCE
    sector_key: str | None = None    # required when source is RESOURCE
```

Replace the `_blob` static method with:

```python
    @staticmethod
    def _blob(b: object, path: Path, where: str) -> Blob:
        if not isinstance(b, dict):
            raise IndexError_(
                f"{path}: {where}: each blob must be a mapping, got {type(b).__name__}"
            )
        raw_source = b.get("source", "sfx")
        try:
            source = BlobSource(raw_source)
        except ValueError as exc:
            valid = ", ".join(s.value for s in BlobSource)
            raise IndexError_(
                f"{path}: {where}: unknown blob source {raw_source!r}, expected one of: {valid}"
            ) from exc
        role = _require_str(b, "role", path, where)
        sha256 = _require_str(b, "sha256", path, where)
        if source is BlobSource.SFX:
            return Blob(
                role=role,
                sha256=sha256,
                source=source,
                path=_require_str(b, "path", path, where),
            )
        return Blob(
            role=role,
            sha256=sha256,
            source=source,
            size_key=_require_str(b, "size_key", path, where),
            sector_key=_require_str(b, "sector_key", path, where),
        )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/index/test_schema.py -v`
Expected: PASS (new tests green, all pre-existing schema tests still green).

- [ ] **Step 5: Verify nothing else regressed**

Run: `.venv/bin/pytest tests/index tests/fetch -v`
Expected: PASS. `fetch/extract.py`'s `verify_blob` uses `blob.path` only for SFX blobs (the shipped index has only SFX blobs at this point), so it is unaffected.

- [ ] **Step 6: Commit**

Run:
```bash
git add src/razerfw/index/schema.py tests/index/test_schema.py
git commit -m "feat(index): add blob source discriminator (sfx vs resource)

Resource-generated firmware images have no path inside the SFX; they are
keyed by their .NET resource size_key/sector_key. Adds BlobSource and
branches blob parsing so phase-3a can index the dongle + headset-master
images. SFX blobs keep requiring a path; default source stays sfx."
```

### Task 1.3b: Harden the SFX extract path against resource blobs  [Code]  (added by review)

Inserted after Task 1.3's code review: making `Blob.path` optional turned
`fetch/extract.py`'s `verify_blob` (`dest_dir / blob.path`) into a latent
`TypeError` the moment Task 1.4 lists `source: resource` blobs (which have
`path is None`). razerfw can't extract resource blobs from the SFX until phase 3b,
so the SFX path must reject them with a controlled `ExtractError`, not crash.

**Files:** modify `src/razerfw/fetch/extract.py`; add tests to
`tests/fetch/test_extract.py` (resource blob → `ExtractError` from both
`verify_blob` and `extract_firmware`) and the symmetric missing-`sector_key`
schema test to `tests/index/test_schema.py`.

- [ ] Guard at the top of `verify_blob`: `if blob.source is not BlobSource.SFX or
  blob.path is None: raise ExtractError(... "resource extraction is not implemented
  until phase 3b")`. Import `BlobSource` in `extract.py`. No change to
  `extract_firmware`'s loop or `core/session.py` — a per-blob controlled error is
  the intended behavior (so `extract`/`update --dry-run` on a resource-only device
  reports resource extraction as a phase-3b capability rather than silently
  succeeding). TDD; full suite green; commit.

### Task 1.4: Complete the `1532:0576` index with the resource blobs  [Code]

Uses the resource keys (Task 1.1) and hashes (Task 1.2, recorded in `docs/re/blackshark-v3-updater.md`). The test pins **structure** (deterministic); the yaml carries the RE-derived values.

**Files:**
- Modify: `src/razerfw/index/devices.yaml`
- Test: `tests/index/test_shipped_index.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/index/test_shipped_index.py` (add `BlobSource` to the existing `from razerfw.index.schema import …` line):

```python
def test_blackshark_usb_release_has_all_three_resource_images():
    """The 0576 v1.3.3 release must index all three flashed images — dongle,
    headset-master, headset-slave — ALL resource-generated (the shipped FW/*.bin
    are stale leftovers; see docs/re/blackshark-v3-updater.md). No SFX blob."""
    entry = next(d for d in Index.load(shipped_path()).devices if d.usb_id == "1532:0576")
    blobs = {b.role: b for b in entry.latest.blobs}
    assert set(blobs) == {"headset_slave", "dongle", "headset_master"}
    for role in ("headset_slave", "dongle", "headset_master"):
        blob = blobs[role]
        assert blob.source is BlobSource.RESOURCE, f"{role} must be resource-sourced"
        assert blob.path is None, f"{role} must not carry an SFX path"
        assert blob.size_key and blob.sector_key, f"{role} missing resource keys"
        assert len(blob.sha256) == 64 and blob.sha256 == blob.sha256.lower()
    # The stale shipped-leftover hash must NOT appear anywhere in the index.
    assert blobs["headset_slave"].sha256 == "93760262c0f9703dd89e5b72d744213c63900f191c983da6407eb87ecedc29f0"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/index/test_shipped_index.py::test_blackshark_usb_release_has_all_three_images -v`
Expected: FAIL — `AssertionError` (only `headset_slave` present).

- [ ] **Step 3: Add the resource blobs to the index**

In `src/razerfw/index/devices.yaml`, under the `1532:0576` device's `firmware[0].blobs`, **replace** the existing stale `headset_slave` SFX blob with all three resource blobs (the shipped `FW/*.bin` are leftovers — Task 1.1/1.2 finding). The labels + hashes below are the confirmed values from `tools/extract-resources` / `docs/re/blackshark-v3-updater.md`:

```yaml
        blobs:
          # All three images are generated at runtime from BSUpdater.resources by
          # ParseFWFile (no SFX path). The shipped FW/*.bin files are STALE
          # LEFTOVERS (wrong sizes, unbacked by resources) and are NOT indexed.
          # Hashes reproduced + size-consistency-oracle-verified via
          # tools/extract-resources; see docs/re/blackshark-v3-updater.md. Phase 3b
          # flashes these; Part 3's on-wire capture is the final confirmation.
          - role: headset_slave
            source: resource
            size_key: "HS Slave FW Size"
            sector_key: "HS Slave FW Sector"
            sha256: "93760262c0f9703dd89e5b72d744213c63900f191c983da6407eb87ecedc29f0"
          - role: dongle
            source: resource
            size_key: "DG FW Size"
            sector_key: "DG FW Sector"
            sha256: "82774c32ebeea497c785f8193793484ab361ccd228d72b332f0687915ef051f6"
          - role: headset_master
            source: resource
            size_key: "HS FW Size"
            sector_key: "HS FW Sector"
            sha256: "1d19230be121ce0d4c40a66e8f18b3e1fe239b908644ca47d708ce264d477b8b"
```

Also update the `blobs:` comment above the list (currently says only the shipped headset-slave is hashable and the resource images "must be extracted before they can be flashed") to reflect that all three are now indexed as resource blobs and the shipped `.bin` files are stale leftovers.

- [ ] **Step 4: Run the shipped-index tests**

Run: `.venv/bin/pytest tests/index/test_shipped_index.py -v`
Expected: PASS — the new test plus all pre-existing ones (`test_blackshark_usb_entry_has_a_real_release` still holds: three 64-char blob sha256s).

- [ ] **Step 5: Full suite regression check**

Run: `.venv/bin/pytest -q 2>&1 | tail -3`
Expected: all green.

- [ ] **Step 6: Commit**

Run:
```bash
git add src/razerfw/index/devices.yaml tests/index/test_shipped_index.py
git commit -m "feat(index): complete 0576 blob set with dongle + headset-master

Adds the two resource-generated firmware images to the v1.3.3 release as
resource-sourced blobs, with size/sector keys and oracle-verified sha256s.
Constraint 3 is now satisfiable for all three 0576 images ahead of the
phase-3b flasher. Firmware itself remains uncommitted."
```

---

## Part 2 — Golden-trace fixture tooling  [Code]

Build the scrubber/loader + firmware-free guard **now**, TDD'd on synthetic data, so Part 4 can distill the real capture the instant it lands. Nothing here touches hardware.

### Task 2.1: Golden-trace schema, loader, and firmware-free assertion  [Code]

**Files:**
- Create: `src/razerfw/transport/golden_trace.py`
- Test: `tests/transport/test_golden_trace.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/transport/test_golden_trace.py`:

```python
import hashlib

import pytest

from razerfw.transport.golden_trace import (
    MAX_INLINE_BYTES,
    MAX_TOTAL_INLINE_BYTES,
    Direction,
    FirmwareChunk,
    GoldenTrace,
    Transfer,
    assert_firmware_free,
    dump_golden_trace,
    load_golden_trace,
    scrub_transfers,
)


def test_scrub_redacts_flagged_transfer_into_a_chunk():
    payload = bytes(range(256)) * 8  # 2048 bytes of "firmware"
    raw = [
        {"dir": "OUT", "transfer_type": "control",
         "setup": {"bRequest": 9}, "data": b"\x01\x02"},
        {"dir": "OUT", "transfer_type": "bulk", "setup": None, "data": payload},
    ]
    result = scrub_transfers(raw, is_firmware=lambda t, i: i == 1)

    assert result[0].data_hex == "0102"
    assert result[0].firmware_chunk is None
    assert result[1].data_hex is None
    assert result[1].firmware_chunk == FirmwareChunk(
        offset=0, length=2048, sha256=hashlib.sha256(payload).hexdigest()
    )


def test_scrub_accumulates_running_offset_across_chunks():
    raw = [
        {"dir": "OUT", "transfer_type": "bulk", "setup": None, "data": b"A" * 1000},
        {"dir": "OUT", "transfer_type": "bulk", "setup": None, "data": b"B" * 500},
    ]
    result = scrub_transfers(raw, is_firmware=lambda t, i: True)
    assert result[0].firmware_chunk.offset == 0
    assert result[1].firmware_chunk.offset == 1000
    assert result[1].firmware_chunk.length == 500


def test_round_trip_dump_then_load(tmp_path):
    trace = GoldenTrace(
        device="1532:0576",
        description="test",
        transfers=(
            Transfer(Direction.OUT, "control", {"bRequest": 9}, "0102", None),
            Transfer(Direction.OUT, "bulk", None, None,
                     FirmwareChunk(0, 2048, "ab" * 32)),
        ),
    )
    path = tmp_path / "trace.json"
    dump_golden_trace(trace, path)
    assert load_golden_trace(path) == trace


def test_assert_firmware_free_passes_on_placeholders():
    trace = GoldenTrace(
        device="d", description="",
        transfers=(
            Transfer(Direction.OUT, "control", None, "00" * MAX_INLINE_BYTES, None),
            Transfer(Direction.OUT, "bulk", None, None, FirmwareChunk(0, 999999, "aa" * 32)),
        ),
    )
    assert_firmware_free(trace)  # no raise


def test_assert_firmware_free_rejects_oversized_inline():
    trace = GoldenTrace(
        device="d", description="",
        transfers=(Transfer(Direction.OUT, "bulk", None, "00" * (MAX_INLINE_BYTES + 1), None),),
    )
    with pytest.raises(AssertionError, match="exceeds"):
        assert_firmware_free(trace)


def test_assert_firmware_free_rejects_many_small_inline_totalling_too_much():
    n = (MAX_TOTAL_INLINE_BYTES // MAX_INLINE_BYTES) + 2
    trace = GoldenTrace(
        device="d", description="",
        transfers=tuple(
            Transfer(Direction.OUT, "interrupt", None, "00" * MAX_INLINE_BYTES, None)
            for _ in range(n)
        ),
    )
    with pytest.raises(AssertionError, match="total inline"):
        assert_firmware_free(trace)
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/transport/test_golden_trace.py -v`
Expected: FAIL — `ModuleNotFoundError: razerfw.transport.golden_trace`.

- [ ] **Step 3: Implement the module**

Create `src/razerfw/transport/golden_trace.py`:

```python
"""Golden-trace fixture: an ordered, firmware-scrubbed record of a USB flash.

Phase 3a commits these as fixtures; phase 3b's ReplayTransport replays them to
prove the flasher emits the same command framing byte-for-byte. Firmware payload
is NEVER stored inline — every firmware chunk is an {offset,length,sha256}
placeholder (CLAUDE.md constraint 1, extended to fixtures by the phase-3a spec).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

#: One inline (non-firmware) payload above this many bytes is treated as a
#: firmware leak. Command framing (HID reports) is far smaller (≤64 bytes here).
MAX_INLINE_BYTES = 256
#: Total inline payload across a whole fixture above this is a leak even if every
#: individual transfer is small — catches firmware streamed as tiny HID reports.
MAX_TOTAL_INLINE_BYTES = 65536


class Direction(Enum):
    OUT = "OUT"
    IN = "IN"


@dataclass(frozen=True)
class FirmwareChunk:
    offset: int   # running byte offset into the redacted firmware stream
    length: int
    sha256: str


@dataclass(frozen=True)
class Transfer:
    dir: Direction
    transfer_type: str          # "control" | "interrupt" | "bulk"
    setup: dict | None          # control setup fields, else None
    data_hex: str | None        # short inline payload (hex), or None if redacted
    firmware_chunk: FirmwareChunk | None


@dataclass(frozen=True)
class GoldenTrace:
    device: str
    description: str
    transfers: tuple[Transfer, ...]


def scrub_transfers(
    raw: list[dict], is_firmware: Callable[[dict, int], bool]
) -> list[Transfer]:
    """Turn raw {dir, transfer_type, setup, data(bytes)} transfers into Transfers,
    redacting any the predicate flags into an {offset,length,sha256} placeholder.

    `is_firmware(transfer, index)` is supplied by the caller: unit tests use a
    trivial rule; Part 4 derives it from the real capture's protocol structure.
    """
    out: list[Transfer] = []
    offset = 0
    for index, t in enumerate(raw):
        data: bytes = t.get("data") or b""
        direction = Direction(t["dir"])
        if is_firmware(t, index):
            out.append(
                Transfer(
                    direction, t["transfer_type"], t.get("setup"), None,
                    FirmwareChunk(offset, len(data), hashlib.sha256(data).hexdigest()),
                )
            )
            offset += len(data)
        else:
            out.append(
                Transfer(direction, t["transfer_type"], t.get("setup"), data.hex(), None)
            )
    return out


def _chunk_to_json(c: FirmwareChunk) -> dict:
    return {"offset": c.offset, "length": c.length, "sha256": c.sha256}


def _transfer_to_json(t: Transfer) -> dict:
    return {
        "dir": t.dir.value,
        "transfer_type": t.transfer_type,
        "setup": t.setup,
        "data_hex": t.data_hex,
        "firmware_chunk": None if t.firmware_chunk is None else _chunk_to_json(t.firmware_chunk),
    }


def dump_golden_trace(trace: GoldenTrace, path: Path) -> None:
    doc = {
        "device": trace.device,
        "description": trace.description,
        "transfers": [_transfer_to_json(t) for t in trace.transfers],
    }
    Path(path).write_text(json.dumps(doc, indent=2) + "\n")


def _transfer_from_json(d: dict) -> Transfer:
    fc = d.get("firmware_chunk")
    return Transfer(
        dir=Direction(d["dir"]),
        transfer_type=d["transfer_type"],
        setup=d.get("setup"),
        data_hex=d.get("data_hex"),
        firmware_chunk=None if fc is None else FirmwareChunk(fc["offset"], fc["length"], fc["sha256"]),
    )


def load_golden_trace(path: Path) -> GoldenTrace:
    doc = json.loads(Path(path).read_text())
    return GoldenTrace(
        device=doc["device"],
        description=doc["description"],
        transfers=tuple(_transfer_from_json(t) for t in doc["transfers"]),
    )


def assert_firmware_free(trace: GoldenTrace) -> None:
    """Raise AssertionError if any inline payload looks like leaked firmware."""
    total = 0
    for i, t in enumerate(trace.transfers):
        if t.data_hex is None:
            continue
        nbytes = len(t.data_hex) // 2
        assert nbytes <= MAX_INLINE_BYTES, (
            f"transfer {i}: {nbytes} inline bytes exceeds {MAX_INLINE_BYTES}; "
            "firmware payload must be a firmware_chunk placeholder"
        )
        total += nbytes
    assert total <= MAX_TOTAL_INLINE_BYTES, (
        f"total inline payload {total} exceeds {MAX_TOTAL_INLINE_BYTES}; "
        "firmware may have leaked as many small inline transfers"
    )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/transport/test_golden_trace.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

Run:
```bash
git add src/razerfw/transport/golden_trace.py tests/transport/test_golden_trace.py
git commit -m "feat(transport): golden-trace schema, scrubber, firmware-free guard

Ordered USB-transfer fixture with firmware redacted to {offset,length,sha256}
placeholders. scrub_transfers takes a caller-supplied is_firmware rule so the
same logic serves unit tests and the real capture. assert_firmware_free guards
both single oversized payloads and many-small-transfer firmware leaks. Phase-3b
ReplayTransport consumes load_golden_trace."
```

### Task 2.2: Firmware-free guard test over committed fixtures  [Code]

**Files:**
- Create: `tests/fixtures/__init__.py` (empty)
- Create: `tests/fixtures/test_no_firmware_committed.py`

- [ ] **Step 1: Create the package marker**

Create `tests/fixtures/__init__.py` as an empty file.

- [ ] **Step 2: Write the guard test**

Create `tests/fixtures/test_no_firmware_committed.py`:

```python
"""Guard: no committed fixture may hold real firmware payload (constraint 1).

Runs in CI with zero hardware. It is a no-op until Part 4 commits the real
golden trace, then it becomes the tripwire against an accidental firmware commit.
"""

import json
from pathlib import Path

import pytest

from razerfw.transport.golden_trace import (
    MAX_INLINE_BYTES,
    assert_firmware_free,
    load_golden_trace,
)

FIXTURES_DIR = Path(__file__).parent


def _golden_trace_files():
    return sorted(FIXTURES_DIR.rglob("*.json"))


def test_no_golden_trace_holds_inline_firmware():
    files = _golden_trace_files()
    for path in files:
        doc = json.loads(path.read_text())
        if "transfers" not in doc:
            continue  # not a golden trace
        assert_firmware_free(load_golden_trace(path))


def test_no_oversized_binary_committed_under_fixtures():
    """A raw binary blob above the inline threshold under tests/fixtures is almost
    certainly leaked firmware — only small text/JSON fixtures belong here."""
    offenders = []
    for path in FIXTURES_DIR.rglob("*"):
        if not path.is_file() or path.suffix in {".json", ".py", ".md", ".txt", ".yaml"}:
            continue
        if path.stat().st_size > MAX_INLINE_BYTES:
            offenders.append(f"{path} ({path.stat().st_size} bytes)")
    assert not offenders, "unexpected large binary fixtures (possible firmware): " + ", ".join(offenders)
```

- [ ] **Step 3: Run the guard test**

Run: `.venv/bin/pytest tests/fixtures/test_no_firmware_committed.py -v`
Expected: PASS (both tests pass vacuously — no fixtures committed yet).

- [ ] **Step 4: Commit**

Run:
```bash
git add tests/fixtures/__init__.py tests/fixtures/test_no_firmware_committed.py
git commit -m "test(fixtures): guard against committing firmware in golden traces

Walks tests/fixtures/ and fails if any golden trace carries inline firmware
(single oversized payload or many small transfers summing past the cap) or if
any large raw binary is committed there. Vacuous until Part 4 lands the real
trace; the tripwire that keeps constraint 1 honest for fixtures."
```

### Task 2.3: `tshark`-to-transfers adapter + scrubber CLI  [Code]

The pure scrub logic is done (Task 2.1). This adds the thin `tshark` I/O layer used in Part 4. The parser is TDD'd against canned `tshark` output so no capture is needed.

**Files:**
- Create: `tools/scrub_capture.py`
- Test: `tests/transport/test_scrub_capture.py`

- [ ] **Step 1: Write the failing parser test**

Create `tests/transport/test_scrub_capture.py`:

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from scrub_capture import parse_tshark_fields  # noqa: E402

# Fields, in order, matching the tshark -T fields -e … invocation:
#   direction | transfer_type | bmRequestType | bRequest | wValue | wIndex | wLength | capdata
CANNED = "\n".join([
    # a control OUT with a 2-byte payload
    "0|0x02|0x21|0x09|0x0300|0x0005|0x0002|01:02",
    # an interrupt IN with no data
    "1|0x01||||||",
    # a bulk OUT firmware-ish chunk
    "0|0x03||||||de:ad:be:ef",
])


def test_parse_maps_direction_type_setup_and_data():
    transfers = parse_tshark_fields(CANNED)
    assert transfers[0]["dir"] == "OUT"
    assert transfers[0]["transfer_type"] == "control"
    assert transfers[0]["setup"] == {
        "bmRequestType": "0x21", "bRequest": "0x09",
        "wValue": "0x0300", "wIndex": "0x0005", "wLength": "0x0002",
    }
    assert transfers[0]["data"] == b"\x01\x02"

    assert transfers[1]["dir"] == "IN"
    assert transfers[1]["transfer_type"] == "interrupt"
    assert transfers[1]["setup"] is None
    assert transfers[1]["data"] == b""

    assert transfers[2]["transfer_type"] == "bulk"
    assert transfers[2]["data"] == b"\xde\xad\xbe\xef"
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/transport/test_scrub_capture.py -v`
Expected: FAIL — `ModuleNotFoundError: scrub_capture`.

- [ ] **Step 3: Implement the CLI**

Create `tools/scrub_capture.py`:

```python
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
```

- [ ] **Step 4: Run the parser test**

Run: `.venv/bin/pytest tests/transport/test_scrub_capture.py -v`
Expected: PASS.

- [ ] **Step 5: Full suite regression check**

Run: `.venv/bin/pytest -q 2>&1 | tail -3`
Expected: all green (≈+11 tests over the Part-0 baseline).

- [ ] **Step 6: Commit**

Run:
```bash
git add tools/scrub_capture.py tests/transport/test_scrub_capture.py
git commit -m "tools: tshark->golden-trace scrubber CLI

Parses a stable tshark field list into transfers and applies a firmware
redaction rule (size- or index-range-based) before emitting a scrubbed
golden trace. Pure parse logic is unit-tested on canned tshark output; the
live tshark call runs in Part 4 against the real capture (kept out of repo)."
```

---

> **⚠ Update (2026-07-25): the VM approach in this Part does not work for this
> device.** Neither VirtualBox nor qemu USB passthrough nor Wine could get Razer's
> updater to detect/handshake the headset — the Airoha flash needs **bare-metal
> Windows**. The capture will be done on real Windows with **USBPcap** and brought
> back here for Part 4. Full finding + revised method:
> `docs/re/blackshark-v3-usb-capture.md`. The steps below are retained for
> reference but the qemu/VBox passthrough path is superseded.

## Part 3 — Dynamic USB capture  [Runbook]  ⚠ ONE-SHOT

**Do not start until Parts 1–2 are committed and green.** This flashes the maintainer's daily-driver headset `1.0 → 1.3.3` via Razer's official updater; there is no downgrade and no second attempt. Every checkpoint below is verified *before* the flash. Host-side `usbmon` capture is chosen because it survives the mid-flash re-enumeration; passthrough only has to keep the flash alive.

### Task 3.1: Build the Windows guest under qemu/KVM

- [ ] **Step 1: Confirm virtualization tooling**

Run:
```bash
for t in qemu-system-x86_64 virt-install virsh; do printf '%-20s ' "$t"; command -v "$t" || echo MISSING; done
lsmod | grep -q kvm && echo "kvm loaded" || echo "kvm MISSING"
```
If `virt-install`/`virsh` are missing, install `libvirt` + `virt-manager` (or drive `qemu-system-x86_64` directly). A Windows 10/11 ISO is required (manual download).

- [ ] **Step 2: Create the VM and install Windows**

Create a Windows guest (example with libvirt; adjust paths):
```bash
virt-install --name razer-win --ram 4096 --vcpus 2 \
  --disk path=$HOME/.cache/razerfw/win.qcow2,size=40 \
  --cdrom /path/to/Windows.iso --os-variant win10 \
  --graphics spice --boot uefi
```
Complete the Windows install interactively.

**Checkpoint:** Windows boots to desktop; the guest has network access to download nothing else — the updater is transferred from the host copy (`~/.cache/razerfw/updater.exe`) via a shared folder or virtio-drive, **not** re-downloaded, so the flashed binary is the sha256-verified one.

### Task 3.2: Pass the headset's physical USB port through to the guest

- [ ] **Step 1: Identify the physical port (not just VID:PID)**

With the headset connected by its USB cable, run:
```bash
lsusb -d 1532: -v 2>/dev/null | grep -E "idVendor|idProduct|iProduct"
lsusb -t   # note the bus and physical port path for the 1532 device
```
Record the `hostbus`/`hostport` (or the libvirt `<address bus=.. port=..>`).

- [ ] **Step 2: Bind the physical port to the guest**

Prefer **port-based** passthrough (survives re-enumeration to bootloader mode). libvirt `<hostdev>` by address, or qemu `-device usb-host,hostbus=N,hostport=P`. Attach while the guest is running (or add to the domain XML and boot).

**Checkpoint (critical):** Inside the Windows guest, Device Manager shows the Razer headset, **and Razer's updater detects the device and reports current firmware `1.0`** (or its Airoha-read equivalent). If passthrough is VID:PID-based and you doubt it will survive re-enumeration, **switch to port-based now** — or fall back to **in-guest capture** (USBPcap/Wireshark in Windows). ⚠ **usbmon is incompatible with VFIO whole-controller handover** (the controller leaves the host and usbmon sees nothing); if you must use VFIO, host-side capture is off the table — use in-guest capture.

### Task 3.3: Start host-side usbmon capture on the right bus

- [ ] **Step 1: Load usbmon and find the device's bus**

Run:
```bash
sudo modprobe usbmon
lsusb -d 1532:   # -> "Bus 0XX Device 0YY"
ls /sys/kernel/debug/usb/usbmon/   # confirm usbmonXu nodes exist
```
Record `BUS` (the `0XX` number).

- [ ] **Step 2: Begin capturing (before starting the flash)**

Run (in a dedicated terminal, kept running across the whole flash):
```bash
sudo tshark -i usbmon${BUS} -w ~/.cache/razerfw/capture.pcapng
```
Narrow to the device address with `-f "usb.device_address == YY"` only if you are certain the address is stable across re-enumeration; otherwise capture the whole bus and filter later.

**Checkpoint:** `tshark` reports a rising packet count as you wiggle device activity (e.g. adjust headset volume). Capturing is confirmed **before** any flash begins.

### Task 3.4: Run the `1.0 → 1.3.3` flash and capture across re-enumeration

- [ ] **Step 1: Flash**

In the Windows guest, run Razer's updater and take the headset `1.0 → 1.3.3`. Let it run to completion, including the device dropping to bootloader mode and re-enumerating back.

**Checkpoint:** the updater reports success and the headset reports `1.3.3` afterward. The host `tshark` spanned the entire sequence (packet count grew throughout, including a gap/burst at re-enumeration).

- [ ] **Step 2: Stop the capture and preserve it (outside the repo)**

Stop `tshark` (Ctrl-C). Verify:
```bash
ls -la ~/.cache/razerfw/capture.pcapng
tshark -r ~/.cache/razerfw/capture.pcapng -Y usb -T fields -e usb.transfer_type | wc -l
```
**Checkpoint:** the file is non-empty and holds thousands of USB transfers. **This file contains firmware — it never enters the working tree.** Optionally back it up outside the repo.

### Task 3.5: Record the bootloader-mode PID

- [ ] **Step 1: Find the re-enumeration PID in the capture**

Run:
```bash
tshark -r ~/.cache/razerfw/capture.pcapng -Y "usb.idVendor == 0x1532" \
  -T fields -e usb.idVendor -e usb.idProduct | sort -u
```
(Or `-Y "usb.descriptor.idProduct"` on GET_DESCRIPTOR responses.) Identify the PID present **only** during the flash window that is neither `0576` nor `0577` — that is the bootloader PID.

- [ ] **Step 2: Write the capture notes**

Create `docs/re/blackshark-v3-usb-capture.md` recording: VM/passthrough setup used, `usbmon` bus, capture provenance (updater sha256 `998f5f91…`, `1.0→1.3.3`), the **observed bootloader-mode PID**, and rough transfer counts/timing. No firmware bytes. Commit:
```bash
git add docs/re/blackshark-v3-usb-capture.md
git commit -m "docs(re): record 1.0->1.3.3 USB capture provenance + bootloader PID

Host-side usbmon/tshark capture of Razer's official updater flashing the
BlackShark V3 Pro. Documents the passthrough setup, the observed
bootloader-mode PID (answers a phase-2 open question), and capture
provenance. The capture itself stays outside the repo (contains firmware)."
```

---

## Part 4 — Distil the capture into a committed golden trace  [Runbook + Code]

### Task 4.1: Inspect the transfer structure and choose the redaction rule

- [ ] **Step 1: Dump the transfer shape**

Run:
```bash
tshark -r ~/.cache/razerfw/capture.pcapng -Y usb -T fields \
  -e frame.number -e usb.endpoint_address.direction -e usb.transfer_type \
  -e usb.bmRequestType -e usb.setup.bRequest -e usb.data_len \
  -E separator='|' | less
```
Identify: where bootloader entry happens, where the firmware payload streaming begins/ends, whether firmware rides on **bulk OUT** or **HID SET_REPORT/interrupt** transfers, and the payload chunk size.

- [ ] **Step 2: Choose the rule and record it**

Pick the redaction rule for `tools/scrub_capture.py`:
  - If firmware is large bulk OUT transfers: `--redact-min-bytes 256`.
  - If firmware streams as many small (≤256 B) reports indistinguishable from commands by size: use `--redact-index LO:HI`, where `LO:HI` is the transfer-index range of the firmware stream (from Step 1). Add per-image sub-ranges to the capture notes if there are three distinct streams (dongle/headset/headset-slave).

**Checkpoint:** you can state, in one sentence, exactly which transfers are firmware and why — recorded in `docs/re/blackshark-v3-usb-capture.md`.

### Task 4.2: Produce, cross-check, and commit the scrubbed fixture

- [ ] **Step 1: Scrub**

Run (substituting the chosen rule and the bootloader PID from Task 3.5):
```bash
python tools/scrub_capture.py \
  ~/.cache/razerfw/capture.pcapng \
  tests/fixtures/blackshark-v3-flash/flash-1.0-to-1.3.3.json \
  --device "1532:0576 -> bootloader 1532:<PID>" \
  --description "Razer official updater flashing BlackShark V3 Pro 1.0 -> 1.3.3" \
  --redact-min-bytes 256    # or --redact-index LO:HI
```

- [ ] **Step 2: Cross-check the redacted volume against the known image sizes**

The scrubber prints `N firmware bytes redacted`. Compare against the sum of the three image sizes recorded in Task 1.2 (dongle + headset-master + headset-slave). Run:
```bash
python - <<'PY'
import json
doc = json.load(open("tests/fixtures/blackshark-v3-flash/flash-1.0-to-1.3.3.json"))
red = sum(t["firmware_chunk"]["length"] for t in doc["transfers"] if t["firmware_chunk"])
print("redacted firmware bytes:", red)
PY
```
**Checkpoint:** the redacted total is close to the sum of the three firmware image sizes (allowing per-chunk framing/padding overhead). A large shortfall means firmware leaked as un-redacted inline transfers (widen the rule); a large excess means command framing got redacted (narrow it). Iterate the rule in Task 4.1 until it reconciles.

- [ ] **Step 3: Run the firmware-free guard against the real fixture**

Run: `.venv/bin/pytest tests/fixtures/test_no_firmware_committed.py -v`
**Checkpoint:** PASS. If it fails with "exceeds" or "total inline", firmware leaked — **do not commit**; fix the rule and regenerate. This guard is the last line before firmware could enter git.

- [ ] **Step 4: Sanity-check the fixture is well-formed and human-readable**

Run:
```bash
.venv/bin/python -c "from razerfw.transport.golden_trace import load_golden_trace; t=load_golden_trace('tests/fixtures/blackshark-v3-flash/flash-1.0-to-1.3.3.json'); print(len(t.transfers), 'transfers', sum(1 for x in t.transfers if x.firmware_chunk), 'chunks')"
```
Expected: prints transfer + chunk counts; loads without error.

- [ ] **Step 5: Commit the scrubbed fixture**

Run:
```bash
.venv/bin/pytest -q 2>&1 | tail -3   # full suite green, incl. the guard over the real fixture
git add tests/fixtures/blackshark-v3-flash/flash-1.0-to-1.3.3.json
git commit -m "test(fixtures): commit scrubbed 1.0->1.3.3 golden trace

Firmware-scrubbed ordered USB transfer record of Razer's official flash,
distilled from the usbmon capture. Every firmware chunk is an
{offset,length,sha256} placeholder; redacted volume reconciles with the
indexed image sizes; the firmware-free guard passes. Phase-3b ReplayTransport
validates the flasher byte-for-byte against this."
```

---

## Part 5 — Ghidra static RE + protocol document  [Runbook]

Ghidra **interprets** the capture (the authoritative artifact); it is time-boxed to that. Static explains *why*, the capture proves *what*.

### Task 5.1: Install Ghidra and import the native DLLs

- [ ] **Step 1: Install Ghidra**

Ghidra is not present. Install a recent release (requires a JDK 17+):
```bash
command -v java || echo "install a JDK 17+ first"
# Download Ghidra from https://github.com/NationalSecurityAgency/ghidra/releases
# unzip to ~/tools/ghidra and run ./ghidraRun
```

- [ ] **Step 2: Import the flash-path DLLs**

New Ghidra project; import from `~/.cache/razerfw/updater-extracted/`:
`FWUpdaterDLL.dll`, `AirohaHidCoreDll.dll` (and `BillieProjectProtocolInterface.dll` if referenced). Auto-analyze.

**Checkpoint:** all three import and analyze without fatal errors; exported/entry functions are listed.

### Task 5.2: Reverse the flash path, annotated against the capture

- [ ] **Step 1: Correlate opcodes with captured transfers**

Working from the captured command sequence (Task 4.1), locate in the DLLs: the **bootloader-entry** command, the **chunk/sector write** structure (opcode, sector addressing, chunk size), the **verify/CRC** step (`Crc32.NET` is a hint), and **how the device version is read**. Annotate each captured command with the DLL function that emits it.

**Checkpoint:** every distinct command opcode in the capture maps to a named DLL routine, or is explicitly marked "observed-only, not located" (time-box respected).

### Task 5.3: Write the flash-protocol document

- [ ] **Step 1: Author `docs/re/blackshark-v3-flash-protocol.md`**

Write the on-wire protocol — phase-3b's primary input. Cover:
  - **Bootloader entry** sequence + the observed bootloader PID (Task 3.5).
  - **Per-image write protocol**: chunk size, sector addressing, opcodes, ordering of the three images (dongle → headset → headset-slave, or as observed).
  - **Verify/CRC** step.
  - **Re-enumeration** timing (bootloader ↔ application).
  - **DFU-vs-proprietary-HID verdict** (answers a phase-2 open question): confirm whether the bootloader exposes a standard USB DFU interface (class `0xFE`/subclass `0x01`) via `lsusb -v` semantics visible in the capture's descriptors, or a proprietary Airoha HID protocol.
  - **Device-version read**: how the updater reads the version, and whether it is the same field as OpenRazer's EEPROM `0x0030` 2-byte read (the version-scheme question). If the capture shows the updater reading a 3-part version, state whether `1.0` and that value are the same field or not.
  - **Firmware encryption note**: whether payload chunks look encrypted/signed (flagged for 3b).
  - No firmware bytes — hashes, opcodes, and structure only.

**Checkpoint:** the document lets a reader implement `enter_bootloader`/`flash`/`verify`/`reset` without re-opening Ghidra. Commit:
```bash
git add docs/re/blackshark-v3-flash-protocol.md
git commit -m "docs(re): on-wire BlackShark V3 Pro flash protocol

Reverse-engineered from the usbmon capture, interpreted with Ghidra on the
Airoha DLLs: bootloader entry + PID, per-image chunk/sector writes, verify/CRC,
re-enumeration timing, the DFU-vs-HID verdict, and the device-version read.
Phase-3b's flasher is specced against this. No firmware content committed."
```

---

## Part 6 — Answer open questions & close out  [Runbook + docs]

### Task 6.1: Fold the answers back into the index and known-issues

- [ ] **Step 1: Record the bootloader PID in the index**

In `src/razerfw/index/devices.yaml`, set `bootloader_usb_id` on the `1532:0576` entry to the observed PID (Task 3.5), replacing `null` and its "unknown until observed" comment. If it matches the generic `1532:110d`, note that `resolver.is_bootloader_id` already recognises it; otherwise add the new PID to `GENERIC_BOOTLOADER_IDS` in `src/razerfw/index/resolver.py` **only if** it is genuinely generic — a per-device bootloader PID belongs in the index entry, not the generic set.

- [ ] **Step 2: Resolve the version-scheme known issue**

In `docs/known-issues.md`, update the version-scheme entry with the Part-5 finding: whether the updater's device-version read is the same field as OpenRazer's EEPROM `0x0030`. If resolved, state the answer; if still ambiguous, record what the capture showed and what remains for a flash+re-read.

- [ ] **Step 3: Run the affected tests + commit**

Run: `.venv/bin/pytest tests/index -v`
Expected: PASS (the `bootloader_usb_id` change round-trips through the schema).
```bash
git add src/razerfw/index/devices.yaml src/razerfw/index/resolver.py docs/known-issues.md
git commit -m "feat(index): record BlackShark V3 Pro bootloader PID; resolve version-scheme note

Fills bootloader_usb_id from the observed re-enumeration and folds the flash
capture's device-version finding into known-issues. Answers two phase-2 open
questions."
```

### Task 6.2: Update CLAUDE.md

- [ ] **Step 1: Update Current state and Open questions**

In `CLAUDE.md`:
  - **Current state:** mark **phase 3a complete** — flash protocol RE'd (`docs/re/blackshark-v3-flash-protocol.md`), golden trace committed + firmware-free-guarded, the `1532:0576` index carrying all three images (dongle + headset-master resource blobs + headset-slave), and the `1.0→1.3.3` flash performed by Razer's updater. Update the test count.
  - **Open questions:** move the three answered ones (bootloader PID, DFU-vs-HID, version scheme — to the extent resolved) out, pointing at the new docs. Set **Next: phase 3b (the flasher)**, specced against the golden trace + protocol doc.
  - Keep it terse; link the docs, don't duplicate them.

- [ ] **Step 2: Commit**

Run:
```bash
git add CLAUDE.md
git commit -m "docs: mark phase 3a complete; point next-step at phase 3b flasher

Flash protocol captured + documented, golden trace committed, index completed.
Records the answered open questions and sets phase 3b (the replay-validated
flasher) as the next step."
```

### Task 6.3: Final verification

- [ ] **Step 1: Full suite + firmware-free guard, clean tree**

Run:
```bash
.venv/bin/pytest -q 2>&1 | tail -5
git status --short
git log --oneline -12
```
**Checkpoint:** all tests pass (baseline ≈199 + the phase-3a additions); the firmware-free guard passes over the committed real fixture; `git status` is clean; no firmware, no `.exe` contents, no `capture.pcapng`, and no `~/.cache/razerfw/*.bin` are tracked. Confirm:
```bash
git ls-files | grep -iE "\.(exe|pcapng)$|fw-extracted|updater-extracted|capture" || echo "clean: no firmware/capture artifacts tracked"
```
Expected: `clean: no firmware/capture artifacts tracked`.

---

## Self-review — spec coverage

| Spec item (§) | Task(s) |
|---|---|
| Goal 1 — capture `1.0→1.3.3` host-side | Part 3 (3.3–3.4) |
| Goal 2 — Ghidra the Airoha DLLs | Part 5 (5.1–5.2) |
| Goal 3 — `blackshark-v3-flash-protocol.md` | Task 5.3 |
| Goal 4 — commit scrubbed golden-trace fixture(s) | Parts 2 + 4 |
| Goal 5 — extract + hash resource images, complete index | Part 1 (1.1–1.4) |
| Goal 6 — answer bootloader PID / DFU-vs-HID / version scheme | Tasks 3.5, 5.3, 6.1 |
| Component 1 — dynamic USB capture (VM/passthrough/usbmon checkpoints) | Part 3 |
| Component 2 — Ghidra static RE | Part 5 |
| Component 3 — protocol document | Task 5.3 |
| Component 4 — golden-trace fixture + scrubber + firmware-free guard | Tasks 2.1–2.3, 4.2 |
| Component 5 — resource extraction + index completion (+ schema `source` wrinkle) | Tasks 1.1–1.4 |
| Constraint 1 (extended to fixtures) — scrubbed fixture, guard test, capture out of repo | Tasks 2.2, 4.2, 3.4 |
| Constraint 3 groundwork — hashes recorded before indexing (oracle-verified) | Tasks 1.2, 1.4 |
| Testing — fixture well-formedness + firmware-free guard; resource-extraction oracle; index round-trip | Tasks 2.2, 4.2, 1.2, 1.4 |
| Non-goal — razerfw writes nothing; flasher/ReplayTransport deferred | Safety notes; no flash task exists |

**Placeholder note (intentional, not a plan failure):** three values are *discovered* by runbook RE and cannot exist before execution — the resource `size_key`/`sector_key` names + dongle/headset-master `sha256` (Tasks 1.1/1.2 → used in 1.4), the redaction rule + redacted-byte total (Task 4.1 → 4.2), and the bootloader PID (Task 3.5 → 6.1). Each is marked at its source and consumed downstream, and each has a deterministic *test* that pins structure (blob source/keys present, guard passes, PID round-trips) rather than a hardcoded value. The C# harness assembly (Task 1.2) is likewise RE-derived but gated by the headset-slave hash oracle. This is inherent to an RE cycle; every purely-deterministic artifact (schema, scrubber, loader, guards) has complete code and complete tests.
