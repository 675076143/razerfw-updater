# razerfw Phase 3a′ — Mouse Family Support + Static Flash-Protocol RE

**Date:** 2026-08-06
**Status:** Approved design, ready for implementation planning
**Parent spec:** `2026-07-24-razer-firmware-updater-design.md`
**Supersedes (in part):** `2026-07-25-razerfw-phase3a-flash-protocol-re-design.md` —
its Part 3 (dynamic USB capture) is **blocked permanently**, not deferred; this
spec replaces it.

## Why this spec exists

Phase 3a assumed a dynamic USB capture of Razer's official updater would be the
ground truth for the flash protocol. That assumption is dead:

- The capture requires **bare-metal Windows** (VirtualBox, qemu/KVM, and Wine all
  failed to get the Airoha updater to detect the headset — see
  `docs/re/blackshark-v3-usb-capture.md`).
- **No Windows machine is available to the maintainer**, and none is coming.

At the same time the hardware situation improved: a **Razer DeathAdder V2 X
HyperSpeed** (`1532:009c`) arrived as a dedicated test device — the project's
first non-daily-driver Razer hardware, and a member of a completely different
device family (standard-protocol mouse, not Airoha headset).

So this cycle pivots: **static RE becomes the only ground truth**, and the mouse
becomes the second supported family. razerfw still writes nothing to hardware.

## Facts established before writing this spec (2026-08-06)

Measured on the live machine, not assumed:

| Fact | Value |
|---|---|
| Device present | `1532:009c` — the **HyperSpeed dongle/receiver** (the mouse is AA-powered, no USB port) |
| hidraw nodes | five; control node is `0003:1532:009C.000F` → `/dev/hidraw6` |
| Access | `/dev/hidraw6` opens **read-write unprivileged** via a uaccess ACL — no sudo, no udev rule |
| Kernel driver | OpenRazer `razermouse` bound (3.12.1) |
| OpenRazer D-Bus | **registers** (serial `632533H22502848`); `getFirmware` → **`v1.0`** |
| OpenRazer sysfs | `firmware_version` = `v1.0`, readable unprivileged |
| Protocol | **standard 90-byte report**, `razer_chroma_standard_get_firmware_version`, **transaction id `0x1f`** (from `razermouse_driver.c`) |
| `razerfw check` today | `unknown device` — no index entry, no driver |
| Official updater | **v1.02.00_r2** (2025-07-09), `rzr.to/ksj3q1` → `https://dl.razerzone.com/drivers/DeathAdderV2XHyperSpeed/win/D56D9059862EEB8B933A9483B9E21E76/DeathAdderV2XHyperSpeed_009C009D_FirmwareUpdater_v1.02.00_r2.exe` |
| Vendor flash flow | two-stage: dongle over USB, then the **mouse over Bluetooth** pairing |
| `009D` | unknown to OpenRazer; presumed the mouse's Bluetooth-mode PID |
| Prior art | `kleborgn/ViperV2ProFWU` — full **C# source** of a Razer *mouse* updater, P/Invoking **`FWUpdaterDLL.dll`** |
| RE target size | BlackShark's `FWUpdaterDLL.dll`: **38,912 B**, PE32+ x86-64, sha256 `f344bcfa18871123fea9d9fb3cceb20ebca1eee4d9c551223183e18d6888d2f9` |

The two findings that make this cycle viable: the mouse speaks a protocol
OpenRazer has already documented, and **Razer ships the same `FWUpdaterDLL.dll`
in both the mouse and headset updaters** — with an open-source C# caller that
narrates how to drive it.

## Locked decisions

1. **Risk posture: probe, but stop at bootloader.** Read-only device I/O is
   permitted this cycle. Bootloader entry, erase, write, and reset are not — and
   no code capable of sending them lands.
2. **Scope: both halves** — `check` support for the mouse *and* the re-aimed RE.
3. **No Wine.** The Wine path is not retried, even with the (simpler) mouse
   updater. Static RE is the only ground truth.
4. **RE depth: byte-level, gaps flagged.** Aim for exact on-wire bytes; where the
   DLL resists, record the gap explicitly with a confidence label rather than
   guessing.

## Non-negotiable constraints

Unchanged from CLAUDE.md (1 — no committed firmware or `.exe` contents; 2 — no
checksum bypass; 3 — never write an unindexed blob; 4 — no daemon/auto-update;
5 — `check` is read-only and network-free; 6 — OpenRazer cooperation). One is
sharpened by the new hardware:

