# Airoha RACE transport + rung-1 version read — design

**Date:** 2026-08-09
**Status:** approved by maintainer (this conversation); **adversarially reviewed
and patched 2026-08-09** before implementation — see *Part A review outcome*.
**Depends on:** `docs/re/airoha-flash-protocol.md` — the completed static RE and
its **not yet** feasibility verdict. Read that document's *Feasibility verdict*,
*Version read*, *Transport* and *Gaps* sections before implementing this spec.
**Governed by:** CLAUDE.md **constraint 7**. Nothing in this spec sends a
bootloader-entry, erase, write, or reset command. Constraint 7 is untouched and
this spec may not relax it.

## Part A review outcome (2026-08-09)

The spec was reviewed as an adversary before implementation. It **survives**, with
fixes applied in place (each marked ⚠ where it changed prior text):

- ✅ **Framing is correct.** The rung-1 report `06 07 00 05 5A 03 00 07 1C 00` +
  zero-padding to 62 was rebuilt from the RE's frame rules from first principles
  (`packet_len = payload_len + 2`; report byte 1 = frame-bytes-from-offset-1 = 7;
  byte 2 = channel `0x00`; `packet_type = 0x05` because the version read is not on
  the flash plane) and matches **byte for byte**.
- ⚠ **Transport reasoning was wrong and is corrected.** `HIDIOCSOUTPUT` is *not* a
  guaranteed `SET_REPORT`; it is the same kernel path as `write()` and falls back
  to `SET_REPORT` only when there is no interrupt OUT endpoint. The approach still
  works because the live headset interface `:1.5` has **only** interrupt IN
  (`0x84`), no interrupt OUT — verified on the device — so the kernel issues the
  vendor's control `SET_REPORT`. An **endpoint gate** was added to make this
  structural rather than incidental.
- ⚠ **Allowlist hardened to two boundaries** (builder + transport send), closing
  the "hand the transport raw bytes" path.
- ⚠ **Under-specifications pinned:** partner role byte = `0x01` (established in the
  RE, not a guess); concrete read poll loop + 2.0 s timeout; the `0x5D` reply
  layout and its inferred parts; descriptor read via `HIDIOCGRDESC`.
- ✅ **Safety architecture respected.** No change to
  `registry.supports_bootloader_entry`, `core/payload.py`'s multi-image refusal,
  or either Task-1 test; `KrakenDriver` gains no method (the probe is a separate
  module). Only `0x1C07` can be emitted.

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

Linux exposes these as hidraw ioctls, present on this machine's kernel:

- `HIDIOCSOUTPUT` — send an Output report
- `HIDIOCGINPUT` — GET_REPORT, Input type (**always** a control transfer)

The headset already has a hidraw node (`hidraw2`, interface `:1.5`, the HID
control channel). So the correct transfer is reachable **without** unbinding the
kernel HID driver and without usbfs.

⚠ **Corrected 2026-08-09 after reading the kernel and the live device (Part A
review). The original text here claimed `HIDIOCSOUTPUT` is "SET_REPORT, Output
type" and `write()` is interrupt OUT, a guaranteed distinction. That is false.**
In `drivers/hid/hidraw.c`, the `HIDIOCSOUTPUT` ioctl and `write()` call the
**identical** function, `hidraw_send_report(..., HID_OUTPUT_REPORT)`, which tries
the interrupt OUT endpoint first (`__hid_hw_output_report`) and falls back to a
control `SET_REPORT` **only when the interface has no interrupt OUT endpoint**
(the call returns `-ENOSYS`). So `HIDIOCSOUTPUT` does **not** force a control
transfer in general.

**Why the approach is nonetheless correct on this hardware, verified on the live
device:** BlackShark interface `:1.5` (hidraw2) declares exactly **one**
endpoint — `0x84`, interrupt **IN**. It has **no interrupt OUT endpoint**.
`__hid_hw_output_report` therefore returns `-ENOSYS` and the kernel issues a
control `SET_REPORT(Output)` — the vendor's exact transfer. `HIDIOCGINPUT` maps
to `GET_REPORT(Input)`, which is always a control transfer and matches the
vendor's `HidD_GetInputReport` poll regardless of endpoints.

