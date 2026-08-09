# Airoha (BlackShark V3 Pro) Flash-Protocol Static RE — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reverse-engineer Razer's BlackShark V3 Pro flash protocol statically — the on-wire Airoha "RACE" HID commands for bootloader entry, erase, write, verify, reset, and version-read — into a confidence-labelled `docs/re/airoha-flash-protocol.md` that ends with a go/not-yet/no verdict on a capture-less flash, while razerfw writes nothing to hardware.

**Architecture:** Symbols-first triangulation. `AirohaHidCoreLib.lib` ships with its MSVC-mangled C++ symbols intact and names the entire command taxonomy (the map); Ghidra on the shipping `AirohaHidCoreDll.dll` resolves each task's on-wire RACE frame (ground truth — it wins where the two disagree); `ilspycmd` on the .NET updater supplies call order and per-PID image selection. Each analysis task appends a committable section to the protocol doc; a final synthesis task writes the Gaps section and the feasibility verdict. One code change: a test pinning that the BlackShark is unflashable today.

**Tech Stack:** Ghidra + JDK, LLVM (`llvm-undname` for MSVC demangling), `ilspycmd` (dotnet SDK), Python 3.14 + pytest (existing). All binaries live in `~/.cache/razerfw/`; nothing vendor-derived enters the repo.

**Spec:** `docs/superpowers/specs/2026-08-09-airoha-flash-protocol-re-design.md`
**Repo:** `/home/buga/Dev/razerfw-updater`. Commands run from the repo root; the venv python is `.venv/bin/python`.

**Safety boundary for the whole plan:** read-only device I/O only. No task may send a bootloader-entry, erase, write, or reset command. Task 1 pins that structurally. There is **no Windows machine and therefore no capture and no recovery path** — a device stranded in bootloader mode cannot be re-driven, which is exactly why this cycle stops at a document and a verdict.

**Commit style (project convention):** imperative subject, body explaining *why*. End every commit body with:

```
Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_015LRiF7ZxVyBhUXYEA7BN91
```

**Codebase facts you need (verified 2026-08-09):**
- `RazerDriver` (`src/razerfw/drivers/base.py`) defines `enter_bootloader()`, `flash(image, progress)`, `verify(image)`, `reset()` all raising `NotImplementedError("flashing arrives in phase 3")`. `KrakenDriver` overrides only `read_version`, so it inherits those stubs. `OrnataDriver` overrides them (it is flash-capable) — do not touch it.
- `KrakenDriver(transport, sleep=...)` (`src/razerfw/drivers/kraken.py`); tests build it with `FakeTransport` from `razerfw.transport.base` and `sleep=lambda _s: None`.
- `select_usb_blob(entry, blobs)` (`src/razerfw/core/payload.py`) raises `PayloadError` when `len(usb) > 1` with a message containing `"multi-image flashing is not implemented"`. The three `1532:0576` blobs have no `transport` field, so they default to `BlobTransport.USB` → the release is a 3-USB-blob release today.
- `load_shipped_index()` in `razerfw.cli.main` returns the parsed shipped `Index`; entries have `.usb_id` and `.latest.blobs`.
- Extracted vendor binaries already present: `~/.cache/razerfw/updater-extracted/{AirohaHidCoreDll.dll,AirohaHidCoreLib.lib,AirohaCommandLib.dll,AirohaPeqLibrary.dll,BillieProjectProtocolInterface.dll,RazerHeadsetFirmwareUpdater.exe,BSUpdater.resources}` (a byte-identical copy is under `~/.cache/razerfw/verify-998f5f91.../`). The updater `.exe` sha256 is `998f5f91764dbafa212ff4cfc2a4aebf80cc179042cc22ce2e05fff47e9080d4`.
- The three images are already indexed under `1532:0576` (`CONCAT_SECTORS`, size keys `"DG FW Size"`/`"HS FW Size"`/`"HS Slave FW Size"`); phase 3a hashes are oracle-verified. **Do not re-derive them.**
- Established RE conventions (`docs/re/razer-mouse-flash-protocol.md`): a target-file table with sha256; per-section confidence labels **confirmed / inferred / unknown**; an explicit **Gaps** section; a closing "nothing validated against a capture" statement. Mirror this file's shape exactly.

