# Device selection for razerfw's device-touching commands

**Date:** 2026-08-08
**Status:** Approved by the maintainer (this conversation)
**Scope:** `extract`, `update`, `recover`, `roundtrip`. `check` is unchanged —
it reports every device and selects nothing.

## Problem

With more than one Razer device connected, the device-touching commands are
inconsistent about how a target is chosen:

- `update` and `extract` already take an optional positional `selector`
  (USB id or `/dev/hidrawN`) and refuse when several devices are present and
  no selector is given.
- `recover` takes no selector: it auto-targets the first bootloader-mode
  device `find_bootloader` returns.
- `roundtrip` targets `ROUNDTRIP_USB_ID`, a module constant, and nothing else.

The maintainer wants one consistent rule across all four commands, so that a
second connected device never requires unplugging anything and never gets
touched by accident.

## Decisions (made by the maintainer, 2026-08-08)

1. **All four commands accept the same optional positional `selector`.**
2. **Strict ambiguity rule:** whenever **two or more** Razer devices are
   detected, an explicit selector is required — even if only one of them is
   eligible for the command. Explicitness beats convenience for commands that
   can write to hardware.
3. **`roundtrip` keeps its expendable-device allowlist.** The selector chooses
   among connected devices, but the chosen device must still be on the
   allowlist (today: only `1532:02a2`, the Ornata V3 X). This deliberately
   widens phase 3b's locked decision 1 from "one implicit constant target" to
   "a constant allowlist of permitted targets, currently of size one" — the
   posture (module constant, reviewable in a diff, not index data, not user
   input) is unchanged. The maintainer approved this widening explicitly.
4. **Selection never substitutes for eligibility.** Choosing a device and
   deciding whether the command may act on it stay separate: `recover` still
   refuses a device that is not in bootloader mode, `roundtrip` still refuses
   a device off the allowlist, `update` still refuses a bootloader-mode
   device. Each refusal names the device and the reason.

## Design

### New component: `core/select.py`

No device I/O, no CLI imports, no imports from the write path (it must stay
importable by `roundtrip` without tripping the no-erase AST test).

```python
class SelectionError(Exception):
    """Selector matched nothing, matched several devices, or was required and absent."""

def select_device(
    devices: list[DetectedDevice], selector: str | None
) -> DetectedDevice: ...
```

Rules:

| situation | result |
|---|---|
| no devices | `SelectionError("no Razer devices found")` |
| one device, no selector | that device |
| 2+ devices, no selector | `SelectionError`; message lists every candidate |
| selector matches exactly one | that device |
| selector matches nothing | `SelectionError` naming the selector |
| selector matches several | `SelectionError` listing the matches, suggesting the path form |

A selector is compared against three spellings of a device:

- its USB id, e.g. `1532:02a2`;
- `str(hidraw_path)`, e.g. `/dev/hidraw9`;
- `str(usbfs.node)`, e.g. `/dev/bus/usb/001/013` — **new**, and required:
  a bootloader-mode device has no hidraw node, so without this form it could
  only ever be selected by USB id.

The multi-match case is real, not theoretical: the Ornata and the DeathAdder
receiver both declare bootloader PID `1532:110e`, so two stranded devices are
indistinguishable by USB id. The usbfs node path is always unique, which is
why the ambiguity error points at it.

The candidate listing prints one line per device: USB id, its path (hidraw
node, usbfs node, or `unreachable`), and name — copy-pasteable as a selector.

### CLI (`cli/main.py`)

- `recover` and `roundtrip` parsers gain the same optional positional
  `selector` that `update`/`extract` already have. Help text on all four:
  `USB id (1532:02a2), /dev/hidrawN, or /dev/bus/usb/BBB/DDD`.
- `_select_device` is deleted. `_extract` and `_update` call
  `core.select.select_device` and translate `SelectionError` into a stderr
  message and `EXIT_ERROR`, preserving the int-return exit-code contract.
- `_recover` and `_roundtrip` pass `args.selector` through to
  `run_recover`/`run_roundtrip`; their selection runs in core, inside the
  process lock, where their detection already happens.
