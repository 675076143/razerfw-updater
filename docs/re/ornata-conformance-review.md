# Conformance review — razerfw's flash path vs the reversed protocol

**Date:** 2026-08-07
**Scope:** phase 3b stage 3. Every byte `razerfw` emits on the Ornata V3 X flash
path, checked against `docs/re/ornata-v3-x-updater.md` ("The flash protocol")
and `docs/re/razer-mouse-flash-protocol.md`, which describe the same recompiled
`FWUpdaterDLL.dll` and must be read together.

**Direction of the check matters.** This was done from the RE documents toward
the code, not from the code toward the documents. The implementation, its tests,
and the fake bootloader were all written from one reading of the DLL, so a pass
that starts at the code can only confirm they agree with each other — which they
would even if that reading were wrong.

**What it can establish:** that razerfw emits what we believe Razer emits.
**What it cannot:** that the belief is correct. No byte in any of this has been
observed on a wire, and no capture exists or will
(`docs/re/blackshark-v3-usb-capture.md`).

---

## Findings

Two, both real, both fixed. Both were in the same place — the transaction
helper — and both would have surfaced first as a *spurious* failure on a device
that was working, which is the worst kind on this code path: it converts a
healthy keyboard into a stranded one.

### F1 — `RAZER_CMD_BUSY` was treated as failure instead of "ask again"

**Severity: high.** `_dfu_transact` sent once, slept 2 ms, read once, and raised
unless the status was `0x02`.

The DLL's helper (`0x1000ad30`) polls `getrepretry` times, **skipping** statuses
`0x00` (not ready) and `0x01` (busy), and re-sends the whole command three times
before giving up. That structure is not defensive padding, it is the protocol:
`0x01` is how the device says *still working*.

Why this matters more than it looks:

- This exact keyboard is **documented** answering `0x01` to a wait that is only
  slightly too short — it is the root cause of OpenRazer's `v0.0` reads
  (`docs/known-issues.md`). It is not a hypothetical device behaviour.
- The command most exposed is **`DFUErase`**. A flash erase is not a register
  read; there is no reason to assume it completes inside a 2 ms delay. And erase
  is the one command with no higher-level retry above it — `write_image` retried
  programs, not erases.
- The failure mode: erase reports failure, `write_image` raises before
  programming anything, and the device is left in its bootloader **with its
  application firmware erased**. Recoverable by design, but a device that was
  fine a second earlier now needs rescuing.

**Fixed.** `_dfu_transact` now implements the vendor's loop: delay, send, poll
`getrepretry` times skipping busy/not-ready and ignoring non-echoing replies,
re-send up to three times. Tests: `tests/drivers/test_ornata.py`, "The transact
loop"; end to end via the fake's `busy_replies`.

### F2 — verify was not retried, while the vendor retries it

**Severity: medium.** `write_image` retried each `DFUProgram` up to
`MAX_CHUNK_ATTEMPTS = 10`, matching `backgroundWorkerProgramFW`, but raised on
the first `DFUVerify` error. `backgroundWorkerVerify` retries to the same
budget.

The failure mode is milder than F1 but sillier: one slow read-back fails the
whole flash at the point where the image on the device is already **complete and
correct**, and the operator is then told to run `recover`, which erases it and
starts over.

**Fixed.** Both walks go through `_with_retries`. A *mismatch* is still not
retried, and that is deliberate on both sides: the vendor retries `VerifyFW` on
a bad status and then does a byte-for-byte compare whose result is final. A
device that answered cleanly and returned the wrong bytes has told us something;
asking again would launder it.

---

## Command-by-command

`retry`/`delay` are the DLL's `getrepretry`/`delay` arguments. Every row was
checked against the disassembly tables, not against the code.

