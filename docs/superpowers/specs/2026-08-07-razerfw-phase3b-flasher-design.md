# razerfw Phase 3b — The Flasher, Recovery First

**Date:** 2026-08-07
**Status:** **D1 approved** (2026-08-07); Stages 0–3 done. **D2 approved and
EXECUTED (2026-08-07)** — outcome in `docs/hardware-notes.md`, "The D2
round-trip": entry worked and was acknowledged, `1532:110e` observed, no
sticky entry state (the bootloader self-exited to the intact application at
~t+299 s), **and the bootloader is EP0-only, which Linux usbhid will not
bind — no DFU-mode command could be sent and Stage 5 is now blocked on a
usbfs transport, not on protocol work.** **D3 is not approved** and may not
be inferred from D2 or its benign outcome — see "The constraint-7 decision".
**Parent spec:** `2026-07-24-razer-firmware-updater-design.md`
**Predecessor:** `2026-08-06-razerfw-phase3a-mouse-static-re-design.md`

## Why this spec exists

Phase 3a′ closed with a stated limitation: the flash protocol could be
*specified* but never *proven*, because the golden-trace capture is permanently
blocked, and phase 3b would therefore implement against RE-only ground truth **on
devices with no recovery path**. It left the go/no-go to this spec.

Two things changed on 2026-08-07 that this spec exists to act on.

**1. The Ornata V3 X flash protocol is now fully reversed**, statically — not an
orientation sketch. Command classes and IDs, chunk size, delays, retry counts,
address encoding, the managed call order, the bootloader identification command,
and two transport-helper deltas the earlier export-level diff missed. See
`docs/re/ornata-v3-x-updater.md`, "The flash protocol".

**2. The "no recovery path" premise was wrong about the protocol.** Razer's
updater *does* recover a device already stuck in bootloader mode — it probes the
bootloader PID **before** the application PID at startup, and if it finds one it
skips bootloader entry and re-flashes directly. The whole path is stock HID
(`blver 2.0` never touches WinUSB), so nothing in it is Windows-specific.

That second point does not make flashing safe. It changes the shape of the risk
from *"a failed flash is permanent"* to *"a failed flash is recoverable by a code
path that has never been executed"*. This spec is built around closing that gap
before spending it.

## The core argument: recovery before flashing

The obvious ordering — build the flasher, then build recovery for when it fails —
is backwards, for three reasons.

1. **Recovery is nearly free once the flasher exists, and vice versa.** Recovery
   *is* `DFUErase` → `DFUProgram` → `DFUVerify` → `DFUExit` against
   `1532:110E`. The flasher is the same four commands with `EnterDeviceMode`
   bolted on the front. Writing recovery first means the flasher is ~1 function
   of additional surface, not a separate project.
2. **The first write is the dangerous one, and recovery is what makes it
   survivable.** If the flasher lands first, the first bootloader entry happens
   with the rescue unwritten. That is the exact configuration constraint 7 was
   written to prevent.
3. **Recovery can be exercised without ever erasing anything.** This is the part
   that makes the whole cycle tractable, and it is the next section.

## The round-trip: how to buy information without spending the device

The bootstrap problem looks circular — recovery cannot be tested without a
device in bootloader mode, and getting one requires the write constraint 7
forbids. It is not actually circular, because **bootloader entry and firmware
erasure are separate operations** and the vendor protocol lets us do the first
without the second.

> **Enter the bootloader, identify the device, and exit. Erase nothing.**
>
> `EnterDeviceMode(mode=1)` → device re-enumerates as `1532:110E` →
> `GetDevPIDInBootloader` (`class 0x10 / id 0x80`) must return `0x02A2` →
> `DFUExit` (`class 0x10 / id 0x05`) → device re-enumerates as `1532:02a2`.

That sequence answers, in one experiment, four of the questions that no amount of
further static RE can touch:

- Does `1532:110E` enumerate at all? (Vendor-declared, never observed.)
- Does the bootloader answer `0x10`/`0x80` at transaction id `0x00`?
- What is the re-enumeration timing, in both directions?
- Can we get **out** again?

