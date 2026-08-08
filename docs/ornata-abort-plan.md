# Abort plan — Ornata V3 X (`1532:02a2`)

**What this is:** what the operator does when a bootloader entry or a flash does
not go as expected. Written **before** any of it is attempted, because the whole
point is to have decided in advance rather than improvise while a keyboard is
not a keyboard.

**Status: partially exercised by the executed D2 round-trip (2026-08-07).**
Case B occurred for real and two of this plan's assumptions broke — carry
these corrections into any future incident:

- **Section C assumed `recover` can reach a device at `1532:110e`. It
  cannot, over hidraw, ever:** the bootloader is EP0-only, Linux `usbhid`
  refuses to bind it, and no hidraw node exists.
  ⚠ **Updated 2026-08-07, twice more, the same day.** First, the usbfs/EP0
  transport landed: detection finds endpoint-less devices and `recover` goes
  through `core/access.py`, so it picks usbfs automatically. Second, the
  **usbfs round-trip actually pointed it at the bootloader** — `identify` and
  `DFUExit` both answered, and the bootloader's own EP0 descriptor came back
  byte-identical to the application's, so R1′ is answered: `recover` would
  accept this device. Third, a live bug in `recover` itself was fixed
  (stage 5, Task 8): it used to refuse any `control_verified=False` device,
  which detection's passive sweep always reports for a bootloader — so it
  would have refused the exact device section C is about, regardless of the
  transport working. `recover` now verifies the interface itself (one EP0
  `GET_DESCRIPTOR`) before deciding. ⚠ None of this means `recover` has run
  against real hardware — the round-trip's checks were made directly, not
  through `recover` — but section C is the known-good path again, not merely
  plausible. Erase/program/verify have still never been sent to this device.
- **The compensating discovery: an idle bootloader self-heals.** With an
  intact application image it exited on its own at ~t+299 s (n=1). So the
  first move when stranded *after a clean entry* is now: **wait five
  minutes, hands off**, before anything else. (Whether this holds with a
  half-written image is unknown — do not rely on it after a failed
  program.)

D3 (a flash) has still not been taken. This document authorises nothing; it
is a precondition for the maintainer being able to.

---

## Read this part before you decide, not after

**If a round-trip strands the device, getting it back means performing the flash
you did not authorise.** `recover` is erase → program → verify → exit. There is
no "just exit the bootloader" command in razerfw, and adding one would be
inventing behaviour we have not reversed — `DFUAbort` exists in Razer's DLL but
is dead code with unknown wire semantics, and its own updater never calls it.

So taking D2 means accepting that you might have to do D3 under time pressure,
with the device already in a bad state. That is not an argument against D2 — it
is the thing to have decided about beforehand rather than at the keyboard.

**The device you are flashing is your keyboard.** After bootloader entry it
stops presenting an HID keyboard interface. If it is the keyboard you type on,
you cannot type the recovery command. **Plug in a second keyboard first.** This
is the single most likely way for this to go badly, and it has nothing to do
with firmware.

---

## Before you start

Every one of these is cheap, and each removes a way for the next ten minutes to
get worse.

1. **A second keyboard is plugged in and works.** Test it by typing into a
   terminal, not by assuming.
2. **The image is on disk and verified.** Every write command re-verifies before
   entry, but do it separately first so a broken download is discovered now:
   ```
   .venv/bin/razerfw extract 1532:02a2
   ```
   Run it **as yourself, not under sudo** — and note this only became worth
   saying on 2026-08-07. Before then `Path.home()` under sudo meant root had a
   separate cache, so this step verified a *different copy* from the one a flash
   would use, and could not catch the thing it exists to catch. The cache now
   resolves to the invoking user's home via `SUDO_USER`, so what you verify here
   is what gets written.
3. **A kernel log is streaming in a visible window.** This is the best signal
   you have for what the USB bus is actually doing:
   ```
   journalctl -kf          # or: sudo dmesg -w
   ```
4. **You know the current state.** Record it — you will want to compare:
   ```
   lsusb -d 1532:
   .venv/bin/razerfw check
   ```
