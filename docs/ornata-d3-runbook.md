# D3 runbook — the Ornata V3 X flash

The first real firmware write in this project's history. Read the whole thing
before you start; most of it is about telling *slow* from *stuck*, and you will
not want to be reading it for the first time while the keyboard is dark.

Companions, both still current:

- `docs/ornata-abort-plan.md` — the incident document. Its decision tree (A–E)
  still applies; this runbook adds the flash-specific cases.
- `docs/ornata-d2-runbook.md` — the round-trip. D3 subsumes it: the flash enters
  the bootloader the same way, with the same command.

## What D3 authorises, exactly

**One flash of the Ornata V3 X (`1532:02a2`) from `2.00.02` to `2.01.00`**, by
the operator at the keyboard, using `razerfw update --confirm-flash`.

It does **not** authorise: a second attempt after a failure (that is a fresh
decision — see "If it fails" below), a flash of any other device, or an agent
running any of this autonomously. CLAUDE.md's rule that this authorisation
belongs to the person at the keyboard does not change for D3.

## What you are actually betting

Be clear-eyed about this, because the tests cannot tell you:

- **`DFUErase`, `DFUProgram` and `DFUVerify` have never been sent to any
  device.** They come from static disassembly of `FWUpdaterDLL.dll`. Both DFU
  rows that *have* been exercised diverged from the RE in some detail — entry
  was acknowledged where silence was predicted, `DFUExit` answered BUSY on a
  successful exit. The method is sound; it has not been exact.
- **`tests/fakes/fake_bootloader.py` is not an oracle.** It was built from the
  same RE as the implementation, so 594 green tests prove the two agree with
  each other, not that either matches the device.
- **The recovery path has never been executed.** Stage 5 fixed it from provably
  broken to reachable. Reachable is not the same as working. If you have not
  run the rehearsal in step 2 below, this is the largest untested thing in the
  system, and it is the net under everything else.

If that is not an acceptable bet on this keyboard, stop here. It remains a
working keyboard on `2.00.02`.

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

```bash
cd /home/buga/Dev/openrazer-firmware-updater
sudo .venv/bin/razerfw update --allow-untested
```

No `--confirm-flash`. This runs every gate, reads the version off the device,
downloads and checksums the image, and stops at the last instruction before the
irreversible one. **Nothing is written and no mode is entered.**

This is not ceremony. The last time this rehearsal was run it exposed that the
write path could not obtain an image for *any* device — the binding constraint
nobody had noticed. Expect it to end with a line naming the byte count and the
target address; if it does not, you have found something, and that is the
rehearsal working.

## Step 2 — rehearse the net (strongly recommended, costs one bootloader entry)

This is the step that converts "the recovery path is reachable in code" into
"we watched it reach the device." It erases nothing.

```bash
sudo .venv/bin/razerfw roundtrip --confirm-bootloader-entry   # enters, identifies, exits
```

…or, to exercise `recover` specifically, enter the bootloader and then, **while
the device is still at `1532:110e`**:

```bash
sudo .venv/bin/razerfw recover --allow-untested   # NO --confirm-flash: dry run
```

That drives detection's endpoint-less sweep, `verify_control_interface` over
EP0, the driver open, `identify`, index resolution and the checksum — then
stops. If it reports the device and the image without an error, the net exists.
If it refuses, **do not proceed to step 3**: you would be flashing with no
recovery.

⚠ You are on a clock. The bootloader self-exited at **t+299 s** on the one
occasion it was left idle. Have the command ready to paste before you enter.

## Step 3 — the flash

```bash
sudo .venv/bin/razerfw update --confirm-flash --allow-untested
```

`--allow-untested` is required: the index entry's `trust` is `untested`.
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
version after flash: 2.1
```

Notes on reading it:

- **The four pre-flight lines may say `FINDING, not a verdict: failed …`.**
  That is expected and is **not** a reason to stop — `DFUVerify` may simply be
  undefined before a `DFUProgram` in the same session, which is exactly what
  the project's own fake models. The flash continues deliberately. Record which
  way it went: this is the first time that command has ever been sent.
- **`version after flash: 2.1` is correct, not a truncation bug.** razerfw reads
  two version bytes, so the indexed `2.01.00` reads back as `2.1`. The comparison
  is component-wise with zero-padding, so it will not warn.
- **Retries are logged individually** as `retry N/10 programming 0x…`. A handful
  is unremarkable. Dozens is the R2 answer arriving.

### Timings — telling slow from stuck

| Phase | Expect | Worry at |
|---|---|---|
| Pre-flight (4 reads) | milliseconds | > 2 s total |
| `DFUErase` | **unknown — this is R2** | it has a 5 s internal budget; if it fails it fails *fast*, it will not hang |
| Program walk (309) | seconds | > 2 min |
| Verify walk (309) | seconds | > 2 min |
| `DFUExit` | ~380 ms observed | > 5 s |
| Re-enumeration | ~1 s | 50 s timeout, then it reports |

The erase is the one with no prior. That is the whole reason for the
instrumentation — whatever number appears there is the deliverable of this run,
whether it succeeds or not.

## If it fails

**The single most important fact: a failed flash leaves the device in the
bootloader on purpose.** Every failure path declines to `exit_bootloader`,
because a device sitting at `1532:110e` is reachable and a device told to start
a half-written image is not. The error message will say so, and now names the
flag: *"Re-run `razerfw recover --confirm-flash` to drive it again."*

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

- [ ] **Copy the record out**: `~/.cache/razerfw/flash-<stamp>.md`. It is owned
      by you (razerfw restores ownership after the sudo write), so no second
      escalation is needed.
- [ ] **Write up the run in `docs/hardware-notes.md`**, in the style of "The D2
      round-trip" and "The usbfs round-trip". Include the erase duration even —
      especially — if it failed.
- [ ] **Update the ground-truth ledger in `CLAUDE.md`.** Three rows should move
      off `❌ RE-only, never sent`, and the note that no DFU-mode write has ever
      happened stops being true.
- [ ] **Answer or re-file the open questions** this run touches: R2 (the erase
      budget), whether `DFUVerify` answers before a program, and — only if it
      failed mid-write — whether a half-programmed device still answers
      `identify`.
- [ ] **Restart the OpenRazer daemon** if razerfw reported it could not
      (`sg input -c 'openrazer-daemon'` is the working invocation here).

## What this run answers

- **R2** — the erase budget. The number lands in the record either way.
- **Three DFU rows** — `DFUErase`, `DFUProgram`, `DFUVerify`, on the wire for
  the first time.
- **Whether the pre-flight `DFUVerify` works before an erase** — its success
  path has never been exercised, even in simulation.
- **Whether the recovery net actually catches anything** — but only if it has
  to, which is not something to hope for.

It does **not** answer R4 (bootloader transaction-id validation): every DFU
command still goes out at `0x00`, which validating and non-validating
bootloaders both accept.
