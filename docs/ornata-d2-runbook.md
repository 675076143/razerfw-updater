# D2 runbook — the Ornata V3 X round-trip

**EXECUTED 2026-08-07.** Outcome: `docs/hardware-notes.md`, "The D2
round-trip". The keyboard entered, the bootloader proved EP0-only (no hidraw
node — `wait_for_bootloader` could not see it, `recover` could not reach it),
and the device self-exited to the intact application after ~5 minutes.

⚠ **The gap that stopped it is closed (2026-08-07, later the same day), so a
re-run now goes further than the first one did.** Detection sweeps sysfs' USB
tree for endpoint-less devices, `wait_for_bootloader` matches on USB ID rather
than a hidraw node, and `transport/usbfs.py` speaks the 90-byte reports over
EP0 — confirmed on hardware by `tools/ornata_ep0_probe.py` (application mode,
read-only). **A re-run would send identify and `DFUExit`, which the first run
could not**: the first DFU-mode commands ever to reach a Razer device from this
project. Read the run table below rather than remembering the first run's — the
expected lines have changed.

**Operator procedure for the one command decision D2 authorises.** Read
`docs/ornata-abort-plan.md` first; this document is the happy path and defers to
that one the moment anything is not as described.

---

## What D2 authorises, exactly

One command, one device, run by a person at the keyboard:

```
sudo ./.venv/bin/razerfw roundtrip --confirm-bootloader-entry
```

It enters the bootloader, asks the device which product it is, and exits. **It
erases nothing** — enforced structurally, by a test that walks
`core/roundtrip.py`'s syntax tree for any call to or import of `erase`,
`program`, `verify_region`, `write_image` or `run_recover`.

**What D2 does not authorise:**

- `update --confirm-flash` or `recover --confirm-flash` as a *deliberate* act.
  That is D3, which has not been taken.
- The same command on any other device. `ROUNDTRIP_USB_ID` is a module constant
  and the command refuses anything else, but the authorisation is narrower than
  the code anyway.
- **An agent running it.** This is operator-run. The reason is physical and in
  the checklist below: after entry the device stops being a keyboard, and
  nothing that cannot see the desk should be starting that.

**What taking D2 already accepted:** if the device does not come back,
`recover --confirm-flash --allow-untested` is the response, and that is a **full
flash** — erase, program, verify, exit. There is no "just exit the bootloader"
command. `DFUAbort` exists in Razer's DLL but is dead code with unknown wire
semantics, and razerfw does not implement it.

---

## Before you touch anything

Physical first. The software checks are the easy half.

1. **A second keyboard is plugged in and works.** Type into a terminal with it.
   Do not assume — this is the most likely way for the next ten minutes to go
   badly, and it has nothing to do with firmware. After entry the Ornata stops
   presenting an HID keyboard interface; if it is what you type on, you cannot
   type the recovery command.
2. **The Ornata is in a port you can reach**, directly on the machine rather
   than behind a hub you would have to hunt for.
3. **A kernel log is streaming in a visible window:**
   ```
   journalctl -kf
   ```
4. **`docs/ornata-abort-plan.md` is open on something that is not this machine.**

Then the software:

5. **Verify the image as yourself, not under sudo:**
   ```
   .venv/bin/razerfw extract 1532:02a2
   ```
   Expect `abb2f88b97d1bc964c37e50b5af36e16084a0b85d5fe723372286ba4dfffc00a`.
   The cache resolves through `SUDO_USER`, so the copy you verify here is the
   copy the root-level run uses — that was not true before 2026-08-07.
6. **Check how the OpenRazer daemon is running, if at all:**
   ```
   pgrep -af openrazer-daemon
   systemctl --user is-active openrazer-daemon
   ```
   razerfw stops the daemon itself when it is a systemd unit, and treats "not
   running at all" as fine. But a daemon started *outside* systemd (the
   `sg input -c openrazer-daemon` workaround from `docs/hardware-notes.md`)
   is one systemctl cannot stop — razerfw will refuse **before entry** rather
   than let it poll mid-operation. If pgrep finds one while the unit is
   inactive, stop it yourself first:
   ```
   pkill -ef openrazer-daemon
   ```
   and restart it the same way you started it once everything is over.
