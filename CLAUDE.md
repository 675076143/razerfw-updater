# CLAUDE.md

Guidance for AI agents working in this repository.

## What this project is

**`razerfw`** — a Linux CLI that detects connected Razer peripherals, reports
whether their firmware is outdated, and flashes updates. It exists because Razer
ships Windows-only firmware updaters, Razer is not on LVFS/fwupd, and OpenRazer
has no firmware write path.

**Authoritative design:** `docs/superpowers/specs/2026-07-24-razer-firmware-updater-design.md`.
Read it before making architectural decisions. If code and spec disagree, that is
a bug in one of them — resolve it explicitly, do not silently diverge.

## Current state

**Phase 2 complete. Phase 3a′ (mouse family + static flash-protocol RE) complete.
razerfw still writes nothing to hardware.** **309 tests, all passing with no
device attached.**

**The "next standard-protocol device is an index entry with zero code changes"
claim was tested and held** (2026-08-07, Ornata V3 X keyboard, a `razerkbd`
family). `src/razerfw/` needed no change: detection found the control interface
from the report descriptor unaided, and the index-supplied `transaction_id`
reached `StandardDriver` untouched. What leaked was *documentation*, not code —
see the delay-tier note below.

- **Read path** — three-source cascade in constraint-6 order **D-Bus → OpenRazer
  sysfs → direct hidraw** (`read_version_layered`; D-Bus via `busctl --json=short`,
  no Python D-Bus dependency). Two drivers: `KrakenDriver` speaks the real
  `razer_kraken_request_report` protocol (37-byte output report + 25 ms + input
  report); `StandardDriver` speaks Razer's standard 90-byte report with the
  transaction id supplied by the **index**, not code — so the next
  standard-protocol device is an index entry with zero code changes *provided it
  needs no more than the 31 ms inter-report delay*. OpenRazer defines four tiers
  (600 µs / 31 ms / 59.9 ms Viper / 400 ms Atheris) and `_DELAY_S` is a flat
  31 ms, which **covers the 600 µs tier too** — keyboards are on 600 µs and read
  fine, because waiting past a device's minimum costs latency, not correctness.
  Only a device needing *more* than 31 ms (Viper, Atheris) forces `_DELAY_S` to
  become per-device.
- **Detection** — `detect_devices` identifies the control interface from each
  hidraw node's **HID report descriptor** (a 90-byte vendor Feature item). The
  old lexicographic pick chose `hidraw10` on the five-interface mouse, an
  interface that cannot answer a firmware query. `DetectedDevice.control_verified`
  is `False` when it fell back to a guess. Kraken-family devices are expected to
  never match (37-byte output report, no such Feature item) and always take the
  fallback — *reasoned from the protocol; not observed, the headset's descriptors
  have not been checked*. **No write path may treat a fallback node as a control
  interface.** First independent confirmation on 2026-08-07: on the Ornata V3 X's
  three interfaces it picked the one OpenRazer had separately chosen for its
  sysfs attrs, from the descriptor alone. ⚠ OpenRazer nonetheless *sends* that
  keyboard's control transfers to a **different** interface (`report_index` 0x01
  vs our if2); both answer reads, but which one a flash needs is unknown.
- **Acquisition** (`fetch/`, no device I/O) — `download.py` streams the official
  `.exe` with hard sha256 verification (no override); `extract.py` unpacks the SFX
  and verifies each blob against the index. `razerfw extract` is a real command.
- **Write scaffolding** (no writes) — `core/preflight.py` gates (battery ≥ 50%,
  trust, USB-cable via `flash_usb_id`); `openrazer/daemon.py` (systemctl
  stop/start); `core/lock.py` (flock). `update`/`recover` are **`--dry-run` only**
  and hard-stop before the flash; every driver's
  `enter_bootloader/flash/verify/reset` raises `NotImplementedError`, pinned by
  tests.
- **Index** — `1532:0576` (BlackShark, v1.3.3), `1532:009c` (DeathAdder
  receiver, v1.02.00) and `1532:02a2` (Ornata V3 X keyboard, v2.01.00), each with
  the vendor `.exe` sha256 and oracle-verified image blobs. No updater ships usable `.bin` files: the
  images are generated at runtime from a `.resources` file, so a resource-sourced
  blob carries a **`BlobEncoding`** (`concat_sectors` / `intel_hex_lines` / `raw`)
  saying how it is assembled, and a **`BlobTransport`** (`usb`, default / `ble`)
  saying which bus it may be written over — the mouse's two images are `ble`
  (Nordic Secure DFU) and razerfw must never push them over USB, so **filter
  `release.blobs` on `transport` before any write**. The BlackShark's shipped
  `FW/*.bin` are **stale
  leftovers** — do not mistake them for the payload. `transaction_id` is index
  data and must be a **quoted, `0x`-prefixed** hex byte, so YAML cannot make `80`
  and `"80"` mean different bytes.
