# Airoha RACE transport + rung-1 version read — Implementation Plan

> **For agentic workers:** implement task-by-task. Steps use checkbox (`- [ ]`)
> syntax. Each task ends green and is committed before the next begins.

**Goal:** Build the smallest useful RACE transport for the Razer BlackShark V3 Pro
(Airoha chipset) and prove it on real silicon with the one read-only, known-good
standalone operation in the protocol — the `0x1C07` version read (rung 1). Ship a
pure frame builder/parser with a **hard `0x1C07`-only opcode allowlist**, a hidraw
`HIDIOCSOUTPUT`/`HIDIOCGINPUT` transport that verifies the interface before its
first send, and a read-only probe that lives beside the drivers so `KrakenDriver`
gains no method.

**Spec:** `docs/superpowers/specs/2026-08-09-airoha-race-transport-design.md`
(adversarially reviewed and patched 2026-08-09 — see its *Part A review outcome*).
**Depends on:** `docs/re/airoha-flash-protocol.md` — the completed static RE.

**Architecture:** Three new modules, each with its own focused test surface, plus
desk work appended to the RE. `transport/race_frame.py` is pure (no I/O): it builds
the 62-byte HID report and parses the reply, and it is the *only* thing that can
construct a RACE frame — and only for `0x1C07`. `transport/race.py`'s
`RaceTransport` opens the hidraw node and issues the two ioctls, re-checking the
opcode on send and gating the first send on two read-only checks (no interrupt OUT
endpoint; report ID `0x06` declared as an Output report). `drivers/race_probe.py`
drives rung 1 end to end. `RaceTransport` is deliberately **not** a `Transport`
Protocol implementation — different semantics, must not be substitutable.

**Tech stack:** Python 3.11+/3.14, pytest. hidraw ioctls via `fcntl.ioctl`. Venv
python is `.venv/bin/python`. Run from repo root.

**Safety boundary (whole plan):** the only frame this code can put on a wire is
`0x1C07`. The allowlist is enforced at the frame builder *and* re-checked at the
transport send. No `write()` fallback. A device rejection/timeout is a terminal,
reported result — never a reason to send `0x1C08` or anything else. Both Task-1
safety pins (`tests/drivers/test_kraken.py::test_kraken_has_no_flash_path`,
`tests/core/test_payload.py::test_shipped_blackshark_release_is_refused_as_multi_image`)
stay true and unmodified; `registry.supports_bootloader_entry` and
`core/payload.py`'s multi-image refusal are untouched.

**Commit style:** imperative subject, body explaining *why*. End every commit body
with exactly:

```
Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_014baf8E2MkASvwLQ3UVEKgX
```

**Codebase facts you need (verified 2026-08-09):**
- `Transport` Protocol + `FakeTransport` live in `src/razerfw/transport/base.py`.
  `HidrawTransport` (`transport/hidraw.py`) already shows the `_ioc()` helper and
  the `fcntl.ioctl` pattern for `HIDIOCSFEATURE`/`HIDIOCGFEATURE` — mirror it.
- `transport/report_descriptor.py` walks HID short items but its predicate is
  hardwired to the 90-byte **Feature** report; do **not** reuse it directly — its
  item-walking *shape* is the model for the new Output/report-ID `0x06` check.
- `DetectedDevice` (`core/device.py`) carries `hidraw_path`, `usb_id`,
  `product_id`. `detect_devices()` returns the BlackShark with `hidraw_path` set to
  its sole HID node (interface `:1.5`); it is the only HID node the device exposes,
  so node selection is unambiguous, but the descriptor gate is the real check.
