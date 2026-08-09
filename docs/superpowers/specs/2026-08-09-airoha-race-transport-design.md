# Airoha RACE transport + rung-1 version read — design

**Date:** 2026-08-09
**Status:** approved by maintainer (this conversation)
**Depends on:** `docs/re/airoha-flash-protocol.md` — the completed static RE and
its **not yet** feasibility verdict. Read that document's *Feasibility verdict*,
*Version read*, *Transport* and *Gaps* sections before implementing this spec.
**Governed by:** CLAUDE.md **constraint 7**. Nothing in this spec sends a
bootloader-entry, erase, write, or reset command. Constraint 7 is untouched and
this spec may not relax it.

## Why this cycle, and why only this

The end goal is "flash my BlackShark V3 Pro dongle and headset." The RE cycle
that just closed produced a full static specification of the protocol and a
**not yet** verdict, anchored on two facts that no further reading removes:

- **Verification is device-side only.** The vendor's verify (`0x1C01`) is a
  self-check; no hash or CRC crosses the wire. A host cannot independently
  confirm a good write.
- **An interrupted flash is terminal.** No bootloader-entry command, no reset
  command, no recovery path, and one unit — the maintainer's daily driver.

This spec does **not** attempt to change either fact. It builds the smallest
useful thing that stands between here and a flash: a working RACE transport,
proven on real silicon by the one operation in the entire protocol that is
read-only and known-good standalone — the `0x1C07` version read.

Everything else is deliberately deferred. See *Roadmap* below.

### Maintainer decisions already taken

Recorded so a later session does not re-litigate them:

- **Deliverable stops at**: code, tests, and running **rung 1 only** against the
  dongle and the headset.
- **No sacrificial second unit.** Mid-program interruption stays undefendable.
  This makes dongle-first ordering and pre-commit host-side verification
  load-bearing rather than optional, in the specs that follow.
- **The `supports_bootloader_entry` redesign is deferred to spec 2** (see
  *Roadmap*, and the ⚠ under *Known architectural gap*).
- **Framing scope is minimal** — only what rung 1 needs. No chunker, no sliding
  window.

## Scope

**In scope**

1. `transport/race_frame.py` — RACE frame + HID report build/parse. Pure, no I/O.
2. `transport/race.py` — `RaceTransport`, using hidraw `HIDIOCSOUTPUT` /
   `HIDIOCGINPUT` ioctls.
3. `drivers/race_probe.py` — a read-only probe performing the `0x1C07` version
   read and returning the device's ASCII version string. It lives beside the
   drivers rather than inside `KrakenDriver`, so that `KrakenDriver` gains no
   new method and the Task-1 pin keeps meaning exactly what it means today.
4. Report-descriptor verification that report ID `0x06` is genuinely declared
   before anything is sent (closes **Gap 34**).
5. Desk work closing **Gaps 19, 28, 29**, appended to `docs/re/airoha-flash-protocol.md`.
6. Running rung 1 against `1532:0577` (dongle) and `1532:0576` (headset).

**Explicitly out of scope**

- Any write, erase, commit, bootloader-entry or reset command.
- `0x1C08` (session open) — it writes device state.
- Rungs 2–4 of the safe ladder (`0x1C00`, `0x0433`, `0x0431`).
- Frame chunking and the 4-deep sliding window.
- Multi-image payload support; `KrakenDriver` flash methods.
- Changing `supports_bootloader_entry` or either Task-1 safety pin.

## Why a dedicated transport rather than parameterising an existing one

The RE established the vendor's transfer primitive from `AirohaHidCoreDll.dll`'s
import table: `HidD_SetOutputReport` and `HidD_GetInputReport` — **SET_REPORT
and GET_REPORT control transfers with Output/Input report types**, report ID
`0x06`, 62-byte reports. Not WinUSB, and *not* a hidraw `write()`, which would
use the interrupt OUT endpoint when one exists — a different transfer.

Linux exposes exactly these as hidraw ioctls, present on this machine's kernel:

- `HIDIOCSOUTPUT` — SET_REPORT, Output type
- `HIDIOCGINPUT` — GET_REPORT, Input type

The headset already has a hidraw node (`hidraw2`, interface `:1.5`, the HID
control channel). So the correct transfer is reachable **without** unbinding the
kernel HID driver and without usbfs.

Three approaches were considered:

| | approach | verdict |
|---|---|---|
| A | dedicated `RaceTransport` module using hidraw ioctls | **chosen** |
| B | parameterise `UsbfsTransport`'s control transfers | rejected |
| C | extend `HidrawTransport` in place | rejected |

**B was rejected** because `UsbfsTransport` exists for a device with *no
endpoints* — its `send_output_report` raises "this device has no endpoints".
Using it here means claiming interface 5 via usbfs, which requires detaching the
kernel HID driver and tears down the `hidraw2` node that `check` and OpenRazer
use. (The Fable review recommended B before the hidraw ioctls were known to be
available.)