- **RE, all static** — `docs/re/blackshark-v3-updater.md` (Airoha headset,
  managed layer), `docs/re/deathadder-v2-x-updater.md` (mouse updater: managed
  layer, both images, the Bluetooth stage),
  `docs/re/razer-mouse-flash-protocol.md` (the on-wire bytes, from
  `FWUpdaterDLL.dll`) and `docs/re/ornata-v3-x-updater.md` (keyboard updater,
  managed layer only). The two mouse docs were independently audited. **No byte in
  them has been observed on a wire** — read their confidence labels before
  implementing anything. The Ornata updater ships a newer `FWUpdaterDLL.dll`
  (1.9 MB, Oct 2025) than the mouse protocol doc was built from (6.6 MB, Mar
  2022), but an export-by-export disassembly diff shows it is a **recompile of
  the same source**: the flash core (`SendCmd`, `Set`/`GetFeatureRpt`, `OutData`,
  `ReadData`, `DFUErase`/`Verify`/`Exit`, and `DFUProgram` bar one equivalent
  encoding) is **byte-identical**. So the mouse protocol doc **does** largely
  describe the keyboard. The exceptions are named in
  `docs/re/ornata-v3-x-updater.md` — chiefly a new device-type branch in
  `EnterDeviceMode`, and a vendor ABI bug that makes Razer's own report-ID byte
  indeterminate. **Do not reimplement that bug**; target what the device accepts.

**The dynamic USB capture is blocked permanently, not deferred.** It requires
bare-metal Windows (VM passthrough and Wine both failed); the maintainer has none
and none is coming. So phase 3a's golden trace does not exist and `ReplayTransport`
has no oracle — the golden-trace tooling is built, unused, and costs nothing to
keep. See `docs/re/blackshark-v3-usb-capture.md` and the phase-3a′ spec,
`docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`.

Not implemented: any flash or bootloader entry; the daemon-managed
stop→flash→restart *with a write*; `ReplayTransport`; reproducing the resource
extraction inside razerfw's Python path (the C# `tools/extract-resources` does it
for indexing); any BLE/GATT path; a udev rule for the hidraw/sysfs read. The
**BlackShark's Airoha flash protocol is still unreversed** — 3a′ deliberately left
it where phase 3a stopped, and the mouse protocol doc does not cover it.

Next: **phase 3b** (the flasher) would be specced against **RE-only** ground
truth — no golden trace, on devices with no recovery path. Whether it proceeds
under that reduced confidence is a decision for its own spec; see "Known
limitation" in the phase-3a′ spec.

Handy: both updaters are already cached under `~/.cache/razerfw/` (BlackShark
`updater.exe`, sha256 `998f5f91…`; DeathAdder under `deathadder-extracted/`), so
RE work needs no re-download.

Update this section when that stops being true.

## Non-negotiable constraints

These are safety and legal properties, not preferences. Do not relax them
without the maintainer explicitly saying so in the conversation.

1. **Never commit Razer firmware blobs or extracted `.exe` contents.** Firmware
   is downloaded from Razer at runtime and cached outside the repo. Redistributing
   it would block distro packaging and fwupd upstreaming.
2. **No flag may skip checksum verification.** Not `--force`, not anything.
3. **Never write a firmware blob whose sha256 is absent from the index.**
4. **No auto-update, no background service, no daemon.** `razerfw` is one-shot
   and user-initiated. A firmware flasher that runs unattended is a footgun.
5. **`check` is read-only and performs no network I/O.** The index ships with the
   package.