⚠ **This property is device-specific, so the transport must make it structural,
not assumed.** Before the first send, `RaceTransport` verifies that the interface
it is about to use has **no interrupt OUT endpoint** (read-only, from sysfs). If
one is present, the kernel would send the frame over interrupt OUT — *not* the
vendor's `SET_REPORT` — and the transport **refuses rather than sends**. This
also correctly covers the dongle (`1532:0577`): if its HID interface turns out to
carry an interrupt OUT endpoint, the hidraw path cannot reproduce the vendor's
transfer and the probe reports a clean, documented refusal instead of putting a
possibly-wrong transfer on the wire. (Forcing `SET_REPORT` against an interrupt-OUT
interface needs a usbfs control transfer, i.e. approach B — out of scope here and
deferred to spec 2.)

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
available.) ⚠ **B remains the only faithful path for any Airoha HID interface
that *does* carry an interrupt OUT endpoint** — see the corrected transport note
above. It is not needed for the headset (`:1.5` has none) and is deferred to
spec 2.

**C was rejected** for isolation, not because `write()` takes the wrong transfer.
⚠ **Correction (Part A):** on an interface with no interrupt OUT endpoint —
which `:1.5` is — `HidrawTransport.send_output_report`'s `os.write()` would *also*
fall back to `SET_REPORT`, so C is not unsafe on this device. C is still rejected
because `HidrawTransport.send_output_report` is entangled with the Kraken/standard
output-report semantics and carries no opcode allowlist; adding a fourth,
allowlisted, self-descriptor-verifying output path to a class three drivers share
is a trap. A dedicated module keeps the allowlist and the endpoint/descriptor
gate in one focused place.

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

⚠ **The allowlist holds at two boundaries, not one.** The frame builder rejects
any race ID other than `0x1C07`, *and* `RaceTransport`'s send re-parses the report
it is handed and rejects anything whose embedded race ID is not `0x1C07`. So even
a caller that bypasses the builder and hands the transport raw bytes cannot put
another opcode on the wire through shipped code. There is no code path in this
spec's modules that emits a non-`0x1C07` frame.

### `transport/race.py` — `RaceTransport`

Opens the hidraw node and issues the two ioctls via `fcntl.ioctl`.

- **No fallback to `write()`.** If an ioctl fails, it raises. It must never
  silently degrade to a hidraw `write()`. On this interface `write()` would in
  fact also fall back to `SET_REPORT` (there is no interrupt OUT endpoint), but
  the explicit ioctl states the intent and keeps the property from depending on
  an accident of endpoint layout that a future device could break.
- **Send re-checks the opcode.** The transport's send accepts only bytes carrying
  race ID `0x1C07` — it re-parses the report and raises otherwise. The allowlist
  thus holds at *both* the frame-builder boundary and the transport boundary, so
  importing the transport and handing it arbitrary bytes still cannot put another
  opcode on the wire. (Defense in depth; see *Opcode allowlist*.)
- Reads take a timeout. No unbounded wait. Because `GET_REPORT` is synchronous
  and returns whatever the device currently holds, the read is a **poll loop**:
  issue `HIDIOCGINPUT` and, until a well-formed `0x5D` reply for `0x1C07` arrives,
  re-poll every `_POLL_INTERVAL_S` (**50 ms**) up to a `_READ_TIMEOUT_S`
  (**2.0 s**) deadline, then raise. 2 s matches the RE's non-long-command timeout
  (Task 5: 2,000 ms for ordinary commands, 9,000 ms only for the long FOTA ones);
  the version read is an ordinary command.