**Why this is meaningfully safer than a flash:** the application firmware is
never touched. A bootloader whose application image is intact and valid has
somewhere to jump back to; that is the ordinary path the vendor's updater takes
on every successful update. The failure mode that strands a device — an erased or
half-written image with no valid application to return to — is not reachable,
because no erase is issued.

**It is not zero risk, and the spec must not pretend otherwise.** Two failure
modes, and the second one undercuts the argument above rather than merely
qualifying it:

1. A bootloader that refuses to exit, or does not re-enumerate, leaves the device
   in bootloader mode. That is precisely the scenario `recover` is written for —
   which is why `recover` must be complete and reviewed *before* this step. This
   is the whole reason for the ordering.
2. ⚠ **The "application firmware is intact" argument assumes `EnterDeviceMode`
   does not itself invalidate it.** Some bootloaders set a sticky "update
   pending" flag on entry and refuse to return to the application until a
   successful program completes; on such a device, entering the bootloader is
   *already* the irreversible step and the round-trip buys nothing that a flash
   would not. **Nothing in the RE tells us which kind this is** — the vendor's
   updater never enters the bootloader without going on to flash, so its code
   cannot distinguish the two behaviours.

   This is the single assumption the round-trip's safety case rests on, and it is
   unverified. It is stated here so the maintainer is deciding with it in view
   rather than around it. The mitigation is not an argument, it is preparation:
   `recover` complete, reviewed, and the image already downloaded and
   sha256-verified **before** entry, so that if the device does refuse to return,
   the immediate next command is a real flash rather than a scramble.

⚠ **`DFUExit` returning an error is expected, not a failure.** It polls once
(`getrepretry = 1`) because the device reboots and cannot answer. Success is
judged by re-enumeration, never by the return code. A flasher that treats the
`DFUExit` timeout as an error will report a successful flash as failed and
invite a destructive retry.

## The constraint-7 decision

Constraint 7 forbids sending a bootloader-entry, erase, write, or reset command
to any device until a reviewed flasher exists. **This spec does not relax it, and
implementing this spec does not authorise a write.** What it does is define
exactly what a maintainer would be authorising, so the decision can be made once,
explicitly, rather than drifting.

The decision has three parts, and they can be taken separately:

| | What it authorises | Reversible? |
|---|---|---|
| **D1** | Implement everything. No device I/O beyond the existing read. | Yes — code only |
| **D2** | The **round-trip** on the Ornata V3 X only: enter bootloader, identify, exit. No erase. | Mostly — see above |
| **D3** | A **full flash** of the Ornata V3 X. | No |

**D1 requires no decision and is where this cycle should start.** Nothing in
"Stages 0–2" below touches hardware. **D1 was taken on 2026-08-07 and Stages
0–2 are done.**

D2 and D3 are the maintainer's alone. **D2 was taken on 2026-08-07**, after the
Stage 3 gate closed and R3 settled — exactly the ordering recommended below.
The operator procedure is `docs/ornata-d2-runbook.md`. **D3 has not been
taken** and remains a separate conversation informed by what D2 actually
observes; taking D2 did, however, include accepting `recover --confirm
--allow-untested` as the response to a stranded round-trip, per the abort plan.

**What stays forbidden regardless:**

