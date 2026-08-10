# Airoha read-only ladder — rungs 2 and 4 — design

**Date:** 2026-08-10
**Status:** draft, awaiting maintainer approval.
**Depends on:** `docs/superpowers/specs/2026-08-09-airoha-race-transport-design.md`
(phase 1, implemented and proven on hardware) and `docs/re/airoha-flash-protocol.md`
(the static RE and its **not yet** verdict). Read the RE's *The safe ladder*,
*First RACE traffic, observed on hardware*, *The remaining session commands* and
the **Gaps** ledger before implementing this spec.
**Governed by:** CLAUDE.md **constraint 7**. Nothing in this spec sends a
bootloader-entry, erase, write, reset or `0x1C08` command. Constraint 7 is
untouched and this spec may not relax it.

This is **phase 2** of the roadmap in the phase-1 spec. That roadmap named phase 2
as "rungs 2–4 (`0x1C00` inquiry, `0x0433` erased-status bitmap, `0x0431` device
SHA-256)". **This spec ships rungs 2 and 4 and defers rung 3, for a measured
reason given below.** The roadmap's phase numbering is otherwise unchanged.

## Review outcome (2026-08-10)

The design was reviewed adversarially before being written up, against the RE,
the phase-1 spec, constraint 7 and the shipped phase-1 code. Verdict:
**go with changes**. Every change is applied here, and each is marked ⚠ where it
overturns what the pre-review design said:

- ⚠ **Rung 3 is deferred, on arithmetic rather than caution** — its reply cannot
  fit one HID report for any BlackShark image. See *Why rung 3 is deferred*.
- ⚠ **The claim "Gap 35 is answered as a byproduct of reusing the frame walker"
  was false and is corrected.** The walker *discards* the ack; closing Gap 35
  needs the probe to record the full ordered frame list. See *Closing Gap 35*.
- ⚠ **`storage_type` threading was under-specified.** It is load-bearing and must
  come from the inquiry reply, never a default. See *Threading the geometry*.
- ⚠ **Rung 4's host-side image comparison is deferred**, keeping only the
  device-side SHA read. It inherits Gaps 29 and 30 and has no anchor address. See
  *Why the host-side hash comparison is deferred*.
- ⚠ **The `check` honesty fix is split into its own sibling spec.** It is pure
  core/CLI with no RACE dependency, and it breaks existing test fixtures that
  this cycle should not be entangled with. See *The `check` fix, split out*.

What the review confirmed as correct and unchanged: the request payloads and
`packet_type` bytes for every rung; the two-boundary allowlist with a pinned
disjointness test; refusing to escalate a cold rejection to `0x1C08`; a separate
probe module so `KrakenDriver` grows no method; dongle-first ordering; and the
conclusion that the dongle needs no usbfs path.

## Why this cycle

Phase 1 proved the RACE transport on real silicon and, in doing so, changed what
this project believes about the hardware. Three protocol facts came from the
device that no amount of static reading had found: replies arrive under HID
report ID `0x07`, not the `0x06` used to transmit; one reply report packs an
`0x5B` acknowledgement ahead of the `0x5D` event; and `GET_REPORT(Input)` is the
delivery mechanism while the interrupt IN endpoint delivers nothing. Each had
failed identically as a silent 2 s timeout.

That is the point of a read-only ladder: it converts silent timeouts into
information, at no risk to the device.

### What phase 1 also established about the maintainer's actual goal

The stated goal is to bring the BlackShark V3 Pro to the vendor's `1.3.3_r1`
firmware. Phase 1's read says **the headset is already there**:

| source | reads | field |
|---|---|---|
| OpenRazer / EEPROM `0x0030` — what `check` uses | `1.0` | 2 BCD bytes |
| Airoha `0x1C07` role `0x00` (agent) | `1.3.3.0` | 7 ASCII bytes |
| Airoha `0x1C07` role `0x01` (partner) | `1.3.3.0` | 7 ASCII bytes |

These are different fields, not two encodings of one (`docs/known-issues.md`,
*RESOLVED 2026-08-10*). The `1.0` that reads as "outdated" is an unrelated EEPROM
byte pair; the field Razer's own updater compares reads `1.3.3.0`, at or above
the vendor's `1.3.3` target. **The vendor's updater would refuse to write this
headset today**, by its own at-or-above-target abort.

**The dongle (`1532:0577`) has never had that field read** — it was not connected
when phase 1 ran. It is a separate device with its own image (`donglefw.bin`) and
its own version target, and it is the one component of this headset system whose
firmware state is genuinely unknown. Rung 1 against the dongle answers the
maintainer's question directly, and it is a read.

