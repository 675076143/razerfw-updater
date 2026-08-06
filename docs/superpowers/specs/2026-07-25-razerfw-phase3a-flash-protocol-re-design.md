# razerfw Phase 3a — Flash-Protocol RE, Golden Traces, and Index Completion

**Date:** 2026-07-25
**Status:** Approved design, ready for implementation planning
**Parent spec:** `2026-07-24-razer-firmware-updater-design.md` (§Phasing, §Reverse-engineering method, §Testing, §Safety)
**Builds on:** `docs/re/blackshark-v3-updater.md` (phase-2 static RE)

> **Status note (2026-08-06): Part 3 — the dynamic USB capture — is superseded.**
> It is **blocked permanently**, not deferred: it requires bare-metal Windows, and
> no Windows machine is available (`docs/re/blackshark-v3-usb-capture.md`).
> Everything downstream of it — the golden-trace *fixture*, `ReplayTransport`
> byte-for-byte validation, and the version-scheme confirmation — has no oracle
> and does not exist.
>
> Parts 1–2 landed and stand: the `1532:0576` index completion and the
> golden-trace **tooling** (which remains valid, unused, and ready if a capture
> ever becomes possible).
>
> The replacement is
> `docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`
> (phase 3a′), which pivots to a second device and **static-only** RE. Read that
> spec before acting on anything below.

## Relationship to the master phasing

Master **phase 3 (flashing)** splits into two cycles, because the flasher cannot
be honestly designed until the on-wire protocol is known:

- **Phase 3a (this spec)** — reverse-engineer the flash protocol (dynamic capture
  + Ghidra), commit firmware-scrubbed **golden-trace fixtures**, and complete the
  device index by extracting + hashing the resource-embedded firmware images.
  **razerfw writes nothing to hardware.**
- **Phase 3b (next cycle)** — implement the flasher (`enter_bootloader`/`flash`/
  `verify`/`reset` for the Airoha/Kraken family), validate it **byte-for-byte
  against the golden trace via `ReplayTransport`**, wire the safety gates /
  confirmation / lockfile / flash log into a real `update`/`recover`, and — only
  if a device is ever safe to write — perform the first real razerfw flash.

## Goals

1. **Capture** Razer's official updater flashing the headset **`1.0 → 1.3.3`** over
   USB, recorded **host-side** with `usbmon` + `tshark`.
2. **Ghidra-reverse** the native Airoha DLLs (`FWUpdaterDLL.dll`,
   `AirohaHidCoreDll.dll`) to interpret the captured command sequence.
3. Produce **`docs/re/blackshark-v3-flash-protocol.md`** — the on-wire flash
   protocol (bootloader entry, chunk/sector writes, verify, re-enumeration).
4. Commit **golden-trace fixture(s)**, firmware-scrubbed, in a format the phase-3b
   `ReplayTransport` can replay.
5. **Extract + hash** the resource-embedded firmware images (dongle, headset-master)
   and complete the `1532:0576` index `blobs` (constraint 3 groundwork).
