# Airoha read-only ladder — rungs 2 and 4 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax. Each task ends green and is committed before
> the next begins.

**Goal:** Extend the phase-1 RACE transport with two more read-only rungs — the
`0x1C00` FOTA inquiry (rung 2, the session's geometry source) and the `0x0431`
partition SHA-256 (rung 4, a device-side hash read) — and drive them end to end
from a new read-only ladder probe, first against the connected dongle (`1532:0577`)
and then the headset (`1532:0576`). Ship the widened opcode allowlist, the two
per-command builders, a reply parser for each rung, a pure frame-list walker that
finally closes Gap 35, and the orchestrator. Rung 3 (`0x0433`) is **deferred** on
measured grounds; the `check` honesty fix is a **separate sibling spec** and is not
in this plan.

**Spec:** `docs/superpowers/specs/2026-08-10-airoha-readonly-ladder-design.md`
(committed `0804b95`, approved). It is the source of truth — read it in full first.
**Builds directly on phase 1:**
`docs/superpowers/specs/2026-08-09-airoha-race-transport-design.md` and its plan
`docs/superpowers/plans/2026-08-09-airoha-race-transport.md`.
**Depends on:** `docs/re/airoha-flash-protocol.md` — the static RE. For the byte
oracles used below, read *The remaining session commands*, the `0x0433`/`0x0431`
request+response layouts under *How erase completion is established* /
*The differential decision*, *Reconstruction* Stage A steps 4/8/9/10, and the
**Gaps** ledger (29, 30, 31, 35, 36).

**Architecture:** Three source files touched. `transport/race_frame.py` (pure, no
I/O) grows a read-only opcode **set** in place of phase 1's single scalar, two
per-command builders, a pure `walk_frames` frame-list walker with `_select_event_frame`
reimplemented on top of it, and a reply parser + canned-reply builder for each new
rung. `transport/race.py` needs **no source change** — its send-time re-check calls
`race_frame.assert_allowed`, which the widened set covers automatically — but gains
tests proving the boundary. `drivers/race_ladder_probe.py` (new, beside
`race_probe.py`, so `KrakenDriver` grows no method and the Task-1 pin keeps its
meaning) orchestrates rung 1 → rung 2 → rung 4, threads the geometry from rung 2
into rung 4, records each rung's parsed fields + raw bytes + frame list, and stops
the moment a rung fails without ever escalating.

**Tech stack:** Python 3.11+/3.14, pytest, `hashlib` (test fakes only). Venv python
is `.venv/bin/python`. Run from repo root.

---

## Safety boundary (whole plan) — read before every task

- **Constraint 7 stands, untouched.** Nothing in this plan sends a bootloader-entry,
  erase, write, reset, or `0x1C08` session-open command by any path. Only the
  maintainer may relax constraint 7, in conversation. This plan is reads only, and
  its results are an **input** to a future maintainer decision, not that decision.
- **`0x1C08` is the trap, and it stays unbuildable.** A *cold rejection* of rung 2
  or rung 4 — the device declining a flash-plane command with no session open — is
  **expected**: the vendor never inquires without first opening a session with
  `0x1C08`. A cold rejection is a **terminal, recorded, acceptable** outcome of this
  cycle, never a reason to escalate. `0x1C08` writes device state (Gap 31) and sits
  two steps before the erase. It is a maintainer decision, not a debugging step. The
  allowlist makes it unbuildable; every failure path in this plan records what
  happened and stops. **This reasoning must survive into the flasher spec, where the
  allowlist necessarily widens** — that is why it is stated here more than once.
- **No test may require hardware.** The RE supplies byte-level oracles for every
  request and reply. The full suite must be green at the end of *every* task.
- **Do not touch the safety rails.** Leave `drivers/registry.py`'s
  `supports_bootloader_entry`, `core/payload.py`'s multi-image refusal, and both
  Task-1 safety pins exactly as they are:
  - `tests/drivers/test_kraken.py::test_kraken_has_no_flash_path`
  - `tests/core/test_payload.py::test_shipped_blackshark_release_is_refused_as_multi_image`

  Both must pass **unmodified** after every task. The new probe lives in its own
  module precisely so the first pin keeps meaning what it means today.

**Commit style:** imperative subject; body explaining *why*. **No AI attribution or
session-link trailers of any kind** — no `Co-Authored-By:` / `Co-Developed-By:`
naming an AI, no `Claude-Session:` / `claude.ai` URL, no "Generated with" footer, in
the subject or the body. (This overrides the phase-1 plan's "Commit style" block,
which showed such trailers — do not reproduce them.)

---

## Codebase facts you need (verified 2026-08-10)

**Run the suite with `.venv/bin/python -m pytest`, not `.venv/bin/pytest`.** The
tests import a `tests` package, so pytest must add the repo root to `sys.path`;
`python -m pytest` does, the bare `pytest` launcher does not (it fails collection
with `ModuleNotFoundError: No module named 'tests'`). Baseline right now:
**`.venv/bin/python -m pytest -q` → 920 passed.**

Phase-1 shipped code you are extending (read all three before starting):
- `src/razerfw/transport/race_frame.py` — pure framing. Today it hardcodes a single
  allowed opcode `RACE_VERSION_READ = 0x1C07`, a module-level `PACKET_TYPE = 0x05`,
  and `_build_report(race_id, payload, *, packet_type)` — which **already** takes
  `packet_type` as a keyword, so generalising the plane byte is small. `build_reply`,
  `_select_event_frame`, `parse_version_reply`, `looks_like_version_reply` and
  `assert_allowed` all live here. The reply arrives under `HID_REPLY_REPORT_ID = 0x07`
  (TX is `HID_REPORT_ID = 0x06`); keep those two distinct.
- `src/razerfw/transport/race.py` — `RaceTransport`. `send()` calls
  `rf.assert_allowed(report)` before any ioctl, so **the transport boundary is
  whatever `assert_allowed` enforces**. Widening `assert_allowed` to the read-only
  set widens the transport too, with no edit to `race.py`. `read_reply(is_complete=…)`
  polls `GET_REPORT(Input)` to a 2 s deadline; both endpoint and descriptor gates
  run before the first send. Do not add a `write()` fallback.
- `src/razerfw/drivers/race_probe.py` — the rung-1 probe. `probe_role(transport, role)`
  returns a `RoleResult` and never raises for a device condition; `probe_device(...)`
  picks roles per PID (headset both, dongle agent). Reuse `probe_device` for rung 1
  in the ladder rather than re-implementing it.

Phase-1 tests you will **extend, not duplicate** (verified paths):
- `tests/transport/test_race_frame.py`
- `tests/transport/test_race.py`
- `tests/drivers/test_race_probe.py`

⚠ **Two phase-1 tests in `test_race_frame.py` assert the *old, narrow* allowlist and
must be updated in Task 1** — they are not duplicates to leave alone, they encode a
rule this spec deliberately changes:
- `test_allowlist_rejects_flash_opcodes_at_builder` lists `0x1C00` and `0x0431`
  among the *rejected* opcodes and asserts the error text matches `"0x1C07"`. Both
  are now **allowed**; the reject list must drop them (keeping the genuinely
  destructive ones) and the `match=` must change.
- `test_allowlist_builds_only_1c07` stays green (`0x1C07` still builds) but its name
  is now misleading; rename/extend it to cover all three read opcodes.

The commands, byte for byte (from the RE, all **confirmed**). Request payloads:

| rung | race ID | packet_type | request payload |
|---|---|:--:|---|
| 1 | `0x1C07` version read | `0x05` (cmd plane) | `[role]` — ships already |
| 2 | `0x1C00` FOTA inquiry | `0x15` (flash plane) | `[0x00]` |
| 4 | `0x0431` partition SHA-256 | `0x15` (flash plane) | `[storage_type, role, addr u32 LE, len u32 LE]` |

⚠ **Rung 4's payload puts `storage_type` first, `role` second** (RE re-verified end
to end; do not swap). ⚠ **`storage_type` comes from rung 2's reply byte 2 and is
never defaulted or guessed** — every later storage command echoes it in payload byte 0.

