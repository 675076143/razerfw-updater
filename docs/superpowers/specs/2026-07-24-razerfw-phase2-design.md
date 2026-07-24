# razerfw Phase 2 — RE Loop, Read-Path Completion, and No-Write Flash Scaffolding

**Date:** 2026-07-24
**Status:** Approved design, ready for implementation planning
**Parent spec:** `2026-07-24-razer-firmware-updater-design.md` (§Phasing, §Reverse-engineering method, §Safety)

## Relationship to the master phasing

The master spec splits the work after `check` into two plans:

- **Master phase 2** — the RE loop: `fetch`/`extract`, decompilation, VM capture,
  golden traces. No writes to hardware.
- **Master phase 3** — flashing: `update`/`recover`, the safety gates, and the
  first real `KrakenDriver.flash()`. Writes.

This document scopes **one implementation plan** that delivers master phase 2 in
full *plus every protocol-independent piece of master phase 3 that can be built
and tested without ever writing to hardware.* It deliberately stops short of:

- any real flash of the device,
- the `KrakenDriver.flash()`/`enter_bootloader()`/`verify()`/`reset()`
  implementations (they remain `NotImplementedError`, and a test pins that), and
- dynamic golden-trace capture (which inherently requires a real flash).

Those three are the content of a **later phase-3 plan**, written *after* the
static decompilation here reveals the flash protocol. The master spec's reason
for the split holds: "phase 2's findings will change phase 3's design in ways
that cannot be specified up front."

## Goals

1. **Finish the read path.** Reads become fully layered and no longer *depend* on
   OpenRazer for the one device we own.
2. **Build the firmware-acquisition path** (`fetch` + `extract`) with its safety
   gates, ending in a real, working `razerfw extract`.
3. **Build all protocol-independent write-path machinery** — preflight safety
   gates, OpenRazer daemon lifecycle, and `update`/`recover` command skeletons —
   validated end-to-end in a `--dry-run` that never writes.
4. **Reverse-engineer the flash protocol statically** and record it as the
   primary input to the phase-3 flash plan.
5. **Land a real firmware index entry** for the BlackShark V3 Pro, produced as an
   output of (2) and (4).

### Non-goals

- Writing firmware to any device.
- Implementing the Kraken *flash* state machine.
- Dynamic (VM/usbmon) capture — deferred to phase 3, where a real flash is on the
  table anyway and the trace is captured once as the final confidence step.
- A Python D-Bus binding dependency (see §Read path).

## Non-negotiable constraints (restated; these govern every task)

From CLAUDE.md and the master spec §Safety. The write-path scaffolding is being
built here, so these are now *live*, not future:

1. **Never commit firmware blobs or extracted `.exe` contents.** Downloaded and
   cached outside the repo (`~/.cache/razerfw`); `.gitignore` already excludes
   `*.exe`/`*.bin`/`*.img`.
2. **No flag skips checksum verification.** Not `--force`, not `--allow-untested`,
   not anything. `--allow-untested` relaxes the *trust tier*, never the checksum.
3. **Never write (or, here, extract as verified) a blob whose sha256 is absent
   from the index.**
4. **No auto-update, no daemon, no background service.** One-shot, user-initiated.
5. **`check` stays read-only and does no network I/O.** `fetch`/`extract`/`update`
   are the only commands allowed to touch the network, and only `update` (phase 3)
   touches the device. The new D-Bus read source does *not* breach this: `busctl`
   is local IPC over the session bus, not network I/O, and the call is read-only.
6. **OpenRazer cooperation.** Reads cooperate (D-Bus → sysfs); writes manage the
   daemon lifecycle. Degrade gracefully when OpenRazer is absent.

## Architecture

Dependency direction is unchanged and strictly one-way:
`cli → core → {drivers, index, fetch} → transport`, with `openrazer/` a
best-effort cooperation layer that `core` consults. Nothing in `transport`
imports upward.

New modules in **bold**, additions marked `+`:

```
transport/
  report.py             (unchanged) standard 90-byte report
  kraken_report.py   ** custom razer_kraken_request_report framing (37-byte output report)
  base.py               + Transport gains send_output_report / read_input_report
  hidraw.py             + output-write (os.write) + timed input-read (select+os.read)
                          — the Kraken read is output+input reports, not feature ioctls
drivers/
  kraken.py             + read_version() via the direct Kraken protocol (real read)
openrazer/
  sysfs.py              + battery_from_sysfs (charge_level) beside firmware_from_sysfs
  dbus.py            ** getFirmware via `busctl --json=short` subprocess, best-effort
  daemon.py          ** OpenRazer daemon stop/start/status via systemctl, injectable runner
index/
  schema.py             + known-issue #1 fix (present-but-null → missing, not "None")
  devices.yaml          + a real firmware release for 1532:0576 (output of fetch+extract+RE)
fetch/                ** new layer, no device I/O
  download.py        ** stream official .exe → incremental sha256 → cache
  extract.py         ** shell out to 7z / innoextract → locate blob → verify blob sha256
  errors.py          ** FetchError / ChecksumMismatch / ExtractError
core/
  preflight.py       ** safety gates as pure, individually-tested predicates
  session.py            + D-Bus source ahead of sysfs in read_version_layered
                          (D-Bus → sysfs → direct); update/recover orchestration
                          (dry-run terminal)
  version.py            + render fix so hardware reads and index entries display alike (#2)
cli/
  main.py               + extract (real); update / recover (--dry-run only)
```

