# D3 runbook — the Ornata V3 X flash

**Executed 2026-08-08 — it succeeded.**
`~/.cache/razerfw/flash-20260808-124355.md`, 4.111 s end to end,
`DFUErase`/`DFUProgram`/`DFUVerify` all wire-confirmed for the first time,
zero retries, device now reads `2.01.00`. Full account:
`docs/hardware-notes.md`, "The first flash". **Before reusing this runbook
for a different flash — this device again, or another one — read Step 2
below**: it shipped broken three times in a row on this exact device. First
`--pause-in-bootloader` didn't exist at all; then, once it did, it held the
process lock for the whole pause, so the second terminal's `recover
--allow-untested` always found the lock held and refused before touching
the device; then, once *that* was fixed, `roundtrip` still held the
bootloader's usb interface claim open for the whole pause, so `recover`
got past the lock and still refused with *"could not be verified as
declaring the standard 90-byte control report"* — `EBUSY` on
`USBDEVFS_CLAIMINTERFACE`, not a bad descriptor. **All three are now
fixed** (2026-08-08): the lock and the device claim are both released for
the pause window, and both are (best-effort for the lock, retried-then-fatal
for the device — see below) re-acquired afterwards. Step 2 reflects the
current, working behaviour.

This was the first real firmware write in this project's history. Read the
whole thing before you start the next one; most of it is about telling *slow*
from *stuck*, and you will not want to be reading it for the first time while
the keyboard is dark.

Companions, both still current:

- `docs/ornata-abort-plan.md` — the incident document. Its decision tree (A–E)
  still applies; this runbook adds the flash-specific cases.
- `docs/ornata-d2-runbook.md` — the round-trip. D3 subsumes it: the flash enters
  the bootloader the same way, with the same command.

## What D3 authorised, exactly

**One flash of the Ornata V3 X (`1532:02a2`) from `2.00.02` to `2.01.00`**, by
the operator at the keyboard, using `razerfw update --confirm-flash` — **done,
2026-08-08, successfully.**

It did **not** authorise, and still does not: a second attempt (a re-flash,
even to the same target, is a fresh decision), a flash of any other device, or
an agent running any of this autonomously. CLAUDE.md's rule that this
authorisation belongs to the person at the keyboard did not change for D3 and
does not change for whatever comes next.

## What you are actually betting

*(This section describes the bet as it stood before 2026-08-08, on the
Ornata. It is kept because the same shape of bet applies to any future flash
— translate it: has *that* device's `DFUErase`/`Program`/`Verify` been sent?
Is *its* recovery path rehearsed? For the Ornata specifically, the answers
below are no longer the risk; a new device's are.)*

Be clear-eyed about this, because the tests cannot tell you:

- **`DFUErase`, `DFUProgram` and `DFUVerify` have never been sent to any
  device.** They come from static disassembly of `FWUpdaterDLL.dll`. Both DFU
  rows that *have* been exercised diverged from the RE in some detail — entry
  was acknowledged where silence was predicted, `DFUExit` answered BUSY on a
  successful exit. The method is sound; it has not been exact. **(Resolved for
  the Ornata 2026-08-08: all three worked, no divergence from the RE beyond
  what the earlier two rows had already shown. See "What this run answered"
  at the bottom.)**
- **`tests/fakes/fake_bootloader.py` is not an oracle.** It was built from the
  same RE as the implementation, so a green suite proves the two agree with
  each other, not that either matches the device. **Two of its behaviours
  were corrected from this exact flash's observations** (`DFUExit`'s BUSY
  reply, `DFUVerify` succeeding before any erase) — it is a better model now,
  still not an oracle.
- **The recovery path has never been executed.** Stage 5 fixed it from provably
  broken to reachable. Reachable is not the same as working. If you have not
  run the rehearsal in step 2 below, this is the largest untested thing in the
  system, and it is the net under everything else. **(Resolved for the accept
  path, twice over, on 2026-08-08: the flash exercised it via `update`'s
  delegation to `recover`, and the step 2 rehearsal then exercised it
  *standing alone* — `recover` found the paused bootloader, verified its
  interface over EP0, identified it, resolved the entry, checksummed the
  image and stopped at the boundary. ⚠ Recovery from an actual mid-flash
  *failure* is still completely untested: nothing has ever gone wrong
  mid-flash, so the retry machinery, the partial-walk summaries, the
  mid-write failure note and `recover --confirm-flash` against a
  half-written device remain unexercised. For a new device, read this
  bullet as it stands unqualified.)**

If that is not an acceptable bet on the device in front of you, stop here.

## Before you touch anything

- [ ] **The keyboard is the only Razer device attached**, or you have checked
      `lsusb -d 1532:` and know exactly what else is there.
- [ ] **`sudo` works without a password prompt mid-run**, or you have primed it
      (`sudo -v`). The Ornata's hidraw nodes are root-only — keyboards get no
      uaccess ACL — and a password prompt landing mid-flash is a bad moment.
      Two agent runs in this project have already died at exactly this `open()`.
- [ ] **You have a second keyboard, or a way to type without this one.** After
      bootloader entry it stops being a keyboard until the flash completes. If
      this is your only input device, do not start.
- [ ] **The OpenRazer daemon is stopped, or you have let razerfw stop it.**
      `razerfw` handles this; you only need to know that it will, and that it
      restarts it afterwards.
- [ ] **You are not on battery / the machine will not sleep.** A suspend
      mid-flash is the one hazard razerfw cannot mitigate.
- [ ] **You have a terminal you will not close**, and you know the record is
      written to disk regardless (`~/.cache/razerfw/flash-<stamp>.md`), so
      losing the terminal is survivable.

## Step 1 — the free rehearsal (do this even if you skip step 2)

(since 2026-08-08 every device-touching command requires an explicit
selector whenever a second Razer device is connected — the commands below
already include the Ornata's usb id, `1532:02a2`, for that reason)

```bash
cd /home/buga/Dev/openrazer-firmware-updater
sudo .venv/bin/razerfw update 1532:02a2
```

(no `--allow-untested`: since 2026-08-08 this entry's `trust` is
`maintainer-verified` — see Step 3. On any *other* device, which is still
`untested`, add the flag.)

No `--confirm-flash`. This runs every gate, reads the version off the device,
downloads and checksums the image, and stops at the last instruction before the
irreversible one. **Nothing is written and no mode is entered.**

This is not ceremony. The last time this rehearsal was run it exposed that the
write path could not obtain an image for *any* device — the binding constraint
nobody had noticed. Expect it to end with a line naming the byte count and the
target address; if it does not, you have found something, and that is the
rehearsal working.

## Step 2 — rehearse the net

**This step works as written now (fixed 2026-08-08, three times).** First,
`--pause-in-bootloader` didn't exist at all — `roundtrip
--confirm-bootloader-entry` used to enter, identify and exit in a single
uninterruptible call, so by the time a second terminal could run `recover`
the device had already left `1532:110e`; the maintainer's attempt at exactly
that returned *"no device is in bootloader mode."* Adding the flag fixed
that: enter → identify → **wait for you** → exit, with `DFUExit` always
running eventually — there is no way to make this leave the device in the
bootloader on purpose.

Then, the next time the flag was actually used, it turned out to hold
`roundtrip`'s process lock for the entire pause — so terminal 2's `recover
--allow-untested` found `/run/lock/razerfw.lock` already held and refused
*before it ever touched the device*, spending a real bootloader entry for
nothing. The lock and the pause were built in direct opposition: the lock
exists to stop a second razerfw process touching a device mid-sequence, and
the pause exists *so that* a second process touches this same device while
the first sits idle. That was fixed the same way the device claim is fixed
below: released right after `PAUSED` is printed, re-acquired afterwards.

Then, the very next time *that* fix was tried on hardware, terminal 2 got
past the lock and still refused — but with a different message: *"could not
be verified as declaring the standard 90-byte control report... refusing to
write to it either way."* That is `recover`'s tri-state verification
refusal, and it looks identical to the bootloader genuinely declaring a bad
descriptor. It was neither: `roundtrip` still held interface 0 of
`1532:110e` open for the whole pause (the driver it opened for `identify`
was never closed), so terminal 2's `USBDEVFS_CLAIMINTERFACE` failed `EBUSY`,
`verify_control_interface` came back empty-handed, and `control_verified`
stayed `False` for a reason that had nothing to do with the descriptor.

**Fixed**: `roundtrip` now releases *both* the lock and the bootloader's usb
interface claim right after printing the `PAUSED` message and before it
blocks, and re-acquires both after the pause ends — the lock best-effort (as
before), the device claim retried for a few seconds and, if it still fails,
raising with an instruction to wait for the bootloader's self-exit rather
than pretending the run finished. You will see this in the log (and on
screen, live) as extra lines around the pause:

```
releasing the process lock for the pause window -- ...
releasing the bootloader's usb interface claim for the pause window -- ...
...
pause ended after N.NNNs: released by the operator
device re-opened after the pause (attempt 1/5)
lock re-acquired after the pause
```

**What you should now see on success**: terminal 2's `recover` reaches the
device, passes verification, resolves the index entry, and prints a
`dry run: would write ... bytes` line — see "What
a good result looks like" below. Terminal 1 then shows `device re-opened
after the pause` (usually on attempt 1) before it sends `DFUExit`.

⚠ **If you still see *"could not be verified as declaring the standard
90-byte control report"* in terminal 2, a busy interface is the first thing
to suspect, not a bad descriptor** — check terminal 1's log for `releasing
the bootloader's usb interface claim` to confirm it actually ran before you
started terminal 2. R1′ (the descriptor genuinely not declaring the control
report) was already answered the good way once; this refusal recurring is
far more likely to be a race than a new finding.