---

## File Structure

| File | Responsibility | Task |
|---|---|---|
| `tests/drivers/test_kraken.py` (modify) | Pin: KrakenDriver flash methods raise `NotImplementedError` | 1 |
| `tests/core/test_payload.py` (modify) | Pin: the shipped `1532:0576` release is refused as multi-image | 1 |
| `docs/re/airoha-flash-protocol.md` (create, grown across tasks) | The protocol RE deliverable | 3–7 |
| `docs/hardware-notes.md` (modify) | BlackShark protocol summary pointer | 8 |
| `docs/known-issues.md` (modify) | Version-scheme entry outcome | 8 |
| `CLAUDE.md` (modify) | RE landed; downstream specs named; current state | 8 |

Tooling and analysis projects live entirely under `~/.cache/razerfw/` (Ghidra install, Ghidra project, ilspy output) — never committed.

---

### Task 1: Safety pin — lock that the BlackShark is unflashable today

Do this first, before any RE, so the boundary is enforced by a test for the rest of the cycle. Two load-bearing but currently-untested facts: `KrakenDriver` has no flash methods, and the three-image `1532:0576` release is refused by the payload selector.

**Files:**
- Modify: `tests/drivers/test_kraken.py`
- Modify: `tests/core/test_payload.py`

- [ ] **Step 1: Write the failing KrakenDriver pin** (append to `tests/drivers/test_kraken.py`; it already imports `pytest`, `KrakenDriver`, and `FakeTransport`):

```python
def test_kraken_has_no_flash_path():
    """The BlackShark is Airoha-chipset; its flash protocol is unREd and
    unproven, and there is no recovery path (no capture, no Windows). Until its
    own reviewed spec, KrakenDriver must inherit RazerDriver's NotImplementedError
    stubs -- this test fails the moment anyone gives it a real flash method."""
    driver = KrakenDriver(FakeTransport(input_reports=[]), sleep=lambda _s: None)
    with pytest.raises(NotImplementedError):
        driver.enter_bootloader()
    with pytest.raises(NotImplementedError):
        driver.flash(b"", lambda _done, _total: None)
    with pytest.raises(NotImplementedError):
        driver.verify(b"")
    with pytest.raises(NotImplementedError):
        driver.reset()
```

- [ ] **Step 2: Write the failing payload pin** (append to `tests/core/test_payload.py`; it imports `select_usb_blob`, `PayloadError`; add `from razerfw.cli.main import load_shipped_index`):

```python
def test_shipped_blackshark_release_is_refused_as_multi_image():
    """The BlackShark flashes three images; the flasher has no multi-image path
    and refusing is the safe default (guessing an order could brick it). This
    pins that the shipped release stays refused until a multi-image spec lands."""
    entry = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:0576"
    )
    with pytest.raises(PayloadError) as excinfo:
        select_usb_blob(entry, entry.latest.blobs)
    assert "multi-image" in str(excinfo.value)
```

- [ ] **Step 2b: Run the two tests**

Run: `cd /home/buga/Dev/razerfw-updater && .venv/bin/python -m pytest tests/drivers/test_kraken.py tests/core/test_payload.py -v`
Expected: **both new tests PASS immediately** — they pin behaviour that already holds. (This task is a regression guard, not red-green; if either fails, the safety assumption is already broken and that must be understood before continuing.)

- [ ] **Step 3: Commit**

```bash
git add tests/drivers/test_kraken.py tests/core/test_payload.py
git commit  # subject: "Pin that the BlackShark is unflashable until its own spec"
```

---

### Task 2: Install the RE toolchain

None of these are present. All install outside the repo.

**Files:** none (environment only).

- [ ] **Step 1: Install Ghidra, a JDK, and LLVM**

```bash
sudo pacman -S --needed jdk-openjdk unzip llvm
mkdir -p ~/.cache/razerfw/tools && cd ~/.cache/razerfw/tools
gh release download --repo NationalSecurityAgency/ghidra --pattern '*_PUBLIC_*.zip' --dir .
unzip -q ghidra_*_PUBLIC_*.zip
ls -d ghidra_*_PUBLIC/
```