- The live headset interface `:1.5` (hidraw2) declares exactly one endpoint,
  `0x84` interrupt **IN** — **no interrupt OUT**. This is why `HIDIOCSOUTPUT` falls
  back to a control `SET_REPORT` (the vendor's transfer). Verified on the device.
- Kernel: `HIDIOCSOUTPUT` and `write()` are the same code path
  (`hidraw_send_report(HID_OUTPUT_REPORT)`), interrupt-OUT-first, `SET_REPORT`
  fallback only when there is no interrupt OUT endpoint. `HIDIOCGINPUT` is always
  a control `GET_REPORT(Input)`.
- The rung-1 golden report, verified byte-for-byte against the RE:
  `06 07 00 05 5A 03 00 07 1C 00` + zero padding to 62 bytes.
- The hidraw node for `1532:0576` is root-only here; the hardware run needs `sudo`.

---

## File Structure

| File | Responsibility | Task |
|---|---|---|
| `src/razerfw/transport/race_frame.py` (create) | Pure RACE frame + HID report build/parse; **`0x1C07`-only allowlist** | 1 |
| `tests/transport/test_race_frame.py` (create) | Golden vector, round-trip, allowlist, single-report, reply parse | 1 |
| `src/razerfw/transport/race.py` (create) | `RaceTransport`: hidraw ioctls, no fallback, poll read, endpoint+descriptor gates | 2 |
| `tests/transport/test_race.py` (create) | Injected-ioctl assertions, gate refusals, poll timeout, send re-check | 2 |
| `src/razerfw/drivers/race_probe.py` (create) | The `0x1C07` probe (role 0x00 + partner 0x01); `python -m` runner | 3 |
| `tests/drivers/test_race_probe.py` (create) | Probe over a canned `0x5D` reply, non-zero status, malformed wrapper, both roles | 3 |
| `docs/re/airoha-flash-protocol.md` (modify) | Close Gaps 19, 28, 29 (and 34) per the maintenance contract; new gaps 35+ | 4 |
| `CLAUDE.md` (modify) | Record the transport landed + rung-1 result | 5 |

Nothing vendor-derived enters the repo (constraint 1).

---

### Task 1: `race_frame.py` — pure framing with the `0x1C07` allowlist

The frame builder is the safety keystone: it is the only thing that constructs a
RACE frame, and it constructs only `0x1C07`.

**Files:** create `src/razerfw/transport/race_frame.py`,
`tests/transport/test_race_frame.py`.

- [ ] **Step 1 (tests first):** golden vector — `build_version_read_report(0x00)`
  equals `bytes.fromhex("0607000 5 5A 03 00 07 1C 00".replace(" ", ""))` + 52 zero
  bytes, length 62.
  Also role `0x01` differs only in the final payload byte.
- [ ] **Step 2:** round-trip — `parse_version_reply(build_reply(...))` recovers
  status/role/data/text; `frame_race_id(report) == 0x1C07`.
- [ ] **Step 3:** allowlist — `build_race_report(race_id, ...)` raises for
  `0x0402`, `0x0404`, `0x1C02`, `0x1C08`; only `0x1C07` builds. `assert_allowed`
  raises on a hand-crafted report carrying another race ID.
- [ ] **Step 4:** single-report — a payload pushing the frame body past MTU 59
  raises rather than truncating.
- [ ] **Step 5:** reply parse — `parse_version_reply` requires report ID `0x06`,
  `race_type 0x5D`, `race_id 0x1C07`; a wrong wrapper, wrong race id, or a
  non-zero status is surfaced (status returned in the result object, mismatches
  raise `RaceFrameError`); `data_len` bytes decoded as ASCII.
- [ ] **Step 6:** implement to green. Constants: `RACE_VERSION_READ = 0x1C07`,
  `HID_REPORT_ID = 0x06`, `MTU = 59`, `REPORT_SIZE = 62`, `PACKET_TYPE = 0x05`,
  `RACE_TYPE_REQUEST = 0x5A`, `RESP_TYPE_EVENT = 0x5D`, `ROLE_AGENT = 0x00`,
  `ROLE_PARTNER = 0x01`. `packet_len = len(payload) + 2`. Report = `[06][nbytes]
  [channel=00][frame-from-offset-1…]` zero-padded to 62.
- [ ] **Verify:** `.venv/bin/pytest tests/transport/test_race_frame.py -q`
- [ ] **Commit:** `Add pure RACE frame builder with 0x1C07-only allowlist`

### Task 2: `race.py` — `RaceTransport` over hidraw ioctls

**Files:** create `src/razerfw/transport/race.py`, `tests/transport/test_race.py`.

- [ ] **Step 1 (tests first):** with an injected fake `ioctl`, `send(report)`
  issues exactly `HIDIOCSOUTPUT(62)` with the 62-byte report buffer; assert the
  exact request number and bytes. An `OSError` from the ioctl raises
  `TransportError` and does **not** fall back to `os.write`.
- [ ] **Step 2:** send re-checks the opcode — `send()` of a report carrying a
  non-`0x1C07` race id raises before any ioctl.
- [ ] **Step 3:** endpoint gate — construction/first-send is refused when the
  injected endpoint check reports an interrupt OUT endpoint present; accepted when
  only interrupt IN is present (the headset shape).
- [ ] **Step 4:** descriptor gate (Gap 34) — first send refused when the injected
  descriptor lacks report ID `0x06` as an Output report; accepted when present.
- [ ] **Step 5:** read poll — `read_reply(is_complete=…)` re-issues `HIDIOCGINPUT`
  every `interval` until `is_complete` is true or the deadline; a never-complete
  fake raises at the deadline (inject `sleep`/`monotonic`).
- [ ] **Step 6:** implement to green. ioctl helpers `hidiocsoutput`,
  `hidiocginput`, `hidiocgrdescsize`, `hidiocgrdesc` mirroring `hidraw.py`'s
  `_ioc`. Real defaults: descriptor via `HIDIOCGRDESCSIZE`+`HIDIOCGRDESC` on the
  fd; endpoint check derives the interface sysfs dir from
  `/sys/class/hidraw/<node>/device`'s realpath parent and scans `ep_*` for a
  `type == Interrupt`, `direction == out`. All of `ioctl`, `opener`, `closer`,
  `read_descriptor`, `interrupt_out_present`, `sleep`, `monotonic` injectable.
- [ ] **Verify:** `.venv/bin/pytest tests/transport/test_race.py -q`
- [ ] **Commit:** `Add RaceTransport with endpoint and report-descriptor gates`

### Task 3: `race_probe.py` — the rung-1 probe

**Files:** create `src/razerfw/drivers/race_probe.py`,
`tests/drivers/test_race_probe.py`.

- [ ] **Step 1 (tests first):** with a fake transport returning a canned `0x5D`
  reply, `probe_role(...)` for role `0x00` returns the ASCII version; role `0x01`
  builds the partner request (assert the sent report's final payload byte is
  `0x01`).
- [ ] **Step 2:** a non-zero status reply is surfaced as a failed `RoleResult`
  (recorded, not raised into a session); a malformed-wrapper reply is a clean
  failure with the raw bytes kept.
- [ ] **Step 3:** `probe_device(...)` picks roles per device — headset (`0576`)
  probes `(0x00, 0x01)`, dongle (`0577`) probes `(0x00,)`; a failure on one role
  does not suppress the other.
- [ ] **Step 4:** implement to green. `RoleResult(role, ok, text, status,
  raw, error)`. A `main()` for `python -m razerfw.drivers.race_probe` that finds
  the device via `detect_devices()`, opens `RaceTransport`, runs the roles, and
  prints each result verbatim. Never sends anything but `0x1C07`.
- [ ] **Verify:** `.venv/bin/pytest tests/drivers/test_race_probe.py -q`
- [ ] **Commit:** `Add read-only 0x1C07 rung-1 probe beside the drivers`

### Task 4: Close Gaps 19, 28, 29 (and 34) in the RE

> ✅ **Status (2026-08-09, done): Gaps 19 and 28 resolved, Gap 29 narrowed,
> Gap 34 narrowed.** Gap 19 corrected a wrong premise (the wire carries `StageEnum`
> `0x200→0x201→0x210→0x211`, success `0x211`; the `STATUS_*` names are a host-side
> UI enum, never sent). Gap 28 gave the `0x0403` read-back layout. Gap 29 stays
> narrowed — the inquiry header is confirmed but the block-list construction in
> `AirohaFotaControl` was not traced. Gap 34: interface/endpoints settled
> read-only, the report-ID-`0x06`-as-Output descriptor read still pending
> (root-only). Ledger now 14 resolved / 5 narrowed / 13 open / 2 blocked. All
> committed. The remaining Gap 29 residue is the only open item from this task.

Desk work, static, per the RE's own maintenance contract: **gap numbers 1–34 are
frozen** — mark resolved rows resolved *in place*, append any genuinely new
unknowns as **gaps 35+**. Add findings prose in the relevant sections and update
the ledger rows. Gap 34 is closed with the report-descriptor evidence gathered by
the transport's descriptor gate (record what the live descriptor declared).

**Files:** modify `docs/re/airoha-flash-protocol.md`.

- [ ] **Step 1:** Gap 28 — read-back (`0x0403` / `RaceReadPage` / `ReadDumpDataTask`)
  request + response layout.
- [ ] **Step 2:** Gap 29 — the 4 KB block list (`0x1C00` inquiry reply records and
  how `QueryFotaStartInfoTask` maps image offsets).
- [ ] **Step 3:** Gap 19 — numeric FOTA state values (`0x1C06` write / `0x1C04`
  query).
- [ ] **Step 4:** Gap 34 — which interface/collection carries report ID `0x06`,
  from the live descriptor.
- [ ] **Step 5:** note whether the version-scheme question (Gaps 24/25) moved.
- [ ] **Verify:** `.venv/bin/pytest -q` (docs-only, suite still green)
- [ ] **Commit:** `Close Airoha RE gaps 19/28/29/34 from static desk work and probe`

### Task 5: Full suite + hardware rung 1 + record

- [ ] **Step 1:** `.venv/bin/pytest -q` — full suite green (884 + new). Confirm
  both Task-1 pins pass unmodified.
- [ ] **Step 2:** run `python -m razerfw.drivers.race_probe` against `1532:0576`
  (needs `sudo` for the hidraw node), and `1532:0577` if the dongle is connected.
  Record each device's verbatim result. A clean documented failure is acceptable;
  never escalate to `0x1C08`.
- [ ] **Step 3:** record the outcome in `CLAUDE.md` and, if the probe answered,
  the version string(s) in the RE's version section.
- [ ] **Commit:** `Record rung-1 hardware result for the BlackShark`