7. **Rehearse.** The same command with no flag enters nothing:
   ```
   sudo ./.venv/bin/razerfw roundtrip
   ```
   It checks every precondition, reads the version, verifies the image, and
   dumps the current report descriptors. **If this is not clean, stop.** The
   real run has nothing extra to offer, and this rehearsal has already found two
   defects that the whole test suite missed.
8. **Record the starting state:**
   ```
   lsusb -d 1532:
   .venv/bin/razerfw check
   ```

---

## The run

```
sudo ./.venv/bin/razerfw roundtrip --confirm-bootloader-entry
```

Observations are written to `~/.cache/razerfw/roundtrip-<timestamp>.md`, flushed
line by line as they happen — the terminal may not be usable when the
interesting part does, so nothing depends on it. The filename is timestamped, so
a second run cannot overwrite the first.

### What you should see, in order

| line | meaning | if it differs |
|---|---|---|
| `target 1532:02a2 … control_verified=True` | the right device, interface identified from its descriptor | it refuses rather than continuing |
| `image 19736 bytes, sha256 abb2f88b… verified on disk` | the way out exists if it is needed | it refuses |
| `application-mode version read: 2.0` | the device is answering normally | see abort plan **A** |
| `application-mode report descriptors` + 10 lines | the baseline the bootloader's get compared against | — |
| `openrazer-daemon stopped for the duration` *or* `…was not running; nothing stopped` | either is fine; the property is that no daemon is polling | a refusal naming a pid means a daemon is running outside systemd — stop it (preflight step 6) and re-run; nothing was sent |
| `sending EnterDeviceMode(mode=1) -- THE IRREVERSIBLE COMMAND` | **the point of no easy return** | — |
| `entry acknowledged with status 0x02` | what the first run saw, ~2 ms in — the vendor's code expects silence | `entry was not acknowledged` is *also* fine and is what the RE predicted |
| `re-enumerated as 1532:110e on None` | the bootloader. **`on None` is correct** — it has no hidraw node and never will | any other PID: record it and stop, the index should learn it |
| `bootloader report descriptors:` + hidraw lines | the sweep. None of these are the bootloader | — |
| `1532:110e interface 0 over EP0 …: 22-byte descriptor` | ⭐ **the R1′ answer, never before read.** The single most valuable line in the run | `EP0 descriptor unreadable` → the transport could not open it; record verbatim, it is still a finding |
| `bootloader control_verified=…` | one of three lines — see the section below | — |
| `identify (0x10/0x80) returned 0x02a2  <-- matches` | ⭐ **first DFU-mode command ever answered.** The bootloader agrees which product it is | `UNEXPECTED` → do not proceed to a flash on it |
| `sending DFUExit (0x10/0x05)` | ⭐ second DFU-mode command ever sent | — |
| `exit did not answer (expected…)` | normal — `getrepretry = 1` because it reboots | an answer is fine and is new information |
| `returned as 1532:02a2 on /dev/hidrawN` | **the round-trip closed** | see abort plan **C** — but **wait five minutes first**, see below |

### Timings

| what | how long | why |
|---|---|---|
| each re-enumeration wait | **50 s**, polled every 250 ms | matches the vendor's own `timerbllistener` / `timerexitbldetect` |
| the whole run | **seconds**, not minutes | there is no erase or program in it |

If a step has not moved for 30 seconds it is stuck, not slow. **Do not
intervene physically and do not re-run** — go to the abort plan and observe
first.

---

## The three `control_verified` lines, and what each means

This is **R1′** from `docs/re/ornata-conformance-review.md`: whether `recover`
would accept the device it exists to rescue. razerfw settles it by calling the
same function `recover` calls, so the log is not a guess about recover's
behaviour — it is recover's behaviour.

