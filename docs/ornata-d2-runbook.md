# D2 runbook — Ornata V3 X round-trip (`1532:02a2`)

**Authorisation:** D2 was taken by the maintainer on 2026-08-07, in-session.
It authorises exactly one command against exactly one device:
`razerfw roundtrip --confirm-bootloader-entry` on the Ornata V3 X.
It does **not** authorise D3 (a flash) — *except* that a stranded round-trip
is recovered by `recover --confirm --allow-untested`, which the maintainer
accepted as part of taking D2 (see `docs/ornata-abort-plan.md`, first section).
Nothing here touches the BlackShark or the DeathAdder.

**Open this file and `docs/ornata-abort-plan.md` on a device that is not this
machine before starting.** After bootloader entry the Ornata stops being a
keyboard.

---

## 0. Ground rules (from the abort plan — read it once in full first)

- **When you do not know what state the device is in: observe.** Do not retry,
  do not unplug.
- **Never unplug during an erase or program sequence.**
- **Never** send `DFUAbort`, write to OpenRazer's `device_mode` sysfs node, or
  try a different image/address/index. Not even mid-incident.
- `DFUExit` reporting an error or timeout is **expected** — the device reboots
  and cannot answer. Re-enumeration is the only success signal.

## 1. Preflight (all cheap; do every one)

```sh
# 1. Second keyboard plugged in — TEST IT BY TYPING into a terminal.
# 2. Image on disk and sha256-verified, before anything enters anything:
cd ~/Dev/openrazer-firmware-updater
.venv/bin/razerfw extract 1532:02a2

# 3. Kernel log streaming in a window you can see:
journalctl -kf        # or: sudo dmesg -w

# 4. Record the current state (you will compare against this):
lsusb -d 1532:                 # expect 1532:02a2
.venv/bin/razerfw check

# 5. No other razerfw running (the flock enforces it, but know it).
# 6. This runbook + abort plan open somewhere that is not this machine.
```

## 2. Rehearsal (enters nothing)

```sh
sudo ./.venv/bin/razerfw roundtrip
```

No flag = dry run: checks every precondition, reads the version, verifies the
image on disk, dumps the current report descriptors. **If this does not come
back clean, stop.** The real run has nothing the rehearsal doesn't check.

## 3. The run

```sh
sudo ./.venv/bin/razerfw roundtrip --confirm-bootloader-entry
```

What it does, in order: preconditions → stop daemon → take lock → log
application-mode descriptors → `EnterDeviceMode(0x01)` → wait for re-enumeration
(≤ 50 s, polled every 250 ms) → **dump every hidraw report descriptor
immediately** (the R1 answer) → identify (`0x10`/`0x80`, expect `0x02A2`) →
`DFUExit` → wait for `1532:02a2` to return (≤ 50 s).

Observations are appended and flushed line-by-line to
`~/.cache/razerfw/roundtrip-observations.md` — the terminal does not need to
survive.

**Timing sense:** each re-enumeration wait can legitimately take up to 50 s.
Anything else is near-instant. If nothing has changed for well past 50 s,
consult the abort plan — do not improvise.

## 4. If it goes wrong → abort plan decision tree

Full detail in `docs/ornata-abort-plan.md`; the map:

| Symptom | Case | First move |
|---|---|---|
| "could not send the bootloader-entry command" | A | Nothing reached the device; it's still a keyboard. Fix access, safe to retry. |
| Entry sent, no re-enumeration in 50 s | B | `lsusb -d 1532:` — the answer decides everything. Do not retry blind. |
| Device sits at `1532:110e` | C | `sudo .venv/bin/razerfw recover` (dry run) first, then `recover --confirm --allow-untested`. |
| `recover` says the control interface was guessed | C/R1 | Capture all report descriptors first — that is the finding *and* the fix. See abort plan. |
| `recover` cannot reach the device | E | Replug → different port → full power cycle (not reboot) → different machine. Record everything. |

## 5. Afterwards, whatever happened

1. Daemon back up: `systemctl --user is-active openrazer-daemon` — if it won't
   start it's the `input`-group issue (`sg input -c 'openrazer-daemon'`), not
   the flash.
2. **Write the observations into `docs/hardware-notes.md`**: timings both
   directions, the bootloader PID actually seen, the identify reply, whether
   `DFUExit` answered, the bootloader's report descriptors. This is the
   project's first on-the-wire DFU-row observation — it is the deliverable.
3. Update the record: index `bootloader_usb_id` if `1532:110E` (or anything
   else) was actually observed; the four stage-4 questions in the phase 3b
   spec; R1/R5 in `docs/re/ornata-conformance-review.md`; CLAUDE.md current
   state.
