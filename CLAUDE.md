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

**Phase 2 complete. Phase 3a′ (mouse family + static flash-protocol RE)
complete. Phase 3b complete: D3 — a deliberate full flash — was taken by the
maintainer and executed by the operator on the Ornata V3 X on 2026-08-08, and
it succeeded.** This is razerfw's first successful firmware write to real
hardware: `DFUErase`, `DFUProgram` and `DFUVerify` all went out on the wire
for the first time and all worked, with zero retries, and the device now
reads back `2.01.00`. Full account: `docs/hardware-notes.md`, "The first
flash". **884 tests, all passing with no device attached** (657 at the time of
the flash; the contributor pipeline below added most of the rest, and the
Airoha RE cycle's two safety pins the last two).

Getting there took three prior runs, briefly (full detail in
`docs/hardware-notes.md`): a hidraw round-trip (2026-08-07,
`roundtrip-20260807-215943.md`) that entered the bootloader but found it
**endpoint-less and unreachable over hidraw** — Linux `usbhid` refuses to
bind a control-only HID device — and self-exited to the intact application
~5 minutes later, unharmed, settling that `EnterDeviceMode` sets no sticky
"update pending" state ("The D2 round-trip"); a read-only EP0 probe that
wire-confirmed the usbfs transport this forced ("The EP0 probe"); a usbfs
round-trip that sent the first DFU-mode commands, `identify` and `DFUExit`
("The usbfs round-trip"); and a second usbfs round-trip on 2026-08-08,
immediately before the flash, that re-confirmed all of it with nothing new
at stake ("A third round-trip").

**The usbfs/EP0 transport, wire-confirmed 2026-08-07 and used in the flash
above.** `transport/usbfs.py` sends the same 90-byte reports as EP0 control
transfers (`SET_REPORT` `0x21/0x09`, `GET_REPORT` `0xa1/0x01`, both `wValue
0x0300`) against `/dev/bus/usb/BBB/DDD`, which is how Windows drives
endpoint-less HID — required because the bootloader has no interrupt
endpoints and Linux `usbhid` refuses to bind it. `tools/ornata_ep0_probe.py
--detach` read the firmware version over hidraw and over EP0, 5/5 each,
**identical bytes**, so the ioctl numbers, `struct usbdevfs_ctrltransfer`
packing, `wValue` and the 90-byte framing were all observed before ever
touching the bootloader. Full account: `docs/hardware-notes.md`, "The EP0
probe". Things worth not rediscovering:

- **usbfs needs the interface claim even for a standard `GET_DESCRIPTOR`** —
  an open question until the probe; all three interfaces gave `EBUSY` without
  `--detach`. Irrelevant to the bootloader (no driver bound to detach), and it
  bites any tool using usbfs on a device Linux is already driving.
- **Two independent methods, one answer:** `declares_standard_control_report`
  over EP0 picked **interface 2**, the same interface hidraw detection picks
  from sysfs. Descriptor lengths cross-check exactly (if0 = 61, if1 = 159,
  if2 = 94 ↔ hidraw6/8/9).

- **The report-ID byte moves.** `HidrawTransport` prepends `0x00` and writes
  91; on the wire the id lives in `wValue` and the payload is the bare **90**.
  Both transports take the same 90 bytes from the driver, which is what lets
  `OrnataDriver` run over either. Mutation-tested.
- **`core/access.py` is the only place that chooses** — `open_transport` /
  `open_driver` / `verify_control_interface` / `read_control_descriptor`.
  `recover`, `update` and `roundtrip` no longer name a transport.
  `read_control_descriptor` is the **only** way to obtain an EP0-only device's
  report descriptor; `verify_control_interface` is built on it, so the flag and
  the bytes can never disagree.
- **`detect_devices` has a second sweep** (`_detect_endpointless`) over sysfs'
  USB tree for Razer devices with no hidraw node. Before it, `check` reported a
  bootloader-mode keyboard as **absent** — indistinguishable from unplugged.
  It is passive: it opens nothing, so a `usbfs` device is always
  `control_verified=False` out of detection, and one HID interface is recorded
  while several are not (that would be a guess). `verify_control_interface`
  settles the flag by fetching the report descriptor over EP0, where a caller
  is about to use the device anyway.
- **The fake bootloader now runs behind the real transport**
  (`usbfs_ioctl` in `tests/fakes/fake_bootloader.py`). The absence of exactly
  this is what let a wholly unreachable device coexist with 503 green tests.
- ⚠ **`roundtrip` must capture the bootloader's descriptor over EP0, not from
  sysfs** (fixed 2026-08-07). The bootloader has no hidraw node, so a sysfs
  sweep dumps every *other* device's descriptor, misses the only one that
  matters, and leaves a log that reads as complete — R1 dropped on the floor
  on the one run where it is answerable. `_capture_descriptors` now takes the
  device and a reader. Guarded by a test that fails if the capture silently
  falls back to the sweep.
- ⚠ **An unverified `usbfs` device means "nobody looked", not "it failed".**
  `roundtrip` used to log "recover would REFUSE this" off detection's passive
  flag — a false alarm at the most alarming moment of the run. It now calls
  `verify_control_interface` first (the same call `recover` makes) and
  distinguishes three outcomes: would accept / **would REFUSE** / **R1
  UNANSWERED**.

**The first DFU-mode commands ever sent reached the device on 2026-08-07**
(the usbfs round-trip, closed cleanly in 1.693 s, then re-confirmed
2026-08-08 in 1.689 s): `identify` (`0x10`/`0x80`, tid `0x00`) returned
`0x02a2`; `DFUExit` (`0x10`/`0x05`) **answered with `status 0x01` (BUSY)**
where the RE predicted silence, and the device exited correctly regardless —
now measured three times, 378/379/378 ms. Full account:
`docs/hardware-notes.md`, "The usbfs round-trip" and "A third round-trip".
Three things not to rediscover:

- ⭐ **R1′ is answered the good way: `recover` would accept the bootloader.**
  Its 22-byte descriptor wraps a vendor block **byte-identical** to the
  application interface 2's (`0600ff0902150025017508955ab101c0`), so
  `control_verified=True`. The recovery net exists.
- ⚠ **The EP0 capture was load-bearing on that run.** In bootloader mode the
  sysfs sweep listed hidraw0–5 and hidraw7 — the Ornata's own nodes were gone.
  A sysfs-only capture would have produced a complete-looking log with R1′
  unanswered and the entry spent for nothing.
- ⚠ **Never gate `DFUExit` on its status byte.** It answered BUSY on a
  *successful* exit. `exit_bootloader` deliberately bypasses `_dfu_transact`
  and judges by re-enumeration; a strict `status == 0x02` check would call a
  good exit a failure and invite a retry.

**Erase, program and verify were sent for the first time in the 2026-08-08
flash, and all three worked** — `DFUErase` in 206 ms, a 309-command program
walk and a 309-command verify walk, zero retries between them. All five DFU
rows are now wire-confirmed; none is RE-only any more. See the ledger below
and `docs/hardware-notes.md`, "The first flash" for the caveats — chiefly
that zero retries means the retry machinery and the recovery-from-failure
path were never actually exercised.

**Release scaffolding landed 2026-08-08 — but 0.1.0 is NOT released** (plan:
`docs/superpowers/plans/2026-08-08-first-public-release.md`, tasks 1–8 plus two
review rounds). The repo now has a GPLv2 `LICENSE`, complete PEP 621 + PEP 639
`pyproject.toml` metadata, `razerfw --version`, a stranger-facing README, a
flash-report issue template, `MANIFEST.in`, CI (test matrix 3.11/3.14 +
package job — there was **no** CI before), a PyPI trusted-publishing workflow
on `v*` tags, and AUR packaging (`packaging/aur/PKGBUILD` + sysusers, verified
with a real `makepkg` dry run). What is left is maintainer-manual and no agent
can do it: register the PyPI trusted publisher, create the `pypi` GitHub
environment, push `master` and the `v0.1.0` tag, `updpkgsums` to pin the real
tarball hash, publish to the AUR. ⚠ **And the GitHub repo is still private**,
which the README, the issue-template link and the README's
`raw.githubusercontent` `curl` line all assume it is not.

**The contributor pipeline landed 2026-08-09** (plan:
`docs/superpowers/plans/2026-08-08-contributor-pipeline.md`, 14 tasks; spec:
`docs/superpowers/specs/2026-08-08-contributor-pipeline-design.md`) — `razerfw
contribute`, `razerfw index verify`, a PR CI job that runs the latter against
Razer's CDN, and `CONTRIBUTING.md` with a PR template. Someone who owns a Razer
device razerfw has never seen can now produce a reviewable index entry without
reading the codebase, and CI can tell whether that entry still describes the
vendor's bytes. Detail under "Contributor pipeline" below. Verified end to end
on 2026-08-09: the full suite green with both oracles *running* rather than
skipping (7 and 3), and `razerfw index verify --network` reporting **0 findings
across all 4 entries** against the live CDN from a **cold** cache — 56 MB
actually downloaded, 3.8 s. Warm, it re-reads the cache and touches no socket,
so a green `--network` run proves nothing about the CDN unless you emptied the
cache first. Negative controls confirm the green is not vacuous: flipping one
hex digit of a pinned updater hash, and of a blob hash, each produced exactly
one `mismatch` finding and exit 3.