Reply layouts (both **confirmed** in the RE). All offsets below are into the RACE
**frame** (`[pt][race_type][len_lo][len_hi][id_lo][id_hi][payload…]`), so payload
byte *k* is `frame[6 + k]`:

- **Rung 2 (`0x1C00`)** payload: status (byte 0), byte 1 (**recorded raw, NOT
  interpreted** — RE labels it partition-id but says it is equally a record count,
  Gap 29), storage type (byte 2), address (bytes 3–6, u32 LE), length (bytes 7–10,
  u32 LE). Event frame is 17 B; +ack 24 B — fits one 62-byte report.
- **Rung 4 (`0x0431`)** payload: bytes 0–2 **unread**, bytes 3–6 address echo
  (checked by the vendor), bytes 7–10 length echo, **bytes 11–42 the 32-byte SHA-256
  digest**. Fixed 43-byte payload regardless of region hashed; event frame 49 B,
  +ack 56 B — fits one report. This fixed size is why rung 4 is safe to read in one
  report and rung 3 is not.

The dongle `1532:0577` is **connected now**, read passively from sysfs (this closes
Gap 36): sole HID interface `:1.5` → `/dev/hidraw2`, exactly one endpoint `ep_84`
Interrupt **IN** (no interrupt OUT), report descriptor declares report ID `0x06` as
Output and `0x07` as Input on vendor usage page `0xFF13`, 61 data bytes each — same
shape as the headset. So both `RaceTransport` gates pass and **no usbfs path is
needed**. Phase 1 proved on the **headset**: `0x1C07` returns `1.3.3.0` for both
roles; replies arrive under report ID `0x07`; one reply packs an `0x5B` ack ahead of
the `0x5D` event; `GET_REPORT(Input)` is the delivery mechanism and interrupt IN
delivers nothing.

Nothing vendor-derived enters the repo (constraint 1). No firmware image bytes are
needed anywhere in this plan — rung 4's checks are host-image-free.

---

## File Structure

| File | Responsibility | Task |
|---|---|---|
| `src/razerfw/transport/race_frame.py` (modify) | Read-only opcode **set**, generalized `packet_type`, `build_inquiry_report` / `build_sha256_report` | 1 |
| `tests/transport/test_race_frame.py` (modify) | Pinned sets, disjointness, golden vectors, `storage_type` required; **update the two narrow-allowlist tests** | 1 |
| `tests/transport/test_race.py` (modify) | Transport send-boundary accepts reads, rejects destructive | 1 |
| `src/razerfw/transport/race_frame.py` (modify) | Pure `walk_frames`; `_select_event_frame` reimplemented on it (closes Gap 35) | 2 |
| `tests/transport/test_race_frame.py` (modify) | Walker: ack-then-event, ack-only, overrun; `_select_event_frame` unchanged | 2 |
| `src/razerfw/transport/race_frame.py` (modify) | `parse_inquiry_reply` / `parse_sha256_reply` + canned reply builders + `looks_like_*` | 3 |
| `tests/transport/test_race_frame.py` (modify) | Parsers vs canned replies; non-zero status, truncated digest, malformed wrapper | 3 |
| `src/razerfw/drivers/race_ladder_probe.py` (create) | Read-only ladder orchestrator + `python -m` runner | 4 |
| `tests/drivers/test_race_ladder_probe.py` (create) | Four rung-2 failure shapes; geometry threading; rung-4 determinism/discrimination | 4 |
| — (no files) | **Operator/maintainer** hardware runs: dongle first, then headset | 5 |
| `docs/re/airoha-flash-protocol.md` (modify) | Gaps 35/36 → resolved, Gap 29 advanced — in place | 6 |
| `CLAUDE.md` (modify) | Current state | 6 |

---

### Task 1: Widen the allowlist to a read-only set, with per-command builders

The allowlist is the safety keystone. Phase 1 allowed exactly `0x1C07`; this task
widens it to the three read-only opcodes and adds a builder per command so **no raw
race ID crosses the API**. It is enforced at **both** existing boundaries — the frame
builder and the transport's send-time re-check — because both call into
`race_frame`. `0x1C08` and the rest of the destructive set stay unbuildable.

**Files:** modify `src/razerfw/transport/race_frame.py`,
`tests/transport/test_race_frame.py`, `tests/transport/test_race.py`.

- [ ] **Step 1 (tests first — pinned sets and disjointness):** add to
  `tests/transport/test_race_frame.py`:

```python
def test_read_only_opcodes_is_exactly_the_three_read_ids():
    assert rf.READ_ONLY_OPCODES == frozenset({0x1C07, 0x1C00, 0x0431})


def test_0x0433_is_deliberately_absent_from_read_only():
    # Read-only in nature but unreadable in one report (its bitmap overflows);
    # shipping a builder for a reply we cannot parse would reintroduce the exact
    # silent-timeout confusion this ladder removes.
    assert 0x0433 not in rf.READ_ONLY_OPCODES


def test_read_only_and_destructive_are_disjoint():
    assert rf.READ_ONLY_OPCODES & rf.DESTRUCTIVE_OPCODES == frozenset()


def test_destructive_set_names_the_session_and_write_opcodes():
    assert rf.DESTRUCTIVE_OPCODES == frozenset(
        {0x1C08, 0x1C06, 0x0404, 0x0402, 0x1C02, 0x1C0A, 0x1C03}
    )
```

- [ ] **Step 2 (tests first — builder golden vectors):** add:

```python
def test_inquiry_report_golden_vector():
    # Rung 2: RACE_FOTA_INQUIRY 0x1C00, payload [0x00], flash plane pt 0x15.
    report = rf.build_inquiry_report()
    expected = bytes.fromhex("0607001 5 5A 03 00 00 1C 00".replace(" ", "")) + bytes(52)
    assert report == expected
    assert len(report) == rf.REPORT_SIZE == 62
    assert rf.frame_race_id(report) == 0x1C00


def test_sha256_report_golden_vector_and_field_order():
    # Rung 4: [storage_type, role, addr u32 LE, len u32 LE], flash plane pt 0x15.
    report = rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x00002000, length=0x00001000
    )
    expected = bytes.fromhex(
        "06 10 00 15 5A 0C 00 31 04 01 00 00 20 00 00 00 10 00 00".replace(" ", "")
    ) + bytes(43)
    assert report == expected
    assert rf.frame_race_id(report) == 0x0431


def test_sha256_storage_type_is_required_no_default():
    # storage_type must be threaded from the rung-2 reply, never guessed.
    with pytest.raises(TypeError):
        rf.build_sha256_report(role=0x00, address=0x2000, length=0x1000)
```

- [ ] **Step 3 (tests first — both boundaries):** add, and **update** the two narrow
  phase-1 tests noted in the codebase facts:

```python
def test_builder_accepts_all_three_read_ids():
    assert rf.build_race_report(0x1C07, b"\x00", packet_type=0x05)
    assert rf.build_race_report(0x1C00, b"\x00", packet_type=0x15)
    assert rf.build_race_report(0x0431, b"\x00" * 10, packet_type=0x15)


def test_builder_rejects_every_destructive_id():
    for race_id in sorted(rf.DESTRUCTIVE_OPCODES):
        with pytest.raises(rf.RaceFrameError):
            rf.build_race_report(race_id, b"\x00", packet_type=0x15)


def test_assert_allowed_accepts_reads_rejects_destructive():
    # The transport calls assert_allowed on every send; it must mirror the builder.
    rf.assert_allowed(rf.build_inquiry_report())
    rf.assert_allowed(rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x2000, length=0x1000))
    bad = bytearray(rf.build_inquiry_report())
    bad[7], bad[8] = 0x08, 0x1C  # race_id -> 0x1C08 by hand, bypassing the builder
    with pytest.raises(rf.RaceFrameError):
        rf.assert_allowed(bytes(bad))
```

  Then edit the existing `test_allowlist_rejects_flash_opcodes_at_builder` so its
  loop rejects only `(0x0402, 0x0404, 0x1C02, 0x1C08, 0x1C0A, 0x1C06, 0x1C03)` and
  drop the `match="0x1C07"` argument (use a bare `pytest.raises(rf.RaceFrameError)`);
  and rename `test_allowlist_builds_only_1c07` to
  `test_allowlist_builds_all_read_only_opcodes`, keeping its `0x1C07` assertion and
  adding `assert rf.build_inquiry_report()` / `assert rf.build_sha256_report(...)`.

- [ ] **Step 4:** run the tests, confirm they **fail** for the right reason.

Run: `.venv/bin/python -m pytest tests/transport/test_race_frame.py -q`
Expected: FAIL — `AttributeError: module ... has no attribute 'READ_ONLY_OPCODES'`
(and `build_inquiry_report` / `build_sha256_report` undefined).

- [ ] **Step 5:** implement in `src/razerfw/transport/race_frame.py`. Replace the
  scalar allowlist and generalise the plane byte:

```python
# opcode identities
RACE_VERSION_READ = 0x1C07      # rung 1 — version read              (pt 0x05)
RACE_FOTA_INQUIRY = 0x1C00      # rung 2 — FOTA inquiry / geometry    (pt 0x15)
RACE_PARTITION_SHA256 = 0x0431  # rung 4 — partition SHA-256          (pt 0x15)

#: The only race IDs the shipped RACE code may build or send. Read-only in nature
#: and each parseable in a single 62-byte report. 0x0433 is deliberately ABSENT:
#: read-only but its erased-status bitmap overflows one report (see the spec's
#: "Why rung 3 is deferred"); it is added only when multi-report reassembly exists.
READ_ONLY_OPCODES = frozenset({
    RACE_VERSION_READ,
    RACE_FOTA_INQUIRY,
    RACE_PARTITION_SHA256,
})

#: Named here so a future author cannot fold one into the read set by accident: the
#: disjointness test fails loudly if they do. Every one writes device state.
DESTRUCTIVE_OPCODES = frozenset({
    0x1C08,  # session open — writes device state (Gap 31)
    0x1C06,  # write state
    0x0404,  # partition erase
    0x0402,  # page program
    0x1C02,  # commit
    0x1C0A,  # start transaction
    0x1C03,  # cancel
})

PACKET_TYPE_CMD = 0x05    # ordinary command plane (rung 1)
PACKET_TYPE_FLASH = 0x15  # flash plane (rungs 2, 4)
PACKET_TYPE = PACKET_TYPE_CMD  # back-compat: the rung-1 reply builder still uses 0x05
```

  Change `build_race_report` to gate on the set and take an optional plane byte, and
  add the two per-command builders:

```python
def build_race_report(
    race_id: int, payload: bytes, *, packet_type: int = PACKET_TYPE_CMD
) -> bytes:
    """Build a 62-byte HID report for ``race_id`` -- allowlisted to READ_ONLY_OPCODES."""
    if race_id not in READ_ONLY_OPCODES:
        raise RaceFrameError(
            f"race ID 0x{race_id:04X} is not in READ_ONLY_OPCODES "
            "{0x1C07, 0x1C00, 0x0431}; this module builds only read-only opcodes. "
            "Erase/write/commit/session-open frames cannot be constructed here."
        )
    return _build_report(race_id, payload, packet_type=packet_type)


def build_inquiry_report() -> bytes:
    """Rung 2 -- RACE_FOTA_INQUIRY (0x1C00), payload [0x00], flash plane."""
    return build_race_report(
        RACE_FOTA_INQUIRY, bytes([0x00]), packet_type=PACKET_TYPE_FLASH
    )


def build_sha256_report(
    *, storage_type: int, role: int, address: int, length: int
) -> bytes:
    """Rung 4 -- RACE_PARTITION_SHA256 (0x0431).

    Payload: [storage_type u8][role u8][address u32 LE][length u32 LE]. Field order
    (storage_type first, role second) is RE-confirmed; do not swap. ``storage_type``
    is keyword-only with no default -- it MUST be threaded from the rung-2 reply,
    never guessed, so omitting it is a TypeError rather than a plausible-looking 0.
    """
    payload = (
        bytes([storage_type & 0xFF, role & 0xFF])
        + (address & 0xFFFFFFFF).to_bytes(4, "little")
        + (length & 0xFFFFFFFF).to_bytes(4, "little")
    )
    return build_race_report(
        RACE_PARTITION_SHA256, payload, packet_type=PACKET_TYPE_FLASH
    )
```

  Update `assert_allowed` to consult the set:

```python
def assert_allowed(report: bytes) -> None:
    """Raise unless ``report`` carries a race ID in READ_ONLY_OPCODES."""
    race_id = frame_race_id(report)
    if race_id not in READ_ONLY_OPCODES:
        raise RaceFrameError(
            f"refusing to send race ID {race_id:#06x}; only "
            f"{sorted(hex(x) for x in READ_ONLY_OPCODES)} are permitted by this transport"
        )
```

- [ ] **Step 6 (tests first — transport boundary):** add to
  `tests/transport/test_race.py` (reuse its `make_transport` / `FakeIoctl`):

```python
def test_send_accepts_inquiry_report():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    t.send(rf.build_inquiry_report())
    assert any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_send_accepts_sha256_report():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    t.send(rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x2000, length=0x1000))
    assert any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_send_still_rejects_handcrafted_session_open():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    bad = bytearray(rf.build_inquiry_report())
    bad[7], bad[8] = 0x08, 0x1C  # -> 0x1C08 session-open, must never reach an ioctl
    with pytest.raises(rf.RaceFrameError):
        t.send(bytes(bad))
    assert not any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)
```

- [ ] **Step 7:** run the full suite; confirm green including both safety pins.

Run: `.venv/bin/python -m pytest -q`
Expected: PASS — 920 + the new tests. Then:
`.venv/bin/python -m pytest tests/drivers/test_kraken.py::test_kraken_has_no_flash_path "tests/core/test_payload.py::test_shipped_blackshark_release_is_refused_as_multi_image" -q`
Expected: 2 passed.

- [ ] **Step 8: Commit.**

```bash
git add src/razerfw/transport/race_frame.py tests/transport/test_race_frame.py tests/transport/test_race.py
git commit -m "Widen RACE allowlist to a read-only set with per-command builders

Phase 1 allowed exactly 0x1C07. Rungs 2 and 4 need 0x1C00 and 0x0431, so
replace the single scalar with READ_ONLY_OPCODES enforced at both the builder
and the transport send re-check, add a disjoint DESTRUCTIVE_OPCODES pinned
against accidental widening, and give each command its own builder so no raw
race ID crosses the API. storage_type is required, not defaulted, because it
must be threaded from the inquiry reply. 0x1C08 stays unbuildable."
```

