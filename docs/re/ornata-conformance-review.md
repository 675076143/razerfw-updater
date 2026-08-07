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

**R1 — the bootloader's report descriptor has never been read.** `recover`
refuses any device with `control_verified=False`, and that flag comes from the
descriptor. If `1532:110E` declares its 91-byte feature report on a non-vendor
usage page, or under a report ID, `recover` will refuse **the exact device it
exists to rescue**. The failure is safe (a refusal, not a bad write) and there
is positive evidence against it — the DLL opens the bootloader with
`featurelen 91`, so a 91-byte feature report is certainly there — but the usage
page is an assumption. If `recover` ever says "the control interface was
guessed", this is why, and it is a finding rather than a device fault.

**R2 — the retry budget is bounded at ~36 ms per command.** Three sends ×
(2 ms + 5 polls × 2 ms). If the device needs longer than that to answer an
erase, razerfw fails — but so would Razer's updater, which ships with the same
budget and evidently works. That is the argument that the budget is sufficient,
and it is an argument, not a measurement.

**R3 — the version gate uses a command the vendor's updater does not.** razerfw
reads `0x00`/`0x81`/`data_size 2` at tid `0xff` (OpenRazer's command); the
updater reads `0x00`/`0x87`/`data_size 8` at tid `0x00` for this device type.
On the *mouse*, a maintainer-authorised read-only probe established that the
two schemes agree on their shared bytes. The equivalent has not been done here.
**This is cheap and safe to settle:** `0x87` is a read, it needs no bootloader
and no write, and it would confirm that the "2.0 < 2.01.00" comparison driving
the whole decision to flash is comparing like with like.

**R4 — whether the bootloader validates the transaction id.** The DLL sends
`0x00`; a `devtype 12` branch in the same DLL proves at least one Razer product
wants `0xE0`.

**R5 — `1532:110E` has never been seen on a bus.** It is vendor-declared. If the
device enumerates as anything else, `wait_for_bootloader` falls back to the
generic Razer bootloader set and would still find it, but the index should learn
the real value.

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

**Recommendation:** settle R3 first. It is a read-only probe, it needs no
bootloader, it is the kind of thing that has already paid off once on the mouse,
and it removes a silent way for the flasher to decide to flash a device that did
not need it.
