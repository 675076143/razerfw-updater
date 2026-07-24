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

**Phase 1 complete.** `razerfw check` detects Razer devices, reads firmware
versions over hidraw, compares against the bundled index, and flags devices
stranded in bootloader mode. Read-only, no network I/O. 119 tests, all passing
without hardware attached.

Implemented: `transport/` (report framing, hidraw ioctls, `FakeTransport`),
`drivers/` (`RazerDriver` ABC, registry, `kraken.read_version()`), `index/`
(schema+loader, resolver, shipped `devices.yaml`), `core/` (version, device,
sysfs detect, session/`run_check`), `cli/` (`check`). Read-only probe at
`tools/probe_transaction_id.py`.

Not implemented: everything a later phase covers — `fetch/` (download+extract),
and every `RazerDriver` method except `read_version()` (`enter_bootloader`,
`flash`, `verify`, `reset` raise `NotImplementedError`; a test pins that).

**Reads now cooperate with OpenRazer** (see constraint 6): `run_check`'s default
reader is `read_version_layered` — OpenRazer sysfs first, direct hidraw fallback.
Confirmed on real hardware 2026-07-24: `sudo razerfw check` read the BlackShark's
firmware as `1.0` via `razerfw.openrazer.sysfs`.

**Known hardware facts** (see `docs/hardware-notes.md`): the standard-protocol
transaction-ID probe returned `status 0x00` on every candidate — the Kraken/
BlackShark family uses a non-standard report (`razer_kraken_request_report`), so
`KrakenDriver` (standard protocol) cannot read it directly; OpenRazer does. The
sysfs node is root-gated here, so the read needed `sudo`.

Deferred, documented: the OpenRazer **D-Bus** source (`getFirmware`) — couldn't be
built/validated because the daemon reports 0 devices (the wireless headset
bind/unbind flaps and never registers); the **daemon stop/flash/restart**
lifecycle (phase 2 writes); a **direct Kraken protocol** implementation; and a udev
rule to drop the `sudo` requirement for the sysfs read.

Next: phase 2 (`extract`, decompile the Windows updater, VM capture, golden traces).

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
  `wine`, `fwupdmgr` (2.1.6).
- Missing, needed later: `dotnet` (for `ilspycmd`), `dfu-util`.
- The user is **not** in the `openrazer` group, so OpenRazer's sysfs attributes
  (`0440 root:openrazer`) are unreadable without sudo. Don't build on them.
- `fwupdmgr get-devices` reports zero Razer devices. Expected — that's the gap.

## Open questions

Keep this list current. Answering these changes the design.

- **Does the Razer bootloader present a standard USB DFU interface** (class
  `0xFE`, subclass `0x01`) or a proprietary HID protocol? Answerable with
  `lsusb -v` against a device in bootloader mode. If DFU, the flashing layer
  shrinks dramatically. **Highest-leverage unknown.**
- What USB PID does the BlackShark V3 Pro present in bootloader mode?
  (`bootloader_usb_id` is `null` in the index.)
- Are Razer's updaters for this device family managed .NET (decompilable) or
  native (Ghidra)?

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