**External-process discipline.** Every shell-out — `busctl`, `7z`,
`innoextract`, `systemctl` — goes through a small injectable *runner* seam
(a callable returning captured output / exit status). Tests inject a fake and
assert on the *arguments we would run* and parse *canned output*; no test ever
spawns a real process, exactly mirroring how `FakeTransport` lets the driver
layer be tested without hardware.

## Component designs

### 1. Read path completion

`core.session.read_version_layered` becomes a **three-source cascade**, each
source best-effort — it either returns a `Version` or signals "can't help"
(returns `None` / raises an internal error the cascade catches) so the next
source runs. The order is fixed by **constraint 6**: cooperate with OpenRazer
first (D-Bus, then its sysfs node) *before* any direct hidraw read.

1. **D-Bus `getFirmware`** (`openrazer/dbus.py`). Shells out to `busctl`:
   - `busctl --user --json=short call org.razer /org/razer razer.devices getDevices`
     enumerates device serials (JSON `{"type":"as","data":[[serials]]}`), then
     `busctl --user --json=short call org.razer /org/razer/device/<serial> razer.device.misc getFirmware`
     returns the version string (JSON `{"type":"s","data":["v1.0"]}`), parsed with
     stdlib `json`.
   - **Correlation is unprivileged-safe only for a single device.** OpenRazer
     exposes no VID/PID over D-Bus, and its `getFirmware` merely re-reads the same
     root-gated `firmware_version` node the daemon can see but an unprivileged user
     cannot — which is precisely the value of the D-Bus route (no elevation). So
     the source uses the D-Bus firmware **only when `getDevices` returns exactly one
     serial**; with several it returns `None` and the cascade falls to the sysfs
     source, which is per-hidraw-node precise. The multi-device gap is documented.
   - Best-effort: `busctl` missing, daemon down, wrong bus (e.g. under `sudo`),
     no/ambiguous devices, or unparseable output all yield `None`.
   - **Not validatable on the dev machine now** (daemon inactive, historically
     reports 0 devices for the flapping wireless headset), so it is **mock-tested
     this phase** against real `busctl --json=short` output shapes; the exact
     `org.razer` interface/method strings (`razer.devices.getDevices` → `as`,
     `razer.device.misc.getFirmware` → `s`, verified against OpenRazer's source)
     are re-confirmed with `busctl introspect` when the daemon registers a device.

2. **OpenRazer sysfs** (`firmware_from_sysfs`, unchanged) — the kernel
   `firmware_version` node, readable with `openrazer` group membership.

3. **Direct device read** (`read_version_over_hidraw`, driver-dispatched). For the
   Kraken family this now uses the **real** protocol (see below), so it reads the
   BlackShark directly with no OpenRazer involvement; for families that speak the
   standard report it uses the existing feature-report read. This is the fallback
   that satisfies "never *require* OpenRazer to read a device we can talk to
   directly" — it runs only when OpenRazer cannot help.

**Direct Kraken protocol** (`drivers/kraken.py` + `transport/kraken_report.py`).
`KrakenDriver.read_version()` is rewritten to OpenRazer's
`razer_kraken_request_report` (verified against `razerkraken_driver.c`): a 37-byte
**output** report `report_id=0x04, destination=0x20, length=0x02, addr=0x0030`,
sent via SET_REPORT; then a **25 ms delay**; then the response arrives as an
**input** report whose bytes `[1]`/`[2]` are the BCD version. This is a different
transport mechanism than our feature-report ioctls, so the transport gains
output-write + timed input-read (see §Architecture). The two response bytes are
rendered `f"{b1:x}.{b2:x}"` — matching OpenRazer's `"v%x.%x"` exactly, and safe
because valid BCD never has a nibble ≥ 0xA (sidestepping the sysfs-source
hex-letter limitation in `docs/known-issues.md`). For `v1.0`: `0x01,0x00` → `"1.0"`.

**The one on-hardware action this phase is read-only:** validating the direct
Kraken read by calling `KrakenDriver` against the BlackShark and confirming it
agrees with phase 1's sysfs read of `v1.0`. Because the cascade prefers OpenRazer,
this validation calls the driver directly rather than relying on the cascade
reaching source 3; and if the input-report mechanism needs tuning on this device,
the cascade still degrades to sysfs, so there is no functional regression.

### 2. `fetch` — download + verify

`fetch/download.py` streams the official updater over HTTPS with stdlib
`urllib.request` (no new dependency), hashing incrementally, into
`~/.cache/razerfw/<sha256>.exe`. On completion it compares against the index's
`.exe` sha256 and **hard-fails on mismatch — there is no override flag**
(constraint 2). A cache hit whose on-disk hash still matches skips the download.
Firmware is never written inside the repo (constraint 1).

### 3. `extract` — unpack + verify blob

`fetch/extract.py` unpacks the cached SFX by shelling out to `7z x` (with
`innoextract` as the Inno-Setup fallback), into a cache subdirectory. For each
`Blob` in the index entry it locates the file at the blob's `path` and verifies
its sha256, **refusing any blob whose sha256 is absent from the index**
(constraint 3). `razerfw extract <selector>` is a **real, working, device-free**
command: it prints the verified blob paths and their roles. This is the bulk of
the reverse-engineering loop at zero hardware risk.

**Known-issue #1 is fixed as part of this work:** `index/schema.py`'s
`_require_str` must treat a present-but-`None` value as missing rather than
coercing it to the string `"None"`, because a `sha256` of `"None"` would fail
every comparison here with a message far from the real cause.

### 4. Preflight safety gates

`core/preflight.py` expresses each master-spec §Safety gate as a small pure
predicate over injected state (never reading global system state directly, so
each is unit-testable):

| Gate | Rule |
|---|---|
| Checksum | `.exe` and every blob sha256 verified; **no override** |
| Battery | block if `charge_level` < 50%; **not-applicable** when unreadable (per spec) |
| USB cable | for devices with a wireless link, block unless on the USB-cable PID |
| Trust | `trust: untested` requires explicit `--allow-untested` (never relaxes checksum) |
| Lockfile | refuse a second concurrent razerfw process |
| Confirmation | interactive; prints the version delta and the brick warning |

Battery reads via a new best-effort `battery_from_sysfs` (`charge_level`),
mirroring `firmware_from_sysfs`; the raw value is scaled to a percentage per
OpenRazer's convention, which the implementation confirms by reading the node
(it is root-gated, so this is verified during the task, not asserted here). A
future Kraken-protocol battery read can slot in without changing the gate.

### 5. OpenRazer daemon lifecycle

`openrazer/daemon.py` provides `status()`, `stop()`, `start()` over `systemctl`
(user unit `openrazer-daemon`), through the injectable runner. Phase 3's `update`
will `stop → flash → start`; this phase builds and tests the manager and exercises
the real stop/restart inside the dry-run (system state only — it does not write
device firmware, and OpenRazer governs lighting/DPI, not the USB-Audio path, so
briefly stopping it does not interrupt audio).

### 6. `update` / `recover` — dry-run only

Both commands are wired end-to-end **except the write**:

```
detect → resolve → preflight gates → fetch → extract →
  (daemon stop) → CONFIRM → [flash] → (daemon restart) → re-read
```

Invoked with `--dry-run` they run every step that is safe — detection, the
layered read, battery/USB-cable checks, download, extract, checksum, the daemon
stop/restart, and the confirmation prompt — then, at the `[flash]` boundary,
print **"all preflight gates passed; firmware flashing arrives in phase 3"** and
exit cleanly. Without `--dry-run` the command refuses with the same message
(there is no code path that writes). `RazerDriver.flash()` et al. stay
`NotImplementedError`; a test asserts they remain unimplemented so this phase
cannot accidentally grow a flash path.

`recover` shares the pipeline but targets a device already in bootloader mode
(re-drives from the flash step); this phase it likewise dry-runs to the boundary.

### 7. Index — a real firmware release

Decision A: land a **real** `firmware:` entry for `1532:0576`. It is an *output*
of §2/§3/§8, not an independent input:

- `url` + `.exe` `sha256` come from locating and verifying Razer's official
  BlackShark V3 Pro updater (RZ04-05410x family).
- `version`, blob `path`s and blob `sha256`s come from actually extracting and
  decompiling that updater.
- `trust` stays `untested` — nobody has flashed with razerfw (constraint: never
  raise a trust tier without evidence).

The wireless PID `1532:0577` keeps `firmware: []` and a note that flashing happens
over the USB PID. If Razer's download genuinely cannot be located or verified,
the fallback is documented: keep `firmware: []`, ship `extract` validated against
a committed **synthetic** fixture archive, and record why in `docs/known-issues.md`.

Landing the first real release triggers **known-issue #2** (a 2-component hardware
read like `1.0` shown beside a 3-component index entry like `1.0.0` reads as a
mismatch to a human though the tool compares them equal). Fixed by rendering both
sides through a single `str(Version)` formatter in the table.