## Scope

**In scope**

1. Widen the opcode allowlist from a single constant to a pinned read-only set,
   with per-command builders (§ *The allowlist*).
2. `0x1C00` FOTA inquiry (rung 2) — builder, reply parser, geometry capture.
3. `0x0431` partition SHA-256 (rung 4) — builder, reply parser, **device-side read
   only**, plus two host-image-free self-consistency checks.
4. Per-reply **frame-list recording**, closing **Gap 35** properly.
5. `drivers/race_ladder_probe.py` — the read-only ladder orchestrator.
6. Hardware runs: the **dongle first**, then the headset.
7. Closing **Gap 36** (the dongle's interface, endpoints and report descriptor)
   with evidence, and advancing **Gap 29** with real geometry.

**Explicitly out of scope**

- Any write, erase, commit, bootloader-entry or reset command.
- `0x1C08` (session open) — it writes device state (Gap 31).
- Rung 3, `0x0433` erased-status (deferred, see below), and the multi-report
  reassembly it requires.
- Any host-side comparison of device SHA-256 against reproduced image bytes.
- The `check` version-scheme fix (sibling spec).
- Changing `registry.supports_bootloader_entry`, `core/payload.py`'s multi-image
  refusal, or either Task-1 safety pin.
- Frame chunking, the 4-deep sliding window, `KrakenDriver` flash methods.

## The commands, byte for byte

All four rows below are read out of `docs/re/airoha-flash-protocol.md`
(*Reconstruction*, Stage A steps 4/8/9/10, and *The remaining session commands*).
⚠ **`packet_type` is a property of the task that builds the packet, not of the
race ID** — the version read is on the ordinary command plane (`0x05`) while the
storage and FOTA commands are on the flash plane (`0x15`). This is confirmed, not
tidiness, and the same race ID appears in the RE with two different `packet_type`
bytes at different call sites.

| rung | race ID | pt | request payload | ships |
|---|---|:--:|---|---|
| 1 | `0x1C07` version read | `0x05` | `[role]` | already (phase 1) |
| 2 | `0x1C00` FOTA inquiry | `0x15` | `[0x00]` | **this spec** |
| 3 | `0x0433` erased status | `0x15` | `[type, role=0, addr u32 LE, len u32 LE]` | **deferred** |
| 4 | `0x0431` partition SHA-256 | `0x15` | `[type, role, addr u32 LE, len u32 LE]` | **this spec** |

⚠ **The 10-byte request layout for rungs 3 and 4 puts `storage_type` first and
`role` second.** The RE re-verified this end to end after a review raised the
possibility that the two were the other way round; they are not, and three
independent readings agree (the builder's append order, the task's `movb`
stores, and the response validator's role check). Do not "tidy" it.

Reply layouts, both **confirmed** in the RE:

- **Rung 2 (`0x1C00`)** — status (byte 0), byte 1, storage type (byte 2), address
  (bytes 3–6, u32 LE), length (bytes 7–10, u32 LE). ⚠ **Byte 1 is recorded raw and
  not interpreted.** The RE labels it a partition ID but states it is equally
  consistent with a record count, and distinguishing them is exactly Gap 29's
  untraced part. The parser exposes it as `byte1_partition_id_or_count`.
- **Rung 4 (`0x0431`)** — bytes 0–2 unread, bytes 3–6 address echo (checked by the
  vendor), bytes 7–10 length echo, **bytes 11–42 the 32-byte SHA-256 digest**.

### The single-report budget, checked

Phase 1's transport reads exactly one 62-byte report per `GET_REPORT`, and the
frame walker sees at most 59 frame bytes. Every reply this spec parses must fit
that, *including* the `0x5B` ack that phase 1 observed packed ahead of the event.
Frame overhead is 6 bytes of header per frame; the ack frame is 7 bytes total:

| rung | reply payload | event frame | + ack | fits (MTU 59) |
|---|---|---|---|---|
| 2 inquiry | 11 B | 17 B | 24 B | ✅ |
| 4 SHA-256 | 43 B (fixed) | 49 B | 56 B | ✅ |

Rung 4's reply is a **fixed** size regardless of how large a region is hashed,
which is what makes it safe to read in one report.

### Why rung 3 is deferred

⚠ **Not caution — arithmetic.** Rung 3's reply carries a bitmap of one bit per
4 KB block over the region queried, and the vendor queries the **whole image
length**. Against the real image sizes in the shipped index
(`BSUpdater.resources`: `DG FW Size` 1,193,920; `HS FW Size` 1,849,696;
`HS Slave FW Size` 1,260,208):

| image | bytes | 4 KB blocks | bitmap | event frame | + ack | fits |
|---|---|---|---|---|---|---|
| dongle | 1,193,920 | 292 | 37 B | 56 B | 63 B | ❌ |
| headset master | 1,849,696 | 452 | 57 B | 76 B | 83 B | ❌ |
| headset slave | 1,260,208 | 308 | 39 B | 58 B | 65 B | ❌ |

**Every one overflows a single 62-byte report once the ack packs ahead**, and the
headset master overflows even alone. The transport reads one report and the frame
walker stops at a frame that runs past the buffer, so rung 3 would surface as an
indistinguishable 2 s timeout — the exact failure mode this ladder exists to
eliminate. Reading it needs multi-report reassembly, which is real new transport
work, is a prerequisite of the erase loop anyway, and belongs with the flasher.

A bounded single-region variant was considered and rejected: shrinking `len`
until the bitmap fits diverges from every call the vendor makes, and the device's
response to a query the vendor never issues is unknown — so a rejection would
teach nothing about the device and a success would not generalise. Rung 3 is
recorded as flasher-spec work with the reassembly requirement named.

### Why the host-side hash comparison is deferred

Rung 4's appeal was cross-validating the *reproduced image bytes* against the
device's own hash — the strongest evidence obtainable short of flashing. It
cannot be built soundly today:

- Slicing the reproduced image to match a device region means mapping an absolute
  flash address to an image offset. That mapping **is Gap 29's unresolved
  residue** — the RE states the one-vs-many and offset→4 KB math live in the
  untraced `AirohaFotaControl`.
- The BlackShark blobs are `encoding: concat_sectors` and carry **no
  `start_address`** in the index (unlike the Intel-HEX blobs, which do), so there
  is no anchor to slice against.
- On the headset, **Gap 30** (how the partner/slave image is distinguished) makes
  any master-vs-slave attribution unsound.

A mismatch would therefore be **non-diagnostic** — bad mapping, bad image and bad
geometry are indistinguishable — which is worse than not running it, because a
false negative here would look like evidence against the image reproduction that
the existing oracles already verify byte-exactly. Deferred to the flasher spec,
where host-side verification already lives in the roadmap.

**What rung 4 still buys this cycle**, without any host image: it proves the
device accepts a flash-plane storage command, echoes the address we sent, and
returns a well-formed digest — validating frame, `packet_type` `0x15`, addressing
and the geometry threaded from rung 2. Two host-image-free checks sharpen it:

1. **Determinism** — hashing the same region twice returns the same digest.
2. **Discrimination** — hashing two different regions returns different digests.

Together these distinguish a device that is really hashing from one returning a
constant or echoing garbage. Neither needs a single byte of firmware image.

## Architecture

### The allowlist

`transport/race_frame.py`'s `RACE_VERSION_READ` scalar becomes a set, consulted at
**both** existing boundaries — the frame builder and `RaceTransport.send`'s
re-check — so the two-boundary guard phase 1 established is preserved exactly:

```python
READ_ONLY_OPCODES = frozenset({
    0x1C07,  # rung 1 — version read            (pt 0x05)
    0x1C00,  # rung 2 — FOTA inquiry / geometry  (pt 0x15)
    0x0431,  # rung 4 — partition SHA-256        (pt 0x15)
})

DESTRUCTIVE_OPCODES = frozenset({
    0x1C08,  # session open — writes device state (Gap 31)
    0x1C06,  # write state
    0x0404,  # partition erase
    0x0402,  # page program
    0x1C02,  # commit
    0x1C0A,  # start transaction
    0x1C03,  # cancel
})
```

⚠ **`0x0433` is deliberately absent** from `READ_ONLY_OPCODES`. It is read-only in
nature but unreadable in practice (above), and shipping a builder for a command
whose reply cannot be parsed would invite exactly the silent-timeout confusion
this ladder exists to remove. It is added when reassembly exists.

Two tests pin this: the set equals exactly those three IDs, and
`READ_ONLY_OPCODES & DESTRUCTIVE_OPCODES == frozenset()`. Widening the allowlist
later therefore trips a red test rather than passing silently.

**No raw race ID crosses the API.** Callers use per-command builders —
`build_version_read_report` (exists), `build_inquiry_report`,
`build_sha256_report` — each of which fixes its own `packet_type` and payload
shape. `_build_report` already accepts `packet_type` as a keyword argument, so
generalising the hardcoded module-level `PACKET_TYPE` is a small change.

### Threading the geometry

⚠ **Rung 4's payload byte 0 is the `storage_type` from rung 2's reply byte 2, and
must never be defaulted or guessed.** The RE is explicit: the storage-type byte
from the inquiry reply is what every later storage command echoes back in payload
byte 0. `build_sha256_report` therefore takes `storage_type`, `role`, `address`
and `length` as **required** arguments with no defaults, and a test asserts that
calling it without a threaded `storage_type` is a `TypeError` rather than a frame
built with a plausible-looking zero.

The address and length passed to rung 4 come from rung 2's reported region, so
rung 4 is only reachable when rung 2 answered.

### Closing Gap 35

⚠ **Reusing `_select_event_frame` does not close Gap 35, and the pre-review design
wrongly claimed it did.** That helper *searches for and returns the `0x5D` event,
discarding everything else* — it records nothing about the ack's presence or
position, and an **ack-only** reply (precisely the shape Gap 35 asks about) makes
it return the ack, whose `race_type` check then fails, surfacing as a timeout.

So this spec adds a **frame-list walker** beside it: a pure function returning the
ordered list of `(race_type, packet_len, raw_bytes)` for every frame in a reply
report, with no interpretation and no selection. `_select_event_frame` is kept and
reimplemented on top of it, so there is one walking implementation.

Every ladder step records its reply's full frame list. That is what answers
Gap 35: whether non-`0x1C07` replies also pack an ack, whether an ack can arrive
alone, and in what order — as observed data rather than an assumption.

### What counts as "rung 2 did not answer"

⚠ A cold rejection may not look like a rejection. If the device declines a
flash-plane command without an open session, the reply may be a non-zero status,
an unexpected `race_type`, an ack with no event, or nothing at all. Under phase
1's poll loop, the last three are all a 2 s timeout.

The ladder therefore treats **all** of these identically as "rung 2 did not
cleanly answer → stop, record the raw bytes and the frame list":

- a `TransportError` (including the poll-loop deadline),
- a well-formed reply with non-zero status,
- a reply whose frames carry no `0x5D` event for `0x1C00`,
- any parse failure.

**And in no case is the response to send `0x1C08`.** That command writes device
state and sits two steps before the erase in the vendor's sequence. It is a
maintainer decision, not a debugging step. The allowlist makes it unbuildable;
this rule is stated anyway so the reasoning survives into the flasher spec, where
the allowlist necessarily widens.

⚠ **A cold rejection is an expected and acceptable outcome of this cycle**, not a
failure to work around. The RE is explicit that the vendor never inquires without
opening a session first, so the device may well refuse. Recording precisely how it
refused — with the frame list — is the deliverable in that case, and it closes
Gap 31's device-side half from the read direction.

### `drivers/race_ladder_probe.py`

A new module beside `drivers/race_probe.py`, for the same reason that one exists:
`KrakenDriver` gains no method, so the Task-1 safety pin keeps meaning exactly
what it means today.

It runs, per device: rung 1 (both roles on the headset, agent on the dongle) →
rung 2 → rung 4 (determinism and discrimination reads). Each rung's outcome is a
result record carrying the parsed fields, the raw reply bytes and the frame list.
A failure at any rung stops that device's ladder and never cascades to the other
device. Both gates in `RaceTransport` (endpoint, descriptor) run before the first
send, as they already do.

The runnable entry point prints each rung verbatim, as `race_probe.main` does, and
returns non-zero only if nothing answered at all.

## The hardware runs

**Dongle first** (`1532:0577`), and it is connected now. The ordering is
well-supported: it is the single-image `LOCAL` device, Gaps 17 and 30 are
headset-only, and it is the device whose firmware state is actually unknown.

Its interface was read passively from sysfs while writing this spec, which
**closes Gap 36**: sole HID interface `:1.5` → `/dev/hidraw2`, exactly one
endpoint `ep_84` **Interrupt IN** (no interrupt OUT), and a report descriptor
declaring, on vendor usage page `0xFF13`, report ID `0x06` as **Output** and
`0x07` as **Input**, 61 data bytes each — the same shape as the headset. So the
kernel will fall back to the vendor's control `SET_REPORT`, both transport gates
pass, and **the dongle needs no usbfs path**. The runtime gates re-verify this at
send time from the device itself, so the transport still fails closed if this
passive reading were somehow wrong.

**Headset second** (`1532:0576`), when the maintainer re-cables it. Rung 1 re-read
plus rungs 2 and 4.

Both require `sudo` for the hidraw node. OpenRazer may be polling the device;
contention on the node is expected and is a reportable outcome, not something to
force.

## Testing

No test requires hardware. The RE supplies byte-level oracles for every request.

- **Golden vectors** for `build_inquiry_report` and `build_sha256_report`, built
  from the RE's payload specs, asserting exact bytes including `packet_type`
  `0x15` and the `[storage_type, role, addr LE, len LE]` field order.
- **Allowlist**: all three read IDs accepted at the builder *and* at the transport
  send; all seven destructive IDs rejected at **both** boundaries, including a
  hand-crafted report that bypasses the builder.
- **Pinned sets**: `READ_ONLY_OPCODES` equals exactly the three IDs;
  `READ_ONLY_OPCODES & DESTRUCTIVE_OPCODES` is empty.
- **`storage_type` is required**: `build_sha256_report` without it raises rather
  than defaulting.
- **Frame-list walker**: a reply packing ack-then-event yields both frames in
  order; an **ack-only** reply yields exactly one frame and is not mistaken for an
  event; a frame whose declared length runs past the buffer terminates the walk
  without raising; `_select_event_frame`'s existing behaviour is unchanged.
- **Parsers** against canned rung-2 and rung-4 replies, including non-zero status,
  a truncated digest, and a malformed wrapper — each a clean failure.
- **Ladder orchestration** with a fake transport: rung 2 rejection (each of the
  four failure shapes) stops the ladder and never emits another frame; a successful
  rung 2 threads `storage_type`, address and length into rung 4; one device's
  failure does not suppress the other's.
- **Rung 4 self-consistency**: determinism and discrimination assertions against a
  fake device that really hashes, and a fake returning a constant, which must fail
  the discrimination check.
- **Both Task-1 safety pins** unmodified and passing; full suite green.

## Success criteria

1. The dongle's true Airoha version read over `0x1C07` — answering whether
   anything in this headset system is actually outdated.
2. Rung 2 answered, or **cleanly and specifically refused with its frame list
   recorded**. Both are valid outcomes; only a silent unexplained timeout is not.
3. Rung 4 attempted where rung 2 answered, with determinism and discrimination
   results recorded.
4. **Gap 35 closed** with observed frame lists for non-`0x1C07` replies.
5. **Gap 36 closed** with the dongle's descriptor and endpoint evidence.
6. **Gap 29 advanced** — real geometry (address, length, storage type, byte 1)
   from a live device, recorded against the RE's untraced block-list question.
7. Findings appended to `docs/re/airoha-flash-protocol.md` and the gap ledger
   updated in place.
8. No write, erase, commit, reset or `0x1C08` sent to any device; both safety pins
   untouched; full suite green.

## The `check` fix, split out

⚠ `razerfw check` reports this headset as **outdated when it is current**, because
`KrakenDriver.read_version` reads EEPROM `0x0030` while the vendor compares the
Airoha field. Today that is harmless — no razerfw write path can reach this family
— but it inverts the safety argument for a flasher: "outdated is the safe
direction" holds for a tool that only reports, while for a tool that writes a false
"outdated" is the *dangerous* direction, and is exactly what the vendor's
at-or-above-target abort exists to prevent.

It is **deliberately not in this spec.** It is pure `core`/CLI with no RACE
dependency, and it touches more surface than it appears to: `run_check`'s
comparison is family-blind (`core/session.py`), a new `Status` member needs CLI
formatting and an exit-code path, and three existing session-test fixtures use the
`kraken` driver generically and would change meaning. Bundling that into a
transport cycle couples two unrelated risks.

It ships as its own small sibling spec, before any BlackShark flasher. The
decision already taken and recorded: `check` **stops claiming a comparison it
cannot make** for this family rather than attempting a RACE-backed read; wiring
`read_version` to the Airoha field is flasher-spec work, because it must also
answer which of the agent and partner values a flasher may compare — the vendor
gates on the **partner**.

## What this spec does not change

Constraint 7 stands exactly as written. This cycle sends only reads, and its
results are an **input** to the maintainer's eventual constraint-7 decision, not
that decision. The verdict in `docs/re/airoha-flash-protocol.md` remains **not
yet**, anchored on two facts no rung here moves: verification is device-side only,
and an interrupted flash is terminal on the only unit there is.
