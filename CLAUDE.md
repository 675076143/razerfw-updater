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

**Phase 2 complete.** On top of phase 1's read-only `check`, phase 2 finished the
read path, built the firmware-acquisition path, and scaffolded the write path —
all without writing to hardware. Phase 1's six layers remain; **197 tests, all
passing without hardware attached.**

- **Read path** — three-source cascade in constraint-6 order **D-Bus → OpenRazer
  sysfs → direct device read**. `read_version_layered` tries OpenRazer D-Bus
  `getFirmware` (via `busctl --json=short`, no Python D-Bus dependency), then the
  `firmware_version` sysfs node, then a direct hidraw read. `KrakenDriver` now
  speaks the **real `razer_kraken_request_report` protocol** (37-byte output
  report + 25 ms + input report), replacing the wrong standard-protocol read.
- **Acquisition** (`fetch/`, no device I/O) — `download.py` streams the official
  `.exe` with hard sha256 verification (no override); `extract.py` unpacks the SFX
  (7z / innoextract) and verifies each blob against the index. `razerfw extract`
  ships as a real command.
- **Write scaffolding** (no writes) — `core/preflight.py` gates (battery ≥ 50%,
  trust, USB-cable via the new `flash_usb_id` index field); `openrazer/daemon.py`
  (systemctl stop/start); `core/lock.py` (flock). `update`/`recover` exist as
  **`--dry-run` only** and hard-stop before the flash; `KrakenDriver.flash()` et al.
  stay `NotImplementedError` (a test pins it). Both known-issues resolved (#1
  sha256-null; #2 → vendor-exact version display).
- **Real index entry** — `1532:0576` carries firmware **v1.3.3** (url + verified
  `.exe` sha256 + **all three flashed images**: dongle + headset-master +
  headset-slave, indexed as `source: resource` blobs with oracle-verified sha256s),
  from decompiling Razer's official updater. **Phase-3a correction:** the shipped
  `FW/*.bin` files are **stale leftovers**, not the v1.3.3 payloads — the real
  images are generated from `BSUpdater.resources` at runtime (`ParseFWFile`,
  reproduced by `tools/extract-resources`), so the old single `80894e7f` slave blob
  was wrong and is superseded. See `docs/re/blackshark-v3-updater.md`.

**Confirmed on real hardware 2026-07-24** (see `docs/hardware-notes.md`): `razerfw
check` reads the BlackShark's firmware as `1.0` **unprivileged** via the sysfs
source (the node is now group-readable) — no `sudo`. The D-Bus source returns
`None` (the flapping wireless headset still doesn't register over D-Bus). The
**direct Kraken read times out** — the bound, polling `razerkraken` kernel driver
consumes the input report — so it stays the last-resort fallback and the cascade
delivers via sysfs with no regression. Battery `charge_level` confirmed 0–255.
`tools/probe_transaction_id.py` was retired (its standard-protocol premise is
disproven by the real Kraken protocol).

Not implemented (phase 3): `KrakenDriver.enter_bootloader/flash/verify/reset`; any
real flash; the daemon-managed stop→flash→restart *with a write*; the dynamic
golden-trace **capture** (tooling exists; the one-shot flash capture is Part 3) +
`ReplayTransport` (3b); reproducing the resource extraction inside razerfw's Python
`extract`/flash path (3b — the C# `tools/extract-resources` does it for indexing
now); a udev rule for the hidraw/sysfs read.

Next: **phase 3 (flashing)**, split into two cycles. **Phase 3a** (RE — capture
the Airoha flash protocol + Ghidra, golden traces, index completion; razerfw
writes nothing) is designed and approved:
`docs/superpowers/specs/2026-07-25-razerfw-phase3a-flash-protocol-re-design.md`.
Plan: `docs/superpowers/plans/2026-07-25-razerfw-phase3a-flash-protocol-re.md`.
**Phase 3a in progress — offline work done (Parts 1–2):** `ParseFWFile` RE'd +
resource images reproduced/hashed (`tools/extract-resources`), the `1532:0576`
index completed with the three resource blobs, the blob-source schema + extract
guard landed, and the golden-trace tooling (`transport/golden_trace.py` schema/
scrubber/loader/firmware-free guard, `tools/scrub_capture.py`, and the
`tests/fixtures/` guard) is built and end-to-end-verified on synthetic data.
**Remaining (Parts 3–6):** the one-shot `1.0→1.3.3` capture is **blocked — it needs
bare-metal Windows.** VirtualBox/qemu USB passthrough and Wine all failed to get
Razer's Airoha updater to detect/handshake the device; the flash must run on real
Windows, captured with **USBPcap**, then distilled here (Part 4). See
`docs/re/blackshark-v3-usb-capture.md`. Also remaining: Ghidra +
`docs/re/blackshark-v3-flash-protocol.md`, and the close-out (bootloader PIDs,
version scheme, this file). Ghidra static RE can proceed without the capture but is
most effective once the capture anchors it. **Phase 3b** (the flasher:
enter_bootloader/flash/verify/reset, ReplayTransport byte-for-byte validation,
safety/recovery wiring; and the real flash, not expected on this device) comes
after, specced against the phase-3a golden trace + protocol doc.

Handy: the official updater is already cached at `~/.cache/razerfw/updater.exe`
(sha256 `998f5f91…`), so phase-3a work can re-extract from there without a
33 MB re-download.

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

## Hardware context

The only Razer device available for development is a **Razer BlackShark V3 Pro**,
a wireless headset. It presents **two different USB product IDs depending on
connection mode**, and switches between them live as the cable is plugged/unplugged:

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
- Wireless headsets typically carry **two** firmware images (headset + dongle).
- **It is the maintainer's daily-driver audio device. There is no sacrificial
  test unit.** Assume any write to it is high-stakes.

Corollary: prefer designs that are developable and testable *without* writing to
hardware. Never run a command that writes to the device without explicit
per-instance confirmation.

## Environment notes

- Present: `python3`, `cargo`/`rustc`, `7z`, `innoextract`, `tshark`, `qemu`,
  `wine`, `fwupdmgr` (2.1.6), and now `dotnet` (10) + `ilspycmd` (used for the
  phase-2 updater decompile).
- Missing, needed later: `dfu-util` (phase 3, only if a DFU path turns up).
- OpenRazer's `firmware_version` sysfs node is now **readable unprivileged** on
  this machine (`razerfw check` reads `1.0` without sudo) — the constraint-6
  cascade uses it as its middle source. D-Bus is still preferred (needs no
  elevation) but returns `None` here because the flapping wireless headset never
  registers over D-Bus.
- `fwupdmgr get-devices` reports zero Razer devices. Expected — that's the gap.

## Open questions

Keep this list current. Answering these changes the design.

- **Does the Razer bootloader present a standard USB DFU interface** (class
  `0xFE`, subclass `0x01`) or a proprietary HID protocol? Answerable with
  `lsusb -v` against a device in bootloader mode. If DFU, the flashing layer
  shrinks dramatically. **Highest-leverage unknown.** (RE leans proprietary: the
  BlackShark V3 Pro is an **Airoha** chipset and the flash protocol lives in
  native Airoha DLLs — see `docs/re/blackshark-v3-updater.md` — but bootloader
  mode hasn't been observed directly.)
- What USB PID does the BlackShark V3 Pro present in bootloader mode?
  (`bootloader_usb_id` is `null` in the index.)
- **Is OpenRazer's 2-byte EEPROM (`0x0030`) firmware read the same version the
  updater compares against?** The device reads `1.0`; the updater targets `1.3.3`
  (3-part). `check` reports outdated (the safe direction), but the schemes may not
  be identical — resolvable by the phase-3 dynamic capture or a flash + re-read.
  See the version-scheme caveat in the RE doc and `docs/known-issues.md`.

**Answered:** Razer's updater for this family is **managed .NET** (decompiled with
`ilspycmd`) orchestrating **native Airoha** flash libraries — see the RE doc.

## Conventions

- Python, CLI-first. Core logic lives in importable modules; `cli/` is a thin
  layer over them so everything is testable without spawning a process.
- One module per device family under `drivers/`, implementing the `RazerDriver`
  ABC. Adding hardware support should mean one new module plus one index entry
  and no other changes. If it doesn't, the abstraction is wrong.
- Tests do not require hardware. Recorded usbmon captures are committed as
  fixtures and replayed through a mock transport.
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
