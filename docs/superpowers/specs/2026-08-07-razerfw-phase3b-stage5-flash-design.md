# razerfw Phase 3b Stage 5 — The Flash

**Date:** 2026-08-07
**Status:** **Design only. D3 is NOT approved** and nothing here may be run
against hardware until it is. Stages 0–4 are done and Stage 4 (the round-trip)
**succeeded** — twice, the second time over usbfs, closing cleanly in 1.693 s.
**Parent spec:** `2026-08-07-razerfw-phase3b-flasher-design.md`, whose Stage 5
section was deliberately left thin pending exactly these observations.
**Evidence base:** `docs/hardware-notes.md`, "The usbfs round-trip";
`docs/re/ornata-conformance-review.md`.

## Why this spec exists now and not before

The parent spec said Stage 5 was "not specced further here on purpose: what it
should look like depends on what Stage 4 observes, and writing it now would be
guessing." Stage 4 has now been observed — two confirmed round-trips plus the
read-only EP0 probe between them — and it moved four things from assumption to
fact:

1. **`recover` would accept the bootloader.** Its 22-byte report descriptor
   wraps a vendor block byte-identical to the application interface 2's
   (`0600ff0902150025017508955ab101c0`), so `control_verified` is True. The
   recovery path is no longer hypothetical at its most important step. This was
   the single largest argument against attempting a flash and it is resolved
   favourably.
2. **`identify` and `DFUExit` work**, and `DFUExit` diverges from the RE in a way
   that matters: it *answers*, with `status 0x01` (BUSY), on a **successful**
   exit. Anything that gates on that byte would report success as failure.
3. **A DFU-mode command can block EP0 for ~378 ms** — roughly 10× the entire
   per-command retry budget. This is the R2 question arriving with a number
   attached.
4. **`wait_for_usb_id` returns before the hidraw nodes exist.** Harmless today;
   Stage 5 is where it stops being harmless.

Everything below is a consequence of one of those four.

## What is left unproven, stated first

**Three of the five DFU rows have never been sent: `DFUErase`, `DFUProgram`,
`DFUVerify`.** They are also the three that cannot be exercised without
destroying the image beneath them. No amount of further design changes that.
This spec's job is to make the first attempt maximally informative and maximally
recoverable, not to make it safe — it is not safe, and a spec that implied
otherwise would be lying.

**R2 is unresolved and now has a worrying data point.** See "The erase budget".

**R4 is untouched.** `identify` was only ever sent at transaction id `0x00`,
which a validating and a non-validating bootloader both answer.

**Whether a device that failed mid-program still answers `identify` is
unknown.** It decides whether `recover` is a real net or only covers clean
entry. Only a real failed flash can settle it, which is a circular problem this
spec does not solve.

## Scope

Stage 5 does **not** re-sequence the flash. `core/flash.py` already implements
erase → program × 309 → verify × 309 → exit, reviewed byte-by-byte against the
RE tables, and it stays as it is apart from the erase budget. Rewriting it would
throw away the review for no gain, and the diff for the one command in this
project that can destroy hardware should be small enough to audit in a sitting.

Considered and rejected:

- **A `flash_session.py` layer** owning the record and the budget. Cleaner on
  paper; in practice it wraps a 100-line single-purpose module in indirection.
- **A resumable state machine** restarting a failed flash at chunk 150. Mostly
  an illusion: the erase wipes the whole region, so resuming means either
  re-erasing (starting over anyway) or programming into un-erased flash, which
  most MCUs reject. Rejected on YAGNI *and* on correctness.

## The sequence

New and changed steps marked. Everything unmarked is existing, reviewed code.

```
    preflight gates · lock · daemon stop                    existing
    download + sha256 verify                                existing, before any entry
    enter bootloader → wait for 1532:110e                   existing (update only)
[N] verify_control_interface on the bootloader              NEW
    identify → resolve index entry from the reported PID    existing
[N] DFUVerify read-back over the LIVE image                 NEW — abort here is free
    ──────────────────── point of no return ────────────────────
[C] DFUErase, own budget, duration recorded                 CHANGED
    DFUProgram × 309, 10 attempts each                      existing
    DFUVerify × 309, mismatch is final                      existing
    DFUExit → wait for application PID                      existing
[N] wait for a hidraw node, then re-read the version        NEW
```

### `verify_control_interface` at write time

Invariant 3 of the parent spec says no write to a node with
`control_verified=False`. Until the usbfs transport existed that was
unenforceable for a bootloader — detection's sweep is passive, so the flag was
always False and the check would have refused every device. It is now both
enforceable and cheap: one standard `GET_DESCRIPTOR`.

The flag must be settled **at write time by `core/access.py`'s
`verify_control_interface`**, not inherited from detection. The round-trip's
false-alarm bug came from trusting a passively-derived flag, and the same
mistake in the flash path would be a refusal to flash rather than a scary log
line — annoying rather than dangerous, but wrong in the same way.