**The recovery path is gone.** Every prior document names "run Razer's updater on
Windows" as the last resort for a device stranded in bootloader mode. With no
Windows, a stranded device stays stranded. This is the reason bootloader entry is
out of scope for a cycle that cannot yet prove the flash protocol.

## Component 1 — `check` support for `1532:009c`

**New driver: `drivers/standard.py` → `StandardDriver`.**

Implements `read_version()` over the existing 90-byte framing in
`transport/report.py` (`command_class 0x00`, `command 0x81`), with the
transaction id supplied by the index entry rather than hardcoded. `flash()`,
`enter_bootloader()`, `verify()`, and `reset()` raise `NotImplementedError`,
pinned by a test — the same shape `KrakenDriver` already has.

It is deliberately **not** a per-model driver. OpenRazer's kernel table shows the
standard-protocol families (mice, keyboards, most non-Kraken devices) differ only
by transaction id — `0x1f`, `0x3f`, `0xff`. Modelling that as index data rather
than code means **the next standard-protocol device is an index entry with zero
code changes**, which is a stronger version of the master spec's reusability seam
("one module + one index entry"). `KrakenDriver` remains the exception it always
was: a genuinely different report format.

**Index schema addition.** An optional `transaction_id` field on a device entry,
required when `driver: standard`, parsed as a hex byte string (`"0x1f"`).
Existing entries are unaffected; the loader rejects an entry that names the
`standard` driver without one.

**Index entry.**

```yaml
- name: "Razer DeathAdder V2 X HyperSpeed"
  usb_id: "1532:009c"
  driver: standard
  transaction_id: "0x1f"
  trust: untested
  bootloader_usb_id: null
  flash_usb_id: null          # no proven flash path; see notes
  firmware:
    - version: "1.02.00"
      url: "https://dl.razerzone.com/drivers/DeathAdderV2XHyperSpeed/win/D56D9059862EEB8B933A9483B9E21E76/DeathAdderV2XHyperSpeed_009C009D_FirmwareUpdater_v1.02.00_r2.exe"
      sha256: "…"             # of the .exe as Razer ships it; computed during implementation
      blobs: […]              # image roles + sha256s, from Component 2
```

`flash_usb_id` stays `null` because the vendor flow flashes the dongle over USB
*and* the mouse over Bluetooth; claiming a single flash PID would be a lie the
preflight gate would later act on.

**Hardware validation (read-only).** Confirm `detect_devices()` selects the
control node out of the five hidraw nodes, and that the **direct hidraw read
agrees with the D-Bus read (`v1.0`)**. That would be the first device on which
all three cascade sources (D-Bus, sysfs, direct) are exercised and agree —
constraint 6's cascade has never been fully validated before, because the headset
fails two of the three.

## Component 2 — Acquisition and managed-layer RE (no device I/O)

Reuse the phase-2 path: download the updater with hard sha256 verification, cache
it outside the repo, unpack the SFX, and decompile the managed layer with
`ilspycmd` — exactly the method that worked on the BlackShark.

Deliverables:

- **Where the mouse firmware images live** — shipped `.bin` files, or generated
  at runtime from `.resources` like the headset's `ParseFWFile`. The headset case
  proved shipped files can be stale leftovers; the same trap is assumed here
  until disproved.
- **Image sha256s in the index `blobs`**, using the existing `source: sfx |
  resource` distinction. Firmware is hashed, never committed.
- **Metadata**: the target version string(s), what `009D` is, and whether the
  updater flashes one image or two (dongle + mouse).
- Findings recorded in **`docs/re/deathadder-v2-x-updater.md`**, mirroring the
  BlackShark RE doc.

**Recorded, not solved:** the device reads `v1.0` while the updater targets
`1.02.00`. This is the same version-scheme question already open for the headset,
so `check` will report **outdated** — the safe direction, which surfaces an
update and never hides one.

## Component 3 — Ghidra static RE → the protocol document

Install Ghidra (and a JDK; neither is present). Import `FWUpdaterDLL.dll` from
the mouse updater and **hash-compare it against the BlackShark's copy**. If they
match, one RE pass documents the flash core for **both** families and reframes
the Airoha DLLs as merely the headset's chipset-specific layer.

The RE is not blind. `ViperV2ProFWU` supplies the exported signatures and the
vendor's call order:

```
GetBootloaderHandle(vid, pid, bcdpid, blver)    EnterPS4Bootloader(handle, featurelen, protocolver)
GetDevPIDInBootloader(handle, blver)            DFUErase(handle, startaddr, endaddr)
GetFWVersion(handle, fwver, devtype)            DFUWrite(handle, datasize, startaddr, delaytime, data)
GetBLFWVERInBootloader(handle, blver, fwver)    DFUVerify(handle, datasize, startaddr, delaytime, data)
```

Ghidra's job therefore narrows to a single question per export: **what bytes does
it put on the wire.**

**Deliverable: `docs/re/razer-mouse-flash-protocol.md`**, answering:

- bootloader entry sequence and the **bootloader-mode PID**;
- **DFU vs proprietary** — the C# uses `WinUSB_ControlOut` alongside HID feature
  reports, suggesting the bootloader is a **vendor-class WinUSB** device rather
  than HID or standard USB DFU;
- erase/write/verify command framing, chunk size, and address layout;
- verify/CRC scheme;
- how the vendor reads the device version (settling `v1.0` vs `1.02.00`);
- re-enumeration behaviour and timing.

Every section carries a **confidence label**, and anything the DLL will not give
up is written as an **explicit gap**, never a guess. No firmware bytes; hashes and
structure only.

## Safety

- **Permitted on hardware:** read-only feature-report round trips (firmware
  version, serial, device mode) on the control node, and stopping/starting the
  OpenRazer daemon via `openrazer/daemon.py` to test contention.
- **Forbidden:** bootloader entry, erase, write, reset — enforced structurally.
  `StandardDriver`'s flash methods raise `NotImplementedError` and a test pins
  that, so no code path exists that could send them.
- **No firmware committed**; the updater and its extraction stay in
  `~/.cache/razerfw`, outside the repo.

## Testing

CI-safe, zero hardware:

- `StandardDriver` framing and version parsing, **parameterised over transaction
  id**, including the response-status and checksum failure paths.
- Index schema: `transaction_id` round-trips; an entry naming `driver: standard`
  without one is rejected; the shipped index loads.
- Registry maps `standard` → `StandardDriver`.
- The flash methods raise `NotImplementedError` (the safety pin).
- The existing 197 tests stay green.

Hardware validation is a **manual read-only checklist**: `check` shows the mouse
with current and latest versions, and the direct read agrees with D-Bus and
sysfs.

## Close-out

- `CLAUDE.md` — new device and second family; the capture is **blocked
  permanently** and why; the no-Windows-means-no-recovery caveat; current state.
- `docs/hardware-notes.md` — a DeathAdder section with the table of facts above.
- `docs/known-issues.md` — the mouse version-scheme entry.
- The phase-3a spec/plan — status corrected to record Part 3 as blocked, with a
  pointer here.
- Cleanup note: `~/.cache/razerfw/win10.qcow2` is a **23 GB** leftover from the
  dead VM attempt and can be removed.

## Explicitly out of scope

Any flash; bootloader entry; `ReplayTransport`; a golden-trace fixture (no
capture is possible); the `009D`/Bluetooth path; and the BlackShark's Airoha
flash protocol, which stays where phase 3a left it.

The golden-trace tooling built in phase 3a Part 2 remains valid and unused —
it costs nothing to keep and unblocks instantly if a capture ever becomes
possible.

## Known limitation, stated plainly

Without a capture, the flash protocol can be **specified but never proven**. The
original design earned confidence through golden-trace replay — asserting our
bytes match the vendor's, packet for packet — and that oracle does not exist
anymore. Phase 3b would therefore implement against RE-only ground truth, on
devices with no recovery path.

This cycle's job is to make that gap **explicit and small**, not to pretend it is
closed. Whether phase 3b proceeds under that reduced confidence is a decision for
its own spec, informed by how many gaps this cycle's protocol document ends up
carrying.

## Open questions

- Is the mouse updater's `FWUpdaterDLL.dll` **byte-identical** to the headset's?
  Determines whether one RE pass covers both families.
- Is the bootloader a **WinUSB vendor-class** interface? If so, a future flasher
  needs raw USB control transfers (libusb / usbfs), not just hidraw — a
  structural input to phase 3b's transport layer.
- Can the **mouse** (as opposed to the dongle) be flashed from Linux at all, given
  the vendor flow uses Bluetooth for it?
- Does `check` need to distinguish the dongle's own firmware from the mouse's?
  The vendor updater tracks them separately.