- Any write to the **BlackShark** (daily driver, three images, Airoha protocol
  still unreversed) or the **DeathAdder** receiver or mouse (not expendable; the
  mouse's bootloader is BLE Nordic DFU, which razerfw has no transport for).
- Bootloader entry as a *probe* on anything, including the Ornata, outside the
  staged round-trip defined here.
- Deriving the `EnterDeviceMode` mode byte from an index field, config, or user
  input. It is a code constant. See "Safety invariants".

## Locked decisions

1. **One device: `1532:02a2`, the Ornata V3 X.** It is the only device the
   maintainer has declared expendable, and it is the easiest target the project
   has: wired (no battery gate, no sleep states), one image, one stage, one PID
   that never switches, no BLE leg.
2. **Recovery ships before flashing.** `recover` is implemented, tested and
   reviewed first; `update` is built on top of it.
3. **Ground truth is RE-only, and every claim carries the RE doc's confidence
   label.** There is no capture and there will not be one.
4. **The vendor updater is not the specification.** Where Razer's code is
   demonstrably buggy (the `EnterDeviceMode` ABI mismatch, the `DFUVerify`
   overrun) razerfw targets what the device accepts, not bug-for-bug parity.
   Where the vendor does something odd but load-bearing (`DFUProgram`'s literal
   `data_size = 8`) razerfw reproduces it exactly.
5. **`--dry-run` stays the default.** Every write path requires an explicit,
   unambiguous opt-in flag; there is no way to flash by omitting an argument.

## Non-negotiable constraints

Unchanged from CLAUDE.md 1–7. Three become load-bearing rather than theoretical
this cycle:

- **Constraint 2/3 (checksums, indexed blobs only).** The flasher writes bytes
  from `release.blobs`, verified against the index sha256, with no override on
  any code path. This is the constraint most likely to be eroded by a
  "just this once" debugging shortcut. It does not bend.
- **Constraint 6 (OpenRazer cooperation).** Reads cooperate, writes manage the
  daemon lifecycle: stop, flash with exclusive access, restart.
- **Constraint 7.** See above.

## Facts this design rests on

Everything here is already established and must not be re-derived. Sources in
brackets.

| Fact | Value |
|---|---|
| Target | `1532:02a2`, Ornata V3 X, reads `2.0`, index target `2.01.00` |
| Control interface | **interface 2** (`/dev/hidraw9`), `control_verified=True` [descriptors; and it is the only interface declaring a 91-byte Feature report, so it is also what Razer's updater must use] |
| Access | hidraw is `root:root 0600` — keyboards get no uaccess ACL. **Root required.** |
| Image | one blob, `0x2000`–`0x6D18`, **19,736 bytes**, sha256 `abb2f88b…`, `transport: usb` |
| Chunking | `PACKLEN = 64` → **309 calls**: 308 × 64 B, then 24 B at `0x6D00` |
| Erase args | `00 00 20 00  00 00 6D 18` (big-endian start, end) |
| Bootloader | declared `1532:110E`; identity is `class 0x10 / id 0x80 / data_size 9`, reply `(args[7]<<8)\|args[8]` must equal `0x02A2` |
| Framing | 91-byte feature report, report ID `0x00`, transaction id `0x00`, CRC computed |
| DFU delays | `delaytime = 2` ms for program and verify; erase/exit 2 ms |
| Read wait | **≥ 2 ms** — this device answers `RAZER_CMD_BUSY` below that; `StandardDriver`'s 31 ms is fine [`docs/known-issues.md`] |

## Stage 0 — Correct what is already wrong (no device I/O) — ✅ **DONE 2026-08-07**

Three existing defects would each be most damaging at exactly the wrong moment.

**Status:** implemented under D1. 0a is a real code fix with tests (the
regression was verified by reverting the fix and watching the integration test
report `unknown device`). 0b and 0c are documentation, because **neither can be
enforced before the write path exists** — `run_update` currently has no version
gate at all, so a `version_source_block` predicate would have no caller. Inventing
one now would be speculative; the enforcement lands in Stage 1 alongside the code
that needs it. The docstrings are written so that the person building Stage 1
cannot miss the constraint.

**0a. `GENERIC_BOOTLOADER_IDS` names the wrong PID.** `index/resolver.py` carries
`{"1532:110d"}` — the master spec's *guess*. The RE says `1532:110E`. A device
stranded at `110E` would today be reported as `unknown device` rather than
`IN BOOTLOADER`, which is the single worst moment for a wrong message. Fix to
`110e`, keep `110d` (it is a real generic Razer bootloader ID, just not this
one), and add a test pinning both.

**0b. `transaction_id` in the index is a *read* parameter and is not documented
as one.** The index carries `0xff` for this device because that is what
`razer_attr_read_firmware_version` sends. **The DFU commands use `0x00`**, left
by the vendor's `memset`. These are different things and must not be conflated:
the flasher must not reach for `entry.transaction_id`. Rename nothing; document
the field, and give the flash path its own module-level constant.

**0c. `check` must not trust OpenRazer for this family.** D-Bus and sysfs both
return `v0.0` about 30% of the time on this keyboard. A flasher that gates on a
version read which is silently wrong a third of the time will decide to reflash
an already-current device. The preflight version read must come from the
**direct** driver read, not the cascade. Documented on `read_version_layered`;
**Stage 1 must add the gate**, calling `read_version_over_hidraw` directly.

## Stage 1 — The bootloader transport and `recover` (no device I/O) — ✅ **DONE 2026-08-07**

**Status:** implemented under D1, 384 tests green. Two deviations from this
section as written, both deliberate:

- **`enter_bootloader` was not implemented.** It is listed below, but recovery
  never needs it — `recover` targets a device that is *already* in the
  bootloader. Leaving it unimplemented means that through the whole of stage 1
  there is no code path in razerfw capable of sending `command_class 0x00 /
  command_id 0x04`. It moves to stage 2 with `update`.
- **`start_address` had to be added to the index schema first.** The flash
  commands take absolute addresses and nothing in the index said where an image
  loads. Recorded below.


**New: `drivers/ornata.py` → `OrnataDriver(StandardDriver)`**, or a shared
`drivers/dfu.py` mixin if a second standard-protocol family lands. Start with the
former; generalise when there is a second caller, not before.

Responsibilities, each a thin wrapper over the 91-byte framing already in
`transport/report.py`:

- `enter_bootloader()` — `class 0x00 / id 0x04`, `data_size 2`,
  `args = [MODE, 0x00]`, tid `0x00`, retry 5, delay 2 ms.
- `identify_bootloader()` — `class 0x10 / id 0x80`, `data_size 9`; returns
  `(args[7] << 8) | args[8]`.
- `erase(start, end)` — `class 0x10 / id 0x01`, `data_size 8`, both addresses
  big-endian 32-bit.
- `program(addr, chunk)` — `class 0x10 / id 0x02`, **`data_size` literal `0x08`**,
  `args = [len, addr BE32, *chunk]`.
- `verify(addr, length)` — `class 0x10 / id 0x83`, `data_size 5`,
  `args = [len, addr BE32]`; read back **exactly `length` bytes**, clamped.
- `exit_bootloader()` — `class 0x10 / id 0x05`, `data_size 0`, single poll.

**New: `core/bootloader.py`** — enumeration and re-enumeration. Waiting for
`1532:110E` to appear (and for `1532:02a2` to reappear) with a timeout, selecting
its control node by **report descriptor**, never by node number.

**`recover` becomes real**, driving: find a bootloader-mode device → identify it
→ resolve the index entry by the application PID it reports → verify the blob
sha256 → erase → program → verify → exit → confirm re-enumeration.

⚠ **Blocked on a schema gap this spec missed.** `DFUErase` and `DFUProgram` both
take absolute addresses, and **nothing in the index says where an image loads**.
`Blob` carries `role`, `sha256`, `source`, `transport`, `path`, `encoding` and
the resource key names; `FirmwareRelease` carries `version`, `url`, `sha256`,
`blobs`. There is no address field anywhere, and razerfw's Python path does not
reproduce the Intel-HEX extraction (the C# `tools/extract-resources` does that
for indexing), so it cannot recover the `0x2000` base from the blob either.

`recover` therefore cannot be completed as specced. The fix is a
`start_address` on `Blob`, required when `encoding` is `intel_hex_lines` or
`concat_sectors` and the transport is `usb`. It is a small change, but it is a
**schema** change with an index migration and its own tests, so it is called out
here rather than smuggled into an orchestration commit.

Note what the gap implies about the current index: an entry can pass every
existing validation and still be unflashable. Worth a test that a `usb` blob
without a load address is rejected at load time, so this cannot recur silently
for the next device.

## Stage 2 — `update`, and the fake bootloader (no device I/O) — ✅ **DONE 2026-08-07**

**Status:** implemented under D1, 424 tests green, nothing run against hardware.
`update` really is one delegation to `run_recover` — the claim below held. Four
things worth knowing that this section did not say:

- **`enter_bootloader` returns the device's reply, or `None`, and never raises
  after a successful send.** A device that entered the bootloader has already
  rebooted and cannot answer, so silence is the expected outcome of *success* —
  the same argument this spec makes for `DFUExit`, which it did not make for
  entry. Razer's `EnterBLMode()` discards the return value and waits on a 50 s
  arrival timer. Success is judged by re-enumeration. The reply is returned
  rather than dropped only so Stage 4 can record whether one arrived, which is
  one of the four questions the round-trip exists to answer. A failure to
  *send* does still raise: nothing reached the device, so there is nothing to
  wait for.
- **The image is downloaded and sha256-verified before entry, not after.**
  Stage 4's preconditions demand this and a naive "recover with entry in front"
  would have done it the other way round. The inner `recover` re-verifies from
  cache, so the check exists twice on purpose.
- **New `core/payload.py`** holds blob selection and the constraint-3 checksum,
  shared by both commands, so the rule that no flag bypasses the hash lives in
  exactly one place and cannot be eroded in one caller only.
- **`update` refuses any family whose driver has not overridden
  `enter_bootloader`.** That is what keeps it off the BlackShark and the
  DeathAdder without answering the open question about an `expendable` index
  field — the guard is structural, and no safety-relevant flag moved into data.

Deferred from stage 2 and **landed as the first item of stage 3**: the flock.
Both commands now hold it for the whole operation, dry runs included. Doing it
surfaced a defect in the existing scaffolding that is worth recording, because
it had been sitting there since phase 2: `DEFAULT_LOCK` was
`~/.local/state/razerfw/razerfw.lock`, and a **per-user** lock does not exclude
the two processes most likely to collide on this hardware — the keyboard's
hidraw node is root-only, so a flash runs under `sudo` while a `check` or a dry
run runs as the user. Two `Path.home()`s, two lockfiles, no exclusion. It is now
`/run/lock/razerfw.lock`, created `0666` so a root-created lock still excludes a
later unprivileged run, and it **fails closed**: if the lock cannot be taken the
command refuses rather than proceeding unlocked.

`update` is `recover` with `enter_bootloader()` and a re-enumeration wait in
front. That is the whole difference, and if it turns out to be more, Stage 1's
decomposition was wrong.

### `enter_bootloader` — the command stage 1 deliberately did not write

This is the irreversible one. It arrives here, and the bytes are restated in
full rather than left as a cross-reference, because "I remembered the layout"
is not an acceptable standard for this particular function.

| offset | value | field |
|---|---|---|
| idx0 | `0x00` | HID report ID |
| idx1 | `0x00` | status |
| idx2 | `0x00` | transaction id — **not** the index's `0xff` |
| idx3–4 | `0x0000` | remaining packets |
| idx5 | `0x00` | protocol type |
| idx6 | `0x02` | data_size |
| idx7 | `0x00` | **command_class** |
| idx8 | `0x04` | **command_id** |
| idx9 | `0x01` | **mode** |
| idx10 | `0x00` | argument 1 |

91-byte feature report, CRC computed. `getrepretry` 5, delay 2 ms.

Three things that are easy to get wrong, each of which has bitten someone:

1. **The mode byte is a module-level constant** (`_BOOTLOADER_MODE = 0x01`) and
   is never a parameter, never index data, never CLI input. CLAUDE.md
   constraint 7 says this explicitly and gives the reason: OpenRazer's
   `set_device_mode` is the *same* `0x00`/`0x04` command with a clamped mode, so
   the mode byte is most of what separates a routine call from an irreversible
   one. Add the test that no call site passes a variable.
2. **Do not reproduce the vendor's ABI bug.** Razer's 2025 `EnterDeviceMode`
   reads an undeclared third argument off uninitialised stack and uses it to
   pick both the report-ID byte *and* whether to send a 91- or 64-byte report,
   the latter with no CRC. Send report ID `0x00`, 91 bytes, CRC computed —
   which is what our read path already does successfully on this device.
3. **`update` must refuse if the device is already in bootloader mode.** That is
   `recover`'s job, and entering the bootloader from the bootloader is
   undefined. Safety invariant 6.

### Also in scope for this stage

- **Replace the phase-2 `run_update` stub** in `core/session.py`. It predates
  all of this and hard-stops at a `pass` where the flash would go.
- **Align the CLI.** `update` still takes `--dry-run`; `recover` now takes
  `--confirm`, and for the reason given in stage 1 — a dry run is the default,
  so writing is what you ask for. `update` should match, and the flag names
  should not differ between two commands that do nearly the same thing.

**Testing without hardware: a fake bootloader.** `tests/fakes/fake_bootloader.py`
implements the documented DFU state machine as a `Transport` — accepting erase,
accumulating programmed chunks, answering verify from what it stored, and
enforcing the state machine (program before erase must fail). The flasher is then
testable end to end in CI.

⚠ **State the limitation in the module docstring, because it is easy to
misread.** The fake is built from the same RE as the implementation, so it proves
the implementation matches *our understanding of* the protocol. It cannot catch
an error in the RE itself. It is a regression harness, not an oracle. The
golden-trace tooling that would have been an oracle has no capture and never
will.

Cases the fake must cover, because they are the ones that brick devices:

- `DFUExit` timing out is **success**, judged by re-enumeration.
- A `DFUProgram` reply carrying `command_id 0x06` (not `0x02`) with
  `remaining_packets == 0` is **accepted** — the 2025 transport helper added this
  alias and a strict matcher will hang.
- A `DFUVerify` reply whose device-supplied length exceeds the requested length
  is **clamped**, not trusted. Razer's own code overruns both buffers here.
- The final short chunk (24 B at `0x6D00`) programs and verifies correctly.
- A mid-flash failure leaves a **clear, actionable** message naming `recover`.

## Stage 3 — Review gate (still no device I/O)

Before any hardware step, and this is the gate D2 hangs on:

**Status: ✅ DONE 2026-08-07.** All four items below. It found two real defects,
which is the answer to whether the gate was worth the delay.

- ✅ **The flock** (2026-08-07). Held by both write commands for the whole
  operation; machine-wide rather than per-user; fails closed. See the stage 2
  note above for the defect this uncovered.
- ✅ Full test suite green — **442 tests**, including the fake-bootloader
  end-to-end path.
- ✅ A **line-by-line review against `docs/re/ornata-v3-x-updater.md`**, checking
  every emitted byte against the RE table — not a code review for style, a
  conformance review. Written up as
  **`docs/re/ornata-conformance-review.md`**, done from the RE documents toward
  the code rather than the reverse, and carrying its own findings, deliberate
  divergences and residual risks.
  - **F1 (high):** `RAZER_CMD_BUSY` was treated as a hard failure instead of
    "ask again", and neither the vendor's reply-poll loop nor its three-send
    outer loop existed. Most exposed on `DFUErase`, which has no higher-level
    retry above it — so the failure mode was a *spurious* erase failure that
    strands a device that was working. This keyboard is already documented
    answering BUSY to a slightly-too-short wait.
  - **F2 (medium):** verify was not retried, while the vendor retries it to the
    same budget as program. One slow read-back would have failed a flash whose
    image was already complete and correct on the device.
  - Both fixed, both covered by tests that fail without the fix.
- ✅ Every safety invariant below has a test that fails if it is violated.
- ✅ A written **abort plan**: `docs/ornata-abort-plan.md`. Its most useful
  content turned out not to be about firmware — the device being flashed is the
  operator's keyboard, and after entry it stops being one, so a second keyboard
  must be plugged in first. It also states plainly what this spec had left
  implicit: **if a round-trip strands the device, recovering it means performing
  the flash D3 would have authorised.** `recover` is erase → program → verify →
  exit; there is no "just exit" command. Taking D2 means accepting D3 under
  duress, and that is worth knowing before rather than at the keyboard.

## Stage 4 — The round-trip (**requires D2**)

**Status: EXECUTED 2026-08-07** (operator-run per `docs/ornata-d2-runbook.md`;
full account in `docs/hardware-notes.md`, "The D2 round-trip"). Of the four
questions below: `1532:110E` enumerates — **yes, observed**; re-enumeration
timing — **~1 s in, self-exit at ~t+299 s back**; can we get out — **yes,
observed once, via the bootloader's own idle exit** (`DFUExit` was never
sent); does the bootloader answer `0x10`/`0x80` at tid `0x00` — **still
unanswered**, because the bootloader is EP0-only, `usbhid` never bound it,
no hidraw node existed, and the command could not be issued. The sequence
below therefore executed only through its entry leg; identify and exit await
the usbfs transport. Writing it needed
no decision — D1 covers implementation — and having it written *before* the
decision is the same ordering that put `recover` before the flasher and the
abort plan before the incident: the choice is made with the code in front of
you rather than as an abstraction.

Three things about the implementation this section did not specify:

- **Every observation is written to disk and flushed as it happens**, not
  printed at the end. The device being driven is the operator's keyboard, and
  after entry it stops being one — nothing may depend on the terminal surviving.
  A test pins that the log already contains the preconditions and the
  application-mode descriptors *before* the entry command goes out.
- **It captures every hidraw report descriptor the instant the bootloader
  appears, before asking the device anything.** That is the R1 answer from the
  conformance review, and it is the observation least likely to survive an
  improvised recovery. If the bootloader's control interface comes back
  `control_verified=False`, the log says in as many words that `recover` would
  have refused this device — which is the sentence the operator needs.
- **"index entry marked expendable" was not implemented as an index field.**
  Whether `expendable` belongs in the index is an open question below that the
  maintainer has not decided, and the command that sends the irreversible byte
  is the wrong place to pre-empt it. `ROUNDTRIP_USB_ID` is a module constant —
  the most restrictive option available, and reviewable in a diff.

`razerfw roundtrip --confirm-bootloader-entry`. A separate command, not a flag on
`update`, so it can never be reached by fat-fingering the flash path. The flag
shares no prefix with `--confirm`, so shell history cannot carry you from one to
the other either.

Preconditions, all enforced in code, all hard failures:

- Device is `1532:02a2`, `control_verified=True`, index entry marked expendable.
- OpenRazer daemon stopped; lockfile held.
- No erase or program code path is reachable from this command. ✅ Enforced as a
  property of the module's syntax tree, not a promise in a docstring: a test
  walks `core/roundtrip.py` for calls to or imports of `erase`, `program`,
  `verify_region`, `write_image` or `run_recover` and fails on any of them. This
  command's entire safety argument is that it is not a flash, so the guarantee
  should not rest on nobody adding one later.
- **The firmware image is already downloaded and sha256-verified on disk.** Not
  because the round-trip writes it, but because failure mode 2 above turns the
  next five minutes into a real flash, and that is not the moment to discover the
  download is broken or the checksum does not match.

  ⚠ **This precondition could not be met when it was written, and that was the
  gap the whole spec missed.** Every blob in the index is `source: resource` —
  the images are generated at runtime from the updater's .NET `.resources`
  table, and razerfw's Python path could not do it; only the C#
  `tools/extract-resources` could. So `extract`, `roundtrip`, `recover
  --confirm` and `update --confirm` all failed identically on every device.
  **Constraint 7 was never what stood between razerfw and a flash; this was.**

  It went unnoticed because every test in the write path injects `extract` as a
  fake — which is what made them hardware-free, and also what made them blind to
  the real one — and because the conformance review checked the protocol rather
  than the acquisition path. It was found the first time the no-flag rehearsal
  was run against real hardware, which is the argument for rehearsals.

  Fixed 2026-08-07: `fetch/dotnet_resources.py` reads the format,
  `fetch/assemble.py` implements all three `BlobEncoding` layouts, and
  `tests/fetch/test_shipped_index_hashes.py` rebuilds all 7 indexed blobs from
  the real updaters and checks them against the indexed sha256 — 7/7
  byte-exact. **That is the only oracle this project has**, and it is worth
  being precise about its scope: it settles the image bytes, not the protocol.

Record everything observed — timings, PIDs, the identify reply, whether
`DFUExit` answered — into `docs/hardware-notes.md`. **This is the first
on-the-wire observation in the project's history**; every RE claim it touches
graduates from "inferred" to "confirmed" or gets corrected.

## Stage 5 — The flash (**requires D3, and D3 requires Stage 4 to have succeeded**)

`razerfw update --allow-untested --confirm-flash`. Not specced further here on
purpose: what it should look like depends on what Stage 4 observes, and writing
it now would be guessing.

## Safety invariants

Each gets a test that fails loudly if violated. These are the properties that
make the difference between a bug and a brick.

1. **The mode byte is a module-level constant.** `_BOOTLOADER_MODE = 0x01`,
   never a parameter, never from the index, config, or CLI. A test asserts no
   call site passes a variable.
2. **Blobs are filtered on `transport == BlobTransport.USB`** before any write.
   A `ble` blob reaching the USB path is a hard error, not a skip.
3. **No write to a node with `control_verified=False`.** A guessed interface is
   never a flash target.
4. **sha256 is verified against the index immediately before the first
   `DFUProgram`**, not only at download. No flag bypasses it.
5. **The version gate uses the direct read**, never D-Bus or sysfs, for this
   family.
6. **`update` refuses to run if the device is already in bootloader mode** — that
   is `recover`'s job, and entering the bootloader from the bootloader is
   undefined.
7. **The daemon is stopped before the first write and restarted in a `finally`**,
   including on crash. A machine left with OpenRazer down is a bad outcome; a
   flash interrupted by a daemon poll is a worse one.

## Testing

CI-safe, zero hardware, in addition to the 309 existing tests staying green:

- Every command's emitted bytes, asserted against the RE tables field by field.
- The seven invariants above.
- Chunking: 19,736 bytes → 309 chunks, the last one 24 bytes, addresses
  `0x2000`…`0x6D00`.
- Big-endian address encoding, including the `0x6D18` end address.
- Re-enumeration: appears, times out, appears as the wrong PID.
- The fake-bootloader end-to-end flash and verify.
- `recover` on a device whose `bootloader_usb_id` is `null` in the index refuses
  with a clear message (this is the shipped state — `1532:110E` is vendor-declared
  and unobserved, so the index correctly does not claim it yet).

## Explicitly out of scope

The BlackShark (Airoha protocol unreversed, daily driver); the DeathAdder
receiver and mouse; any BLE/GATT transport; `ReplayTransport` and golden traces
(no capture exists); auto-recovery or any unattended behaviour (constraint 4);
`0x0294`, the sibling SKU with different firmware and no hardware here; and
`DFUAbort`, whose wire semantics are unknown and which Razer's own updater never
calls.

## Known limitations, stated plainly

- **The RE has never been validated against a wire.** Every byte in this design
  comes from reading a Windows binary. Stage 4 is the first test of that, and it
  is deliberately the cheapest possible test — but see failure mode 2: "cheapest"
  is conditional on an assumption that cannot be checked in advance.
- **This spec details Stages 0–4 only.** Stage 5 is deliberately thin, because
  its design depends on what Stage 4 observes. If Stage 4 never happens, Stages
  0–3 still stand on their own as reviewed, tested code that writes nothing.
- **The fake bootloader cannot catch an RE error**, only an implementation error.
- **`1532:110E` is a vendor claim.** If the device enumerates as something else,
  Stage 4 stops there and the index gains a real `bootloader_usb_id`.
- **Recovery has never been executed.** The whole argument for this ordering is
  that it is better to have an untested rescue than none. That is a real
  improvement and it is not the same as safety.

## Open questions

- Does a device that failed **mid-program** still answer `0x10`/`0x80`? Only a
  real failed flash settles it, and it decides whether recovery is a genuine
  safety net or only covers clean bootloader entry. **This is the highest-value
  unknown in the project.**
- **Does `EnterDeviceMode` set a sticky "update pending" state?** If it does,
  bootloader entry is itself irreversible and the round-trip's safety advantage
  over a full flash disappears. Unanswerable statically — the vendor never enters
  the bootloader without flashing — and it is the assumption Stage 4 rests on.
- Does the Ornata's bootloader validate the transaction id? The DLL sends `0x00`;
  a `devtype 12` branch in the same DLL proves at least one Razer product wants
  `0xE0`.
- Does this bootloader use the `command_id 0x06` program-reply alias?
- Should `expendable` be an index field, or a config setting, or neither? An
  index field is self-documenting and reviewable in a diff; the counter-argument
  is that it puts a safety-relevant flag in data. It gates *whether* a write is
  attempted and never *what bytes are sent*, which is the distinction constraint
  7 draws — but it deserves an explicit decision rather than an assumption.