| line | meaning | what to do |
|---|---|---|
| `control_verified=True … recover would accept this interface` | the bootloader declares the 90-byte vendor-page Feature item. **The recovery net exists.** | nothing; record it |
| `control_verified=False … does NOT declare … <-- R1: recover would REFUSE this` | genuinely answered, the bad way. `recover` would refuse the device | ⚠ if the run then completes normally, nothing is on fire — fixing recover's check becomes a leisurely code task **with the real descriptor in hand**. If it does *not* complete, you are in abort plan **C** with recover unavailable |
| `control_verified=False, but nothing could read its report descriptor … R1 is UNANSWERED` | the check could not run at all | **not** a refusal. Do not read it as one. Record the EP0 error line above it |

⚠ The third line exists because until 2026-08-07 razerfw printed the second one
in all three cases — detection's usbfs sweep is passive, so an unverified
bootloader means *nobody looked*. If you remember "it said recover would refuse"
from the first run's docs, that was the false alarm, now fixed.

---

## Two things to do with your hands, that cost nothing and settle a question

1. **Keep your hands off the keyboard once entry is sent.** The first run's
   bootloader self-exited at t+299 s and the trigger is unresolved at n=1: an
   inactivity watchdog and an internal key-scan both fit, because the operator
   pressed keys near the exit. Keys cannot reach the host (no endpoints), but
   the MCU scans its matrix regardless. A hands-off run distinguishes them for
   free. Type on the *second* keyboard.
2. **If it strands, wait five minutes before doing anything.** An idle
   bootloader with an intact application image self-healed once, unprompted.
   That is n=1, but waiting costs nothing and every alternative is a full flash.
   The abort plan's escalation ladder starts *after* those five minutes.

---

## Afterwards, whatever happened

1. **Put the daemon back the way you found it.** razerfw restarts in a
   `finally` only what it stopped: if the log said `stopped for the duration`,
   check it came back (`systemctl --user is-active openrazer-daemon`); if it
   said `was not running`, or you stopped an `sg input`-started one yourself
   in preflight step 6, restart it the way it was started
   (`sg input -c 'openrazer-daemon'`) — razerfw deliberately does not.
2. **Copy the observations into `docs/hardware-notes.md`.** This is the
   deliverable. It is the project's **first sustained on-the-wire observation**
   of the flash protocol, and every claim it touches either graduates from
   "inferred" to "confirmed" or gets corrected.
3. **Update what it settles:**
   - `bootloader_usb_id` in `src/razerfw/index/devices.yaml` — currently `null`
     precisely because `1532:110E` was vendor-declared and never observed. If it
     enumerated, it is no longer a claim.
   - The confidence labels in `docs/re/ornata-v3-x-updater.md` for anything
     observed.
   - R1′ and R4 in `docs/re/ornata-conformance-review.md`. (R1 and R5 were
     settled by the first run.)
   - The ground-truth ledger in CLAUDE.md: if identify and `DFUExit` answered,
     **two DFU-mode rows graduate from RE-only to wire-confirmed** — the first
     ever to do so. Say which, and leave erase/program/verify where they are.
   - The open question about what triggers the bootloader's self-exit, if you
     kept your hands off the keys and it exited anyway.
4. **Do not proceed to D3 on the strength of a good result.** A successful
   round-trip makes a flash better-informed, not authorised. It is a separate
   conversation, and it should be informed by what this actually observed rather
   than by relief that it worked.

---

## The assumption underneath all of this

The round-trip is safer than a flash because the application firmware is never
touched, so there is always somewhere valid to jump back to. **That argument
assumes `EnterDeviceMode` does not itself invalidate the application image.**
Some bootloaders set a sticky "update pending" flag on entry and refuse to
return until a program completes; on such a device, entry is already the
irreversible step and this buys nothing a flash would not.

Nothing in the reverse engineering tells us which kind this is, because Razer's
updater never enters the bootloader without going on to flash — its code cannot
distinguish the two behaviours. This is stated here, at the end, so it is the
last thing read before the command is typed rather than something discovered
afterwards.