### 8. Static reverse engineering (the deliverable)

Install `dotnet` + `ilspycmd` (documented environment step; currently missing).
`7z x` the SFX, classify managed-vs-native, and decompile the flashing state
machine. Produce **`docs/re/blackshark-v3-updater.md`** capturing:

- managed (.NET, `ilspycmd`) vs native (Ghidra) — expected .NET per the master
  spec's precedent (`ViperV2ProFWU`);
- the exact command/report sequence the updater issues to flash;
- **whether the bootloader presents a standard USB DFU interface (class `0xFE`,
  subclass `0x01`) or a proprietary HID protocol** — the master spec's
  highest-leverage open question; a DFU answer shrinks the phase-3 flash layer
  dramatically;
- the bootloader-mode PID (fills `bootloader_usb_id`, currently `null`);
- the two-image (headset + dongle) split and flash ordering.

No code depends on this document, so it cannot block the deterministic work; it
is the primary input to the phase-3 flash plan.

## Testing

Everything below runs in CI with zero hardware:

- **Kraken report framing** — field offsets, the SET/GET pairing, the 25 ms delay
  recorded by `FakeTransport`, decimal rendering from raw bytes.
- **D-Bus source** — parse real `busctl --json=short` output shapes via an
  injected fake runner; serial-matching; every best-effort failure → `None`.