---

### Task 2: Pure `walk_frames`, and reimplement `_select_event_frame` on it

This is what actually closes **Gap 35**. The spec is explicit: reusing
`_select_event_frame` alone does **not** close it, because that helper searches for
the `0x5D` event and *discards* everything else — it records nothing about the ack's
presence, order, or an ack that arrives alone. The ladder must record the full
ordered frame list, so a single pure walker is added and `_select_event_frame` is
rebuilt on top of it, keeping exactly one walking implementation with unchanged
behaviour.

**Files:** modify `src/razerfw/transport/race_frame.py`,
`tests/transport/test_race_frame.py`.

- [ ] **Step 1 (tests first):** add to `tests/transport/test_race_frame.py`. The
  two hardware-captured replies `_HW_AGENT_REPLY` / `_HW_PARTNER_REPLY` already exist
  in this file — reuse `_HW_AGENT_REPLY` (it packs `0x5B` ack then `0x5D` event):

```python
def test_walk_frames_returns_ack_then_event_in_order():
    frames_region = _HW_AGENT_REPLY[3 : 3 + _HW_AGENT_REPLY[1]]
    walked = rf.walk_frames(frames_region)
    assert [f.race_type for f in walked] == [0x5B, rf.RESP_TYPE_EVENT]
    assert walked[0].packet_len == 3           # ack: payload 1 + 2
    assert walked[1].race_type == rf.RESP_TYPE_EVENT
    assert walked[1].raw[6:] .startswith(b"\x00\x07")  # status, role... event payload


def test_walk_frames_ack_only_yields_exactly_one_frame():
    # A lone 0x5B ack (the shape Gap 35 asks about) is one frame, not mistaken
    # for an event and not raised over.
    ack = bytes.fromhex("05 5B 03 00 00 1C 00".replace(" ", ""))
    walked = rf.walk_frames(ack)
    assert len(walked) == 1
    assert walked[0].race_type == 0x5B


def test_walk_frames_overrun_length_terminates_without_raising():
    # A frame declaring more payload than the buffer holds stops the walk cleanly.
    overrun = bytes.fromhex("05 5D 40 00 00 1C 00".replace(" ", ""))  # packet_len 0x40
    walked = rf.walk_frames(overrun)
    assert walked == []  # nothing fit; caller's own checks report the error


def test_select_event_frame_behaviour_unchanged():
    frames_region = _HW_AGENT_REPLY[3 : 3 + _HW_AGENT_REPLY[1]]
    event = rf._select_event_frame(frames_region)
    assert event[1] == rf.RESP_TYPE_EVENT
```

- [ ] **Step 2:** run, confirm failure.

Run: `.venv/bin/python -m pytest tests/transport/test_race_frame.py -k "walk_frames" -q`
Expected: FAIL — `walk_frames` not defined.

- [ ] **Step 3:** implement in `race_frame.py`. Add a `NamedTuple` (imports
  `from typing import NamedTuple`) and the walker, then rewrite `_select_event_frame`
  on top of it:

```python
class Frame(NamedTuple):
    """One RACE frame lifted from a reply's frame region. No interpretation."""

    race_type: int
    packet_len: int
    raw: bytes


def walk_frames(frames: bytes) -> list[Frame]:
    """Return the ordered list of RACE frames packed in a reply's frame region.

    Pure. No selection, no interpretation -- this is what records whether a reply
    packs an 0x5B ack ahead of the 0x5D event, whether an ack arrives alone, and in
    what order (Gap 35), as observed data. Each frame's own packet_len (payload + 2)
    advances the cursor; a frame whose declared length runs past the buffer stops
    the walk without raising, so a truncated/overrun report degrades to the frames
    that did fit rather than an exception.
    """
    out: list[Frame] = []
    offset = 0
    n = len(frames)
    while offset + 6 <= n:
        packet_len = frames[offset + 2] | (frames[offset + 3] << 8)
        end = offset + 6 + max(0, packet_len - 2)
        if end > n:
            break
        raw = frames[offset:end]
        out.append(Frame(race_type=raw[1], packet_len=packet_len, raw=bytes(raw)))
        offset = end
    return out


def _select_event_frame(frames: bytes) -> bytes:
    """Return the 0x5D event frame, else the first frame, else the raw region.

    Reimplemented on walk_frames so there is one walking implementation. Behaviour
    is unchanged from phase 1: an event is preferred, otherwise the first frame is
    handed back so the caller's race_type check reports what actually arrived.
    """
    walked = walk_frames(frames)
    for frame in walked:
        if frame.race_type == RESP_TYPE_EVENT:
            return frame.raw
    if walked:
        return walked[0].raw
    return frames
```

- [ ] **Step 4:** run the walker tests and the pre-existing hardware/parse tests
  together to prove `_select_event_frame`'s behaviour is unchanged.

Run: `.venv/bin/python -m pytest tests/transport/test_race_frame.py -q`
Expected: PASS (all, including `test_hardware_reply_packs_an_ack_frame_before_the_event_frame`).

- [ ] **Step 5:** full suite green.

Run: `.venv/bin/python -m pytest -q`
Expected: PASS.

- [ ] **Step 6: Commit.**

```bash
git add src/razerfw/transport/race_frame.py tests/transport/test_race_frame.py
git commit -m "Add a pure frame-list walker and rebuild _select_event_frame on it

Closing Gap 35 needs the full ordered frame list of every reply, not just the
0x5D event: whether non-0x1C07 replies also pack an 0x5B ack, whether an ack can
arrive alone, and in what order. _select_event_frame discards all of that, so add
walk_frames as the single walking implementation and reimplement _select_event_frame
on top of it with unchanged behaviour."
```

---

### Task 3: Reply parsers for rung 2 and rung 4

Two parsers, each with a canned-reply builder (mirroring the existing `build_reply`
for rung 1) so tests and the ladder's fakes share one source of the reply layout.
Rung 2's byte 1 is recorded raw and never interpreted; rung 4's digest is a fixed
32 bytes.

**Files:** modify `src/razerfw/transport/race_frame.py`,
`tests/transport/test_race_frame.py`.

- [ ] **Step 1 (tests first):** add to `tests/transport/test_race_frame.py`:

```python
def test_inquiry_reply_round_trip():
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x02, storage_type=0x01,
        address=0x00002000, length=0x0004ED18,
    )
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.ok is True
    assert parsed.status == 0x00
    assert parsed.byte1_partition_id_or_count == 0x02  # raw, uninterpreted
    assert parsed.storage_type == 0x01
    assert parsed.address == 0x00002000
    assert parsed.length == 0x0004ED18
    assert [f.race_type for f in parsed.frames] == [rf.RESP_TYPE_EVENT]


def test_inquiry_reply_with_ack_parses_the_event_and_records_both_frames():
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x00, storage_type=0x01,
        address=0x2000, length=0x1000, with_ack=True,
    )
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.address == 0x2000
    assert [f.race_type for f in parsed.frames] == [0x5B, rf.RESP_TYPE_EVENT]


def test_inquiry_reply_nonzero_status_is_surfaced_not_raised():
    reply = rf.build_inquiry_reply(
        status=0x05, byte1=0, storage_type=0, address=0, length=0)
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.status == 0x05 and parsed.ok is False


def test_inquiry_reply_no_event_frame_raises():
    # An ack-only reply carries no 0x5D event for 0x1C00 -> clean RaceFrameError.
    ack_only = bytes([rf.HID_REPLY_REPORT_ID, 7, 0x00]) + bytes.fromhex(
        "05 5B 03 00 00 1C 00".replace(" ", "")
    )
    ack_only += bytes(rf.REPORT_SIZE - len(ack_only))
    with pytest.raises(rf.RaceFrameError):
        rf.parse_inquiry_reply(ack_only)


def test_sha256_reply_round_trip():
    digest = bytes(range(32))
    reply = rf.build_sha256_reply(address=0x00002000, length=0x1000, digest=digest)
    parsed = rf.parse_sha256_reply(reply)
    assert parsed.address_echo == 0x00002000
    assert parsed.length_echo == 0x1000
    assert parsed.digest == digest and len(parsed.digest) == 32


def test_sha256_reply_truncated_digest_raises():
    reply = bytearray(rf.build_sha256_reply(
        address=0x2000, length=0x1000, digest=bytes(32)))
    reply[1] = 12  # shrink the HID nbytes so the digest is cut off
    with pytest.raises(rf.RaceFrameError):
        rf.parse_sha256_reply(bytes(reply))


def test_sha256_reply_rejects_wrong_race_id():
    reply = bytearray(rf.build_sha256_reply(
        address=0x2000, length=0x1000, digest=bytes(32)))
    # race_id low byte of the event frame -> corrupt it
    idx = reply.index(0x31)  # 0x0431 low byte
    reply[idx] = 0x00
    with pytest.raises(rf.RaceFrameError):
        rf.parse_sha256_reply(bytes(reply))


def test_looks_like_predicates():
    good2 = rf.build_inquiry_reply(status=0, byte1=0, storage_type=1,
                                   address=0x2000, length=0x1000)
    good4 = rf.build_sha256_reply(address=0x2000, length=0x1000, digest=bytes(32))
    assert rf.looks_like_inquiry_reply(good2) is True
    assert rf.looks_like_sha256_reply(good4) is True
    assert rf.looks_like_inquiry_reply(bytes(62)) is False
    assert rf.looks_like_sha256_reply(bytes(62)) is False
```

- [ ] **Step 2:** run, confirm failure.

Run: `.venv/bin/python -m pytest tests/transport/test_race_frame.py -k "inquiry or sha256 or looks_like_pred" -q`
Expected: FAIL — parsers/builders not defined.

- [ ] **Step 3:** implement in `race_frame.py`. Add the dataclasses, canned-reply
  builders and parsers. Payload byte *k* is `event[6 + k]`:

```python
@dataclass(frozen=True)
class InquiryReply:
    """Parsed 0x1C00 reply. byte1 is recorded raw, not interpreted (Gap 29)."""

    status: int
    byte1_partition_id_or_count: int
    storage_type: int
    address: int
    length: int
    frames: tuple[Frame, ...]
    raw: bytes

    @property
    def ok(self) -> bool:
        return self.status == 0x00


@dataclass(frozen=True)
class Sha256Reply:
    """Parsed 0x0431 reply. Bytes 0-2 are unread; the digest is a fixed 32 bytes."""

    head: bytes            # payload bytes 0-2, recorded raw, unread by the vendor
    address_echo: int
    length_echo: int
    digest: bytes
    frames: tuple[Frame, ...]
    raw: bytes


def _ack_frame(race_id: int, packet_type: int) -> bytes:
    # Mirror the observed ack shape: packet_len 3, one 0x00 payload byte.
    return bytes([packet_type, 0x5B, 0x03, 0x00, race_id & 0xFF, (race_id >> 8) & 0xFF, 0x00])


def _wrap_reply(frame_after_channel: bytes) -> bytes:
    report = bytes([HID_REPLY_REPORT_ID, len(frame_after_channel), DEFAULT_CHANNEL])
    report += frame_after_channel
    if len(report) > REPORT_SIZE:
        raise RaceFrameError("canned reply exceeds a single report")
    report += bytes(REPORT_SIZE - len(report))
    return report


def build_inquiry_reply(
    *, status: int, byte1: int, storage_type: int,
    address: int, length: int, with_ack: bool = False,
) -> bytes:
    """Build a canned 0x1C00 (0x5D) reply -- for tests and the ladder's fakes."""
    payload = (
        bytes([status, byte1, storage_type])
        + (address & 0xFFFFFFFF).to_bytes(4, "little")
        + (length & 0xFFFFFFFF).to_bytes(4, "little")
    )
    event = bytes([
        PACKET_TYPE_FLASH, RESP_TYPE_EVENT,
        (len(payload) + 2) & 0xFF, ((len(payload) + 2) >> 8) & 0xFF,
        RACE_FOTA_INQUIRY & 0xFF, (RACE_FOTA_INQUIRY >> 8) & 0xFF,
    ]) + payload
    ack = _ack_frame(RACE_FOTA_INQUIRY, PACKET_TYPE_FLASH) if with_ack else b""
    return _wrap_reply(ack + event)


def build_sha256_reply(
    *, address: int, length: int, digest: bytes,
    head: bytes = b"\x00\x00\x00", with_ack: bool = False,
) -> bytes:
    """Build a canned 0x0431 (0x5D) reply carrying a 32-byte digest."""
    if len(digest) != 32:
        raise RaceFrameError("digest must be 32 bytes")
    payload = (
        bytes(head[:3]).ljust(3, b"\x00")
        + (address & 0xFFFFFFFF).to_bytes(4, "little")
        + (length & 0xFFFFFFFF).to_bytes(4, "little")
        + digest
    )
    event = bytes([
        PACKET_TYPE_FLASH, RESP_TYPE_EVENT,
        (len(payload) + 2) & 0xFF, ((len(payload) + 2) >> 8) & 0xFF,
        RACE_PARTITION_SHA256 & 0xFF, (RACE_PARTITION_SHA256 >> 8) & 0xFF,
    ]) + payload
    ack = _ack_frame(RACE_PARTITION_SHA256, PACKET_TYPE_FLASH) if with_ack else b""
    return _wrap_reply(ack + event)


def _unwrap_event(report: bytes, expected_race_id: int) -> tuple[bytes, list[Frame]]:
    if len(report) < 3:
        raise RaceFrameError("reply shorter than the HID wrapper")
    if report[0] != HID_REPLY_REPORT_ID:
        raise RaceFrameError(
            f"reply report ID {report[0]:#04x} != {HID_REPLY_REPORT_ID:#04x}"
        )
    frames_region = report[3 : 3 + report[1]]
    frames = walk_frames(frames_region)
    event = _select_event_frame(frames_region)
    if len(event) < 6 or event[1] != RESP_TYPE_EVENT:
        raise RaceFrameError(
            f"no 0x{RESP_TYPE_EVENT:02X} event frame in reply for "
            f"{expected_race_id:#06x}"
        )
    race_id = event[4] | (event[5] << 8)
    if race_id != expected_race_id:
        raise RaceFrameError(f"reply race ID {race_id:#06x} != {expected_race_id:#06x}")
    return event, frames


def parse_inquiry_reply(report: bytes) -> InquiryReply:
    event, frames = _unwrap_event(report, RACE_FOTA_INQUIRY)
    if len(event) < 6 + 11:
        raise RaceFrameError("inquiry reply frame too short for its 11-byte payload")
    return InquiryReply(
        status=event[6],
        byte1_partition_id_or_count=event[7],
        storage_type=event[8],
        address=int.from_bytes(event[9:13], "little"),
        length=int.from_bytes(event[13:17], "little"),
        frames=tuple(frames),
        raw=bytes(report),
    )


def parse_sha256_reply(report: bytes) -> Sha256Reply:
    event, frames = _unwrap_event(report, RACE_PARTITION_SHA256)
    if len(event) < 6 + 43:
        raise RaceFrameError("sha256 reply frame too short for a 32-byte digest")
    return Sha256Reply(
        head=bytes(event[6:9]),
        address_echo=int.from_bytes(event[9:13], "little"),
        length_echo=int.from_bytes(event[13:17], "little"),
        digest=bytes(event[17:49]),
        frames=tuple(frames),
        raw=bytes(report),
    )


def looks_like_inquiry_reply(report: bytes) -> bool:
    try:
        parse_inquiry_reply(report)
    except RaceFrameError:
        return False
    return True


def looks_like_sha256_reply(report: bytes) -> bool:
    try:
        parse_sha256_reply(report)
    except RaceFrameError:
        return False
    return True
```