⚠ **This branch changes what an already-shipped command does: `recover` now
refuses any family whose flash protocol razerfw has not reversed.**
`supports_bootloader_entry` moved from `core/update.py` to
`drivers/registry.py` and **both** write commands now ask it, so `standard`
(the DeathAdder receiver) and `kraken` (the BlackShark) are refused by
`recover` exactly as they already were by `update`. Only `OrnataDriver`
overrides `enter_bootloader`, so today only `ornata` passes.

The gap it closes was reachable and *guided*: `update` refused those families,
`recover` did not, and `check` printed the `recover` command for any device it
found stranded on a bootloader PID. A DeathAdder receiver stranded in
`1532:110e` would therefore have been offered, and then given, a full
erase-and-rewrite driven by the **Ornata's** DFU commands — precisely the
"guessing at its bootloader" that `update`'s own refusal exists to prevent.
Gate on the **family**, never on the shape of the release: `kraken` only
happened to be saved by `select_usb_blob`'s multi-blob refusal, an accident of
the BlackShark's three images and not a rule.

**The accepted cost, stated plainly:** a stranded `standard` or `kraken` device
now has **no razerfw recovery path at all** until a driver for its family
exists — Razer's Windows updater is the only remaining route. That is the
intended trade (a device sitting in a bootloader is recoverable; a device
written with another family's DFU protocol may not be), but it is a real cost
paid by a real user at their worst moment, and `recover`'s refusal says so in
those words rather than reading as a bug.

⚠ **`check` cannot pre-empt that refusal, and its hint no longer pretends to**
(2026-08-09). Bootloader PIDs are shared — `1532:110e` is the Ornata's *and*
the DeathAdder receiver's — and only the bootloader's `identify` reply resolves
the family, which is device I/O constraint 5 forbids `check`. So the hint now
reads "It may be recoverable: try `razerfw recover <sel>`" followed by a shared
`_RECOVER_MAY_REFUSE` tail naming the reason and the cost of trying, at all
three sites that name `recover` to someone holding a stranded device (`check`,
`update`'s already-in-bootloader redirect, and `index verify --device`). Do not
"tidy" that back into a promise; it was one, and it was false for two of the
three indexed families.

⚠ **"There is no remaining task that does not require a maintainer decision"
stood in this spot twice and was wrong both times.** First because the write
path could not obtain an image for **any** device — every indexed blob is
`source: resource` and resource extraction lived only in a C# tool; found by
running `razerfw roundtrip`, the no-flag rehearsal, and fixed 2026-08-07.
**Constraint 7 was never the binding constraint; that was.** Then because an
entire first release was undone and unnoticed. Before writing it a third time,
run the rehearsal *and* walk the path a stranger takes.

⚠ **D1, D2 and now D3 have all been taken and executed.** D1 ("implement
everything, no device I/O") was approved 2026-08-07; D2 (the round-trip on
the Ornata only) was taken and executed the same evening
(`docs/ornata-d2-runbook.md`); **D3 (a deliberate full flash) was taken by
the maintainer and executed by the operator on 2026-08-08**
(`docs/ornata-d3-runbook.md`), and it succeeded. Every one of these was for
the operator at the keyboard, never an agent autonomously, and that does not
change for any future device or re-run. **This does not relax constraint 7**
— see the note next to it for what is and is not different now.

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
  31 ms, which covers the shorter tiers too, because waiting past a device's
  minimum costs latency, not correctness. Only a device needing *more* than 31 ms
  (Viper, Atheris) forces `_DELAY_S` to become per-device.
  ⚠ **This generosity turned out to be load-bearing, not merely tidy.** The
  Ornata V3 X needs **~2 ms**, not the 600 µs OpenRazer assigns every keyboard —
  measured by sweep, 2026-08-07. Had `_DELAY_S` been "optimised" to match
  OpenRazer's per-family tiers, razerfw would have inherited its `v0.0` bug. So
  read "keyboards are on 600 µs" as *what OpenRazer believes*, not as fact.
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
  sysfs attrs, from the descriptor alone — and it is also the interface Razer's
  own updater must use (only if2 declares a 91-byte Feature report; see Answered
  below). ⚠ OpenRazer nonetheless *sends* that keyboard's control transfers to a
  **different** interface (`report_index` 0x01 vs our if2), which is a live
  candidate cause of its `v0.0` reads.
- **Acquisition** (`fetch/`, no device I/O) — `download.py` streams the official
  `.exe` with hard sha256 verification (no override); `extract.py` unpacks the SFX
  and verifies each blob against the index. `razerfw extract` is a real command.
  **`dotnet_resources.py` + `assemble.py` rebuild the images from the updater's
  .NET `.resources` table** (2026-08-07), which is where every indexed blob
  actually comes from — no Razer updater ships a usable `.bin`. All three
  `BlobEncoding` layouts are implemented, ported from the C# `tools/extract-
  resources`; the `.resources` file is located by *content* (which one carries
  the blob's keys), so a new device needs no extra index field.
  ⚠ **`assemble.py` reproduces Razer's writer, it does not improve on it** —
  512-byte block buffering, `0` as a "not started" sentinel, and all. The index
  sha256 pins what Razer's code produces, so a tidier equivalent is a mismatch.
  ⚠ **`tests/fetch/test_shipped_index_hashes.py` was the project's only oracle;
  since 2026-08-09 there are two** — the drafter's,
  `tests/fetch/test_draft_oracle.py`, is the other (see "Contributor pipeline").
  It rebuilds all 7 indexed blobs from the cached updaters and checks
  them against the indexed hashes — 7/7 byte-exact, covering all three
  encodings and all three families — and it now runs *through* `index/verify.py`,
  the same core `razerfw index verify` uses. Both **skip without
  `~/.cache/razerfw`**, so a green CI run has *not* run them: confirm they
  actually ran (7 passed and 3 passed) rather than trusting the suite's colour.
  Note the scope: they are oracles for the image
  bytes, and say nothing about the flash protocol, which still has none.
- **Write path — phase 3b stages 1–5 are implemented, and stage 5's flash ran
  successfully against real hardware on 2026-08-08** (see Current state and
  `docs/hardware-notes.md`, "The first flash"). `drivers/ornata.py` speaks all
  six flash commands (`DFUErase`/`Program`/`Verify`/`Exit`, the `0x10`/`0x80`
  identify, and — new in stage 2 — `EnterDeviceMode`, `class 0x00 / id 0x04`)
  and, since 2026-08-08, overrides `read_version` to use `GetFWVersion`
  (`0x00`/`0x87`, `data_size` 8) instead of the base class's `0x81` — the same
  field, but all three version bytes rather than two, so `check` shows
  `2.01.00` instead of `2.0` and two devices differing only in the patch byte
  stop reading as equal. `StandardDriver` keeps `0x81`; `0x87` is only
  verified on this family. `core/bootloader.py`
  does chunking and re-enumeration; `core/flash.py` is the
  erase→program→verify→exit sequence; `core/payload.py` picks the blob and
  enforces the constraint-3 checksum for both write commands;
  `core/recover.py` + `razerfw recover --confirm-flash` drive a device already
  in bootloader mode, and `core/update.py` + `razerfw update --confirm-flash` are that
  plus bootloader entry and a re-enumeration wait in front — **one delegation,
  literally `run_recover`**, so there is one write sequence and one checksum.
  Both commands are dry runs by default; `update`'s `--dry-run` flag is gone.
  Things it is expensive to rediscover:
  - **`_BOOTLOADER_MODE = 0x01` is a module constant and `enter_bootloader`
    takes no argument**, with a test that fails if any call site passes one.
    Constraint 7's margin is that byte.
  - **`enter_bootloader` never raises after a successful send, and returns the
    reply or `None`.** A device that entered has rebooted and cannot answer, so
    silence means success; re-enumeration is the judge, exactly as for
    `DFUExit`. A failed *send* does raise.
  - **The image is downloaded and sha256-verified before entry**, so a broken
    download leaves a working keyboard rather than a bootloader waiting for
    bytes we then refuse to send.
  - **Both write commands refuse any family whose driver has not overridden
    `enter_bootloader`** — that is what keeps them off the BlackShark and the
    DeathAdder, structurally, with no safety flag in index data. The predicate
    is `drivers/registry.supports_bootloader_entry`, which lives there rather
    than in `core/update.py` (where it started) because `core/update.py`
    imports `core/recover.py`, so the two cannot share a helper defined in
    either. It takes the driver *name*, not an `IndexEntry`, to keep the driver
    layer free of the index layer. `recover` gained this gate on 2026-08-09 —
    see the ⚠ note under Current state for what that costs a stranded device.
  - **Every failure path declines to `exit_bootloader`**, leaving the device
    where `recover` can reach it rather than jumping to a half-written image.
  - The flash path uses transaction id `0x00`, *not* the index's
    `transaction_id`, which describes the version read.
  - **Both commands hold `core/lock.py`'s flock for the whole operation**,
    dry runs included — a dry run sends a real feature report, and one landing
    mid-DFU-sequence is the hazard we stop the OpenRazer daemon for. The lock
    is **`/run/lock/razerfw.lock`, not per-user**: it used to live under
    `~/.local/state`, which failed to exclude the two processes most likely to
    collide here, since the keyboard needs `sudo` while `check` does not. It
    **fails closed**, so an unprivileged run says so and stops rather than
    proceeding unlocked. `update` hands the inner `recover` a null lock — flock
    does not nest, even within one process.
  - **`core/roundtrip.py` + `razerfw roundtrip --confirm-bootloader-entry`** is
    stage 4: enter, identify, exit, **erase nothing**. A separate command so the
    flash path cannot be fat-fingered into. It shares the `--confirm-` stem
    with `update`/`recover`'s `--confirm-flash` (stage 5 renamed the old bare
    `--confirm`), so `main()` rejects the bare `--confirm` explicitly, before
    `parse_args`, naming the right flag per subcommand.
    ⚠ **That literal check does NOT stop argparse's abbreviation matching, and
    a version of this file used to claim it did** (fixed 2026-08-08, final
    review). `--conf`, `--c`, `--confirm-f` and `--confirm-b` all resolve
    unambiguously to `--confirm-flash`/`--confirm-bootloader-entry` under
    argparse's default `allow_abbrev=True`, without ever equaling the literal
    string `"--confirm"` the check looks for — so the stage 5 rename made the
    destructive flag *easier* to fat-finger (`--c` sufficed), not harder. What
    actually closes it is `allow_abbrev=False`, now set on the top-level parser
    and on every subparser in `main()` (subparsers do not inherit it from
    their parent). The literal check is kept only because it gives a friendlier
    message than argparse's generic "unrecognized arguments". See the CLI
    abbreviation tests in `tests/cli/test_main.py`.

    Its no-erase guarantee is structural — a test walks the
    module's syntax tree for calls to or imports of `erase`/`program`/
    `write_image`/`run_recover`. Observations are flushed to disk line by line
    as they happen, because the device being driven is the operator's keyboard
    and after entry it stops being one. It dumps every hidraw report descriptor
    **and fetches the bootloader's own over EP0** the moment the bootloader
    appears, which is the only cheap answer to R1 — the sysfs sweep alone would
    miss it entirely, since the bootloader has no hidraw node.
    Its target is `ROUNDTRIP_USB_ID`, a **module constant** — deliberately not
    an index field, because whether `expendable` belongs in the index is still
    an open question.
    Since 2026-08-08 all four device-touching commands share one selection
    rule (`core/select.py`, strict: 2+ detected devices require an explicit
    selector; spec `docs/superpowers/specs/2026-08-08-device-selection-design.md`) --
    `roundtrip` and `recover` gained the same optional positional selector
    `update`/`extract` had, `roundtrip`'s constant now acts as an allowlist
    the selector cannot override, `recover` refuses a selected device that
    is not in bootloader mode instead of auto-finding one, and `update`
    passes the freshly-entered bootloader's node path as the selector for
    its delegated `run_recover` call (without which a second connected
    device would make the inner selection refuse AFTER the irreversible
    entry command).
  - `tests/fakes/fake_bootloader.py` is the DFU state machine as a `Transport`,
    so the real driver, sequence and orchestration run end to end in CI. **Read
    its docstring before trusting it** — it was built from the same RE as the
    implementation, so it is a regression harness, not an oracle. **Two of its
    behaviours have since been corrected from hardware rather than the RE**:
    `DFUExit` answering `status 0x01` instead of silence (usbfs round-trip,
    2026-08-07), and `DFUVerify` succeeding before any erase instead of
    failing (the first flash, 2026-08-08 — the pre-flight reads real flash
    contents, including a recognisable ARM vector table, before anything is
    erased).
  - **Stage 5 (2026-08-08) added the operational hardening a first real flash
    needs, and that flash ran the same day.**
    `_ERASE_BUDGET_S = 5.0` gives erase its own wall-clock retry budget rather
    than the fixed per-command allowance every other command gets: it is the
    one unretried DFU command, and `DFUExit` alone blocked EP0 for ~378 ms on
    the usbfs round-trip, so "a DFU command finishes fast" is not safe to
    assume going into the command where running out strands the device. A
    non-destructive `DFUVerify` read-back (`_preflight_verify`, four regions)
    now runs before the erase.
    ⚠ **It records and continues on failure rather than aborting** — a
    deliberate policy, now confirmed rather than merely hedged: the first
    flash's four pre-flight reads all succeeded, before any erase, with real
    flash contents (2026-08-08), so the old fake-bootloader model of a
    failure here was wrong and has been corrected (see the
    `fake_bootloader.py` note above). The pre-flight's **success path now has
    end-to-end coverage** — it no longer always takes the failure branch —
    and `_preflight_verify` stays non-aborting on general grounds (it is
    forensic, not a gate) rather than the coverage gap that used to be the
    only reason given.
    `wait_for_flashable_device` (`core/bootloader.py`) closes the race
    `wait_for_usb_id` leaves open: the latter returns the instant a USB ID
    enumerates, ahead of `usbhid`/the family driver binding, so code that
    wants to *talk* to the device right after entry or a flash must wait for
    a hidraw node, not just the PID. `Recorder.note` (`core/record.py`) now
    swallows I/O and `print` failures (e.g. `BrokenPipeError` from a closed
    terminal) — a class built to survive an operator losing their terminal
    must not die of it; this also closed a dozen previously-unguarded `note`
    calls in `roundtrip.py`. `flash.py`'s `_observe_safely` is a separate,
    deliberate wrapper for a generic injected `observe` callable that need
    not be a `Recorder` — do not collapse the two. A flash that fails
    mid-write now records why before the exception propagates;
    `RecoverResult` carries `record_path` and the CLI prints it. The
    post-flash version check uses `Version` equality, not a string compare —
    razerfw reads two version bytes, so an index target of `2.01.00` reads
    back as `2.1`, and `Version` right-pads with zeros so the two compare
    equal; a naive string compare would warn on every successful flash.
    Pinned by a test.
  ⚠ **The record path used to reach the operator only on `recover`'s success
  path** (fixed 2026-08-08, final review). `UpdateResult` had no `record_path`
  field at all, so `update` — the natural entry point for a *first* real
  flash, since the device starts in application mode — never reported it, even
  on a clean flash; and a `FlashError`/`DriverError` from a failed write fell
  through both commands' `except (…Error, LockError)` clauses into `main()`'s
  generic handler, which prints only `error: {exc}`. So on every failed flash
  — exactly the run where the record matters most — the operator was never
  told where it was. `core/recover.py`'s failure handler now attaches
  `record_path` to the exception it re-raises; `UpdateResult` carries
  `record_path` threaded from the inner `recover` call; and both CLI commands
  catch `(FlashError, DriverError)` explicitly and print the path (via
  `getattr(exc, "record_path", None)`, since most refusals happen before any
  `Recorder` exists) alongside the error.
  ⚠ **A second `update`→`recover` delegation gap, found by the flash itself
  rather than by review** (fixed 2026-08-08, `21066ed`). `run_update` resolved
  `read_version` for its own pre-flash gate but never passed it to the inner
  `run_recover` call, which defaults it to `None` — "skip the post-flash
  confirmation." So that confirmation never fired when the write went through
  `update`, the entry point for a device's first flash. This is exactly why
  the first flash's own record ends with a hedged "should now be on
  `2.01.00`" rather than an actual read-back — the fix landed after that run,
  so the flash record itself still shows the old behaviour.
- **Write scaffolding** — `core/preflight.py` gates (battery ≥ 50%, trust,
  USB-cable via `flash_usb_id`); `openrazer/daemon.py` (systemctl stop/start);
  `core/lock.py` (flock).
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
  ⚠ **`trust` is deliberately a two-place change.** `1532:02a2` is
  `maintainer-verified` since the 2026-08-08 flash; every other entry is
  `untested`; and `test_only_the_ornata_is_trusted_above_untested` pins the
  above-`untested` set to exactly `["1532:02a2"]`, so promoting a device means
  editing the yaml **and** the test. Consequence for docs and messages:
  `--allow-untested` is now a **no-op on the Ornata** and still required on
  everything else.
- **Packaging & distribution** (2026-08-08) — `pyproject.toml`, `MANIFEST.in`,
  `.github/workflows/{ci,publish}.yml`, `packaging/{aur,udev,sysusers}`. What
  the test suite structurally cannot tell you:
  - ⚠ **The editable install makes the entire test suite blind to packaging
    regressions.** Proven by negative control: deleting
    `[tool.setuptools.package-data]` leaves the whole suite green, `twine
    check` green and `razerfw --version` working, while the built wheel cannot
    load its own index. That is why CI and publish both **install the wheel
    and load the shipped index from it** — no in-tree test can replace that.
  - ⚠ **The sdist shipped exactly one test file** before `MANIFEST.in` (the
    setuptools default picks up only top-level `tests/test*.py`), so a
    packager running `pytest` from it got 1 pass and a green exit; `packaging/`
    shipped in nothing. Keep its includes narrow — a `graft` is how a cached
    firmware blob gets vacuumed into a distributable (constraint 1).
  - ⚠ **`sudo razerfw` does not resolve after `pipx install`** — pipx installs
    to `~/.local/bin`, which sudo's `secure_path` excludes. Any doc telling a
    user to flash must say `sudo ~/.local/bin/razerfw` or the venv path.
  - ⚠ **The CLI's module docstring is `--help` text, i.e. user-facing**, and it
    had drifted into telling every reader that flashing was not authorised,
    citing constraint 7 — false since the flash and contradicted by the README
    (same for the "nothing here is authorised to run" banners in
    `core/recover.py` / `core/update.py`; all corrected). When a constraint's
    *scope* changes, grep the strings users see, not just this file.
  - A GitHub `permissions:` block sets every unlisted scope to none, so
    `publish.yml` needs an explicit `contents: read` for checkout — the repo is
    private.
- **Contributor pipeline** (2026-08-09) — `fetch/draft.py`,
  `fetch/inventory.py`, `index/emit.py`, `index/verify.py`,
  `core/contribute.py`, the `contribute` and `index verify` commands,
  `.github/workflows/verify-index.yml`, `CONTRIBUTING.md` and a PR template.
  An entry can land at any of **three tiers**, weakest first: *recognition*
  (name, driver, transaction id), *provenance* (plus a pinned updater URL and
  its sha256), *flashable* (plus blob hashes). A weaker tier is a complete,
  useful contribution, not a failed strong one — which is why refusing to draft
  blobs does not fail the run. What is expensive to rediscover:
  - **`contribute` is read-only on hardware, structurally.** It sends exactly
    one version read, deliberately via `read_version_over_hidraw` and never the
    layered reader: a D-Bus or sysfs answer comes from OpenRazer and would not
    exercise the driver/transaction-id pairing the contributor is claiming (and
    lies besides — `docs/known-issues.md`). That read *is* the verification.
  - ⚠ **The drafter is exactly one updater family wide.** `fetch/draft.py`
    drafts blobs only for the **CustomerFWU2Point5** framework, and within it
    only when `BLVER<N>` is `"2.0"` and `FWType<N>` is `2`. Both gates are
    load-bearing, not tidiness: `BLVER` is what selects the *vendor's*
    transport (`1.0`/`1.1`/`3.0` pick vendor-class WinUSB, which razerfw has no
    path to), and `FWType` is both the Intel-HEX layout marker and the BLE
    marker — the sibling BLE table declares `MouseFWType=4`. Without them
    razerfw could draft a **USB write authorization for a device that does not
    speak USB HID**. Every unmet rule is a named refusal that falls back to the
    provenance tier, never a fallback guess, and drafting is opt-in
    (`--draft-blobs`).
  - ⭐ **The drafter has its own oracle** (`tests/fetch/test_draft_oracle.py`):
    it must re-derive the hand-RE'd Ornata blob — line key, count key, start
    address, sha256, encoding — exactly, or the feature does not ship. Like the
    older oracle it **skips without `~/.cache/razerfw`**; confirm it *ran*.
  - **`index verify` is a shared core, not a second implementation.**
    `index/verify.py` holds the logic and
    `tests/fetch/test_shipped_index_hashes.py` now runs *through* it, so there
    is exactly one answer to "does the indexed sha256 still describe what the
    vendor's updater produces". Failures are `Finding`s rather than exceptions,
    so one bad entry cannot hide the others — a contributor whose PR touches
    four entries needs all four problems in one run. `FindingKind` decides the
    exit code; `NOT_CHECKED` alone exits 0, because it means "nothing was
    examined", not "this is wrong".
  - ⚠ **The unpack directory is keyed by the updater's *content*, not by
    (usb_id, version)** — `7z x -y -o<dest>` merges into an existing tree, so a
    version-keyed name let a re-pinned installer rebuild its blob from the
    *previous* installer's leftovers and report green. That false green was
    demonstrated before the fix, not hypothesised, and it is the exact case
    (a re-uploaded installer) this module exists to catch.
  - ⚠ **`verify-index.yml` has never actually run.** It is written and
    reviewed; no PR has been opened against this repo to fire it, and the repo
    is still private. Treat its first real run as the test, and note that it is
    the *only* CI path that downloads a vendor updater — `ci.yml` runs the
    image oracle, which skips on a cold runner.
  - **Provenance releases (`blobs: []`) are a legal shape.** The schema accepts
    them, `contribute` emits them, and `core/payload.py`'s `select_usb_blob`
    refuses them by name ("this release pins provenance only … no flashable
    image is indexed", pointing at CONTRIBUTING.md) rather than falling through
    a generic error. **No shipped entry uses the shape yet** — of the four
    indexed devices, three carry blobs and `1532:0577` carries no release at
    all — so the refusal is exercised only by tests until an outside
    contribution lands.
  - **`assemble.py` was hardened on the way in.** Intel-HEX records must now
    declare the data length they carry, and type-04 records must declare
    exactly 2 data bytes. The second is not cosmetic: the validator read the
    upper address from `record[4:6]` while the writer read `count*2` chars, so
    any other length let the writer act on an address jump the validator had
    approved. A four-byte type-04 record assembled a **16,711,684-byte image of
    padding** that passed every check and had a sha256 drafted onto it.
- **RE, all static** — `docs/re/airoha-flash-protocol.md` (the BlackShark's
  on-wire Airoha RACE flash protocol, 2026-08-09 — see "The Airoha
  flash-protocol RE" below), `docs/re/blackshark-v3-updater.md` (Airoha headset,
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
  ⚠ The export-level diff was **incomplete**: the protocol lives in a shared
  transact helper that is *not* an export, and it differs in two ways — a
  `devtype == 12` branch forcing transaction id `0xE0` (dead here), and a reply
  matcher that accepts `command_id 0x06` in answer to `DFUProgram`'s `0x02`. A
  strict `command_id` match will hang. **The Ornata DFU sequence, the bootloader
  protocol, `SetDevType` and the recovery path are now fully reversed** — see
  "The flash protocol" in that doc; it is written as deltas against the mouse doc
  and both must be read together.

**The dynamic USB capture is blocked permanently, not deferred.** It requires
bare-metal Windows (VM passthrough and Wine both failed); the maintainer has none
and none is coming. So phase 3a's golden trace does not exist and `ReplayTransport`
has no oracle — the golden-trace tooling is built, unused, and costs nothing to
keep. See `docs/re/blackshark-v3-usb-capture.md` and the phase-3a′ spec,
`docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`.

Not implemented: `ReplayTransport`; any BLE/GATT path. The udev rule *does*
exist (`packaging/udev/99-razerfw.rules`, installed by the AUR package, copied
by hand otherwise) — read its own security header before recommending it: it
matches every Razer hidraw node, keystroke interface included. The write path
has now been *run*, once, on one device (the Ornata); on the DeathAdder
receiver and the BlackShark nothing has been run.

**The Airoha flash-protocol RE landed 2026-08-09** (spec:
`docs/superpowers/specs/2026-08-09-airoha-flash-protocol-re-design.md`; plan:
`docs/superpowers/plans/2026-08-09-airoha-flash-protocol-re.md`; 8 tasks).
`docs/re/airoha-flash-protocol.md` is the BlackShark's on-wire protocol, read out
of the vendor's own binaries: the RACE frame byte for byte, all 23 opcodes, erase,
write with its per-page CRC8, verify, commit, both session orders task-for-task,
an end-to-end reconstruction and a 34-row gap ledger. So "the BlackShark's Airoha
flash protocol is still unreversed", which stood in this spot, is no longer true.
⚠ **But it is specified, not proven** — nothing in it has been validated against
a capture, hardware, or any device I/O, and there will never be a capture. **This
cycle wrote nothing to hardware** beyond the one read-only `razerfw check` it was
permitted, and shipped no `src/` change at all: only docs, plus two safety-pin
tests (Task 1) that assert `KrakenDriver` still inherits `RazerDriver`'s
`NotImplementedError` flash stubs and that the shipped three-image `1532:0576`
release stays refused by `select_usb_blob` as multi-image. Either could otherwise
have regressed silently while the RE proceeded.

⚠ **Its verdict is "not yet", and it is not "no".** Nothing found says a Linux
flash of this device is impossible or even far away. The verdict is anchored on
two facts no further reading removes: **verification is device-side only**
(`0x1C01` is a self-check whose entire verdict is one status byte — no hash
crosses the wire, so a pass on a bad flash is indistinguishable from a pass on a
good one), and **an interrupted flash is terminal** on the only unit there is.
Remaining static reading is "hours, not weeks" and is explicitly *not* what the
decision turns on. **Constraint 7 stands and this cycle does not touch it** — the
verdict is an *input* to that maintainer decision, not the decision.

Two downstream specs, in order:

1. **Transport + RACE framing (rung 1 only) — implemented 2026-08-09, code
   complete, hardware run still pending.** Spec
   `docs/superpowers/specs/2026-08-09-airoha-race-transport-design.md` (Part-A
   reviewed and patched), plan
   `docs/superpowers/plans/2026-08-09-airoha-race-transport.md`. Shipped:
   `transport/race_frame.py` (pure frame/report build+parse, **hard `0x1C07`-only
   allowlist**, golden vector pinned against the RE), `transport/race.py`
   (`RaceTransport` over the `HIDIOCSOUTPUT`/`HIDIOCGINPUT` ioctls — **no `write()`
   fallback**, opcode re-checked on send, first send gated on *no interrupt OUT
   endpoint* and *report ID `0x06` declared as Output* for Gap 34, `GET_REPORT`
   poll with a 2 s deadline), and `drivers/race_probe.py` (the read-only probe;
   **not** a `KrakenDriver` method, so the Task-1 pin is untouched). 32 new tests;
   suite 916 green. ⚠ **Deliberately minimal**: no chunker, no sliding window, and
   the allowlist means the shipped code *cannot* build anything but `0x1C07`.
   ⚠ **Transport correction worth keeping:** on Linux `HIDIOCSOUTPUT` and `write()`
   are the **same** kernel path and only fall back to a control `SET_REPORT` when
   the interface has no interrupt OUT endpoint — the earlier assumption that the
   ioctl *is* `SET_REPORT` was wrong. The headset's HID interface `:1.5` (hidraw2)
   declares only an interrupt **IN** endpoint (`0x84`), verified live, so the
   kernel does issue the vendor's `SET_REPORT`; the transport enforces that as a
   gate rather than trusting it. usbfs (approach B) remains the only faithful path
   for any Airoha HID interface that *does* carry an interrupt OUT endpoint.
   ⚠ **The rung-1 hardware run has NOT happened**: the BlackShark's hidraw node is
   root-only here and no non-interactive `sudo` was available to the agent. The
   probe runs clean up to the node open (detection finds `1532:0576` at
   `/dev/hidraw2` and refuses cleanly on EACCES, sending nothing). To finish:
   `sudo .venv/bin/python -m razerfw.drivers.race_probe`. Only `0x1C07` is ever
   sent; a rejection/timeout is terminal — **never** escalate to `0x1C08`.
   ⚠ **Only rung 1 (`0x1C07`) is known-good on its own.** The vendor never sends
   the geometry inquiry (`0x1C00`) or the rungs after it without opening a session
   with `0x1C08` first, and whether the device answers them unprefixed is
   **unknown**. `0x1C08` **writes device state** (Gap 31) and sits two steps before
   the erase, so adding it is a maintainer decision, not a debugging step.
   ✅ **Both rung-1 hardware runs have now happened** — headset 2026-08-09,
   dongle 2026-08-11 — and the "unknown" above is now **answered for `0x1C00`**:
   see item 1b.
1b. **The read-only ladder (rungs 2 and 4) — implemented and run 2026-08-11.**
   Spec `docs/superpowers/specs/2026-08-10-airoha-readonly-ladder-design.md`,
   plan `docs/superpowers/plans/2026-08-10-airoha-readonly-ladder.md`. Ships the
   opcode allowlist widened from a scalar to `READ_ONLY_OPCODES` =
   {`0x1C07`, `0x1C00`, `0x0431`} with a **pinned disjoint** `DESTRUCTIVE_OPCODES`
   and per-command builders (no raw race ID crosses the API), a pure `walk_frames`
   frame-list walker, rung-2/rung-4 reply parsers, and
   `drivers/race_ladder_probe.py`. Suite **964 green**; both Task-1 pins untouched.
   ⚠ **Rung 3 (`0x0433`) is deliberately NOT shipped and not in the allowlist** —
   its erased-status bitmap overflows one 62-byte report for **every** BlackShark
   image (63/83/65 B against a 59 B MTU once the ack packs), so it needs
   multi-report reassembly, which belongs with the flasher.
   ⭐ **Hardware result: every Airoha component here is already on `1.3.3.0`** —
   headset agent+partner (2026-08-09) and now the **dongle** (2026-08-11) — i.e.
   at the vendor's `1.3.3` target, which Razer's own updater would refuse to
   overwrite. `check` still calls both **outdated**.
   ⚠ **And the `1.0` `check` shows for this family is a HARDCODED STRING in the
   kernel driver, not a reading of anything** (found 2026-08-11 by reading the
   bound module). `openrazer-driver-blackshark` 3.12.1 —
   *not* upstream, which has no BlackShark V3 Pro PIDs at all — returns
   `sprintf(buf, "v1.0\n")` for every BlackShark V3 PID **before any device
   I/O**. So the long-standing description of that number as "OpenRazer's EEPROM
   `0x0030` read" is **wrong for this device**, in this file and everywhere else
   it appears; the conclusion (the two numbers are unrelated) survives, the
   mechanism does not. razerfw's own `KrakenDriver.read_version` *does* implement
   the real `0x0030` exchange, but the constraint-6 cascade takes the sysfs
   answer first, so it never runs — **what `0x0030` holds here is still unread by
   anything.** `docs/known-issues.md`, *CORRECTION 2026-08-11*.
   ⚠ Lesson worth keeping: a plausible number from a trusted-looking source was
   taken at face value for three cycles. It was settled in minutes by reading the
   driver's source, which was on this machine the whole time.
   ⚠ **The device does not answer `0x1C00` cold**: a byte-exact inquiry drew an
   **empty input report** (ID `0x07`, 61 zeros, no frame). Terminal and expected.
   **Gap 35 was attempted and is still open** — no non-`0x1C07` reply arrived, so
   there were no frames to observe. New **Gap 37** records the two candidate
   causes (session required vs a readiness precondition like `0x0A0C`), and
   ⚠ **neither licenses sending `0x1C08`**.
   Three defects were caught by checking against the RE rather than trusting it,
   worth not reintroducing: `assert_allowed` validated only the **first** frame in
   a report, so a hand-crafted report packing `0x1C07` + `0x1C08` passed the
   transport boundary (now requires a well-formed single-frame request); the
   inquiry parser demanded `0x5D` when the RE's opcode book says `0x1C00` answers
   **`0x5B`** (replies are now selected by race_id with a per-command accepted-type
   set); and `read_reply` discarded the bytes it last polled on timeout, which
   would have thrown away exactly the ack-only evidence Gap 35 needs.
2. **Multi-image support in `core/payload.py` and the flasher, then the Airoha
   driver's flash methods, then the constraint-7 flash decision.** This is the
   flasher, and it is what constraint 7 is about.

Next: **the manual release steps listed under Current state** — maintainer-only,
including making the repo public, which the contributor pipeline now depends on
too: nobody can open the PR that `verify-index.yml` is waiting for while the
repo is private. After that there is no queued implementation
work: D1, D2 and D3 have all been taken and executed; the only rows still open
are R4 (needs a deliberate wrong-tid send, not authorised) and the
mid-program-failure/self-exit-trigger questions below, none of which is a code
task. Two candidates, both unstarted. Extending flashing to the DeathAdder
receiver or the BlackShark — constraint 7 governs that exactly as it did the
Ornata, and note that `recover` now refuses both families outright, so neither
has a recovery net until its driver exists. And a **first external contribution
dry-run**: walk `contribute` → PR → `verify-index.yml` end to end on a device
razerfw does not index. Every piece of that funnel is tested in isolation and
none of it has been used by anyone who did not build it, which is the only test
that will say whether it works.

**Stage 5 landed 2026-08-08** (`docs/superpowers/plans/2026-08-07-stage5-flash.md`,
twelve TDD tasks, all D1-class; spec:
`docs/superpowers/specs/2026-08-07-razerfw-phase3b-stage5-flash-design.md`),
and its operational hardening did its job on the first real flash the same
day.

✅ **Task 8's live bug is fixed, and the flash exercised the exact code path
it fixed.** `recover` used to refuse any device whose `control_verified` was
False; detection's usbfs sweep is passive, so a bootloader-mode device
**always** arrived False, and `recover` refused the exact device the usbfs
round-trip proved it would accept. `_recover_locked` now calls
`verify_control_interface` itself (one EP0 `GET_DESCRIPTOR`) before deciding —
detail under "Write path" above. `update` delegates the actual write to this
same `run_recover` after entering the bootloader itself, so **the 2026-08-08
flash is the first real-hardware exercise of this fix, and it worked**: the
freshly-entered `1532:110e` was accepted and flashed.

**The fix was rehearsed a second, independent way the same day: bare
`recover` against a bootloader it did not enter itself.**
`roundtrip` gained `--pause-in-bootloader` (enter → identify → wait for the
operator → `DFUExit`), so a second terminal can run `recover` against a live
bootloader while the first sits idle. Getting that rehearsal to actually work
took two more hardware-found fixes on top of adding the flag itself: `roundtrip` was holding a resource
(the process lock, then the bootloader's usbfs interface claim) that the
second terminal's `recover` needed, and refused before ever reaching the
device, twice, for two different reasons. Both are fixed: the pause now
releases the lock and closes the transport, and re-acquires/reopens both
afterwards (device reopen retried-then-fatal, lock best-effort — a third,
narrower fix closed a `KeyboardInterrupt` gap in that reopen retry loop).
**Whoever touches `_roundtrip_locked` next should know this before
"simplifying" it**: releasing the lock and the device for the pause window
is not incidental cleanup, it is the entire point, and putting either back
for the whole call reintroduces one of the bugs found on hardware. Once
fixed, the rehearsal ran clean: `recover --allow-untested` printed
`dry run: would write 19736 bytes to 1532:02a2 at 0x00002000.` Full account,
including the tri-state refusal message that turned out to be a race rather
than a bad descriptor, and the Ctrl-C finding below: `docs/hardware-notes.md`,
"The recovery-net rehearsal".

The rest, in one line each (detail under "Write path" above), all confirmed
working on 2026-08-08: erase got a 5 s wall-clock budget and used 206 ms of
it; the non-destructive `DFUVerify` pre-flight read-back ran before the erase
and succeeded on all four reads; `wait_for_flashable_device` closed a
re-enumeration race; the flash's flush-to-disk record captured every
command's duration (`~/.cache/razerfw/flash-20260808-124355.md`); `--confirm`
became `--confirm-flash`, removed not aliased, and that is the flag that was
actually typed.

**What D3 settled:** **R2** — the erase took 206 ms (see the caveat under
Open questions before treating that as more than a measurement) — and "do
`DFUErase`/`DFUProgram`/`DFUVerify` work as reversed?" — **yes**. **What it
did not touch**, because the flash never failed: **R4** (bootloader tid
validation — every DFU command, including this run's, still went out at
`0x00`), whether a device that fails *mid-program* still answers `identify`,
and the bootloader's self-exit trigger.

One design input from before the flash, now moot for this run but not
settled in general: the bootloader **self-exited at t+299 s** after the
*first* round-trip (inactivity watchdog vs internal key-scan, unestablished
at n=1), and the worry was that a slow or heavily-retrying flash could jump
back to the application *mid-write*. The actual flash took 4.111 s end to end
and never came close to idling, so the worry never became live here — but the
self-exit trigger itself remains unsettled; nothing about this flash bore on
it.

The decision documents, updated post-flash:

- `docs/hardware-notes.md`, "The D2 round-trip" and "The EP0 probe" — the
  hidraw entry and the transport confirmation; unchanged by the flash. Then
  "The usbfs round-trip", "A third round-trip" and "The first flash" — the
  three runs that got DFU-mode commands onto the wire, ending in the flash
  itself. Then "The recovery-net rehearsal" — `recover`'s accept path proven
  on hardware standing on its own, not just as part of a flash.
- `docs/re/ornata-conformance-review.md` — the byte-level review, written
  2026-08-07. It already records R1, R1′, R3 and R5 as settled by earlier
  runs; **R2 is now also settled** (206 ms — this file's ledger and
  `docs/hardware-notes.md` carry the number and its caveat), leaving **R4**
  as the only standing item. The review file's own text predates the flash
  and still says "R2 and R4 stand" — not re-edited here, so read its R2
  entry as superseded rather than current.
- `docs/ornata-abort-plan.md` — still the incident doc for any future entry;
  unexercised by this flash, since nothing failed. Post-D2 corrections still
  apply: `recover` cannot reach this bootloader over hidraw at all (section C
  assumed it could), and an idle bootloader **self-heals in ~5 minutes**
  (n=1) — though that self-heal is known **not** to extend to a post-erase
  state (see `docs/ornata-d3-runbook.md`).
- `docs/ornata-d3-runbook.md` — the flash runbook, **executed 2026-08-08,
  successfully**, and its Step 2 rehearsal (a `recover` dry-run against a
  live, paused bootloader) **now works as written and has itself been run
  successfully on hardware** — see Current state above and
  `docs/hardware-notes.md`, "The recovery-net rehearsal". It took three
  hardware-found fixes to get there; the runbook's own preamble narrates
  them so the next reader does not have to rediscover any of the three.
  Kept as the template for the next flash, on this device or another.

The ground truth ledger after the first flash:

| row | status |
|---|---|
| `EnterDeviceMode` `0x00`/`0x04` | ✅ wire-confirmed (D2, n=2; acked `0x02`) |
| version reads `0x81` / `0x87` | ✅ wire-confirmed |
| usbfs/EP0 framing | ✅ wire-confirmed (EP0 probe + round-trip) |
| `identify` `0x10`/`0x80` | ✅ wire-confirmed (usbfs round-trip) |
| `DFUExit` `0x10`/`0x05` | ✅ wire-confirmed — with a divergence: it *answers*, `status 0x01`; measured 378/379/378 ms three times |
| `DFUErase` `0x10`/`0x01` | ✅ **wire-confirmed 2026-08-08** — `0x00002000..0x00006d18`, 206 ms |
| `DFUProgram` `0x10`/`0x02` | ✅ **wire-confirmed 2026-08-08** — 309-chunk walk, 4–22 ms/command, 0 retries |
| `DFUVerify` `0x10`/`0x83` | ✅ **wire-confirmed 2026-08-08** — pre-flight (4 reads, before the erase) and a 309-chunk post-program walk, 0 retries |

No row is RE-only any more. What none of this exercised: a retry (zero across
618 program+verify commands), a failure of any kind, or the recovery-from-
failure path — the flash never needed it. See `docs/hardware-notes.md`, "The
first flash", for exactly what that does and does not license you to assume.

The fake bootloader got the protocol plausibly right and the transport wrong
at first — trust it accordingly, and see the two hardware-corrected
behaviours under "Write path" above (`DFUExit`'s BUSY reply, `DFUVerify`
succeeding pre-erase).

Handy: all three updaters are already cached under `~/.cache/razerfw/`
(BlackShark `updater.exe`, sha256 `998f5f91…`; DeathAdder under
`deathadder-extracted/`; Ornata under `ornata-extracted/`), so RE work needs no
re-download. ⚠ **`razerfw index verify --network` does not rebuild what the
oracles need** — it re-fetches the `.exe`s in ~4 s but unpacks into
`verify-<sha256>/`, not the `*-extracted/` trees the oracles read, so on a cold
cache all 10 oracle tests still skip after a full `--network` run (checked).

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
   "just to see what it answers". The original reason was recovery: **Razer's
   Windows updater is the only known tool that can drive a device in bootloader
   mode, and there is no Windows machine here.** A device stranded in bootloader
   mode stays stranded — permanently, not until the next release.

   ⚠ **That premise weakened on 2026-08-07 and the constraint did not.** Static
   RE showed the updater's recovery path is stock HID with no Windows-specific
   dependency, so a Linux tool *could* in principle drive a bootloader-mode
   device (see Answered, and `docs/re/ornata-v3-x-updater.md`). But it has never
   been executed or observed; `1532:110E` has never been seen on a bus; and
   whether a device that failed *mid-program* still answers at all is unknown.
   "A recovery path that has never been run" is a different risk profile, not an
   absent one. **This constraint stands as written until the maintainer says
   otherwise** — an agent may not relax it on the strength of this finding.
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

   ⚠ **As of phase 3b stage 2 (2026-08-07) razerfw contains that command.**
   `OrnataDriver.enter_bootloader` sends class `0x00` / id `0x04` / mode `0x01`,
   and `razerfw update --confirm-flash` reaches it. The mode byte is
   `_BOOTLOADER_MODE`, a module constant; the method takes no argument; a test
   fails the build if any call site passes one. **The constraint is unchanged by
   its existence** — D1 authorised writing the code and explicitly did not
   authorise running it. Do not run `update --confirm-flash` or
   `recover --confirm-flash` against hardware, and do not treat "the flasher is
   reviewed" as satisfied until stage 3 has actually happened and the
   maintainer has taken D2.

   ⚠ **D3 was taken and executed successfully on the Ornata on 2026-08-08**
   (`docs/ornata-d3-runbook.md`, `docs/hardware-notes.md` "The first flash") —
   the "until a reviewed flasher exists" precondition this constraint opens
   with is now arguably met, for this one device. **This constraint's wording
   has not been revisited and stays exactly as written above until the
   maintainer decides otherwise; do not infer a relaxation from this note.**
   What is genuinely different: a flasher that has been run once,
   successfully, end to end, on one device. What is **not** different: the
   DeathAdder receiver (`1532:009c`) and the BlackShark, where nothing has
   been run, nothing has changed, and — per the receiver note above — the
   margin there is thinner than the Ornata's, not thicker. Do not run
   `update --confirm-flash` or `recover --confirm-flash` against either of
   those without a fresh maintainer decision.

   ⚠ **The BlackShark's flash protocol was reversed on 2026-08-09 and this
   constraint is untouched by it.** `docs/re/airoha-flash-protocol.md` specifies
   erase, write and commit for that headset end to end — and reaches its own
   feasibility verdict of **not yet**, on the grounds that verification is
   device-side only and an interrupted flash is terminal on the maintainer's
   daily driver. That verdict is an **input** to a constraint-7 decision, not a
   decision, and it points the same way this constraint does. There is still no
   Airoha driver, no RACE transport, and no multi-image write path — and a test
   pins the first and the third of those three in place (`KrakenDriver`'s
   `NotImplementedError` flash stubs; `select_usb_blob`'s multi-image refusal of
   the shipped `1532:0576` release). **An agent may not read "the protocol is now
   known" as authorisation for anything.**

## Hardware context

Three Razer devices are available. Empirical detail for all three is in
`docs/hardware-notes.md`; this is the orientation.

### Razer Ornata V3 X — wired keyboard, `1532:02a2` (since 2026-08-07)

Third device family, first `razerkbd` one. Wired, so no battery or sleep cases.

**The maintainer has declared this keyboard expendable (2026-08-07)** — it is the
designated first flash target, and the only Razer device here that is. That makes
it the best write candidate the project has had: wired (no battery gate, no sleep
states), **one** image, one stage over USB HID, no BLE leg, and a single PID that
never switches. Contrast the BlackShark (three images across two devices, an
Airoha protocol that is reversed but unproven and carries a **not yet** verdict,
daily-driver audio) and the DeathAdder (two transports, one of them BLE we have
no path to).

**Expendable does not weaken constraint 7** — see the note there. As of
2026-08-08 this keyboard has been flashed successfully once
(`docs/hardware-notes.md`, "The first flash"): `DFUErase`, `DFUProgram` and
`DFUVerify` are wire-confirmed. `recover`'s accept-path is now proven on
hardware two ways: through `update`'s delegation during the flash, and
directly and independently via `recover --allow-untested` against a
bootloader paused with `roundtrip --pause-in-bootloader` (same day,
`docs/hardware-notes.md`, "The recovery-net rehearsal"). What is still
untested is recovery *from a genuine failure* — nothing has ever failed
mid-flash, so a device stranded mid-write after an erase, and
`recover --confirm-flash` run against it, have still never been reached.

- Three HID interfaces; the control one is **interface 2** (typically
  `/dev/hidraw9`), found by report descriptor and `control_verified=True`.
- **Its hidraw nodes are root-only** — keyboards get no uaccess ACL, unlike the
  mouse receiver. The direct read needs `sudo`; the sysfs read does not.
- Read **`2.0`** against an indexed **`2.01.00`** — genuinely outdated, until
  2026-08-08: the flash brought it to `2.01.00`, and `check` now reports it up
  to date. (The `2.1` the flash's own log reported used the pre-fix `0x81`
  read; `OrnataDriver.read_version`'s `0x87` override, which shows the full
  `2.01.00`, landed after that run.)
- ⚠ **OpenRazer returns `v0.0` on ~30% of reads, over *both* sysfs and D-Bus**
  (same kernel node) — a plausible value that passes every validation, so it is
  silently wrong rather than an error. **Cause: OpenRazer's 600 µs wait is too
  short for this firmware, which answers `status 0x01` BUSY, which OpenRazer
  treats as success** (see Answered). razerfw waits 31 ms and reads clean 40/40.
  Because D-Bus is first in the cascade and succeeds with a wrong answer,
  `razerfw check` inherits it ~1 run in 6. A flasher must not gate a write on
  *either* OpenRazer source for this family.
- ⚠ **With this keyboard plugged in, the OpenRazer daemon dies outright** unless
  it has the `input` group (it cannot open the keyboard's event file), so D-Bus
  is unavailable for *every* device. `usermod -aG input` is done, but a terminal
  re-login is **not** enough — `user@1000.service` keeps the old supplementary
  groups, so it needs `loginctl terminate-user buga` or a reboot. Until then the
  working start is `sg input -c 'openrazer-daemon'`, verified stable and serving
  D-Bus.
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
- Dedicated does **not** mean expendable: constraint 7 applies here too. The
  bootloader-first recovery probe found for the Ornata is **also present in the
  2022 `BLECustomerFWU`**, with a `GetBCDPID` identity check — so it is the
  framework's design, not a 2025 addition, and it covers the **receiver**. (Not
  the mouse: that is BLE Nordic DFU, a different transport entirely.) Still never
  executed or observed on either.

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
  ⚠ **They are not relayed over 2.4 GHz** — the two USB devices are flashed over
  their own connections in turn, `0577` taking one image and `0576` taking two.
  The relay premise is refuted, not merely unresolved.
- **Its flash protocol is statically reversed** as of 2026-08-09
  (`docs/re/airoha-flash-protocol.md`) — **specified, never proven**, with a
  feasibility verdict of **not yet**. See Current state and constraint 7.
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

- **Is OpenRazer's 2-byte EEPROM (`0x0030`) read the same version the BlackShark
  updater compares against?** ⚠ **Sharpened 2026-08-09, and the old "the capture
  that would have settled it is gone" is no longer why it is open.** Static RE
  found that the vendor's updater **never reads `0x0030` at all** (a confirmed
  absence, with the search stated), so no binary can relate the two fields. What
  settles it is **one read-only RACE `0x1C07` round trip**, which needs the
  transport parameterisation + framing of downstream spec 1 above and nothing
  else — no flash, no capture. ⚠ Separately and already confirmed: even a "same
  field" answer leaves `check` comparing the wrong quantity, because the vendor
  gates on the **partner** version while `read_version` returns one role-less
  value. `docs/known-issues.md`; `docs/re/airoha-flash-protocol.md`, *The verdict
  on EEPROM `0x0030`*.
- **Can the DeathAdder *mouse* (not the receiver) be flashed from Linux over
  BlueZ/GATT?** Its vendor path is stock **Nordic Secure DFU**, a published
  protocol with existing Linux tooling — so this is plausible, but it is a
  completely different transport from the hidraw path razerfw has today.
- **Does a device that failed *mid-program* still answer `0x10`/`0x80`?** Now
  the highest-value unknown, and only a real *failed* flash can settle it —
  the 2026-08-08 flash succeeded outright, so this is untouched. It decides
  whether the recovery path is a genuine safety net or covers only clean
  bootloader entry. Post-D2 rider: does the ~5-minute self-exit also happen
  with a half-written image, and where does it jump? Probably not answerable
  before it happens by accident.
- **What triggers the Ornata bootloader's self-exit?** Observed once
  (2026-08-07): idle bootloader exited to the application at t+299 s. An
  inactivity watchdog (~5 min) and an internal key-scan trigger both fit; the
  operator pressed keys near the exit, and keys cannot reach the host (no
  endpoints) but the MCU scans its matrix regardless. A second entry with
  hands off the keys would settle it — needs maintainer authorisation.
  ⚠ **The usbfs round-trip did not settle it**: it exited the bootloader
  deliberately after 0.9 s and never idled, so there was nothing to observe.
  Settling it costs a deliberate ~5-minute wait in the bootloader.
  ⚠ **The 2026-08-08 recovery-net rehearsal raised the lower bound to
  ~51 s** (its longest `--pause-in-bootloader` pause, released by Ctrl-C,
  `roundtrip-20260808-143343.md`) without settling anything — it neither
  distinguishes a watchdog from an absolute timer nor closes much of the gap
  to 299 s. Still needs the deliberate ~5-minute wait to answer.
- ✅ **`wait_for_usb_id` returns before the hidraw nodes exist — fixed in code
  by stage 5's `wait_for_flashable_device` (Task 9), still unverified on
  hardware.** The round-trip logged `returned as 1532:02a2 on None` — it
  matched the USB device the instant it enumerated, ahead of
  `usbhid`/`razerkbd` binding. `recover`'s post-flash version read now waits
  for a verified control interface over an actual hidraw node before reading,
  rather than racing it — but the 2026-08-08 flash did not exercise this
  either: the version-read confirmation it guards never ran, due to the
  separate `update`→`recover` `read_version` bug fixed the same day
  (`21066ed`, see "Write path" above). `wait_for_usb_id` itself is unchanged
  and still returns on the PID alone, so any *other* new caller must still
  choose the right one deliberately.
- **Is the DeathAdder receiver's bootloader also EP0-only?** Its updater
  declares the same `1532:110E` and the same framework; if its bootloader is
  also endpoint-less, the usbfs transport is a family requirement, not an
  Ornata quirk. Unknowable without entering it, which is not authorised.

**Answered:**

- **Do `DFUErase`/`DFUProgram`/`DFUVerify` work as reversed? YES** — settled
  2026-08-08 by the first successful flash. `DFUErase 0x00002000..0x00006d18`
  returned `ok` in 206 ms; the 309-chunk program walk and the 309-chunk
  verify walk both completed with **zero retries**; the device came back
  reading `2.01.00`. Full account: `docs/hardware-notes.md`, "The first
  flash". ⚠ This says nothing about failure handling — zero retries means the
  retry machinery, the partial-walk summaries, and the recovery-from-failure
  path were never exercised, because nothing failed.
- **Is the erase/retry budget enough for a real erase (R2)? The number is in:
  206 ms**, against the 5 s wall-clock budget stage 5 gave `DFUErase` and the
  ~36 ms per-command allowance every other DFU command shares. ⚠ **Be careful
  what this proves.** From the flash's record alone you cannot tell whether
  the *old* ~36 ms budget would have failed: 206 ms of EP0 blocking (the
  mechanism `DFUExit` already demonstrated) and 206 ms of BUSY polling are
  indistinguishable from the log. The honest claim is "erase took 206 ms and
  the 5 s budget was nowhere near tested," not "the 5 s budget saved the
  flash."
- **Does `EnterDeviceMode` set a sticky "update pending" state? NO** — settled
  2026-08-07 by the executed D2 round-trip, the single assumption its safety
  case rested on. The application image survived entry and the idle bootloader
  returned to it on its own at t+299 s. Also observed: entry is *acknowledged*
  (`status 0x02`, ~2 ms) before the reboot, where the vendor's code expects
  silence; `1532:110e` is real and now indexed; `bcdDevice` carries the
  application PID (`0x02a2`). And the run's biggest finding was structural:
  **the bootloader has no interrupt endpoints, Linux `usbhid` refuses to bind
  it, and razerfw's entire hidraw-based bootloader path cannot reach it** —
  see Current state and `docs/hardware-notes.md`, "The D2 round-trip".

- **Does razerfw's version gate read the same field Razer's updater compares
  against? Yes — and the Ornata is genuinely outdated.** Settled 2026-08-07 by a
  maintainer-authorised **read-only** probe (`tools/ornata_version_probe.py`,
  n=20/condition, 60/60 deterministic, no BUSY even with the daemon running).
  `0x87` (the updater's command for devtype 2) returns
  `02 00 02 00 00 00 00 00`; `0x81` (ours and OpenRazer's) returns `02 00`. The
  shared bytes are identical, so it is the same field. The updater renders
  `arguments[0..2]` as `M.NN.PP`, so **this keyboard is on `2.00.02`** against an
  index target of `2.01.00` — `check`'s "outdated" is right on the merits.
  ⚠ Two riders. **`0x81` drops the patch byte**, so razerfw displays `2.0` where
  Razer displays `2.00.02`; harmless now, and wrong only for a target sharing
  major *and* minor with the device while differing in the patch, device ahead.
  And **this firmware ignores the transaction id on reads** (`0x87` identical at
  `0x00` and `0xff`), as the DeathAdder's `0x93` did.
  ⚠ **Bigger than the question it answered:** this is the project's **first
  on-the-wire confirmation of a row from the flash-protocol command table** —
  class, id, `data_size`, "sends no arguments" and the managed rendering all
  predicted from the disassembly and all observed exactly. It says nothing
  directly about the DFU rows; it is the first evidence that the *method* that
  produced them yields correct rows. `docs/hardware-notes.md`,
  `docs/re/ornata-conformance-review.md` (R3).

- **Why OpenRazer returns `v0.0` on the Ornata V3 X: the 600 µs wait, and BUSY
  swallowed as success.** Settled 2026-08-07 by a read-only 2×2 factorial
  (`tools/ornata_zero_probe.py`, n=40 per cell). At 31 ms **both** interfaces
  read `v2.0` 40/40; at 600 µs both fail at the same rate (14/40 if2, 13/40 if1).
  **The interface is irrelevant** — which kills the obvious-looking upstream
  patch (adding the X variants to the `report_index = 0x02` group), since that
  changes only the interface. Every failure is `status = 0x01`
  (`RAZER_CMD_BUSY`): the device has not prepared the answer, and OpenRazer
  deliberately treats BUSY as success, then formats a zeroed buffer. ⚠ The busy
  reply carries `data_size = 2`, so `StandardDriver`'s `data_size` guard does
  **not** catch it — only its strict `status == 0x02` check does. A wait sweep
  puts the threshold **between 1 ms and 2 ms** (600 µs → 30% busy, 1 ms → 12%,
  2 ms and above → 0/40), so this keyboard needs ~3× the wait OpenRazer gives
  every keyboard. Likely not V3-X-specific. Report and patch:
  `docs/upstream/openrazer-ornata-v3-x-busy.md`; detail in
  `docs/known-issues.md`.
- **What `DFUAbort` and `DeviceReset` do — and whether a bootloader-stranded
  device can be recovered.** Settled 2026-08-07 by a full static pass over the
  2025 DLL (`docs/re/ornata-v3-x-updater.md`, "The flash protocol"). Two parts:
  - **Neither export is a recovery primitive.** `DeviceReset` is the 2022
    `BackToDefult` renamed — identical wire command `class 0x00 / id 0x0b`, an
    *application*-mode class, called only after a successful flash. `DFUAbort`
    (`class 0x10 / id 0x04`) is genuinely new but is **dead code**: `AbortBL`
    appears exactly once in the whole updater, its own definition, with no
    caller. Its wire semantics are unknowable statically.
  - ⚠ **But Razer's updater *does* recover a bootloader-stranded device**, via
    the managed layer's startup probe order rather than any export: it opens the
    **bootloader** PID before the application PID, and if that succeeds it skips
    `EnterBLMode()` and goes straight to erase/program/verify/exit. Recovery is a
    *restart of the tool*, not an in-process rollback — on failure the updater
    does nothing at all. **The whole path is stock HID** (`blver 2.0` never
    touches WinUSB), so nothing in it is Windows-specific. **This changes the
    risk profile constraint 7 rests on** — from "no recovery tool can exist on
    Linux" to "a specified recovery path exists that has never been executed or
    observed". Constraint 7 stands as written; whether it should is the
    maintainer's call and phase 3b's spec's.
- **Which interface a flash must use on the Ornata: interface 2.** The updater
  selects devices by `FeatureReportByteLength == 91` and nothing else — there is
  no usage-page filter anywhere in the DLL. Reading all three report descriptors
  shows **only if2 declares any Feature item at all** (`95 5a b1 01`, 90 bytes,
  vendor page); if0 and if1 declare none. So Razer's updater necessarily uses
  if2, which is where razerfw's detection already points. Inferred from host code
  plus descriptors, not observed.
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
  flash libraries — see `docs/re/blackshark-v3-updater.md`. The native side is
  now reversed too: `docs/re/airoha-flash-protocol.md`.
- **What USB PID does the BlackShark present in bootloader mode? None — there is
  no bootloader mode.** Settled 2026-08-09 as a *confirmed absence*: no
  bootloader-entry command, no second PID, no PID transition at any point. The
  FOTA session is opened inside the running firmware (`0x1C08`) and — *inferred*,
  not confirmed — the device reboots itself after commit and comes back on the
  same VID/PID, with the host only waiting. The master spec's guessed
  `1532:110D` is unsupported by anything in the vendor's binaries, and
  `bootloader_usb_id` stays `null` — not pending an observation, but because
  there is nothing to observe. `docs/re/airoha-flash-protocol.md`, *Bootloader /
  update-mode entry* and *Reset & re-enumeration*.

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