- **fetch** — download against a `http.server` serving a fixture file; checksum
  match, mismatch (hard fail), and cache-hit paths.
- **extract** — against a committed **synthetic** SFX fixture (a tiny archive
  containing a non-firmware fake blob); blob location, per-blob sha256 verify,
  and the "sha256 absent from index" refusal.
- **preflight** — each gate in isolation: battery below/at/above threshold and
  unreadable; wrong-PID USB-cable block; untested-trust gating; lockfile
  contention; checksum has no bypass.
- **daemon** — stop/start/status argument construction and output parsing via the
  fake runner.
- **dry-run** — `update`/`recover` drive the whole pipeline with fakes and stop
  at the flash boundary; a test pins that the flash methods still raise
  `NotImplementedError`.
- **schema/version** — the two known-issue regressions.

**One manual, read-only hardware check:** the direct-Kraken read of the BlackShark
returns a version agreeing with sysfs (`v1.0`). Documented in
`docs/hardware-notes.md`. Total test count should land well above the current 134.

## Sequencing

The deterministic, hardware-free work is the bulk and proceeds without waiting on
the RE:

1. Known-issue #1 fix + Kraken report framing + direct-Kraken read (read path).
2. D-Bus source; `battery_from_sysfs`; three-source layering (D-Bus → sysfs → direct).
3. `fetch` then `extract` (real command).
4. Preflight gates; daemon lifecycle.
5. `update`/`recover` dry-run wiring; flash-still-unimplemented pin.

In parallel, an early **investigation task**: download + `7z x` + decompile the
real updater → `docs/re/blackshark-v3-updater.md`. Its outputs feed the **real
index entry** (§7) and known-issue #2's fix, which land once extraction has run.

The single on-hardware step (direct-Kraken read validation) happens whenever
convenient; it gates nothing.

## Explicitly deferred to phase 3

- `KrakenDriver.enter_bootloader()/flash()/verify()/reset()`.
- Any real flash; the daemon-managed `stop → flash → restart` *with an actual
  write*.
- Dynamic golden-trace capture (VM + usbmon/tshark) and the `ReplayTransport`
  regression harness — captured with the first real flash.
- `dfu-util` install and a DFU flash path (only if the RE finds standard DFU).
- A udev rule dropping `sudo` for the OpenRazer sysfs/hidraw reads.
- Real-daemon validation of the D-Bus source.

## Open questions / risks

- **Can the official updater be located and verified?** Decision A depends on it;
  the documented fixture-only fallback keeps the plan shippable if not.
- **Bootloader = DFU or proprietary HID?** Unresolved until the decompilation (or
  a phase-3 bootloader-mode `lsusb -v`); it reshapes phase 3, not this plan.
- **busctl session-bus reachability under `sudo`.** Accepted: the cascade falls
  through to the Kraken/sysfs sources; not a busctl-specific weakness.
- **Wireless-headset D-Bus flapping.** Known; it is exactly why the D-Bus source
  is best-effort and mock-tested here rather than validated on hardware.