**C was rejected** because `HidrawTransport.send_output_report` already means
"interrupt OUT" — precisely the transfer the RE warns is wrong for RACE. Two
near-identical output paths with different semantics on a class three drivers
share is a trap.

**A** keeps the existing `Transport` Protocol, both existing drivers, and both
safety pins provably unaffected, and gives RACE its own focused test surface.
`RaceTransport` is deliberately **not** a `Transport` Protocol implementation —
it has different semantics and must not be substitutable for one.

## Architecture

### `transport/race_frame.py` — pure framing

The RACE frame, all fields confirmed in the RE:

```
[channel][packet_type][race_type][packet_len LE u16][race_id LE u16][payload...]
```

`packet_len = len(payload) + 2`. The 6-byte header excludes the channel byte,
which is what the device's own `RACE lenght < 6, wrong format` reject string
measures.

The HID report wrapper, confirmed from `HidTransport::parseTxDataToPacket`:

| off | width | field |
|---|---|---|
| 0 | uint8 | HID report ID = `0x06` |
| 1 | uint8 | number of frame bytes in this report |
| 2 | uint8 | channel (the frame's byte 0, repeated in every report) |
| 3 | … | up to `mtu` frame bytes, **from frame offset 1 onward** |

`mtu` is **59**, so every report is **62 bytes**, zero-padded.

**Single-report frames only.** A frame whose body exceeds 59 bytes must raise,
never truncate. Chunking belongs to spec 2.

⚠ **Opcode allowlist.** This module accepts **only race ID `0x1C07`**.
Constructing any other race ID raises. The code shipped by this spec therefore
*cannot* build an erase, write, commit, or `0x1C08` frame — not as a probe, not
by accident, and not if a later session imports the module and passes a
different constant. This is the same instinct as `supports_bootloader_entry`,
applied where it actually holds.

### `transport/race.py` — `RaceTransport`

Opens the hidraw node and issues the two ioctls via `fcntl.ioctl`.

- **No fallback to `write()`.** If an ioctl fails, it raises. It must never
  silently degrade to a hidraw `write()` — that is the interrupt-OUT transfer
  the RE warns against.
- Reads take a timeout. No unbounded wait.
- Verifies the report descriptor declares a 62-byte Output report with ID `0x06`
  on the interface it is about to use, **before the first send**. This closes
  Gap 34 read-only and honours the project's existing `control_verified`
  principle: a guessed interface is never a write target. razerfw already has
  `read_report_descriptor` and a descriptor parser to reuse.

### The probe

Builds `0x1C07` with a role byte, sends, reads, parses the `0x5D` reply
(`status`, `role`, `data_len`), and returns the ASCII version string. The RE
confirmed the device emits ASCII: `respParser` copies `data_len` bytes verbatim
and formats nothing.

**Which roles to probe.** `0x1C07` is per role, not per device. The RE's worked
example uses role `0x00`, and `RACE_FW_VERSION_AGENT` / `_PARTNER` are distinct
command names. Probe **role `0x00` first on both devices**; on the headset, then
probe the partner role as well, because the vendor gates the headset flash on
the *partner* version and `check` today returns a single role-less value. If the
partner role's byte value is not established from the RE at implementation time,
that is a finding to record, not a value to guess — probe `0x00` only and say so.

### Data flow — rung 1 end to end

```
role byte 0x00
  → frame  00 | 05 5A 03 00 07 1C | 00
  → report 06 07 00 | 05 5A 03 00 07 1C 00 | <zero padding to 62>
  → HIDIOCSOUTPUT → device
  → HIDIOCGINPUT  → reply report
  → unwrap → parse 0x5D → status, role, data_len, ASCII bytes
```

## Error handling and operational safety

- **A rejection is a terminal result, not a retry condition.** If the device
  NAKs, returns a non-zero status, or times out: report it and stop. Do **not**
  respond by sending `0x1C08` to "make it work" — that writes device state, two
  steps before the erase in the vendor's sequence. The allowlist makes this
  unreachable by construction; the rule is stated anyway because the reasoning
  must survive into spec 2, where the allowlist will necessarily widen.
- OpenRazer may be polling this device; expect contention on the node.
- The dongle (`1532:0577`) must be physically connected to be probed. Only the
  headset (`1532:0576`) was connected when this spec was written.
- A failed probe is an acceptable outcome of this cycle. Recording precisely how
  it failed is worth more than a forced success.

## Testing

The RE supplies a **byte-exact oracle**: `06 07 00 05 5A 03 00 07 1C 00` plus
padding is a verified rung-1 report. The frame builder is therefore fully
testable with no device present.

- Golden vector: building rung 1 produces exactly those 62 bytes.
- Round-trip: build → parse → identity.
- A frame body over 59 bytes raises rather than truncates.
- The allowlist rejects `0x0402`, `0x0404`, `0x1C02`, `0x1C08`.
- `RaceTransport` with an injected fake ioctl: assert the exact ioctl request
  number and buffer contents, and assert an ioctl failure raises rather than
  falling back.
- The probe against a canned `0x5D` reply, including a non-zero status path.
- Both Task-1 safety pins still pass, unmodified.

## Success criteria

1. A version string read from the dongle and the headset over `0x1C07`, **or** a
   clean, documented failure explaining exactly what happened.
2. Gap 34 closed with report-descriptor evidence.
3. Gaps 19, 28, 29 closed in `docs/re/airoha-flash-protocol.md`.
4. The version-scheme question (Gaps 24, 25) resolved or sharpened — this is the
   experiment `docs/known-issues.md` names as the thing that would settle it.
5. Full suite green; both safety pins untouched and passing.
6. No write, erase, commit, reset, or `0x1C08` command sent to any device.

## Known architectural gap, deferred to spec 2

⚠ `drivers/registry.supports_bootloader_entry` gates writes on whether a driver
overrides `enter_bootloader`. **The Airoha device has no bootloader-entry
command** — it flashes over its normal PID — so that gate does not map to this
family, and it silently stops protecting the moment `KrakenDriver` grows a flash
method. Spec 2 must design an explicit "reviewed flash capability" predicate
before adding any flash method. Nothing is unsafe meanwhile: no such method
exists, and `kraken` currently answers `False`.

## Roadmap — what comes after this spec

For sessions picking this up later. Each phase is its own spec → plan →
implementation cycle, in this order.

**Phase 1 — this spec.** RACE transport + rung-1 version read + gaps 19/28/29.
Delivers: the transport proven on real silicon, the version-scheme question
settled, and the only host-side verification primitive (Gap 28's `0x0403`
read-back) understood on paper.

**Phase 2 — the remaining read-only ladder.** Rungs 2–4 (`0x1C00` inquiry,
`0x0433` erased-status bitmap, `0x0431` device SHA-256). ⚠ These are never sent
by the vendor without `0x1C08` first, so they may be rejected cold. **A
rejection is a stop, never an escalation to `0x1C08`** — sending it is a
separate maintainer decision, not a debugging step. If rung 4 *does* answer, it
cross-validates frame, transport, geometry and image reproduction in a single
non-destructive read, which is the strongest evidence obtainable short of
flashing. Needs a maintainer decision to run.

**Phase 3 — the constraint-7 decision.** The maintainer accepts or declines
device-side-only verification and terminal failure, per device. **No agent may
take this decision or relax constraint 7.** Declining is a complete and valid
answer. Information that should be in hand first: phase 1 and 2 results; gaps
19, 29 closed (and 17, 30 for the headset); Gap 28's read-back understood; a
reviewed flasher design.

**Phase 4 — dongle flasher (`1532:0577`).** Only if phase 3 says yes. Dongle
first is well-supported: its `LOCAL` session is the simpler of the two, and
**Gaps 17 and 30 — including the worst one, "writes the slave image into the
master's flash" — are headset-only**, so they cannot bite the dongle. Contains:
the `supports_bootloader_entry` redesign above; multi-image payload support
(flipping `select_usb_blob`'s refusal, currently pinned by a Task-1 test);
`KrakenDriver` flash methods; indexing the dongle's `donglefw.bin` (the release
is currently indexed whole under `0576`); a fake RACE device state machine in
tests; a CRC8 golden-vector test pinning `check("123456789") == 0x45` **and**
failing on `refout=false`; dry-run-by-default; and independent host-side
post-write verification using `0x0403` read-back plus a post-program,
pre-commit `0x0431` re-read — two confirmations before the irreversible commit
that the vendor never does.

**Phase 5 — headset flasher (`1532:0576`).** Last, deliberately: it is the daily
driver. Requires Gaps 17 and 30 closed and reviewed, and the dongle flash having
run successfully at least once.

### The single most likely way this ends with bricked hardware

Committing a write that `0x1C01` self-checked as "pass" but that put the
vendor's own bytes at wrong offsets — a mis-built block list (Gap 29) or, on the
headset, the slave image written into the master's region (Gap 30).
`0x1C01` returns pass-on-bad indistinguishably from pass-on-good; you commit; it
reboots into a corrupt image with no bootloader and no capture to diagnose.

What prevents it: Gap 28 read-back used post-program; a pre-commit `0x0431`
re-read; rung 4 as a flasher precondition; dongle-first; and the at-or-above
target downgrade abort.

**The honest limit:** all of those require the device to still answer, which is
guaranteed only for a *completed* write. Against a write interrupted
mid-program there is no defence — that is the second gating fact, and with no
sacrificial unit available it remains unaddressed. Any later session proposing
to flash should say so out loud rather than let it disappear behind the
mitigations that do exist.