### The DFUVerify pre-flight

Before the erase, read back a small number of regions of the firmware **already
on the device** and abort if any read fails.

```
0x00002000   start of the image region
0x00003000   arbitrary interior
0x00005000   arbitrary interior
0x00006D00   the final chunk's address
```

Rationale: `DFUVerify` is a read. Pointing it at the live image costs
milliseconds inside a run that was happening anyway, and it converts "we hope
the verify row is right" into "we watched it work" **while the image is still
intact**. If `DFUVerify` is broken, this finds out before the erase instead of
309 programs later, at which point the device has no image and the tool cannot
confirm what it wrote.

Four regions rather than the whole image: this is a smoke test of the command,
not a dump. The full read-back happens anyway in the post-program verify walk.

⚠ **What this is not.** The bytes it returns are forensic only. They are **not a
recovery image** and must never be treated as one: constraint 3 forbids writing
any blob whose sha256 is absent from the index, and the device's current
`2.00.02` firmware is not indexed and never will be. Recording them is useful;
writing them back is prohibited. The design deliberately does not store them
anywhere that invites the mistake — they go into the observation record as hex,
not into the cache as a `.bin`.

⚠ **Failure of the pre-flight is not proof the flash would fail.** `DFUVerify`
might be defined only after a `DFUProgram` in the same session. The abort is
still correct: at the moment of choosing, an unexplained failure of a DFU-mode
read is a reason to stop, and stopping is free. If it aborts, that is a finding
to take away and think about, not a bug to work around in the moment.

### The erase budget

**Decision: `DFUErase` gets its own budget of `_ERASE_BUDGET_S = 5.0`, a
documented divergence from the vendor. Every DFU command's actual duration is
recorded.**

The vendor's structure is three sends × (2 ms + 5 polls × 2 ms) ≈ 36 ms per
command, and `core/flash.py` today calls `driver.erase()` with no outer retry at
all — program and verify each get `MAX_CHUNK_ATTEMPTS = 10`, erase gets nothing.
That is the single riskiest line in the codebase: the one unretried command, and
the one whose failure leaves a device with no image.

The conformance argument for keeping 36 ms is that Razer ships it and it
evidently works. That argument is weaker than it looks — it was measured on
Windows' HID stack, and the 378 ms we observed is *our* stack's number on *this*
device. The costs are asymmetric and not close:

| choice | if the budget is too generous | if the budget is too small |
|---|---|---|
| generous | a progress bar stalls for a second | — |
| vendor-exact | — | erase fails, device has no image, tool gives up |

`_ERASE_BUDGET_S` is a named constant with the divergence and this table's
reasoning at its definition. **5.0 s is ~13× the worst DFU-command duration ever
observed (378 ms) and ~140× the assumed one (36 ms)** — chosen to be
uncomfortably generous, because the number it is hedging against does not exist
yet. **The first flash measures R2 rather than assuming it**, and the measured
number feeds back into the constant.

Program and verify keep the vendor's `MAX_CHUNK_ATTEMPTS = 10`. Nothing observed
suggests they need more, and 618 commands × a generous timeout is a materially
slower flash for no evidenced benefit.

### Post-flash confirmation, and the race it exposes

The flash should confirm it landed by re-reading the firmware version and
comparing it to the index's `2.01.00`.

That is not currently possible reliably. `wait_for_usb_id` matches the instant
the USB device enumerates, ahead of `usbhid`/`razerkbd` binding — the round-trip
logged `returned as 1532:02a2 on None` for exactly this reason. `recover` gets
away with it today because it only uses `returned.usb_id` in a message. A
version read needs a node.

**Stage 5 fixes the race, because Stage 5 is where it becomes live.** The
post-flash wait is satisfied only by a device that detection returns with **a
hidraw node and `control_verified=True`** — not merely a matching USB ID, and
not merely `reachable` (which a usbfs handle would satisfy, and a version read
for this family goes over hidraw). That is exactly the condition a version read
needs, so the wait proves its own postcondition. The 50 s ceiling is unchanged.

A version mismatch after a clean flash is reported loudly but does **not** dirty
the exit code into suggesting the device is broken — a device that programmed and
verified 309 chunks and then read back an unexpected version is a puzzle, not a
brick, and the operator must not be pushed toward a destructive retry. Note the
known truncation: razerfw reads two bytes and displays `2.1`, where Razer would
show `2.01.00`.

## The observation record

`Recorder` currently lives inside `core/roundtrip.py`. **Extract it to
`core/record.py`** and use it for both. This is the one piece of refactoring in
scope, and it is justified rather than opportunistic: the flash is longer, more
dangerous, and far more likely to lose its terminal than the round-trip that
already has the facility.

Its properties carry over unchanged: append-and-flush per line, timestamped
filename so a second run cannot overwrite the first, ownership restored to the
invoking user through `SUDO_USER`.

**What gets logged.** 618 commands is too many to log one per line — a record
nobody can read is not a record. So:

- **Individually, with duration:** `identify`, each pre-flight `DFUVerify`,
  `DFUErase`, `DFUExit`, the re-enumerations, the post-flash version read.
- **Periodically:** progress through the program and verify walks.
- **Per walk, a summary:** count, min/max/mean command duration, total retries.
- **Always individually, wherever it happens:** ⚠ **every retry.** A retry is the
  interesting event and it is precisely what R2 is about. A flash that completes
  after 40 retries is a different outcome from one that completes after none,
  and only the record can tell them apart afterwards.

The record must be open and flushed **before** the erase, so a flash that dies at
the point of no return still leaves the operator everything known up to it.

## The command line

**`--confirm` is renamed to `--confirm-flash` on both `update` and `recover`,
and the old flag is removed rather than aliased.**

`roundtrip` guards a *reversible* operation with `--confirm-bootloader-entry`,
chosen to share no prefix with anything shorter. `update --confirm` — the
genuinely destructive command — currently has the least distinctive flag in the
CLI. That is backwards.

Removing rather than aliasing is the point: a stale invocation from muscle
memory or a copy-pasted note must fail loudly rather than erase something. The
error names the replacement and says what it does.

```
$ razerfw update --confirm
error: unrecognized argument '--confirm'.
  Did you mean --confirm-flash? It erases the device.
```

`--allow-untested` is unchanged and still required; the Ornata's `trust` is
`untested` and that is accurate.

## Safety invariants

The parent spec's seven stand unchanged. Stage 5 adds four, each with a test
that fails if violated:

8. **The DFUVerify pre-flight must succeed before `DFUErase` is sent.** No flag
   skips it.
9. **`control_verified` is settled at write time** by `verify_control_interface`,
   not inherited from detection.
10. **The erase budget is a named constant**, with the divergence documented at
    its definition — not a literal, not from the index, not from the CLI.
11. **The record is open and flushed before the erase.** Tested the way the
    round-trip tests it: the erase callback asserts on the file's contents.

## Testing

CI-safe, zero hardware, with all 554 existing tests staying green.

- **The fake bootloader is corrected to answer `DFUExit` with `status 0x01`**,
  matching hardware. It currently models silence. This is a real strengthening:
  the end-to-end test presently passes against a model we know to be wrong, and
  correcting it is the first time the fake has been updated from an observation
  rather than from the RE.
- Pre-flight: a fake whose `DFUVerify` fails must abort **before** any erase —
  asserted against the fake's command log, not by inspecting a return value.
- Erase budget: a fake whose erase answers slowly still succeeds within the new
  budget, and one that never answers fails without exiting the bootloader.
- Every retry appears in the record individually; the walk summaries add up.
- `--confirm` is rejected with the message above; `--confirm-flash` works.
- The post-flash wait requires a hidraw node with `control_verified=True`, not
  merely a present USB ID — a bus carrying the right PID with no node, and one
  carrying it with only a usbfs handle, must both fail to satisfy it.
- The existing structural guarantees keep holding: blob transport filtering,
  the checksum immediately before the first program, refusal on unverified
  interfaces, daemon restart in `finally`.

## What D3 would authorise, exactly

One command, one device, one operator at the keyboard:

```
sudo ./.venv/bin/razerfw update --allow-untested --confirm-flash
```

- **Device:** `1532:02a2`, the Ornata V3 X, the only device the maintainer has
  declared expendable. Not the DeathAdder receiver, not the BlackShark.
- **Not an agent.** Same reason as D2 and it does not weaken with familiarity:
  after entry the device stops being a keyboard, and nothing that cannot see the
  desk should start that.
- **Not implied by anything.** Not by D2, not by the round-trip's clean result,
  not by this spec existing, not by the tests being green. D3 is taken
  explicitly or it is not taken.

**What taking D3 accepts:** that `DFUErase`, `DFUProgram` and `DFUVerify` have
never been sent; that R2 is unresolved; that if the flash fails mid-program the
recovery path (`recover --confirm-flash`) has itself never been executed against
a half-written device; and that the ~5-minute self-heal observed after a clean
entry **will not help here** — it returned to an intact application image, and
after an erase there is nothing to return to.

## Known limitations, stated plainly

- **Three of five DFU rows remain RE-only until this runs.** The pre-flight
  moves `DFUVerify` to "exercised against a live image", which is not the same
  as "exercised as part of a write".
- **The fake bootloader still cannot catch an RE error**, only an implementation
  error — even with the `DFUExit` correction. It was built from the same reading
  as the code it tests.
- **The read-back is forensic, never a recovery image.** Constraint 3.
- **R2 is measured by this run, not before it.** The generous budget is a
  hedge against a number we do not have, chosen on asymmetric cost rather than
  evidence.
- **A mid-program failure is the one scenario with no rehearsal.** Every other
  failure mode in this spec has either been observed or is reachable by a path
  that has been observed.