Verify: `~/.cache/razerfw/tools/ghidra_*_PUBLIC/ghidraRun` and `~/.cache/razerfw/tools/ghidra_*_PUBLIC/support/analyzeHeadless` exist. `which llvm-undname` resolves (it demangles **MSVC** names, which `llvm-cxxfilt` does not).

- [ ] **Step 2: Install `ilspycmd`**

```bash
command -v dotnet || sudo pacman -S --needed dotnet-sdk
dotnet tool install --global ilspycmd || dotnet tool update --global ilspycmd
export PATH="$PATH:$HOME/.dotnet/tools"
ilspycmd --version
```

Expected: a version prints (the BlackShark `.exe` was originally decompiled with ilspycmd 10.1.1; any recent version is fine). If `ilspycmd` is not found after install, add `~/.dotnet/tools` to PATH for the session.

- [ ] **Step 3: Confirm the analysis targets are present**

```bash
cd ~/.cache/razerfw/updater-extracted
sha256sum AirohaHidCoreDll.dll AirohaHidCoreLib.lib
python3 -c "import pefile" 2>/dev/null || .venv/bin/pip install pefile 2>/dev/null; true
ls -la AirohaHidCoreDll.dll AirohaHidCoreLib.lib RazerHeadsetFirmwareUpdater.exe BillieProjectProtocolInterface.dll
```

Record the two sha256 values — they become the target-file table in the doc (Task 3). No commit (environment only).

---

### Task 3: The command-taxonomy map from `AirohaHidCoreLib.lib`

Demangle the static lib's symbols into the flash command taxonomy — the map that turns Ghidra into a targeted "what bytes does this task emit" search rather than blind exploration. This task creates the doc with its header, target-file table, and a **Command taxonomy** section.

**Files:**
- Create: `docs/re/airoha-flash-protocol.md`

- [ ] **Step 1: Extract and demangle the relevant symbols**

```bash
cd ~/.cache/razerfw/updater-extracted
# Candidate flash/version/framing symbols, demangled. llvm-undname reads one
# mangled name per line on stdin.
strings -n 6 AirohaHidCoreLib.lib \
  | grep -E '^\?\?|^\?' \
  | grep -iE 'flash|erase|write|verify|version|fwinfo|nvdm|partition|race|fota|bootloader|reset|reboot|download|storage|command' \
  | sort -u > ~/.cache/razerfw/airoha-symbols-mangled.txt
llvm-undname < ~/.cache/razerfw/airoha-symbols-mangled.txt \
  | sort -u > ~/.cache/razerfw/airoha-symbols-demangled.txt
wc -l ~/.cache/razerfw/airoha-symbols-demangled.txt
grep -iE 'Task|Cmd|Command|Result|::' ~/.cache/razerfw/airoha-symbols-demangled.txt | head -80
```

Expected: demangled C++ signatures naming classes such as `DiffFlashPartitionEraseStorageTask`, `DualDiffFlashPartitionEraseStorageTask`, `GetPartitionErasedStatusTask`, `EraseStatusResult`, `CustomWriteNVTask`, `DualWriteStateTask`, `DualRaceWriteState`, `QueryFwVersionTask`, `DualQueryFwVersionTask`, `GetNvdmVersionTask`, `GetFwInfoCmd`, `RaceBaseResult`, `CommandFactory`, `AirohaBaseTask`, `FotaSettings`. These files stay in the cache, not the repo.

- [ ] **Step 2: Write the doc skeleton and taxonomy section**

Create `docs/re/airoha-flash-protocol.md`:

```markdown
# RE: Airoha "RACE" flash protocol (Razer BlackShark V3 Pro)

Static reverse-engineering of the **native** flash path of Razer's BlackShark V3
Pro updater — the on-wire Airoha HID commands that `docs/re/blackshark-v3-updater.md`
could only name as opaque native calls. That document is the map of the .NET
orchestration and the firmware images (already reproduced + indexed); this one is
the wire protocol.

**No firmware blob, `.exe`, or DLL content is committed** (CLAUDE.md constraint 1).
Hashes, report layouts, and findings only; vendor code is described, not pasted.

## ⚠ Nothing here is validated against a USB capture

A dynamic capture needs bare-metal Windows, which is unavailable
(`docs/re/blackshark-v3-usb-capture.md`, abandoned indefinitely). Everything below
is read from binaries, not from the wire. The protocol is **specified, never
proven.** Read the Gaps and Feasibility verdict sections before any
implementation is even planned.

## Confidence labels

- **confirmed** — read directly out of the disassembly/decompilation of a file on
  this machine; reproducible by anyone with the same file.
- **inferred** — deduced from surrounding code, the import table, the managed
  caller, or platform/protocol semantics. Reasonable, not proven by the bytes.
- **unknown** — not established; listed in **Gaps**.

## Targets

| file | size (bytes) | sha256 |
|---|---|---|
| `AirohaHidCoreDll.dll` | <fill> | <fill from Task 2 Step 3> |
| `AirohaHidCoreLib.lib` | <fill> | <fill from Task 2 Step 3> |

Both from the v1.3.3_r1 updater (`.exe` sha256 `998f5f91…9080d4`), unpacked to
`~/.cache/razerfw/updater-extracted/`.

## Command taxonomy (confidence: confirmed — symbol names)

`AirohaHidCoreLib.lib` retains its MSVC-mangled C++ symbols; demangling them
(`llvm-undname`) recovers the operation set. The `Race*` prefix identifies the
framing as Airoha's **RACE** command protocol; the `Dual*` prefix denotes the
dongle+headset pair flashed together (matching the three-image finding).

| operation | task/command class(es) | notes |
|---|---|---|
| version read | `QueryFwVersionTask`, `DualQueryFwVersionTask`, `GetNvdmVersionTask`, `GetFwInfoCmd` | resolved on the wire in the Version-read section |
| erase | `DiffFlashPartitionEraseStorageTask`, `DualDiffFlashPartitionEraseStorageTask` | partition/diff model |
| erase status | `GetPartitionErasedStatusTask`, `DualGetPartitionErasedStatusTask`, `EraseStatusResult` | completion polling |
| write | `CustomWriteNVTask`, `DualWriteStateTask`, `DualRaceWriteState` | chunked write + state machine |
| framing / infra | `RaceBaseResult`, `CommandFactory`, `AirohaBaseTask`, `FotaSettings`, `SkipType` | base RACE frame + factory |

> The single-vs-`Dual` split is the mechanism behind three images over one USB
> PID: the dongle relays headset/slave images over the 2.4 GHz link. Confirmed or
> refuted in the Reconstruction section.

<!-- Sections appended by later tasks: RACE frame · Bootloader entry ·
     Erase · Write · Verify · Reset & re-enumeration · Version read ·
     Reconstruction · Gaps · Feasibility verdict -->
```

Fill the two `<fill>` cells from Task 2 Step 3's `sha256sum`/`ls` output. Keep the taxonomy table faithful to what the demangler actually produced — drop any row the symbols don't support, add any flash-relevant class they do.

- [ ] **Step 3: Commit**

```bash
git add docs/re/airoha-flash-protocol.md
git commit  # subject: "Start the Airoha protocol doc: taxonomy from the .lib symbols"
```

---

### Task 4: .NET orchestration — call order and per-PID selection

`RazerHeadsetFirmwareUpdater.exe` and `BillieProjectProtocolInterface.dll` are managed code: they drive the native tasks and are far cheaper to read than the DLL. Establish the *sequence* before reversing the *bytes*, so Ghidra work is ordered by the real call graph.

**Files:**
- Modify: `docs/re/airoha-flash-protocol.md` (append)

- [ ] **Step 1: Decompile the managed layer**

```bash
cd ~/.cache/razerfw/updater-extracted
mkdir -p ~/.cache/razerfw/ilspy-bs
ilspycmd -o ~/.cache/razerfw/ilspy-bs RazerHeadsetFirmwareUpdater.exe
ilspycmd -o ~/.cache/razerfw/ilspy-bs BillieProjectProtocolInterface.dll
ilspycmd -o ~/.cache/razerfw/ilspy-bs AirohaCommandLib.dll
grep -rniE 'erase|write|verify|version|bootloader|reset|reboot|EnterDfu|Fota|StartUpdate|flash' \
  ~/.cache/razerfw/ilspy-bs --include='*.cs' -l | head
```

