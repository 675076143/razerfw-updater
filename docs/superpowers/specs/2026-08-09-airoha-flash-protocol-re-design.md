# Airoha (BlackShark V3 Pro) flash-protocol static RE — design

**Date:** 2026-08-09
**Status:** approved by maintainer (this conversation)
**Depends on:** the BlackShark updater RE (`docs/re/blackshark-v3-updater.md`,
phases 2 + 3a — the three firmware images are already reproduced, hashed, and
indexed), the abandoned-capture finding (`docs/re/blackshark-v3-usb-capture.md`),
and the mouse static-RE precedent this cycle mirrors
(`docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`
→ `docs/re/razer-mouse-flash-protocol.md`).

## Why this cycle, and why only this

The goal behind the request is "flash my BlackShark V3 Pro." That end goal is
separated from today by three hard, sequential gaps, and this spec deliberately
addresses only the first:

1. **The on-wire flash protocol is unknown** — it lives in the native Airoha
   DLLs (`AirohaHidCoreDll.dll`, backed by `AirohaHidCoreLib.lib`), a
   proprietary HID command protocol, not the Razer-standard/DFU protocol the
   Ornata and mouse work reused. *(This cycle.)*
2. **The flasher cannot do multi-image flashing** — `core/payload.py`'s
   `select_usb_blob` refuses any release with more than one USB blob, and the
   BlackShark needs three. *(Future spec.)*
3. **There is no capture-based oracle, and cannot be one** — a golden USB trace
   needs bare-metal Windows, which is unavailable; VM/Wine all failed the Airoha
   handshake. The protocol can be **specified but never proven** before it
   touches hardware. *(Governs the constraint-7 flash decision, a future spec.)*

This cycle is **pure static reverse-engineering with zero device writes**. It
produces the knowledge the two downstream specs need and, critically, an honest
verdict on whether a capture-less flash of a daily-driver headset is sane at all
— so that decision is made on evidence, not optimism.

**What is already done (not in scope, stated so nobody redoes it):** the three
images — `dongle`, `headset_master`, `headset_slave` — are reproduced from
`BSUpdater.resources` via `CONCAT_SECTORS`, size-oracle-verified, hashed, and
present in the index under `1532:0576` with the real v1.3.3 sha256s. `check`
already reports the headset outdated (1.0 → 1.3.3).

## The key asset: symbol-rich static library

`AirohaHidCoreLib.lib` (~105 MB) is a C++ static library shipping with its
**mangled symbol names intact**. Those names are a near-complete map of the
flash command taxonomy — a far richer starting point than the mouse RE had.
Observed classes (via `strings`, 2026-08-09):

- **Erase:** `DiffFlashPartitionEraseStorageTask`,
  `DualDiffFlashPartitionEraseStorageTask`, `GetPartitionErasedStatusTask`,
  `DualGetPartitionErasedStatusTask`, `EraseStatusResult`
- **Write:** `CustomWriteNVTask`, `DualWriteStateTask`, `DualRaceWriteState`
- **Version:** `QueryFwVersionTask`, `DualQueryFwVersionTask`,
  `GetNvdmVersionTask`, `GetFwInfoCmd`
- **Framing / infra:** `RaceBaseResult`, `CommandFactory`, `AirohaBaseTask`,
  `FotaSettings`, `SkipType`

The `Race*` prefix identifies the protocol as **Airoha's "RACE" command
framing** (proprietary HID, documented in fragments across Airoha/MediaTek BT
SDKs). The `Dual*` prefix (dongle + headset flashed together) corroborates the
three-image finding. The RE is therefore **symbols-first**: the names say *what*
each operation is; Ghidra's job narrows to *what RACE bytes each emits*.

## RE workflow (symbols-first triangulation)

Tooling to install (none present today, per the mouse cycle): **Ghidra** + a
**JDK**; a demangler (**`llvm-cxxfilt`**, with `undname`/`ilspycmd`'s help for
MSVC-mangled names); **`ilspycmd`** for the .NET layer. All operate on files in
`~/.cache/razerfw/updater-extracted/` (and the verify-copy under
`~/.cache/razerfw/verify-<sha>/`); nothing is copied into the repo.

Three inputs, triangulated:

1. **The map — `AirohaHidCoreLib.lib`.** Demangle every symbol; catalogue the
   `*Task` / `*Cmd` / `*Result` classes and their signatures. This yields the
   command set and the single-vs-dual (headset-only vs dongle+headset) split
   without touching a disassembler.
2. **Ground truth — `AirohaHidCoreDll.dll`.** Ghidra import + analysis. For each
   task identified in (1), find the code that serialises its RACE frame and read
   out the exact bytes: report ID, header/opcode, length, payload layout, CRC.
   **Where the `.lib` and the shipping DLL disagree, the DLL wins** — it is what
   runs on the wire.
3. **Orchestration — the .NET app.** `ilspycmd` on
   `RazerHeadsetFirmwareUpdater.exe`, `BillieProjectProtocolInterface.dll`, and
   `AirohaCommandLib.dll` for call order, per-PID image selection (the
   `Contains("577")&&Contains("576")` slave branch already found in phase 3a),
   inter-step delays, and success/retry handling.

**Confidence discipline** (inherited verbatim from the mouse RE): every claim is
tagged **confirmed** (read directly from a binary/source on this machine, anyone
with the same file reproduces it), **inferred** (deduced from surrounding code /
imports / the managed caller / platform semantics), or **unknown**. Unknowns are
collected in an explicit **Gaps** section. Nothing is guessed to look complete.