⚠ **If terminal 2's `recover` reports the lock held, that
is a real finding, not expected noise** — it should only happen if you run
it *before* terminal 1 prints `PAUSED`, or *after* you have already released
the pause in terminal 1. Anywhere in between, the lock is free. The reverse
case — terminal 1 failing to get the lock back — is silent by design: it
just logs `lock NOT re-acquired after the pause` and sends `DFUExit` anyway,
because gating the exit on winning the lock back is exactly the kind of
stranding bug this flag exists to avoid. **The device claim is different: a
failed re-open is fatal**, not silent — terminal 1 raises, exits non-zero,
and its log says plainly that nothing was erased and the device should
return to the application on its own within about five minutes. If that
happens, wait out the five minutes before escalating (`docs/ornata-abort-plan.md`);
do not assume the device is stuck just because this process could not
re-open it.

⚠ This still spends a real bootloader entry, same as the plain round-trip.
Only do this if you have not already decided to go straight to Step 3 (which
exercises the net's accept-path for real anyway, via `update`'s delegation to
`recover`).

### What to run

**Terminal 1** — enter the bootloader and pause in it:

```bash
sudo .venv/bin/razerfw roundtrip 1532:02a2 --confirm-bootloader-entry --pause-in-bootloader
```

It runs exactly like the plain round-trip up through `identify`, then prints
something like:

```
>>> Paused in the bootloader. In another terminal, run:
        sudo .venv/bin/razerfw recover 1532:110e --allow-untested
    (a dry run -- it writes nothing) to see whether recover reaches this device.
    Press Enter here -- or Ctrl-C -- to release the pause and send DFUExit.
```

and blocks. Leave it there.

⚠ **That printed suggestion still carries `--allow-untested`** — the string
lives in `core/roundtrip.py` and predates the trust promotion. On this
keyboard the flag is now a no-op (see Step 3); it is still needed on every
other device, which is why the message keeps it.

**Terminal 2** — while terminal 1 is paused, run the dry run:

```bash
sudo .venv/bin/razerfw recover 1532:110e
```

(`recover` resolves the bootloader's `1532:110e` back to the *application*
entry `1532:02a2` before checking trust, so the promotion covers this
command too.)

### What a good result looks like

`recover` should find `1532:110e`, silently pass its own
control-interface verification (this is R1′, already answered once — the
bootloader's descriptor wraps the same 90-byte control report the application
does), resolve the index entry, and print something like:

```
dry run: would write 19736 bytes to 1532:02a2 at 0x00002000. Re-run with --confirm-flash to write.
```

No `--confirm-flash` was given, so nothing is written. That message — not an
error — is "the net reaches the device," the thing Step 2 exists to check.
**The diagnostic `recover` used to give here, *"no device is in bootloader
mode,"* was retired by the 2026-08-08 selection rework** (`core/select.py`)
and no longer appears; its successors are *"no Razer devices found"* (no
Razer device is connected at all), *"multiple devices present; pass a USB
id (1532:02a2), /dev/hidrawN, or /dev/bus/usb/BBB/DDD"* (a second Razer
device is connected and no selector was given — should not happen with the
command above, which already passes `1532:110e`), and *"no connected device
matches '1532:110e'; connected: ..."* (the selector was `1532:110e`, but the
device has already left the bootloader and re-enumerated as `1532:02a2`, so
nothing on the bus matches the id that was passed — the listing in that
message will show `1532:02a2` back). Eligibility's own *"... is not in
bootloader mode"* message can only ever name a selector that *did* resolve to
a connected, non-bootloader device — e.g. an operator passing `1532:02a2`
while the keyboard is still in application mode — never `1532:110e`, since
selection would have already failed to match before eligibility gets a
chance to run. If `recover` exits with the "no connected device matches"
message above, the device already self-exited (see the clock below) or
terminal 1 is not actually paused (check it didn't error out before reaching
the pause). If it exits with
*"could not be verified as declaring the standard 90-byte control report,"*
**check terminal 1's log for `releasing the bootloader's usb interface claim`
first** — a busy interface (terminal 2 running before that line, or before
`PAUSED`, prints) is now the far more likely explanation, confirmed on
hardware 2026-08-08. Only treat it as R1′ coming back the bad way — the
bootloader's descriptor genuinely not declaring the control report — once
you have confirmed the claim really was released before terminal 2 ran.

**Release the pause** by going back to terminal 1 and pressing Enter. It logs
how long the pause lasted and how it ended, then sends `DFUExit`, waits for
re-enumeration, and finishes exactly like the plain round-trip.

**Ctrl-C in terminal 1 is safe.** It releases the pause the same as Enter and
proceeds straight to `DFUExit` — it does not abort the tool and does not
strand the device. If you get nervous partway through, hitting Ctrl-C is the
correct move, not something to avoid.

⚠ You are on a clock regardless: the bootloader self-exited at **t+299 s** on
the one occasion it was left idle, and whether that is an inactivity watchdog
or an absolute timer is still unresolved. If you have the time and hands off
the keyboard, waiting out that clock during the pause (instead of pressing
Enter promptly) is itself a useful experiment — the pause's logged duration is
exactly the data that would settle it. But that is optional; do not treat it
as part of the rehearsal's success criteria.

## Step 3 — the flash

```bash
sudo .venv/bin/razerfw update 1532:02a2 --confirm-flash
```

⚠ **`--allow-untested` is no longer required for this device, and the
2026-08-08 run that this runbook records was executed *with* it** — the
commands in `docs/hardware-notes.md` show the flag for that reason and are
correct as history. It became unnecessary the same day: the successful flash
is the evidence that promoted `1532:02a2` to `trust: maintainer-verified` in
`src/razerfw/index/devices.yaml`, so the gate it overrides no longer fires
here. Passing it anyway is harmless (a no-op), but do not read it as
required. **On any other device it still is** — every other index entry is
`untested`, and a test pins the above-`untested` set to exactly
`["1532:02a2"]`, so promoting another device is a deliberate two-place
change, not a silent one.

`--confirm-flash` is the only flag that writes. Abbreviations of it are
rejected — `--conf`, `--c` and `--confirm` all fail rather than flash.

### What you should see, in order

The record at `~/.cache/razerfw/flash-<stamp>.md` gets each line as it happens,
flushed, and the same lines go to your terminal:

```
target 1532:02a2 on /dev/hidraw9
image 19736 bytes, sha256 …, verified on disk
pre-flight DFUVerify 0x00002000 -> <32 hex chars> in N ms
pre-flight DFUVerify 0x00003000 -> …
pre-flight DFUVerify 0x00005000 -> …
pre-flight DFUVerify 0x00006d00 -> …
DFUErase 0x00002000..0x00006d18 -> ok in N ms
program walk: 309 commands, min N ms, max N ms, mean N ms, R retries
verify walk: 309 commands, min N ms, max N ms, mean N ms, R retries
DFUExit -> returned in N ms (status is never a gate)
returned as 1532:02a2
version after flash: 2.01.00
```

Notes on reading it:

- **The four pre-flight lines may say `FINDING, not a verdict: failed …`, but
  on 2026-08-08 they didn't — all four succeeded**, in 5 ms each, reading real
  flash contents (one a recognisable ARM Cortex-M vector table). A failure is
  still not a reason to stop if you see one on a *different* device:
  `DFUVerify` may be undefined before any `DFUProgram` on that device's
  firmware, and the flash continues deliberately either way. The fake
  bootloader's model of this was wrong for the Ornata and has been corrected
  to match what was observed.
- **`version after flash: 2.01.00` is the current behaviour** — as of
  `OrnataDriver.read_version`'s `0x87` override (landed 2026-08-08, *after*
  the flash this runbook records), the family reads all three version bytes.
  The 2026-08-08 run's own record shows `version after flash: 2.1` (the
  pre-fix two-byte `0x81` rendering) — and, because of a separate bug fixed
  the same day (`update` not threading `read_version` into its delegation to
  `recover`), that line was actually a hedge ("should now be on 2.01.00"),
  not a real read-back. Both are fixed now; expect an actual `2.01.00`
  read-back on the next run.
- **Retries are logged individually** as `retry N/10 programming 0x…`. A
  handful is unremarkable. Dozens is worth writing up — R2 (see below) came
  back with zero, so this device's baseline is clean.

### Timings — telling slow from stuck

| Phase | Expect | Worry at | Observed 2026-08-08 |
|---|---|---|---|
| Pre-flight (4 reads) | milliseconds | > 2 s total | 5 ms each, 19 ms total |
| `DFUErase` | (see R2, now answered below) | it has a 5 s internal budget; if it fails it fails *fast*, it will not hang | **206 ms** |
| Program walk (309) | seconds | > 2 min | 1.48 s, 4–22 ms/command, 0 retries |
| Verify walk (309) | seconds | > 2 min | 1.52 s, 4–123 ms/command, 0 retries |
| `DFUExit` | ~380 ms observed | > 5 s | 378 ms — third measurement in a row within 1 ms of the first two |
| Re-enumeration | ~1 s | 50 s timeout, then it reports | ~0.5 s |

The erase had no prior going into the 2026-08-08 run; that is why the whole
timing table exists. **206 ms, against the 5 s budget — but be careful what
that proves.** From the record alone you cannot tell whether the *old*
~36 ms per-command allowance would have failed: 206 ms of the device blocking
EP0 for the whole erase (the mechanism `DFUExit` already demonstrates) and
206 ms of BUSY-and-retry polling read identically in a log. Treat this as
"erase took 206 ms and the 5 s budget was nowhere near tested," not "the
budget saved the flash." On a future device, expect no prior again unless
that device is also this Ornata.

## If it fails

*(None of this triggered on 2026-08-08 — the flash succeeded outright. Kept
below, unchanged, for the next flash where it might.)*

**The single most important fact: a failed flash leaves the device in the
bootloader on purpose.** Every failure path declines to `exit_bootloader`,
because a device sitting at `1532:110e` is reachable and a device told to start
a half-written image is not. The error message will say so, and now names the
flag: *"Re-run `razerfw recover 1532:110e --confirm-flash` to drive it
again."*

**Do not immediately re-run it.** Read the record first. Retrying is a fresh
decision, not the default.

| What you see | What it means | What to do |
|---|---|---|
| `DFUErase … -> FAILED after N ms` | The erase never took. The **original firmware is probably intact** — this is the best failure to have. | Note N. That is R2 data. Do not retry blind; the budget may need raising. |
| `program walk (PARTIAL — stopped early)` | The image is part-written. The device is in the bootloader. | `recover --confirm-flash` is the intended response, but see below first. |
| `verify walk (PARTIAL — stopped early)` | Everything programmed; a read-back disagreed. | Same. The summary tells you how far it got. |
| `verify mismatch at 0x…` | The device stored something other than what we wrote. **Deliberately not retried** — asking again only launders it. | Stop. This is a finding. Capture the record before doing anything. |
| Nothing re-enumerates within 50 s | Follow the abort plan, section B. | Wait before escalating; an idle bootloader self-healed in ~5 min once. |

⚠ **The ~5-minute self-heal does not apply after an erase.** It returned to an
*intact* application image. Once the erase has succeeded there is nothing to
return to, so do not wait for it to fix itself.

⚠ **Whether a device that failed mid-`program` still answers `identify` is
unknown.** If `recover` cannot see it, you are in genuinely uncharted territory
— abort plan, section E, and stop rather than improvising.

## Afterwards, whatever happened

*(Completed for the 2026-08-08 run as part of writing this update — kept
below as the checklist for next time, on this device or another.)*

- [ ] **Copy the record out**: `~/.cache/razerfw/flash-<stamp>.md`. It is owned
      by you (razerfw restores ownership after the sudo write), so no second
      escalation is needed.
- [ ] **Write up the run in `docs/hardware-notes.md`**, in the style of "The D2
      round-trip" and "The usbfs round-trip". Include the erase duration even —
      especially — if it failed.
- [ ] **Update the ground-truth ledger in `CLAUDE.md`.** Any row still marked
      RE-only for the device you just flashed should move to wire-confirmed.
- [ ] **Answer or re-file the open questions** this run touches: the erase
      budget for *that* device, whether `DFUVerify` answers before a program,
      and — only if it failed mid-write — whether a half-programmed device
      still answers `identify`.
- [ ] **Restart the OpenRazer daemon** if razerfw reported it could not
      (`sg input -c 'openrazer-daemon'` is the working invocation here).

## What this run answered (2026-08-08)

- **R2** — 206 ms. See the caveat under Step 3's timing table before treating
  that as more than a measurement.
- **Three DFU rows** — `DFUErase`, `DFUProgram`, `DFUVerify` all went out on
  the wire for the first time and all worked, with zero retries.
- **The pre-flight `DFUVerify` works before an erase** — all four reads
  succeeded, correcting the fake bootloader's RE-derived guess that it would
  fail.
- **The recovery net's accept-path** — exercised for real, since `update`
  delegates the actual write to `recover` after entering the bootloader
  itself, and it worked. **Not** exercised: recovery *from a genuine
  failure* — this flash never failed, so a device stranded mid-write has
  still never been reached.

It did **not** answer R4 (bootloader transaction-id validation): every DFU
command in this run, like every one before it, still went out at `0x00`,
which validating and non-validating bootloaders both accept. Nor did it
answer whether a device that fails *mid-program* still answers `identify` —
nothing failed, so there was nothing to observe.

**For the next flash, on this device or another:** re-read "What you are
actually betting" above with the new device in mind. Step 2 now works as
written (see the lock note in that section) — the accept-path no longer
requires using the flasher for real just to rehearse it.