| command | class | id | `data_size` | arguments | retry | delay | razerfw |
|---|:--:|:--:|:--:|---|:--:|:--:|:--:|
| `EnterDeviceMode` | `0x00` | `0x04` | 2 | `[0x01, 0x00]` | 5 | 2 ms | ✅ ¹ |
| `GetDevPIDInBootloader` | `0x10` | `0x80` | 9 | none | 5 | 2 ms | ✅ |
| `DFUErase` | `0x10` | `0x01` | 8 | start BE32, end BE32 | 5 | 2 ms | ✅ |
| `DFUProgram` | `0x10` | `0x02` | **literal 8** | `[len, addr BE32, data…]` | 5 | 2 ms | ✅ |
| `DFUVerify` | `0x10` | `0x83` | 5 | `[len, addr BE32]` | 5 | 2 ms | ✅ ² |
| `DFUExit` | `0x10` | `0x05` | 0 | none | **1** | 2 ms | ✅ |

¹ sent once rather than up to three times — see D1 below.
² read-back clamped to the requested length — see D5.

**Framing.** Report ID `0x00`, 91 bytes on the wire (90-byte report plus the
leading ID, prepended by `HidrawTransport`), CRC = XOR of report bytes 2…87
stored at byte 88. The DLL's CRC routine (`0x1000acd0`) is
`for (i = 2; i < 0x58; i++) crc ^= p[i]; p[0x58] = crc` over `buffer + 1` —
byte-for-byte identical, and independently identical to OpenRazer's
`razer_calculate_crc`. ✅

**Transaction id.** `0x00` on every flash command, including bootloader entry.
Not the index's `0xff`, which describes the version read. Replies are matched on
it, as the DLL does. ✅

**Addresses and chunking.** `StartAddr 0x00002000`, `EndAddr 0x00006D18`, image
19,736 bytes, `PACKLEN 64` → 309 programs (308 × 64, then 24 at `0x6D00`), same
split for verify. Erase arguments are literally `00 00 20 00  00 00 6D 18`. ✅

**Call order.** enter → (re-enumerate) → identify → erase → program × 309 →
verify × 309 → exit → (re-enumerate), matching `FormFWUStep1`'s background
workers. Asserted end to end against the fake's own command log. ✅

**Interface selection.** The DLL matches candidates on VID/PID plus
`HIDP_CAPS.FeatureReportByteLength == 91` and nothing else — no usage-page
filter. razerfw picks the node whose report descriptor declares a 90-byte
Feature item on a vendor usage page, which is the same property (90 + report
ID). ✅ — but see R1.

---

## Deliberate divergences

Each of these is a place where razerfw does **not** do what the DLL does, on
purpose. Locked decision 4: the vendor updater is not the specification.

**D1 — bootloader entry is sent exactly once.** The DLL's outer loop re-sends
every command up to three times. We do not, for this one command. We cannot
distinguish "the device ignored it" from "the device entered and is no longer
answering", and re-sending the irreversible command on that guess is not a
decision to make automatically. The 50-second re-enumeration wait is the real
detector, and it is what the vendor actually relies on too — `EnterBLMode()`
discards the return value entirely.

**D2 — a failed send raises instead of being retried.** The DLL retries
`HidD_SetFeature` three times before reporting code 4. On Linux a failed
`HIDIOCSFEATURE` is a real error — `EACCES` or `ENODEV` — and retrying only
delays the report.

**D3 — real sleeps, not spin-waits.** The DLL busy-loops on
`QueryPerformanceCounter` and burns a core. The RE doc explicitly recommends a
port use a real sleep.

**D4 — the `EnterDeviceMode` ABI bug is not reproduced.** Razer's 2025 build
reads an undeclared third argument off uninitialised stack and uses it to pick
both the report-ID byte and whether to send a 91- or 64-byte report, the latter
with no CRC. razerfw sends report ID `0x00`, 91 bytes, CRC computed — which is
what our read path already does successfully on this device.

**D5 — `DFUVerify`'s read-back is clamped to the requested length.** The DLL
copies a device-supplied byte count of up to 255 out of a 91-byte stack frame
into a 64-byte caller buffer. That is a concrete overflow in Razer's own tool.