5. **No other razerfw is running.** The flock enforces this, but knowing beats
   being told.
6. **This document is open on something that is not the machine being flashed.**
7. **Rehearse it.** `sudo ./.venv/bin/razerfw roundtrip` with no flag checks
   every precondition, reads the version, verifies the image on disk and dumps
   the current report descriptors — and enters nothing. If that does not come
   back clean, stop; the real run has nothing extra to offer.

---

## Timings, so you can tell "slow" from "stuck"

| what | how long | where it comes from |
|---|---|---|
| Re-enumeration wait, either direction | **50 s**, polled every 250 ms | `DEFAULT_TIMEOUT_S` in `core/bootloader.py`, matching the vendor's `timerbllistener` / `timerexitbldetect` |
| The whole erase → program → verify → exit | **a few seconds** | 620 transactions (1 + 309 + 309 + 1) at a 2 ms delay each |
| Per-chunk program retries | **10** | `MAX_CHUNK_ATTEMPTS`, matching the vendor's `MAX_RETRY` |

⚠ **The flash is fast.** If the progress counter has not moved for 30 seconds,
it is not working slowly, it is stuck. Do not wait ten minutes "to be safe" —
but do not intervene physically either. See the decision tree.

---

## The rule

**When you do not know what state the device is in, observe. Do not retry, and
do not unplug.**

The dangerous instinct here is to re-run the command. Every failure path in
razerfw deliberately leaves the device in the bootloader rather than jumping to
a half-written image, precisely so that the next step can be a considered one.

---

## Decision tree

### A. The command failed and said it could not send anything

> `could not send the bootloader-entry command: …`

**Nothing reached the device.** It is still a keyboard. This is a permissions or
node problem, not a firmware one.

```
lsusb -d 1532:                    # expect 1532:02a2
ls -l /dev/hidraw9                # expect root:root 0600 — this needs sudo
.venv/bin/razerfw check
```

Fix the access problem and start over. Safe to retry.

### B. The entry command went out, and nothing re-enumerated within 50 s

razerfw raises `no device in bootloader mode appeared within 50s`. **You do not
yet know whether the device ignored the command or entered and failed to
enumerate.** Find out before doing anything:

```
lsusb -d 1532:
```

| what you see | what it means | what to do |
|---|---|---|
| `1532:02a2` | The device ignored the entry command. It is fine. | Stop. Do not retry — work out why it was ignored first. This is a finding, not a hiccup. |
| `1532:110e` | It entered; razerfw's detection missed it. | Go to **C**. The device is fine; our detection is not. |
| `1532:` something else | An undocumented bootloader PID. | Stop and record it. This is new information and the index should learn it. |
| nothing at all | It is not enumerating. | Unplug, wait 5 s, plug into **a different USB port**, and re-check. A hub or port fault is more likely than a dead device. |

### C. The device is at `1532:110e` and you want it back

This is what `recover` is for, and it is the case it was written and reviewed
for first.

```
sudo .venv/bin/razerfw recover 1532:110e                      # dry run: identifies, verifies, writes nothing
sudo .venv/bin/razerfw recover 1532:110e --confirm-flash --allow-untested
```

(If two devices are ever stranded in bootloader mode at once, they will both
enumerate as `1532:110e` and this selector will no longer pick one of them
unambiguously — use the device path from the refusal's listing
(`/dev/bus/usb/BBB/DDD`) instead.)

Run the dry run first. It asks the bootloader which device it is, resolves the
index entry from the answer, and checksums the image — every step except the
write. If the dry run cannot identify the device, the confirmed run will not
help.

⚠ **Updated 2026-08-07.** The dry run now verifies the interface itself (one
EP0 `GET_DESCRIPTOR`) before deciding, and R1′ is answered — a healthy
bootloader's descriptor is known to match, so a clean dry run should succeed
outright. If it instead says `could not be verified as declaring the standard
90-byte control report`, that is a real finding, not the known gap this
paragraph used to describe: capture the descriptor by hand (below) and treat
it as new information.