- [ ] **Step 2: Read out the flash orchestration**

In the decompiled `.cs`, follow the update entry point (look for the button/worker that starts the flash, e.g. a `StartUpdate`/`DoUpdate`/`backgroundWorker` handler). Record, with confidence labels:

- the **order** of operations (version-read → erase → write → verify → reset, or whatever it actually is);
- the **per-PID image selection** — confirm the `Contains("577") && Contains("576")` slave branch from `docs/re/blackshark-v3-updater.md` and note which task each of the three images (`dongle`, `headset_master`, `headset_slave`) is handed to;
- **inter-step delays / retries / success checks** the managed layer imposes;
- which native entry points (P/Invoke or C++/CLI) each step calls — the names that bridge into `AirohaHidCoreDll.dll` and become Ghidra's entry list in Task 5.

- [ ] **Step 3: Append the "Flash orchestration (.NET)" section**

Add a section to `docs/re/airoha-flash-protocol.md` documenting the sequence as a numbered list, the per-PID selection, the delays/retries, and the native call bridge — each claim confidence-labelled, anything unresolved noted for the Gaps section. No firmware bytes.

- [ ] **Step 4: Commit**

```bash
git add docs/re/airoha-flash-protocol.md
git commit  # subject: "Document the BlackShark flash orchestration from the .NET updater"
```

---

### Task 5: Ghidra — the RACE frame and the erase/write/verify/reset bytes

The core RE. For each task named in Task 3 and ordered by Task 4, read out the exact RACE bytes the DLL puts on the wire. **The DLL is ground truth; where it and the `.lib` symbols disagree, the DLL wins.**

**Files:**
- Modify: `docs/re/airoha-flash-protocol.md` (append)

- [ ] **Step 1: Import and analyse the DLL headlessly**

```bash
cd ~/.cache/razerfw/tools/ghidra_*_PUBLIC
mkdir -p ~/.cache/razerfw/ghidra-proj
./support/analyzeHeadless ~/.cache/razerfw/ghidra-proj airoha \
  -import ~/.cache/razerfw/updater-extracted/AirohaHidCoreDll.dll \
  -analysisTimeoutPerFile 1200
```

Expected: analysis completes and reports the import. This DLL is larger than the mouse's `FWUpdaterDLL.dll`; allow the longer timeout.

- [ ] **Step 2: Seed function names from the .lib symbols**

The `.lib` and DLL were built from the same sources, so RACE opcode constants and `log4net`/debug strings are shared anchors. In the Ghidra GUI (`./ghidraRun` → open project `airoha` → `AirohaHidCoreDll.dll`):

- Use **Search → For Strings** to find log/format strings mentioning the task class names from Task 3 (`"…WriteState…"`, `"…PartitionErase…"`, `"…FwVersion…"`); their xrefs land you inside the corresponding functions.
- Rename those functions to the demangled class/method names so the decompilation reads against the taxonomy.

- [ ] **Step 3: Reverse the RACE frame first, then each operation**

Work in this order (cheapest/most informative first). For each, record the exact bytes and transfer type (HID SET/GET_FEATURE report vs interrupt OUT/IN; report ID; whether it is WinUSB control) and a confidence label:

1. **RACE frame** — the common header the `CommandFactory`/`AirohaBaseTask` serialiser emits: report ID, channel/opcode byte(s), length field, payload offset, and the checksum/CRC (`Crc32.NET.dll` ships alongside — determine whether CRC32 covers the frame, the image, or both).
2. **Version read** (`QueryFwVersion`/`GetFwInfo`) — smallest round trip; establishes request/response framing. (Feeds Task 6.)
3. **Bootloader / update-mode entry** — the command that puts the device (and/or dongle) into flash mode, plus the **bootloader-mode PID** if the code reveals it (master spec guesses `1532:110D`; confirm or mark unknown — `bootloader_usb_id` stays `null` regardless).
4. **Erase** (`DiffFlashPartitionErase`) — the partition model, address/range arguments, and how `GetPartitionErasedStatus`/`EraseStatusResult` signal completion.
5. **Write** (`CustomWriteNV`/`DualWriteState`) — chunk size, address layout/increment, per-chunk ack vs streamed, and any inter-chunk delay.
6. **Verify** — the post-write CRC/hash exchange and what the device returns.
7. **Reset & re-enumeration** — the reboot command and the expected PID transition/timing.