## Deliverable: `docs/re/airoha-flash-protocol.md`

Structured like `docs/re/razer-mouse-flash-protocol.md` (target-file table with
sha256, confidence labels per section, a Gaps section, a closing
"nothing validated against a capture" statement). It must answer:

- **Bootloader entry** — the command sequence that puts the headset (and/or
  dongle) into flash/bootloader mode, and the **bootloader-mode PID** (the
  master spec guesses `1532:110D`; confirm from the binary or mark unknown —
  `bootloader_usb_id` stays `null` in the index either way).
- **RACE frame structure** — report ID, header/opcode encoding, length field,
  payload framing, and the CRC/checksum scheme (`Crc32.NET.dll` ships alongside
  — confirm whether it is the frame CRC or image CRC).
- **Erase** — the partition model behind `DiffFlashPartitionErase`: what is
  erased, addressing, and how `GetPartitionErasedStatus`/`EraseStatusResult`
  report completion.
- **Write** — chunk/sector size, address layout, the `CustomWriteNV` /
  `DualWriteState` path, and flow control (ack per chunk vs streamed).
- **Verify** — the post-write verification/CRC exchange.
- **Reset & re-enumeration** — the reboot command, expected PID transitions, and
  timing between phases.
- **Dual / three-image ordering** — the order the dongle, headset-master, and
  headset-slave images are written, and **how the dongle relays** slave/headset
  images to the headset over the 2.4 GHz link (the mechanism that makes three
  images flow over one USB PID).
- **Device-version read** — the `QueryFwVersion` / `GetNvdmVersion` exchange, and
  whether the value it returns is the same field OpenRazer reads from EEPROM
  `0x0030` (2 BCD bytes) or a different one — **resolving the version-scheme
  ambiguity** (`docs/known-issues.md`). This settles whether `check`'s current
  `1.0` reading is the real firmware version.

No firmware bytes; hashes, report layouts, and structure only.

## The feasibility verdict (the point of "decide later")

The document closes with an explicit, gap-counting **verdict section**: given
what was recovered and what remains unknown, is a capture-less flash of the
BlackShark sane to attempt, and under what conditions (e.g. "only the
version-read path is solid; the write CRC is an unresolved gap → not yet"). This
is the concrete input the deferred constraint-7 flash decision consumes; this
cycle does not make that decision.

## The one code change: a safety pin

Today the BlackShark is unflashable structurally: `KrakenDriver` overrides only
`read_version` and inherits `RazerDriver`'s `enter_bootloader`/`flash`/`verify`/
`reset` — all raising `NotImplementedError` — and the three BlackShark blobs
default to `transport: usb`, so `select_usb_blob` refuses the release as
multi-image. Both facts are load-bearing and currently untested. This cycle adds
a test pinning them, so landing the RE (or any later edit) cannot silently open a
flash path before its own reviewed spec:

- `KrakenDriver().enter_bootloader()` / `flash()` / `verify()` / `reset()` each
  raise `NotImplementedError`.
- `select_usb_blob` raises `PayloadError` for the shipped `1532:0576` release
  (three USB blobs), and the message names multi-image.

No production code changes.

## Error handling

No device I/O and no network, so no device-facing error paths. The failure this
cycle guards against is **false confidence**: the deliverable's worth is an
honest gap map, enforced by the confidence-label discipline and the verdict
section weighing every unknown explicitly.

## Testing

CI-safe, zero hardware:

- The safety-pin test above.
- The existing suite (882 tests) stays green.

Permitted on hardware (optional, for the version-read finding only): read-only
feature-report round-trips and OpenRazer daemon stop/start. **Forbidden:**
bootloader entry, erase, write, reset — and no code path can send them (the pin).

## Close-out

- **`docs/re/airoha-flash-protocol.md`** — the deliverable.
- **`CLAUDE.md`** — the RE landed; the protocol is specified-not-proven (no
  capture); the two downstream specs named (multi-image flasher; Airoha driver +
  the constraint-7 flash); current state.
- **`docs/hardware-notes.md`** — a BlackShark protocol summary pointing at the RE
  doc.
- **`docs/known-issues.md`** — update the version-scheme entry with whatever the
  version-read RE settled (resolved, or sharpened into a named gap).

## Explicitly out of scope

Any flash; bootloader entry, erase, write, reset; multi-image support in
`core/payload.py`/the flasher; the Airoha driver's flash-method implementations;
`ReplayTransport` or a golden-trace fixture (no capture is possible); the
`0577` dongle-only / Bluetooth path. Each downstream piece gets its own
spec, and the first of them proceeds only if this cycle's verdict supports it.

## Success criteria

1. `docs/re/airoha-flash-protocol.md` exists, structured like the mouse protocol
   doc, every section confidence-labelled, with a Gaps section and a
   no-capture caveat.
2. It answers each bullet under "Deliverable" — or records it as an explicit,
   confidence-labelled gap. No guesses presented as fact.
3. The device-version-read question is either resolved or sharpened into a named
   gap, and `docs/known-issues.md` reflects the outcome.
4. It closes with a feasibility verdict that counts the gaps and gives a clear
   go / not-yet / no on a capture-less flash.
5. The safety-pin test passes and the full suite stays green.
6. No firmware bytes, `.exe`, or DLL content committed.