**D6 — the handle is not re-opened between phases.** The managed layer re-opens
the bootloader handle before each background worker. That reads as a consequence
of its threading model rather than a protocol requirement, and no protocol
reason for it is visible. **If a real flash stalls between phases, this is the
first thing to suspect.**

**D7 — `DFUAbort` is not implemented.** `0x10`/`0x04`, new in the 2025 build,
and dead code: `AbortBL` appears exactly once, its own definition, with no
caller. Its wire semantics are unknowable statically.

**D8 — `DeviceReset` is not called after a successful flash.** The vendor calls
it (`0x00`/`0x0B`, the renamed `BackToDefult`) once the flash succeeds. It is an
application-mode command, not part of erase → program → verify → exit, and it
appears to reset device settings rather than anything the firmware needs. We do
not send it, because adding an unnecessary **write** command to the flash path
is not an improvement. ⚠ This is a judgement call and it is the divergence most
likely to be wrong — if a freshly flashed device behaves oddly, try this before
anything else.

---

## Residual risks — only hardware settles these

**R1 — ⚠ SUPERSEDED 2026-08-07 by the D2 round-trip, and reality was one
level worse than the risk as written.** The question was whether the
bootloader's report descriptor would let `recover` verify the control
interface. The answer: **no hidraw node exists to verify.** `1532:110E`
presents one HID interface with **zero endpoints**, and Linux `usbhid`
refuses to bind an interface without an interrupt-IN endpoint
(`couldn't find an input interrupt endpoint`), so no hid device and no
hidraw node are ever created. `recover` did not refuse the device it exists
to rescue — it could not *see* it, and neither can any other hidraw-based
path. The failure mode observed was still safe (razerfw timed out watching
hidraw and declined to act), and the device later exited the bootloader on
its own. The fix is not a descriptor check: it is a **usbfs/EP0 transport**
(HID SET_REPORT/GET_REPORT as control transfers), which is how Windows'
HID stack drives this device. The 22-byte report descriptor the HID header
advertises remains unread until that transport exists. See
`docs/hardware-notes.md`, "The D2 round-trip".

**R2 — the retry budget is bounded at ~36 ms per command, and it just got more
worrying, not less.** Three sends × (2 ms + 5 polls × 2 ms). If the device needs
longer than that to answer an erase, razerfw fails — but so would Razer's
updater, which ships with the same budget and evidently works. That is the
argument that the budget is sufficient, and it is an argument, not a
measurement.

⚠ **First real datum, 2026-08-07:** the `DFUExit` exchange took **~378 ms** of
wire time against a 2 ms assumed inter-report delay — ~10× the entire
per-command budget. `DFUExit` is the one command guaranteed to be slow (the
device is rebooting through it) and razerfw does not gate on it, so nothing
broke. But "a DFU-mode command on this device can block EP0 for a third of a
second" is no longer hypothetical, and **erase is the next candidate** — the one
command where exhausting the budget leaves a device with no valid image. By
contrast `identify` answered in ~5 ms, comfortably inside budget. R2 stands, and
it is now the highest-value unknown that a flash would resolve.

**R1′ — ✅ SETTLED 2026-08-07 by the usbfs round-trip, and it is the good
answer.** The question was whether `recover` would accept the bootloader or
refuse the device it exists to rescue. **It would accept it.** The bootloader's
22-byte report descriptor was read over EP0 and its vendor block is
byte-identical to the one the application's interface 2 declares
(`0600ff0902150025017508955ab101c0`) — same usage page, same 90-byte Feature
item — wrapped in a bare Generic-Desktop application collection. So
`declares_standard_control_report` returns True and `control_verified` is True.
The recovery net exists. Full decode: `docs/hardware-notes.md`, "The usbfs
round-trip".

⚠ **It was capturable only over EP0.** During the run the sysfs sweep listed
hidraw0–5 and hidraw7; the Ornata's own nodes had vanished with the application
device. A sysfs-only capture would have produced a complete-looking log with
R1′ unanswered and the bootloader entry spent for nothing.

The machinery that answered it, for the next device:

- The bootloader's 22-byte report descriptor is fetched over EP0 by
  `core/access.py`'s `read_control_descriptor`. **Its contents have still
  never been read** — a sysfs sweep cannot see them, and the only moment they
  are obtainable is while a device is sitting in the bootloader.
- `core/access.py`'s `verify_control_interface` turns those bytes into the
  `control_verified` flag, and it is the *same call* `recover` makes — so
  what it answers is what recover would answer, by construction rather than
  by re-implementing the check.
- `core/roundtrip.py` does both the instant the bootloader appears and
  before anything is asked of it, and its log distinguishes three outcomes
  that were previously conflated: verified (recover would accept), read and
  does not declare the control report (**recover would REFUSE**), and no
  descriptor obtainable at all (**R1 UNANSWERED** — not answered no).

⚠ That last distinction was the fix for a real defect, not a nicety. Detection's
usbfs sweep is deliberately passive — it opens nothing — so a bootloader always
arrives `control_verified=False`. The previous code reported that as "recover
would REFUSE this", which would have raised a false alarm on this very run: the
log would have declared the recovery net missing at the exact moment it was
being confirmed present.

**R1″ — the two DFU rows that answered, and the three that did not.** The usbfs
round-trip sent `identify` and `DFUExit`. Both behaved:

| row | predicted | observed |
|---|---|---|
| `identify` `0x10`/`0x80`, tid `0x00` | returns the application PID | `0x02a2` ✅ ~5 ms |
| `DFUExit` `0x10`/`0x05` | **no reply** — vendor sets `getrepretry = 1` | **replied, `status 0x01` (BUSY)**, ~378 ms — and the device exited correctly anyway |

⚠ **The `DFUExit` divergence is the interesting one and it validates a
deliberate design choice.** razerfw judges the exit by re-enumeration and never
gates on the status byte (`drivers/ornata.py`, `exit_bootloader`, which does not
go through `_dfu_transact` precisely because that polls, re-sends and raises). A
strict `status == 0x02` check — the obvious implementation — would have called a
successful exit a failure and invited a retry. That was argued from the RE; it is
now observed.

**Erase, program and verify have still never been sent.**

**R3 — ✅ SETTLED 2026-08-07, and the flash decision is correct.** Probed with
`tools/ornata_version_probe.py`, n=20 per condition, maintainer-authorised and
read-only. Results were deterministic — 60/60, no `RAZER_CMD_BUSY`, with the
OpenRazer daemon running:

| condition | reply |
|---|---|
| `0x81` `ds 2` tid `0xff` (razerfw, OpenRazer) | `ds=2  02 00 00 00 00 00 00 00` |
| `0x87` `ds 8` tid `0x00` (Razer's updater) | `ds=8  02 00 02 00 00 00 00 00` |
| `0x87` `ds 8` tid `0xff` | `ds=8  02 00 02 00 00 00 00 00` — identical |

**Same field.** `0x87`'s first two argument bytes are `02 00`, exactly what
`0x81` returns. razerfw is not reading something else.

**The device is on `2.00.02`, and the index target `2.01.00` is genuinely
newer.** `DeviceInterface.GetDevFWVer` renders `arguments[0..2]` as
`{0:D}.{1:D2}.{2:D2}`, so `02 00 02` is `2.00.02`. `FormFWUStep1` asks for the
`nxp: false` rendering first (`arguments[4..6]`, here `00 00 00` → `"0.00.00"`)
and **falls back to `nxp: true` when it gets exactly that string**, so Razer's
own updater reads this keyboard as `2.00.02` too. Its comparison is a
`string.Compare` against the resource version, and `"2.00.02" < "2.01.00"` — the
updater would flash, and so would razerfw. ✅

⚠ **What remains: razerfw's version string is truncated, not wrong.** `0x81`
returns two bytes, so razerfw sees `2.0` where Razer sees `2.00.02` — the patch
byte is dropped. It does not affect this release, and it is safe in most
directions, because a two-byte read pads to `(major, minor, 0)`, which is `<=`
any real patch level. **The one case it gets wrong is an index target that
shares major and minor with the device and differs only in the patch byte, with
the device ahead** — e.g. device `2.00.02` against a target `2.00.01`, where
razerfw would compare `(2,0,0) < (2,0,1)` and decide to flash a device that is
already newer. No such entry exists today, and none can arise from the current
index.

Recorded as its own item rather than fixed here: switching the version gate to
`0x87` is now well-evidenced (it answered 40/40 and is what the vendor uses),
but it changes what `check` displays on every device and the `0x87`/`0x93`
choice is keyed on a vendor `devtype` the index does not carry. That is a
schema-and-display decision, not a conformance fix.

**Bonus, and it is not a small one: this is the project's first on-the-wire
confirmation of a row from the flash-protocol command table.** `0x00`/`0x87`,
`data_size 8`, no arguments, 8 bytes back — predicted from the disassembly,
observed exactly, including the managed layer's byte-for-byte rendering. It says
nothing directly about the DFU rows. It says the method that produced them
yields correct rows, which is the first evidence of that kind this project has.

**R4 — whether the bootloader validates the transaction id. Still standing, and
the round-trip did *not* touch it.** The DLL sends `0x00`; a `devtype 12` branch
in the same DLL proves at least one Razer product wants `0xE0`.

⚠ Do not read the successful `identify` as evidence here. It was sent at tid
`0x00` and answered — which is what a validating bootloader and a
non-validating one both do. Settling R4 needs a *wrong* id sent deliberately,
which nothing has done. (The application firmware demonstrably ignores the id
on reads — `0x87` was identical at `0x00` and `0xff` — but that is a different
mode of a different image and does not transfer.)

**R5 — ✅ SETTLED 2026-08-07: `1532:110e` observed on a bus.** It enumerated
~1 s after `EnterDeviceMode`, exactly as vendor-declared, with `bcdDevice`
carrying the application PID (`0x02a2` — the `GetBCDPID` identity, answered
passively by the device descriptor). The index now records it. Rider:
`wait_for_bootloader` still never *found* it — not because of the PID, which
was right, but because it watches hidraw and no node appears (see R1).

---

## Verdict

The emitted bytes conform. The two findings above were structural rather than
byte-level — razerfw had the right bytes and the wrong conversation around
them — and both are fixed and covered by tests that fail without the fix.

**This does not clear D2.** It clears the item the spec put in front of D2. What
remains unresolved is everything in "Residual risks", none of which more static
work can touch, plus the assumption the round-trip's entire safety case rests
on: whether `EnterDeviceMode` sets a sticky "update pending" state, which the
vendor's code cannot tell us because it never enters the bootloader without
going on to flash.

**R3 was settled on 2026-08-07** and came out in razerfw's favour: same field,
and the device is genuinely on `2.00.02` against an index target of `2.01.00`.
The flash decision is correct on the merits, not merely in the safe direction.

**Remaining recommendation (updated 2026-08-07, after the usbfs round-trip):**
R1, R1′, R3 and R5 are settled. **R2 and R4 stand.**

What the two runs bought, in order: the transport is wire-confirmed (EP0
probe), the bootloader is reachable and *identifiable* (`identify` → `0x02a2`),
it can be left again (`DFUExit`, judged by re-enumeration), and — the one that
matters most — **`recover` would accept it**, because its descriptor declares
the same 90-byte control report the application does. The recovery path is no
longer "specified but never executed" at its most important step.

⚠ **Two of five DFU rows are confirmed. Erase, program and verify are not.**
They are also the three that cannot be tested without destroying the image
under them, and they are where R2 now points: `DFUExit` blocked EP0 for ~378 ms,
so "a DFU command finishes inside the ~36 ms budget" is no longer a safe
assumption to carry into an erase.

The compensating discovery from D2 is unchanged: an idle bootloader exits to
the intact application on its own (~5 min, n=1), so a failed *entry*
self-heals; what a failed *program* does remains the highest-value unknown, and
it is now also the last one standing between here and a defensible flash.