6. **Answer** three phase-2 open questions: the **bootloader-mode PID**,
   **DFU-vs-proprietary-HID**, and the **version scheme** (how the updater reads
   the device version vs OpenRazer's EEPROM `0x0030` read).

### Non-goals

- **Any razerfw write to the device.** razerfw writes nothing this cycle; the only
  hardware write is Razer's own sanctioned updater doing the `1.0→1.3.3` update.
- Implementing the flasher methods (`enter_bootloader`/`flash`/`verify`/`reset`).
- Building `ReplayTransport` (it belongs with the flasher it validates, phase 3b).
- The real razerfw flash — deferred, and per the phase-3 goal decision, **not
  expected to ever fire on this device** (after `1.3.3` there is no downgrade).

## Locked decisions

1. **Phase-3 goal:** capture + build a replay-proven flasher; do **not** fire
   razerfw's own flash on this daily-driver device.
2. **RE method:** **both** — dynamic capture as ground truth *and* Ghidra to
   interpret the DLLs.
3. **Index completion:** extract + hash the resource-embedded firmware images and
   add them to the index **this cycle**.
4. **Plan shape:** a **checkpointed runbook** executed interactively, with the
   small deterministic code artifacts done as subagent TDD tasks.

## Non-negotiable constraints (restated; one sharpened)

From CLAUDE.md and the master spec. Unchanged, with constraint 1 extended for the
new artifact type:

1. **Never commit firmware blobs or extracted `.exe` contents — and the
   golden-trace fixture is subject to this too.** The raw capture *contains the
   firmware payload*; the committed fixture must have every firmware-payload chunk
   **replaced by an `{offset, length, sha256}` placeholder — never the firmware
   bytes.** A test guards against accidentally committing firmware-sized binary
   blobs in a fixture.
2. No flag skips checksum verification.
3. Never write (or here, index) a blob whose sha256 isn't recorded — this cycle
   *produces* those sha256s so phase 3b can honour the rule.
4. No auto-update / daemon / background service.
5. `check` stays read-only + no network I/O.
6. OpenRazer cooperation (reads cooperate; writes manage the daemon lifecycle).

**This cycle's only hardware write is Razer's official updater** (sanctioned,
safest-possible, the update you're due anyway). razerfw itself writes nothing.

## Component 1 — Dynamic USB capture (runbook)

Host-side capture is robust to the mid-flash re-enumeration; the passthrough only
has to survive it so the *flash* completes.

- **VM.** A Windows guest under **qemu/KVM** (preferred over VirtualBox here because
  `-device usb-host,hostbus=N,hostport=P` binds the **physical port**, which
  survives the device re-enumerating to bootloader mode — VID:PID passthrough
  breaks halfway). Requires a Windows ISO; building the VM is a manual runbook step.
  VirtualBox (already installed) is a documented fallback with the caveat that
  device-based passthrough may drop on re-enumeration.
- **Passthrough.** Bind the headset's **physical USB port** to the guest. Verify
  the guest sees `1532:0576/0577` and Razer's updater detects the device.
- **Host capture.** `sudo modprobe usbmon`; identify the device's bus
  (`lsusb` → busnum); `sudo tshark -i usbmonN -w capture.pcapng` (narrowed to the
  device's bus/address where possible). Keep capturing across the whole flash.
- **Flash.** Run Razer's updater in the guest; it takes the headset `1.0→1.3.3`.
  The host capture spans the re-enumeration to bootloader mode and back.
- **Record.** The **bootloader-mode PID** (from the re-enumeration in the capture),
  the full transfer sequence, and timing.
- **Checkpoints** (each verified before proceeding): VM boots → passthrough works
  (device + updater see it) → `usbmon` capturing the right bus → flash completes →
  `capture.pcapng` saved (kept **outside** the repo).

**Practical note:** the capture is the one-shot event (no downgrade after). Do it
carefully and completely; a second attempt isn't available on this device.

## Component 2 — Ghidra static RE

Install Ghidra (not currently present). Import the 32-bit native DLLs from the
extracted updater (`FWUpdaterDLL.dll`, `AirohaHidCoreDll.dll`; `BillieProject...`,
`AirohaHidCoreLib` as needed). Reverse the flash path: command opcodes, chunk/
sector write structure, CRC/verify (`Crc32.NET` is a hint), bootloader entry, and
how the device version is read (the version-scheme question). Annotate findings
**against** the captured trace — static explains *why*, the capture proves *what*.

## Component 3 — Protocol document

`docs/re/blackshark-v3-flash-protocol.md`: bootloader entry sequence + observed
PID; per-image write protocol (chunk size, sector addressing, opcodes); verify/CRC;
re-enumeration timing; DFU-vs-HID verdict; and the device-version read (resolving
whether it matches OpenRazer's EEPROM `0x0030`). This is phase 3b's primary input.
No firmware bytes; hashes and structure only.

## Component 4 — Golden-trace fixture + scrubber

Distill `capture.pcapng` into a **small, committed, human-readable fixture**
(JSON/YAML) under `tests/fixtures/blackshark-v3-flash/`: an ordered list of
transfers `{dir: OUT|IN, type, setup?, data}` where every **firmware-payload chunk
is a placeholder `{firmware_chunk: {offset, length, sha256}}` — never bytes.** A
small **scrubber/parser** produces and loads it. This cycle ships:
- the fixture(s),
- a documented schema (so phase-3b `ReplayTransport` consumes it),
- a **firmware-free guard test** (asserts no fixture contains a non-placeholder
  binary blob above a small threshold — catches accidental firmware commits).

`ReplayTransport` and the byte-for-byte flasher assertion are **phase 3b**.

## Component 5 — Resource-firmware extraction + index completion

Reproduce the updater's `ParseFWFile`: read the size/sector-keyed byte-array
payloads from `BSUpdater.resources` and materialise the dongle + headset-master
images (they are generated at runtime, not shipped as files). Hash them, and add
them to the `1532:0576` index `blobs`.

- **Validation hook.** ⚠ **Corrected during implementation (2026-07-25):** the
  original premise — that the shipped `FW/headsetslavefw.bin` (`80894e7f…`) matches
  the resource-generated image and can serve as the oracle — is **false**. Dynamic
  reproduction shows the shipped `FW/*.bin` files are **stale leftovers** (the
  shipped slave is 1,449,952 B; the v1.3.3 resources encode a 1,260,208 B slave,
  `93760262…`), never flashed because `ParseFWFile` regenerates them from resources
  first. The oracle is therefore the **size-consistency invariant**: each sector
  family is contiguous from `0`, sums byte-exact to its declared size, and is fully
  consumed (all three pass). Part 3's on-wire capture is the ultimate confirmation.
  See `docs/re/blackshark-v3-updater.md`.
- **Schema wrinkle:** the current `Blob{role, path, sha256}` assumes a path *inside
  the extracted SFX*. Resource-generated images have no SFX path, so the plan adds
  a small blob **source** distinction (e.g. `source: sfx | resource`, resource
  blobs carrying the resource/size/sector key instead of a path). Phase 3b's
  `extract`/flash reproduces the resource extraction; this cycle records the hashes
  + representation so constraint 3 can be honoured later.
- Firmware is **hashed, never committed.**

## Safety

- **Only write:** Razer's official updater (`1.0→1.3.3`). razerfw writes nothing.
- **Brick risk** is real but minimal and Razer-owned: a botched Razer flash strands
  the headset in bootloader mode, which Razer's own updater re-drives from — the
  documented last resort. You are performing an update you are due regardless.
- **Technical risk:** USB passthrough surviving the re-enumeration. Mitigated by
  port-based (qemu `usb-host,hostbus/hostport`) passthrough. **Note:** host-side
  `usbmon` works only with **usbfs-based** passthrough (qemu `usb-host` or
  VirtualBox) — it is **incompatible with VFIO** whole-controller handover, which
  removes the controller from the host so `usbmon` sees nothing. If port-based
  passthrough will not survive the re-enumeration, the fallback is **in-guest
  capture** (USBPcap / Wireshark on the Windows guest), not VFIO.
- **No firmware committed**; golden trace scrubbed; capture kept outside the repo.

## Testing

CI-safe, zero hardware:
- **Fixture well-formedness + firmware-free guard** — schema valid; no committed
  fixture holds real firmware payload.
- **Resource extraction** — the extraction is validated by the size-consistency
  oracle (each sector family sums byte-exact to its declared size; see the
  correction above — the shipped `80894e7f` is a stale leftover, superseded by the
  resource-derived `93760262…`); the index validates with all three resource blobs.
- **Index/schema** — the new blob-source representation round-trips and the shipped
  index loads.

The capture, Ghidra work, and the `1.0→1.3.3` flash are the manual runbook; they
are validated by checkpoints, not CI.

## Plan shape (Decision B)

A **checkpointed runbook** executed interactively:
- **Manual RE steps** (VM build, passthrough, `usbmon`/`tshark` capture, the
  `1.0→1.3.3` flash, Ghidra reversing) — each with a concrete verification
  checkpoint, done together in-session (not delegated to subagents).
- **Deterministic code artifacts** (fixture parser/scrubber, resource extractor,
  blob-source schema extension, index update, the guard/validation tests) — done
  as subagent TDD tasks with the phase-1/2 spec+quality review rigor.

## Explicitly deferred to phase 3b (the flasher cycle)

- `ReplayTransport` and the byte-for-byte command-match validation.
- `KrakenDriver`/Airoha `enter_bootloader`/`flash`/`verify`/`reset`.
- Wiring the safety gates + interactive confirmation + lockfile + `flash.log` into
  a real `update`, and completing `recover` (re-drive from bootloader) with a real
  flash.
- Reproducing the resource extraction inside razerfw's `extract`/flash path.
- The real razerfw flash — deferred, and not expected on this device.

## Open questions / risks

- **Can the Windows VM + port-based passthrough survive the re-enumeration?** The
  biggest execution risk; fallbacks documented above.
- **Is the firmware payload encrypted/signed?** `headsetslavefw.bin` looked
  encrypted; if the flash streams encrypted chunks, the *command framing* is still
  captured and replay-validatable, but phase 3b's flasher must handle whatever the
  device expects — a 3b concern, flagged here.
- **Ghidra effort** on a native vendor USB stack is open-ended; the capture is the
  authoritative artifact, so Ghidra is time-boxed to interpreting it.
- **One-shot capture** — no second attempt on this device; the runbook front-loads
  verification of VM/passthrough/usbmon *before* the flash.