- [ ] **Step 4:** run parser tests, then the full suite.

Run: `.venv/bin/python -m pytest tests/transport/test_race_frame.py -q`
Expected: PASS.
Run: `.venv/bin/python -m pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit.**

```bash
git add src/razerfw/transport/race_frame.py tests/transport/test_race_frame.py
git commit -m "Parse the rung-2 inquiry and rung-4 SHA-256 replies

Add InquiryReply / Sha256Reply parsers plus canned-reply builders so tests and
the ladder's fakes share one source of the RE-confirmed layouts. Rung 2's byte 1
is recorded raw and never interpreted as a partition id (Gap 29); rung 4's digest
is a fixed 32 bytes. Non-zero inquiry status is surfaced, not raised; a missing
event frame, truncated digest or wrong race id is a clean RaceFrameError."
```

---

### Task 4: `race_ladder_probe.py` — the read-only ladder orchestrator

A new module **beside** `race_probe.py` (not a `KrakenDriver` method) that runs
rung 1 → rung 2 → rung 4 per device, threads `storage_type`/address/length from
rung 2 into rung 4, records each rung's parsed fields + raw bytes + frame list, and
stops the moment a rung fails — never escalating to `0x1C08`. Rung 4 runs two
host-image-free checks: **determinism** (same region twice → same digest) and
**discrimination** (two different regions → different digests).

**Files:** create `src/razerfw/drivers/race_ladder_probe.py`,
`tests/drivers/test_race_ladder_probe.py`.

- [ ] **Step 1 (tests first):** create `tests/drivers/test_race_ladder_probe.py`.
  The fakes below stand in for `RaceTransport`; one "really hashes" (digest depends
  on the region), one returns a **constant** digest (must fail discrimination):

```python
import hashlib

import pytest

from razerfw.drivers import race_ladder_probe as ladder
from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError


class FakeLadderTransport:
    """Answers each rung from canned bytes. inquiry=None simulates a cold reject."""

    def __init__(self, *, inquiry, hashing="real", version="1.3.3.0"):
        self._inquiry = inquiry          # bytes reply, or None -> TransportError
        self._hashing = hashing          # "real" | "constant"
        self._version = version
        self.sent = []

    def send(self, report):
        rf.assert_allowed(report)        # mirror the real transport's guard
        self.sent.append(report)

    def read_reply(self, *, is_complete, timeout_s=2.0, interval_s=0.05):
        last = self.sent[-1]
        race_id = rf.frame_race_id(last)
        if race_id == rf.RACE_VERSION_READ:
            role = last[9]
            reply = rf.build_reply(status=0, role=role, data=self._version.encode())
        elif race_id == rf.RACE_FOTA_INQUIRY:
            if self._inquiry is None:
                raise TransportError("no reply (cold rejection)")
            reply = self._inquiry
        elif race_id == rf.RACE_PARTITION_SHA256:
            # Payload: [type, role, addr u32 LE, len u32 LE] at report[9:]
            addr = int.from_bytes(last[11:15], "little")
            length = int.from_bytes(last[15:19], "little")
            if self._hashing == "constant":
                digest = bytes(32)
            else:
                digest = hashlib.sha256(f"{addr}:{length}".encode()).digest()
            reply = rf.build_sha256_reply(address=addr, length=length, digest=digest)
        else:  # pragma: no cover - allowlist blocks anything else
            raise AssertionError(race_id)
        if not is_complete(reply):
            raise TransportError("reply not complete")
        return reply

    def close(self):
        pass


def _good_inquiry():
    return rf.build_inquiry_reply(
        status=0x00, byte1=0x02, storage_type=0x01,
        address=0x00002000, length=0x00040000,
    )


def test_ladder_threads_geometry_into_rung4():
    t = FakeLadderTransport(inquiry=_good_inquiry())
    result = ladder.run_ladder(t, product_id=rf.RACE_PARTITION_SHA256 and 0x0577)
    assert result.rung2.ok
    assert result.rung2.fields["storage_type"] == 0x01
    assert result.rung2.fields["address"] == 0x00002000
    # rung 4 sent its storage_type/address from rung 2, never a default 0.
    sha_sends = [s for s in t.sent if rf.frame_race_id(s) == rf.RACE_PARTITION_SHA256]
    assert sha_sends and sha_sends[0][9] == 0x01  # storage_type payload byte 0


@pytest.mark.parametrize("inquiry,hashing,note", [
    (None, "real", "transport error / poll deadline"),
    (rf.build_inquiry_reply(status=0x05, byte1=0, storage_type=0,
                            address=0, length=0), "real", "non-zero status"),
])
def test_rung2_failure_shapes_stop_the_ladder(inquiry, hashing, note):
    t = FakeLadderTransport(inquiry=inquiry, hashing=hashing)
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung2.ok is False, note
    assert result.rung4 is None, "rung 4 must not run after a failed rung 2"
    # No SHA-256 frame was ever emitted.
    assert not any(rf.frame_race_id(s) == rf.RACE_PARTITION_SHA256 for s in t.sent)


def test_rung2_no_event_frame_is_a_failure_shape():
    ack_only = bytes([rf.HID_REPLY_REPORT_ID, 7, 0x00]) + bytes.fromhex(
        "05 5B 03 00 00 1C 00".replace(" ", ""))
    ack_only += bytes(rf.REPORT_SIZE - len(ack_only))
    t = FakeLadderTransport(inquiry=ack_only)
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung2.ok is False
    assert result.rung2.frames  # the frame list is recorded even on failure
    assert result.rung4 is None


def test_ladder_never_sends_a_destructive_opcode():
    t = FakeLadderTransport(inquiry=_good_inquiry())
    ladder.run_ladder(t, product_id=0x0577)
    for s in t.sent:
        assert rf.frame_race_id(s) in rf.READ_ONLY_OPCODES


def test_rung4_determinism_and_discrimination_pass_for_a_real_hasher():
    t = FakeLadderTransport(inquiry=_good_inquiry(), hashing="real")
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung4.ok is True
    assert result.rung4.fields["determinism"] is True
    assert result.rung4.fields["discrimination"] is True


def test_rung4_constant_digest_fails_discrimination():
    t = FakeLadderTransport(inquiry=_good_inquiry(), hashing="constant")
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung4.fields["determinism"] is True    # constant is stable...
    assert result.rung4.fields["discrimination"] is False  # ...but cannot discriminate
    assert result.rung4.ok is False