- `check`'s bootloader hint becomes copy-pasteable and uses the detected id:
  ``Run `razerfw recover 1532:110e` to re-drive it.``
  ⚠ **Superseded 2026-08-08 (pre-release review).** The hint now prints the
  device *path* — usbfs node, else hidraw node, with the id only as a last
  resort. The id is the wrong spelling for exactly this case by this
  document's own reasoning above: the Ornata and the DeathAdder receiver
  share bootloader PID `1532:110e`, so with two stranded devices it matches
  both and `recover` refuses — after the hint told the user to type it.
  `README.md` already advised the usbfs form here, so the hint was the half
  that disagreed. See `_recover_selector` in `cli/main.py`.
- The comment claiming "`recover` takes no selector" is replaced with the new
  rationale (decision 4 above).
- No new option begins with `--confirm`; the abbreviation-safety posture
  (`allow_abbrev=False` everywhere) is untouched. A positional selector
  cannot be abbreviated into anything.

### Core

- **`run_recover(..., selector: str | None = None)`** — `_recover_locked`
  replaces `find_bootloader(detect())` with
  `select_device(detect(), selector)`. `SelectionError` is re-raised as
  `RecoverError` (same CLI exception contract as today). If the chosen device
  is not bootloader-mode (`is_bootloader_id`), refuse:
  `"<usb_id> is not in bootloader mode; recover only re-drives a device that
  is already there and cannot put one into it"`.
  Behavior change accepted under decision 2: with a second Razer device
  connected, `recover` now requires a selector where it used to auto-find the
  stranded device. `find_bootloader` itself is not removed — `wait_for_bootloader`
  still uses its predicate — but `recover` no longer calls it.
- **`run_roundtrip(..., selector: str | None = None)`** — `_roundtrip_locked`
  selects with the same function (`SelectionError` → `RoundTripError`), then
  enforces the allowlist: the chosen device's USB id must equal
  `ROUNDTRIP_USB_ID`, else
  `"<usb_id> is not declared expendable; the round-trip may only target
  1532:02a2"`. The index-entry lookup keys off the selected device's USB id.
  The existing precondition refusals (already-in-bootloader,
  `control_verified`) are unchanged, as is **all** of the pause / lock-release
  / device-reopen machinery.
- **`run_update`** — unchanged; the CLI selects before calling it, as today.
  *(Correction 2026-08-08, implementation review: `run_update`'s delegated
  `run_recover` call now passes `selector=` — the freshly-entered
  bootloader's usbfs node path, usb-id fallback — because under the strict
  rule a second connected device would otherwise make the inner selection
  refuse after the irreversible entry command. See tests in
  tests/core/test_update.py.)*

### Error handling

All selection failures speak with one voice (the `SelectionError` message,
composed in `core/select.py`) regardless of which command surfaced them.
Eligibility refusals stay per-command and name both the device and the rule it
failed. Exit codes are unchanged: selection failures exit `EXIT_ERROR` from
`extract`/`update` (as today) and surface as
`RecoverError`/`RoundTripError` → `EXIT_ATTENTION` from `recover`/`roundtrip`
(the existing contract for their refusals).

### Testing

TDD, no hardware:

- `tests/core/test_select.py`: every row of the rules table, each selector
  spelling, the usbfs-node form, the `1532:110e` double-match, and the
  candidate-listing format.
- CLI: `recover`/`roundtrip` accept and thread `selector`; `check` prints the
  detected bootloader id in its hint; existing abbreviation tests stay green.
- Core: `run_recover` strict-refusal and non-bootloader refusal;
  `run_roundtrip` allowlist refusal and a successful selector-chosen run
  against the fake bootloader; the no-erase AST test stays green with the new
  import.
- Existing `update`/`extract` selector tests keep passing unmodified in
  behavior (wording of the ambiguity error may change; tests asserting on it
  are updated to the new listing format).

### Out of scope

- Any change to which devices are flashable, to constraint 7, or to the
  allowlist's contents.
- An `expendable` index field — still an open question; the allowlist stays a
  module constant.
- Selection UX for `check` (it has none, by design).