- [ ] **Step 4: Append the wire-protocol sections**

Add one section per operation above to `docs/re/airoha-flash-protocol.md`, each confidence-labelled, each recording exact framing (no firmware bytes). Anything the DLL will not yield → an explicit note destined for the Gaps section (Task 7). If an operation turns out **not** to be resolvable statically, say so plainly rather than inventing plausible bytes.

- [ ] **Step 5: Commit**

```bash
git add docs/re/airoha-flash-protocol.md
git commit  # subject: "Reverse the Airoha RACE frame and flash commands from the DLL"
```

---

### Task 6: The device-version-read path — resolve the version-scheme ambiguity

The spec asks this cycle to settle whether the version the updater reads over Airoha HID is the same field OpenRazer reads from EEPROM `0x0030` (2 BCD bytes → `check`'s current `1.0`). Task 5 already recovered the version-read framing; this task interprets it and, optionally, checks it read-only against the real headset.

**Files:**
- Modify: `docs/re/airoha-flash-protocol.md` (append)

- [ ] **Step 1: Determine the version field from the RE**

From the `QueryFwVersion`/`GetNvdmVersion`/`GetFwInfo` reversing (Task 5) and the .NET `OnCompareDeviceVersion` logic (Task 4 / `docs/re/blackshark-v3-updater.md`), establish: how many components the Airoha-reported version has, where it is stored on the device, and whether it plausibly corresponds to EEPROM `0x0030` or is a distinct field. Assign a confidence label.

- [ ] **Step 2 (optional, read-only hardware): compare against the device**

Permitted because it is a read-only feature-report round trip, the only hardware contact this whole cycle allows. If the headset is connected in USB-cable mode (`1532:0576`):

```bash
.venv/bin/razerfw check   # shows what OpenRazer/EEPROM reports today (expect 1.0)
```

Do **not** attempt to send the Airoha version query from razerfw — no such transport exists and adding one is out of scope. Comparing the RE'd Airoha version format against the EEPROM value is a paper exercise here; a live Airoha read belongs to a future driver spec. Record whichever of "same field" / "different field" / "undetermined" the evidence supports.

- [ ] **Step 3: Append the "Device version read" section and note the outcome**

Add the section to the doc. State the verdict on the EEPROM-vs-Airoha question with its confidence label; if undetermined, frame it as a precise gap ("settled only by a live Airoha version read, which needs the driver from the next spec"). This outcome feeds `docs/known-issues.md` in Task 8.

- [ ] **Step 4: Commit**

```bash
git add docs/re/airoha-flash-protocol.md
git commit  # subject: "Resolve (or sharpen) the BlackShark version-scheme question"
```

---

### Task 7: Synthesis — Reconstruction, Gaps, and the feasibility verdict

Turn the per-operation findings into an implementer-followable sequence, an honest gap map, and the go/not-yet/no verdict that is this cycle's whole reason to exist.

**Files:**
- Modify: `docs/re/airoha-flash-protocol.md` (append)

- [ ] **Step 1: Write the Reconstruction section**

A single numbered end-to-end flash sequence for `0576/0577` — the way a future implementer would follow it — covering: enter update mode → per-image (erase → write → verify) in the confirmed order for `dongle`, `headset_master`, `headset_slave`, including how the dongle relays the headset/slave images over 2.4 GHz → reset → re-enumerate → confirm version. Mark each step confirmed/inferred/unknown. Where a step is unknown, the sequence says so; it does not paper over it.

- [ ] **Step 2: Write the Gaps section**

List every unresolved question, each with what would settle it (a capture / a live device read / deeper Ghidra work). Pull in every "unknown" flagged by Tasks 4–6. This section's completeness is the deliverable's real value.

- [ ] **Step 3: Write the Feasibility verdict**

A clear **go / not-yet / no** on attempting a capture-less flash of the daily-driver headset, justified by counting the gaps and weighing the no-recovery reality. Examples of the shape (use the real findings): "not-yet — the write path's per-chunk ack and the verify CRC are unknown; a wrong verify would report success on a bad flash" or "no — bootloader entry is unresolved". This is the input to the deferred constraint-7 decision; the verdict is a recommendation, not that decision.

- [ ] **Step 4: Self-check the doc against the spec's success criteria**

Confirm the finished `docs/re/airoha-flash-protocol.md`: mirrors the mouse doc's shape; every section is confidence-labelled; has a Gaps section and the no-capture caveat; answers each spec bullet or records it as an explicit gap; contains no firmware/DLL bytes. Fix any shortfall inline.

- [ ] **Step 5: Commit**

```bash
git add docs/re/airoha-flash-protocol.md
git commit  # subject: "Add the Airoha reconstruction, gaps, and feasibility verdict"
```

---

### Task 8: Close-out

**Files:**
- Modify: `docs/known-issues.md`
- Modify: `docs/hardware-notes.md`
- Modify: `CLAUDE.md`

- [ ] **Step 1: Update `docs/known-issues.md`**

Edit the BlackShark version-scheme entry with Task 6's outcome — either resolved (say what the field is) or sharpened into the precise remaining gap and a pointer to `docs/re/airoha-flash-protocol.md`.

- [ ] **Step 2: Update `docs/hardware-notes.md`**

Add a BlackShark protocol-summary paragraph: RACE HID framing, three-image dual flash, the feasibility verdict in one line, and a pointer to the RE doc. No firmware bytes.

- [ ] **Step 3: Update `CLAUDE.md`**

In the current-state/roadmap section, record: the Airoha flash-protocol RE landed (specified, not proven — no capture); the feasibility verdict; the two downstream specs still ahead (multi-image support in `core/payload.py`/the flasher, then the Airoha driver flash methods + the constraint-7 flash), with the first gated on the verdict; and the safety pin from Task 1. Follow the file's existing style; do not delete history it keeps.

- [ ] **Step 4: Full verification and commit**

```bash
.venv/bin/python -m pytest -q            # all pass (884 after Task 1's two pins)
```

Expected: green. Then:

```bash
git add docs/known-issues.md docs/hardware-notes.md CLAUDE.md
git commit  # subject: "Close out the Airoha RE cycle"
```

---

## Self-Review

**Spec coverage:**
- RE-only, zero device writes → whole plan; enforced by Task 1 and the safety boundary note.
- Symbols-first triangulation (.lib map / DLL truth / .NET orchestration) → Tasks 3, 4, 5.
- Deliverable answers bootloader entry+PID, RACE frame, erase, write, verify, reset+re-enum, dual/three-image ordering → Tasks 5, 7.
- Device-version read + version-scheme resolution → Task 6, closed in Task 8.
- Confidence labels + explicit Gaps → doc skeleton (Task 3), enforced every appending task, consolidated Task 7.
- Feasibility verdict → Task 7 Step 3.
- Safety pin (KrakenDriver + multi-image refusal) → Task 1.
- Close-out (CLAUDE.md, hardware-notes, known-issues) → Task 8.
- No firmware/DLL bytes committed → stated in every doc-writing task.

**Placeholder scan:** The `<fill>` cells in the Task 3 skeleton are intentional — they are filled from Task 2 Step 3's real output within the same plan, not left as TODOs. No other placeholders.

**Type consistency:** `select_usb_blob(entry, blobs)`, `load_shipped_index()`, `KrakenDriver(transport, sleep=…)`, and the `NotImplementedError` stubs all match the verified codebase facts in the header. The two Task 1 tests pin existing behaviour (pass on first run) — noted explicitly so no one "fixes" a non-failure.

---

## Success criteria (from the spec)

1. `docs/re/airoha-flash-protocol.md` exists, mirrors the mouse doc, every section confidence-labelled, Gaps section + no-capture caveat present (Tasks 3–7).
2. Answers each Deliverable bullet or records an explicit, labelled gap (Tasks 5, 7).
3. Version-read question resolved or sharpened; `docs/known-issues.md` updated (Tasks 6, 8).
4. Closes with a go/not-yet/no feasibility verdict (Task 7).
5. The safety-pin tests pass; full suite green (Tasks 1, 8).
6. No firmware/`.exe`/DLL bytes committed (every doc task).