- **Endpoint gate (new, Part A).** Before the first send, verifies from sysfs
  that the interface backing the node has **no interrupt OUT endpoint**. If one
  exists, the kernel's `HIDIOCSOUTPUT` would take the interrupt-OUT path rather
  than the vendor's `SET_REPORT`, so the transport refuses. Read-only.
- **Descriptor gate (Gap 34).** Verifies the report descriptor declares report ID
  `0x06` as an Output report on the interface it is about to use, **before the
  first send**. This honours the project's existing `control_verified` principle:
  a guessed interface is never a write target. The descriptor is read via the
  `HIDIOCGRDESCSIZE`/`HIDIOCGRDESC` ioctls on the already-open fd (robust, no
  sysfs-path dependency). The existing `report_descriptor.py` parser is specific
  to the 90-byte *Feature* report, so this needs a small focused walk over the
  descriptor's Report ID / report-size / Output main-item items — the same
  short-item parsing shape, a different predicate.

### The probe

Builds `0x1C07` with a role byte, sends, reads, parses the `0x5D` reply
(`status`, `role`, `data_len`), and returns the ASCII version string. The RE
confirmed the device emits ASCII: `respParser` copies `data_len` bytes verbatim
and formats nothing.

**Reply layout to parse.** The reply is a RACE frame wrapped in a HID **input**
report. Unwrap and parse in this order (from the RE's *Version read* and the
response validator, `packet_type/race_type/race_id` checked in that order):

```
input report:  06 <nbytes> <channel> | <frame bytes from offset 1...> | padding
frame(off1..): <packet_type> 5D <packet_len LE> 07 1C <status> <role> <data_len> <ASCII…>
```

- Require report ID `0x06`, `race_type == 0x5D`, `race_id == 0x1C07`. Any
  mismatch, or `status != 0` (⚠ the exact "ok" value is **inferred `0x00`**, not
  confirmed — the RE never read the version status byte), is a **clean failure**,
  reported verbatim, never retried into a session.
- `data_len` is **one byte** (confirmed from the XML `ResponseFormat`), then
  `data_len` ASCII bytes follow. Return them decoded as ASCII.
- ⚠ The exact input-report wrapper the device emits (that it re-uses the same
  3-byte `06/nbytes/channel` header on the reply) is **inferred** from the shared
  `HidTransport` framing, not observed. Parse defensively: if the bytes do not
  fit this shape, that too is a clean failure with the raw bytes recorded.

**Which roles to probe.** `0x1C07` is per role, not per device. Both role byte
values **are** established from the RE (*Version read*): `RACE_FW_VERSION_AGENT`
sends **role `0x00`**, `RACE_FW_VERSION_PARTNER` sends **role `0x01`** — the XML
command book names both on race ID `0x1C07`, and `RaceGetAgentClientVersion`'s
`+0xe8` role field defaults to `0x00`. So no value need be guessed. Probe **role
`0x00` first on both devices**; on the headset, then probe **role `0x01`
(partner)** as well, because the vendor gates the headset flash on the partner
version and `check` today returns a single role-less value. Each role is an
independent read; a failure on one is reported and does not suppress the other.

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
- The allowlist rejects `0x0402`, `0x0404`, `0x1C02`, `0x1C08` at the builder,
  **and** the transport send rejects a hand-crafted report carrying any of them.
- `RaceTransport` with an injected fake ioctl: assert the exact ioctl request
  number and buffer contents, and assert an ioctl failure raises rather than
  falling back.
- The endpoint gate: an interface presenting an interrupt OUT endpoint is
  refused; one with only interrupt IN (the headset's shape) is accepted.
- The descriptor gate (Gap 34): a descriptor declaring report ID `0x06` as an
  Output report passes; one without it is refused.
- The read poll loop: a fake that returns an empty/059 reply first and the real
  `0x5D` reply second succeeds within the deadline; one that never answers raises
  at the deadline.
- The probe against a canned `0x5D` reply for role `0x00` **and** role `0x01`,
  including a non-zero status path and a malformed-wrapper path.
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