```

  (Note: `product_id` in the first test is written oddly to avoid a magic literal;
  simplify to `product_id=0x0577` when implementing — it is the dongle, agent-only.)

- [ ] **Step 2:** run, confirm failure.

Run: `.venv/bin/python -m pytest tests/drivers/test_race_ladder_probe.py -q`
Expected: FAIL — module `race_ladder_probe` not found.

- [ ] **Step 3:** implement `src/razerfw/drivers/race_ladder_probe.py`:

```python
"""Read-only ladder probe: rung 1 (0x1C07) -> rung 2 (0x1C00) -> rung 4 (0x0431).

Beside race_probe.py, not inside KrakenDriver, so the Task-1 safety pin keeps its
meaning. Structurally read-only: it can only build READ_ONLY_OPCODES, re-checked by
RaceTransport.send. Every rung failure is a terminal, recorded result -- a cold
rejection of a flash-plane command (the vendor never inquires without opening a
session with 0x1C08) is EXPECTED and ACCEPTABLE. Nothing here ever sends 0x1C08 or
any other destructive command; there is no escalation path, by construction.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from razerfw.drivers import race_probe
from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError

#: Region size for the rung-4 self-consistency reads (host-image-free): one 4 KB
#: block, or half the reported length if the partition is smaller than two blocks.
_PROBE_BLOCK = 0x1000
#: Role for the rung-4 reads. Agent only -- distinguishing the partner/slave image
#: is Gap 30 and out of scope for this read-only cycle.
_RUNG4_ROLE = rf.ROLE_AGENT


@dataclass(frozen=True)
class RungResult:
    rung: int
    name: str
    ok: bool
    fields: dict = field(default_factory=dict)
    raw: bytes | None = None
    frames: tuple = ()
    error: str | None = None


@dataclass(frozen=True)
class LadderResult:
    product_id: int
    rung1: list  # list[race_probe.RoleResult]
    rung2: RungResult
    rung4: RungResult | None

    @property
    def any_answered(self) -> bool:
        return any(r.ok for r in self.rung1) or self.rung2.ok


def _frame_list(raw: bytes) -> tuple:
    if not raw or len(raw) < 3:
        return ()
    return tuple(rf.walk_frames(raw[3 : 3 + raw[1]]))


def run_inquiry(transport) -> RungResult:
    """Rung 2. All four 'did not cleanly answer' shapes stop the ladder here."""
    report = rf.build_inquiry_report()
    try:
        transport.send(report)
        raw = transport.read_reply(is_complete=rf.looks_like_inquiry_reply)
    except (TransportError, rf.RaceFrameError) as exc:
        return RungResult(2, "inquiry", ok=False, error=str(exc))
    frames = _frame_list(raw)
    try:
        reply = rf.parse_inquiry_reply(raw)
    except rf.RaceFrameError as exc:
        return RungResult(2, "inquiry", ok=False, raw=raw, frames=frames, error=str(exc))
    fields = {
        "byte1_partition_id_or_count": reply.byte1_partition_id_or_count,
        "storage_type": reply.storage_type,
        "address": reply.address,
        "length": reply.length,
    }
    if not reply.ok:
        return RungResult(2, "inquiry", ok=False, raw=raw, frames=frames,
                          fields=fields, error=f"non-zero status {reply.status:#04x}")
    return RungResult(2, "inquiry", ok=True, raw=raw, frames=frames, fields=fields)


def _read_sha256(transport, *, storage_type, address, length):
    report = rf.build_sha256_report(
        storage_type=storage_type, role=_RUNG4_ROLE, address=address, length=length)
    transport.send(report)
    raw = transport.read_reply(is_complete=rf.looks_like_sha256_reply)
    return rf.parse_sha256_reply(raw), raw


def run_sha256_checks(transport, *, storage_type, address, length) -> RungResult:
    """Rung 4: determinism (same region twice) + discrimination (two regions)."""
    block = max(1, min(_PROBE_BLOCK, length // 2)) if length else _PROBE_BLOCK
    region_a = (address, block)
    region_b = (address + block, block)
    try:
        a1, raw1 = _read_sha256(transport, storage_type=storage_type,
                                address=region_a[0], length=region_a[1])
        a2, _ = _read_sha256(transport, storage_type=storage_type,
                             address=region_a[0], length=region_a[1])
        b1, _ = _read_sha256(transport, storage_type=storage_type,
                             address=region_b[0], length=region_b[1])
    except (TransportError, rf.RaceFrameError) as exc:
        return RungResult(4, "sha256", ok=False, error=str(exc))
    determinism = a1.digest == a2.digest
    discrimination = b1.digest != a1.digest
    fields = {
        "region_a": region_a,
        "region_b": region_b,
        "digest_a": a1.digest.hex(),
        "digest_b": b1.digest.hex(),
        "address_echo": a1.address_echo,
        "determinism": determinism,
        "discrimination": discrimination,
    }
    return RungResult(4, "sha256", ok=(determinism and discrimination),
                      raw=raw1, frames=_frame_list(raw1), fields=fields,
                      error=None if (determinism and discrimination)
                      else "determinism/discrimination check failed")


def run_ladder(transport, *, product_id: int) -> LadderResult:
    rung1 = race_probe.probe_device(transport, product_id=product_id)
    rung2 = run_inquiry(transport)
    if not rung2.ok:
        return LadderResult(product_id, rung1, rung2, None)
    rung4 = run_sha256_checks(
        transport,
        storage_type=rung2.fields["storage_type"],
        address=rung2.fields["address"],
        length=rung2.fields["length"],
    )
    return LadderResult(product_id, rung1, rung2, rung4)


# --- runnable entry point ------------------------------------------------------

def _format_rung(r: RungResult) -> str:
    head = f"  rung {r.rung} ({r.name}): {'OK' if r.ok else 'FAILED'}"
    if r.fields:
        head += "  " + " ".join(f"{k}={v}" for k, v in r.fields.items())
    if r.error:
        head += f"  [{r.error}]"
    if r.raw:
        head += f"\n    raw={r.raw.hex(' ')}"
        head += f"\n    frames={[(hex(f.race_type), f.packet_len) for f in r.frames]}"
    return head


def main(argv: list[str] | None = None) -> int:
    """Run the read-only ladder against the connected BlackShark(s). Needs sudo.

    Dongle (0x0577) is probed first when present. Read-only throughout; a clean
    documented refusal is a valid outcome. Returns 0 if anything answered at all.
    """
    from razerfw.core.detect import detect_devices
    from razerfw.transport.race import RaceTransport

    pids = (race_probe.PID_DONGLE, race_probe.PID_HEADSET)
    devices = [d for d in detect_devices()
               if d.product_id in pids and d.hidraw_path is not None]
    # Dongle first.
    devices.sort(key=lambda d: 0 if d.product_id == race_probe.PID_DONGLE else 1)
    if not devices:
        print("no connected BlackShark (1532:0576 / 1532:0577) with a hidraw node")
        return 1

    any_answered = False
    for device in devices:
        print(f"{device.usb_id} @ {device.hidraw_path}")
        try:
            transport = RaceTransport(device.hidraw_path)
        except TransportError as exc:
            print(f"  could not open: {exc}")
            continue
        try:
            result = run_ladder(transport, product_id=device.product_id)
            for role in result.rung1:
                print(race_probe._format(role))
            print(_format_rung(result.rung2))
            if result.rung4 is not None:
                print(_format_rung(result.rung4))
            any_answered = any_answered or result.any_answered
        finally:
            transport.close()
    return 0 if any_answered else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
```

  When wiring the first test's `product_id`, use the plain literal `0x0577`.

- [ ] **Step 4:** run the ladder tests, then the full suite + both pins.

Run: `.venv/bin/python -m pytest tests/drivers/test_race_ladder_probe.py -q`
Expected: PASS.
Run: `.venv/bin/python -m pytest -q`
Expected: PASS (920 + all new).
Run: `.venv/bin/python -m pytest tests/drivers/test_kraken.py::test_kraken_has_no_flash_path "tests/core/test_payload.py::test_shipped_blackshark_release_is_refused_as_multi_image" -q`
Expected: 2 passed.

- [ ] **Step 5: Commit.**

```bash
git add src/razerfw/drivers/race_ladder_probe.py tests/drivers/test_race_ladder_probe.py
git commit -m "Add the read-only Airoha ladder probe (rungs 1, 2, 4)

Orchestrate the version read, the FOTA inquiry and the partition SHA-256 read,
threading storage_type/address/length from the inquiry into the SHA read so no
geometry is ever defaulted. All four 'inquiry did not cleanly answer' shapes stop
the device's ladder identically, record the raw bytes and frame list, and never
escalate to 0x1C08. Rung 4 runs two host-image-free checks -- determinism and
discrimination -- so a device returning a constant digest is caught. Lives beside
race_probe.py so KrakenDriver grows no method."
```

---

### Task 5: Hardware runs — OPERATOR / MAINTAINER, not agent-autonomous

⚠ **These steps are executed by the operator at the keyboard, never by an agent.**
They send real (read-only) RACE traffic to real hardware. Every command here is in
`READ_ONLY_OPCODES`; a rejection or timeout is a **terminal, recorded, acceptable**
result — **never** escalate to `0x1C08`. The BlackShark hidraw node is root-only
here, so the run needs `sudo`. OpenRazer may be polling the device; contention on
the node is a reportable outcome, not something to force.

- [ ] **Step 1 (operator — dongle first, connected now):** with the dongle
  `1532:0577` connected, run:

```
sudo .venv/bin/python -m razerfw.drivers.race_ladder_probe
```

  Capture the **verbatim** output for every rung: rung 1 version string(s); rung 2's
  status / byte1 / storage_type / address / length **and its frame list**; rung 4's
  two digests with the determinism and discrimination verdicts, or the exact refusal.
  Both transport gates should pass (interrupt-IN-only, report ID `0x06` Output) — the
  dongle needs no usbfs path. A clean documented cold rejection of rung 2/4 is a
  success of this cycle, not a failure.

- [ ] **Step 2 (maintainer — headset, after re-cabling):** when the maintainer
  re-cables the headset `1532:0576` into USB-cable mode, run the same command and
  capture the same fields (rung 1 re-read of both roles, plus rungs 2 and 4). Do not
  run this without the device present and the maintainer's go-ahead.

- [ ] **Step 3:** save both verbatim transcripts for Task 6 (paste into the RE's
  findings section). Do not commit any firmware bytes; the ladder emits none.

*(No `git commit` in this task — it produces evidence consumed by Task 6.)*

---

### Task 6: Record the findings — RE ledger in place, then CLAUDE.md

Desk work, docs only, per the RE's maintenance contract: **gap numbers are frozen**
— mark resolved rows resolved **in place** and advance narrowed ones; append any
genuinely new unknown as **gap 37+**. Then update CLAUDE.md's Current state.

**Files:** modify `docs/re/airoha-flash-protocol.md`, `CLAUDE.md`.

- [ ] **Step 1:** in `docs/re/airoha-flash-protocol.md`, add a findings subsection
  under *First RACE traffic, observed on hardware* recording the Task-5 transcripts:
  the dongle's `0x1C07` version (the one genuinely unknown firmware state in the
  system), rung 2's geometry, rung 4's determinism/discrimination result, and the
  **observed frame list** of each non-`0x1C07` reply (ack present? alone? order?).

- [ ] **Step 2:** update the Gaps ledger rows **in place**:
  - **Gap 35** (`open` → **resolved**): state, from the recorded frame lists, whether
    replies to `0x1C00`/`0x0431` also pack an `0x5B` ack ahead of the `0x5D` event
    and whether an ack ever arrives alone. Cite the new findings subsection.
  - **Gap 36** (`open` → **resolved**): the dongle `1532:0577`'s HID interface,
    endpoints and report descriptor — `:1.5` / `/dev/hidraw2`, `ep_84` Interrupt IN
    only, `0xFF13` page, `0x06` Output / `0x07` Input. (This was read passively while
    writing the spec; confirm against the live run.)
  - **Gap 29** (`narrowed`, **advance it**): fold in the real geometry — address,
    length, storage type, and byte 1 — read from a live device, against the RE's
    still-untraced `AirohaFotaControl` block-list question. Note byte 1's observed
    value and whether it reads more like a partition id or a record count, without
    claiming to resolve the one-vs-many math (that stays Gap 29's residue).
  - If rung 2 was cold-rejected, note that this closes **Gap 31**'s device-side half
    from the read direction (the device refuses a flash-plane command with no session
    open) — but do **not** relax Gap 31 or constraint 7 on the strength of it.

- [ ] **Step 3:** update `CLAUDE.md` Current state: the read-only ladder (rungs 2 and
  4) shipped; the dongle's real Airoha version; rung 2/4 hardware outcome; Gaps 35/36
  resolved and 29 advanced; new suite count; constraint 7 untouched; rung 3 still
  deferred and the `check` fix still a separate sibling spec.

- [ ] **Step 4:** confirm the suite is still green (docs-only change).

Run: `.venv/bin/python -m pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit.**

```bash
git add docs/re/airoha-flash-protocol.md CLAUDE.md
git commit -m "Record the read-only ladder's hardware findings

Append the dongle and headset ladder transcripts, resolve Gaps 35 (reply frame
packing for non-0x1C07 commands) and 36 (the dongle's interface/endpoints/descriptor),
and advance Gap 29 with real geometry from a live device. Constraint 7 is untouched:
these are reads, an input to a future maintainer decision, not that decision."
```

---

## Self-Review

**Spec coverage:** every in-scope item maps to a task — allowlist set + per-command
builders + generalized `packet_type` (Task 1); frame-list walker closing Gap 35
(Task 2); rung-2 and rung-4 parsers (Task 3); `race_ladder_probe.py` with geometry
threading, the four rung-2 failure shapes, and rung-4 determinism/discrimination
(Task 4); dongle-first then headset hardware runs (Task 5); RE ledger update in place
and CLAUDE.md (Task 6). Rung 3 and the host-side hash comparison are out of scope by
the spec and correctly absent. The `check` fix is the sibling spec and correctly
absent. The two safety pins and the multi-image/`supports_bootloader_entry` rails are
untouched and re-checked in Tasks 1 and 4.

**Type consistency:** `READ_ONLY_OPCODES` / `DESTRUCTIVE_OPCODES`,
`build_inquiry_report()`, `build_sha256_report(storage_type=…, role=…, address=…,
length=…)`, `walk_frames → list[Frame(race_type, packet_len, raw)]`,
`parse_inquiry_reply → InquiryReply(status, byte1_partition_id_or_count, storage_type,
address, length, frames, raw)`, `parse_sha256_reply → Sha256Reply(head, address_echo,
length_echo, digest, frames, raw)`, `looks_like_inquiry_reply` / `looks_like_sha256_reply`,
and `run_ladder(transport, *, product_id) → LadderResult(rung1, rung2, rung4)` are
used consistently across Tasks 1–4 and the tests.

**Placeholder scan:** every code and test step carries complete code; no TBD/TODO,
no "add error handling", no "similar to Task N".