6. **OpenRazer cooperation (revised 2026-07-24, supersedes the original
   "no OpenRazer dependency" rule).** OpenRazer is now a sanctioned *optional*
   dependency, because it already solves per-family read protocols we would
   otherwise have to reverse-engineer (e.g. the Kraken/BlackShark family uses a
   custom `razer_kraken_request_report`, not the standard 90-byte command — our
   standard-protocol read returns `status 0x00` on those devices).
   - **Reads (`check`) cooperate:** get the firmware version via OpenRazer when
     available — its D-Bus API (`org.razer` → `getFirmware`) or, failing that, its
     kernel `firmware_version` sysfs node — before falling back to a direct hidraw
     read. This avoids fighting the daemon's polling and covers devices whose
     native hidraw protocol we haven't implemented.
   - **Writes (flashing, phase 2/3) manage the daemon lifecycle:** stop the
     OpenRazer daemon, flash with exclusive device access, then restart it. A
     daemon polling mid-flash can corrupt the write. OpenRazer is still a *hazard*
     for writes — the difference is we now control it rather than just refusing to
     run.
   - Still true: we must degrade gracefully when OpenRazer is absent (direct
     hidraw fallback for families whose protocol we've implemented), and never
     require it merely to read a device we can talk to directly.
7. **Never send a bootloader-entry, erase, write, or reset command to any device
   until a reviewed flasher exists** (added 2026-08-06). Not as a probe, not
   "just to see what it answers". The reason is recovery: **Razer's Windows
   updater is the only known tool that can drive a device in bootloader mode, and
   there is no Windows machine here.** A device stranded in bootloader mode stays
   stranded — permanently, not until the next release. That is why this is
   absolute rather than a matter of care.
   The margin is thinner than it looks, and it is thinnest on the **receiver**
   (`1532:009c`) — not the safe one. Everything below (the `0x00`/`0x04` command,
   the `device_mode` sysfs node, bootloader PID `1532:110E`) is the receiver's;
   the *mouse's* own bootloader is a BLE peripheral razerfw has no path to at all.
   Bootloader entry on the receiver is
   `command_class 0x00 / command_id 0x04` — **byte-for-byte OpenRazer's
   `set_device_mode`**. The updater passes mode `0x01`; OpenRazer clamps its mode
   argument to `0x00`/`0x03`. **Two** bytes separate the safe call from the
   irreversible one: the mode byte, and the transaction id (`0x00` vs OpenRazer's
   `0x1f`, whose significance is unknown). And on any machine running OpenRazer,
   `dev_attr_device_mode` is created unconditionally for mouse-protocol
   interfaces, is mode `0660`, and passes two raw userspace bytes straight through
   with this PID supported — so `printf '\x01\x00' > device_mode` is that
   four-line clamp away from bootloader entry, with no second check anywhere.
   Any razerfw code that sends class `0x00`/id `0x04` must treat the mode byte as
   a live weapon and must never derive it from an index field, config, or user
   input. Detail: `docs/re/razer-mouse-flash-protocol.md`.

## Hardware context

Three Razer devices are available. Empirical detail for all three is in
`docs/hardware-notes.md`; this is the orientation.

### Razer Ornata V3 X — wired keyboard, `1532:02a2` (since 2026-08-07)

Third device family, first `razerkbd` one. Wired, so no battery or sleep cases.

**The maintainer has declared this keyboard expendable (2026-08-07)** — it is the
designated first flash target, and the only Razer device here that is. That makes
it the best write candidate the project has had: wired (no battery gate, no sleep
states), **one** image, one stage over USB HID, no BLE leg, and a single PID that
never switches. Contrast the BlackShark (three images, unreversed Airoha
protocol, daily-driver audio) and the DeathAdder (two transports, one of them BLE
we have no path to).

**Expendable does not weaken constraint 7.** It changes which device is worth
risking; it does not authorise a write before a reviewed flasher exists, and it
does not create a recovery path — there is still no Windows machine, so a
bootloader-stranded keyboard is still stranded. It also does not license probe
commands "to see what it answers".

- Three HID interfaces; the control one is **interface 2** (typically
  `/dev/hidraw9`), found by report descriptor and `control_verified=True`.
- **Its hidraw nodes are root-only** — keyboards get no uaccess ACL, unlike the
  mouse receiver. The direct read needs `sudo`; the sysfs read does not.
- Reads **`2.0`** against an indexed **`2.01.00`**, so it is genuinely outdated.
- ⚠ **OpenRazer's sysfs read returns `v0.0` on ~25–30% of reads** — a plausible
  value that passes every validation, so it is silently wrong rather than an
  error. razerfw's own direct read was 20/20 clean. See `docs/known-issues.md`;
  a flasher must not gate a write on the sysfs value for this family.
- ⚠ **With this keyboard plugged in, the OpenRazer daemon dies outright** unless
  the user is in the `input` group (it cannot open the keyboard's event file), so
  D-Bus is unavailable for *every* device. Group changes need a re-login.
- `0x0294` is a sibling SKU with **different firmware**; deliberately not indexed.

### Razer DeathAdder V2 X HyperSpeed — the **dedicated test unit** (since 2026-08-06)

The project's first non-daily-driver Razer hardware, and a second device family
(standard-protocol mouse, not Airoha headset).

- `1532:009c` is the **2.4 GHz HyperSpeed receiver** — the mouse is AA-powered and
  has no USB port, so the dongle is what enumerates. Five HID interfaces; the
  control one is found by report descriptor, typically `/dev/hidraw6`, and opens
  **read-write unprivileged** via a uaccess ACL.
- OpenRazer binds `razermouse`. It is the **only device on which all three
  cascade sources work and agree** (`1.0`), including the direct hidraw read with
  the driver bound and the daemon running.
- `009D` is **not** a USB PID — it is the mouse's Bluetooth PnP PID. razerfw has
  no read path to the mouse's own firmware, only the receiver's.
- Dedicated does **not** mean expendable: constraint 7 applies here too, because
  there is no recovery path for either device.

### Razer BlackShark V3 Pro — the maintainer's **daily-driver** headset

It presents **two different USB product IDs depending on connection mode**, and
switches between them live as the cable is plugged/unplugged:

- `1532:0576` — "BlackShark V3 Pro USB", **USB-cable mode**. This is the PID to
  flash over; the spec's "flash over USB only" refers to this one.
- `1532:0577` — "BlackShark V3 Pro", **2.4 GHz wireless dongle mode**.

Both bind OpenRazer's `razerkraken` driver, both appear at the same physical USB
port, and both are recognised by `check`. `detect_devices()` returns whichever is
currently connected — do not hardcode `0576`; read the live PID (e.g. `lsusb -d
1532:`). Other details:

- Composite device. Interfaces 0–4 are USB Audio Class; **interface 5 is HID**
  and is the control channel (typically `/dev/hidraw6`, but the number moves on
  re-enumeration).
- The OpenRazer daemon polls it. A poll landing mid-flash could corrupt the write.
- It carries **three** firmware images (dongle + headset-master + headset-slave).
- **It is the maintainer's daily-driver audio device.** Assume any write to it is
  high-stakes.

Corollary: prefer designs that are developable and testable *without* writing to
hardware. Never run a command that writes to a device without explicit
per-instance confirmation (and see constraint 7).

## Environment notes

- Present: `python3`, `cargo`/`rustc`, `7z`, `innoextract`, `tshark`, `qemu`,
  `wine`, `fwupdmgr` (2.1.6), `dotnet` (10) + `ilspycmd` (the updater decompiles),
  and **Ghidra 12.1.2 at `~/.cache/razerfw/tools/`** (user-local, no sudo; JDK 21
  was already present).
- ⚠ **Ghidra's decompiler silently dropped code** on `FWUpdaterDLL.dll` — it typed
  the `__cdecl` exports `void`, so every computation feeding `eax` became dead and
  was eliminated, including the return codes that carry the protocol's only
  success signal. Raw `objdump` was authoritative throughout. **Force function
  signatures before trusting a decompilation of a vendor DLL**, and cross-check
  anything load-bearing against the disassembly.
- **`~/.cache/razerfw/win10.qcow2` is a 23 GB leftover** from the abandoned VM
  capture attempt and can be deleted.
- OpenRazer's `firmware_version` sysfs node is **readable unprivileged** here, and
  the mouse also registers over D-Bus; the headset does not (it bind/unbind-flaps
  and `getFirmware` returns `None`).
- `fwupdmgr get-devices` reports zero Razer devices. Expected — that's the gap.

## Open questions

Keep this list current. Answering these changes the design.

- What USB PID does the **BlackShark V3 Pro** present in bootloader mode?
  (`bootloader_usb_id` is `null` in the index. The master spec guessed `1532:110D`;
  still unverified.)
- **Is OpenRazer's 2-byte EEPROM (`0x0030`) read the same version the BlackShark
  updater compares against?** The headset reads `1.0`; the updater targets `1.3.3`
  (3-part). `check` reports outdated — the safe direction — but the schemes may
  not be identical, and the capture that would have settled it is gone.
- **Can the DeathAdder *mouse* (not the receiver) be flashed from Linux over
  BlueZ/GATT?** Its vendor path is stock **Nordic Secure DFU**, a published
  protocol with existing Linux tooling — so this is plausible, but it is a
  completely different transport from the hidraw path razerfw has today.
- **Why does OpenRazer's sysfs read of the Ornata V3 X return `v0.0` a quarter of
  the time when our direct read never does?** Two candidates, not yet separated:
  OpenRazer's 600 µs wait (vs our 31 ms) or its interface-1 addressing (vs our
  if2). Both are settleable with read-only probes, and the answer is probably an
  upstream OpenRazer fix worth reporting. See `docs/known-issues.md`.
- **What do `DFUAbort` and `DeviceReset` do on the wire?** Both are new in the
  2025 `FWUpdaterDLL.dll` and both are plausibly **recovery** primitives. This is
  now the highest-value unknown in the project: if razerfw can drive a device in
  bootloader mode, a failed flash stops being a permanent brick, which is the
  single assumption constraint 7 rests on.

**Answered:**

- **DFU vs proprietary HID** — the former "highest-leverage unknown". It is
  **proprietary HID**, in both application and bootloader mode: a `blver` float
  selects the transport inside `FWUpdaterDLL.dll`, and this product is `2.0` → the
  HID branch, so a Linux flasher needs only `hidraw`. *Confirmed:* Razer's updater
  implements no DFU path at all. *Inferred, not observed:* that the device exposes
  no DFU interface — that is an argument from absence in **host** code.
  (`docs/re/razer-mouse-flash-protocol.md`.)
- **DeathAdder receiver bootloader PID: `1532:110E`** — vendor-declared in the
  updater's resources, **never observed on a bus**, so `bootloader_usb_id` stays
  `null` in the index until it is. It is one *above* the `1532:110D` the master
  spec guessed.
- **What `009D` is** — the mouse's **Bluetooth** PnP PID (paired with vendor
  `068E`, not Razer's `1532`). It never appears on USB and must not be indexed as
  a USB ID. The mouse is flashed over stock Nordic Secure DFU via GATT, not any
  Razer protocol, so razerfw has **no read path to the mouse's own firmware** —
  only the receiver's.
- **Do the mouse updater and OpenRazer read the same version field?** **Yes** —
  settled 2026-08-07 by a maintainer-authorised **read-only** probe. `0x93`
  returns `01 00 07` (nxp **`1.00.07`**), `0x81` returns `01 00`; the shared bytes
  are identical, so OpenRazer's 2-byte read is the same field with the patch byte
  dropped. The receiver is genuinely on `1.00.07` vs the index's `1.02.00`, so
  `check`'s "outdated" is **correct on the merits**, not just the safe direction.
  ⚠ The probe also found `0x93` answers identically at transaction id `0x00` and
  `0x1f` — this firmware seems not to validate the tid. That is read-command
  evidence and does *not* settle Gap 12, but it means the margin in constraint 7
  may be the **mode byte alone**. See `docs/known-issues.md`.
- Razer's BlackShark updater is **managed .NET** orchestrating **native Airoha**
  flash libraries — see `docs/re/blackshark-v3-updater.md`.

## Conventions

- Python, CLI-first. Core logic lives in importable modules; `cli/` is a thin
  layer over them so everything is testable without spawning a process.
- One module per device family under `drivers/`, implementing the `RazerDriver`
  ABC. Adding hardware support should mean one new module plus one index entry
  and no other changes. If it doesn't, the abstraction is wrong.
- Tests do not require hardware. The golden-trace tooling exists to commit
  scrubbed captures as fixtures and replay them, but **no capture exists** (see
  Current state), so today every test runs against mocks.
- Commit messages: imperative subject, body explaining *why*.

## Maintaining this file

**This file is meant to be edited by agents.** Any agent may add, update, or
remove entries here as the project changes. It is loaded into every agent's
context, so treat it as a shared working memory with a strict budget.

Do:

- Update **Current state** whenever a phase completes or the structure changes.
- Move items out of **Open questions** as they get answered, recording the answer
  where it belongs (usually the spec, sometimes here).
- Add a constraint when a mistake is made that future agents should not repeat —
  with the reason, not just the rule.
- Correct anything you discover is stale. A wrong CLAUDE.md is worse than a thin
  one, because agents trust it.

Don't:

- Duplicate the spec. Link to it. This file is orientation; the spec is truth.
- Record transient state (what you're working on right now, one-off command
  output, conversation context).
- Let it sprawl. If a section is getting long, it probably belongs in `docs/`
  with a one-line pointer here.