⚠ **Do not reach for the hidraw sweep here.** The bootloader has **no hidraw
node**, so `/sys/class/hidraw/*` will show you every other device on the
machine and nothing about this one — a listing that looks productive and
answers nothing. Its descriptor exists only over EP0:

```
sudo .venv/bin/python - <<'EOF'
from razerfw.core.access import read_control_descriptor
from razerfw.core.detect import detect_devices
for d in detect_devices():
    if d.usb_id == "1532:110e":
        print(d.usbfs, (read_control_descriptor(d) or b"").hex())
EOF
```

That sends one standard `GET_DESCRIPTOR` and nothing else. `razerfw roundtrip`
does it automatically and writes it into its observation record, but in an
incident you are probably not inside a round-trip.

`--allow-untested` is required because this entry's `trust` is `untested`. That
is correct and not a formality: nothing about this device's flash path has been
observed.

### D. The flash failed part-way through

razerfw says so, names `recover`, and **has deliberately not exited the
bootloader** — the device was not told to start a half-written image.

Go to **C**. The device is in the state `recover` expects.

⚠ **This is the case with a genuine unknown behind it.** Whether a device that
failed *mid-program* still answers the identify command (`0x10`/`0x80`) has
never been established, and only a real failed flash can settle it. If `recover`
cannot identify the device, that question has just been answered the bad way.

### E. `recover` cannot reach the device

You are at the end of what razerfw can do. In order, cheapest first:

1. Unplug, wait 5 s, replug. Watch the kernel log.
2. A different USB port, preferably one on a different controller.
3. A full power cycle of the machine, not a reboot — some hubs do not drop VBUS
   on a warm restart.
4. A different machine, if one is available.

If none of that produces `1532:110e` or `1532:02a2` on the bus, razerfw has no
further path. Razer's Windows updater is the only other tool known to drive this
device, and there is no Windows machine here — that is the situation CLAUDE.md
constraint 7 exists to avoid arriving at.

**Record everything before you stop:** what was on the bus, what the kernel log
said, at which step it failed, and how long each phase took. A device that
cannot be recovered is still evidence, and it is the most expensive evidence
this project will ever collect.

---

## Afterwards, whatever happened

1. **Restart the OpenRazer daemon.** razerfw restarts it in a `finally`, so this
   should already be done — check rather than assume:
   ```
   systemctl --user is-active openrazer-daemon
   systemctl --user start openrazer-daemon
   ```
   ⚠ If it will not start, it is the `input`-group problem, not the flash. See
   `docs/hardware-notes.md` — the working start is `sg input -c 'openrazer-daemon'`
   until `loginctl terminate-user buga` or a reboot.
2. **The lock needs no cleanup.** It is an flock in `/run/lock`, released when
   the process dies and cleared on reboot. If something says the lock is held,
   another razerfw really is running.
3. **Write down what happened**, into `docs/hardware-notes.md`. Timings, PIDs,
   which commands answered and which did not, whether `DFUExit` replied. Every
   RE claim this touched either graduates from "inferred" to "confirmed" or gets
   corrected, and that is the entire point of doing this at all.

---

## Never, under any circumstances

- **Do not unplug the device during a program or erase sequence.** Everything
  else on this list is recoverable in principle; this is how you get a device
  that answers nothing.
- **Do not re-run `update --confirm-flash` on a device in bootloader mode.** razerfw
  refuses, but the instinct is wrong for a reason worth internalising: entering
  the bootloader from the bootloader is undefined.
- **Do not send `DFUAbort` (`0x10`/`0x04`).** Its wire semantics are unknown and
  Razer's own updater never calls it. razerfw does not implement it; do not add
  it in the middle of an incident.
- **Do not write to OpenRazer's `device_mode` sysfs node.** It is the same
  `0x00`/`0x04` command with a clamp that two bytes of userspace input get past.
- **Do not "just try" a different image**, a different address, or a modified
  index. Constraints 2 and 3 do not bend, least of all here.
