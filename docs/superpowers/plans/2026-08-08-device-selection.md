# Device Selection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One shared device-selection rule across `extract`, `update`, `recover` and `roundtrip`: an optional positional selector, required whenever two or more Razer devices are detected, with `roundtrip`'s expendable-device allowlist kept.

**Architecture:** A new `core/select.py` owns the rule and its error wording (`select_device` / `SelectionError`). The CLI uses it directly for `extract`/`update` (which detect in the CLI); `run_recover` and `run_roundtrip` gain a `selector: str | None = None` parameter and apply the same function to their own detection results inside the process lock. Selection never decides *eligibility* — `recover` still refuses a non-bootloader-mode target and `roundtrip` still refuses anything but `ROUNDTRIP_USB_ID`.

**Tech Stack:** Python stdlib only, pytest, no hardware in any test.

**Spec:** `docs/superpowers/specs/2026-08-08-device-selection-design.md`. Read it first.

**Safety context (read before touching `roundtrip.py` or `recover.py`):**
- `_roundtrip_locked`'s pause / lock-release / device-reopen machinery must NOT be modified. Releasing the lock and the device for the pause window is deliberate, hardware-proven behavior (see CLAUDE.md).
- `tests/core/test_roundtrip.py::test_no_erase_or_program_is_reachable_from_this_module` walks `roundtrip.py`'s AST for forbidden calls/imports (`erase`, `program`, `write_image`, `verify_region`, `run_recover`). `select_device` is not forbidden; do not add anything else.
- No new CLI option may share the `--confirm` stem, and every parser already has `allow_abbrev=False`. A positional argument is safe.

---

### Task 1: `core/select.py` — the shared rule

**Files:**
- Create: `src/razerfw/core/select.py`
- Create: `tests/core/test_select.py`

- [ ] **Step 1: Write the failing tests**

Create `tests/core/test_select.py`:

```python
"""One selection rule for every device-touching command.

The strict rule (maintainer decision, 2026-08-08): whenever two or more
devices are detected, an explicit selector is required -- even if only one of
them is eligible for the command at hand. Selection is pure filtering; whether
the chosen device is *appropriate* stays with each command.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.select import SelectionError, select_device


def dev(pid=0x02A2, *, hidraw="/dev/hidraw9", usbfs_node=None, name="Razer Ornata V3 X"):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name=name,
        hidraw_path=Path(hidraw) if hidraw else None,
        usbfs=SimpleNamespace(node=Path(usbfs_node)) if usbfs_node else None,
    )


# --- no selector ---


def test_no_devices_is_an_error():
    with pytest.raises(SelectionError, match="no Razer devices found"):
        select_device([], None)


def test_a_single_device_needs_no_selector():
    only = dev()
    assert select_device([only], None) is only


def test_two_devices_without_a_selector_is_refused_with_a_listing():
    """The strict rule. The message must list every candidate in a form the
    operator can copy-paste as a selector."""
    devices = [dev(0x02A2), dev(0x0577, hidraw="/dev/hidraw6", name="BlackShark V3 Pro")]
    with pytest.raises(SelectionError) as exc:
        select_device(devices, None)
    message = str(exc.value)
    assert "1532:02a2" in message
    assert "1532:0577" in message
    assert "/dev/hidraw6" in message
    assert "BlackShark V3 Pro" in message


# --- selector forms ---


def test_selects_by_usb_id():
    target = dev(0x02A2)
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "1532:02a2") is target


def test_selects_by_hidraw_path():
    target = dev(0x02A2, hidraw="/dev/hidraw9")
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "/dev/hidraw9") is target


def test_selects_by_usbfs_node_path():
    """A bootloader-mode device has no hidraw node; the usbfs node path is the
    only path spelling it has."""
    target = dev(0x110E, hidraw=None, usbfs_node="/dev/bus/usb/001/013")
    other = dev(0x0577, hidraw="/dev/hidraw6")
    assert select_device([other, target], "/dev/bus/usb/001/013") is target


def test_a_selector_matching_nothing_is_an_error():
    with pytest.raises(SelectionError, match="1532:9999"):
        select_device([dev(0x02A2)], "1532:9999")


def test_an_ambiguous_usb_id_is_refused_and_points_at_the_path_form():
    """Real, not theoretical: the Ornata and the DeathAdder receiver both
    declare bootloader PID 1532:110e, so two stranded devices are
    indistinguishable by USB id. The usbfs node path is always unique."""
    a = dev(0x110E, hidraw=None, usbfs_node="/dev/bus/usb/001/013", name="Razer bootloader")
    b = dev(0x110E, hidraw=None, usbfs_node="/dev/bus/usb/001/014", name="Razer bootloader")
    with pytest.raises(SelectionError) as exc:
        select_device([a, b], "1532:110e")
    message = str(exc.value)
    assert "/dev/bus/usb/001/013" in message
    assert "/dev/bus/usb/001/014" in message


def test_an_unreachable_device_is_listed_as_such():
    """A device with neither a hidraw node nor a usbfs handle can still be
    detected; the listing must render it honestly rather than crash."""
    devices = [dev(0x02A2), dev(0x0576, hidraw=None, name="BlackShark V3 Pro USB")]
    with pytest.raises(SelectionError) as exc:
        select_device(devices, None)
    assert "unreachable" in str(exc.value)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd /home/buga/Dev/openrazer-firmware-updater && .venv/bin/python -m pytest tests/core/test_select.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'razerfw.core.select'`

- [ ] **Step 3: Write the implementation**

Create `src/razerfw/core/select.py`:

```python
"""Choose one device from whatever detection found.

One rule for every device-touching command (`extract`, `update`, `recover`,
`roundtrip`), so the wording and the semantics cannot drift between them:

- no devices: error;
- one device, no selector: that device;
- two or more devices, no selector: error -- **always**, even when only one
  of them is eligible for the command (the maintainer chose explicitness
  over convenience for commands that can write to hardware, 2026-08-08);
- a selector must match exactly one device.

A selector is compared against three spellings of a device: its USB id
(`1532:02a2`), its hidraw node (`/dev/hidraw9`), and its usbfs node
(`/dev/bus/usb/001/013`). The last one is not a nicety: a bootloader-mode
device has no hidraw node, and the Ornata and DeathAdder receiver share
bootloader PID `1532:110e`, so the usbfs node path is the only spelling that
can distinguish two stranded devices.

Selection is pure filtering. It never decides whether the chosen device is
*appropriate* for the command -- `recover`'s bootloader-mode check and
`roundtrip`'s expendable allowlist stay with those commands, as their own
explicit refusals. No device I/O happens here.

Spec: docs/superpowers/specs/2026-08-08-device-selection-design.md.
"""

from __future__ import annotations

from razerfw.core.device import DetectedDevice

#: What the CLI help and error messages call the accepted selector forms.
SELECTOR_FORMS = "a USB id (1532:02a2), /dev/hidrawN, or /dev/bus/usb/BBB/DDD"


class SelectionError(Exception):
    """The selector matched nothing, matched several devices, or was required
    and absent. Nothing has been opened or written."""


def _node_of(device: DetectedDevice) -> str:
    """The device's path spelling for listings: hidraw node, usbfs node, or
    `unreachable`. `getattr` because `DetectedDevice.usbfs` is deliberately
    typed `object` to keep `core/device.py` free of transport imports."""
    if device.hidraw_path is not None:
        return str(device.hidraw_path)
    node = getattr(device.usbfs, "node", None)
    return str(node) if node is not None else "unreachable"


def _spellings(device: DetectedDevice) -> set[str]:
    forms = {device.usb_id}
    if device.hidraw_path is not None:
        forms.add(str(device.hidraw_path))
    node = getattr(device.usbfs, "node", None)
    if node is not None:
        forms.add(str(node))
    return forms


def _listing(devices: list[DetectedDevice]) -> str:
    return "\n".join(f"  {d.usb_id}  {_node_of(d)}  {d.name}" for d in devices)


def select_device(
    devices: list[DetectedDevice], selector: str | None
) -> DetectedDevice:
    """Return the one device `selector` names, or the only device present.

    Raises `SelectionError` in every other case; its message is the exact
    user-facing text, composed here so every command speaks with one voice.
    """
    if not devices:
        raise SelectionError("no Razer devices found")

    if selector is None:
        if len(devices) == 1:
            return devices[0]
        raise SelectionError(
            f"multiple devices present; pass {SELECTOR_FORMS}:\n"
            + _listing(devices)
        )

    matches = [d for d in devices if selector in _spellings(d)]
    if not matches:
        raise SelectionError(f"no connected device matches {selector!r}")
    if len(matches) > 1:
        raise SelectionError(
            f"{selector!r} matches {len(matches)} devices; use the device "
            "path, which is unique:\n" + _listing(matches)
        )
    return matches[0]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd /home/buga/Dev/openrazer-firmware-updater && .venv/bin/python -m pytest tests/core/test_select.py -v`
Expected: all 10 PASS

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/select.py tests/core/test_select.py
git commit -m "Add core/select.py: one device-selection rule for every command

update/extract, recover and roundtrip each chose their target a different
way. One function now owns the rule and its wording; commands keep their
own eligibility refusals. Strict by maintainer decision: 2+ devices always
require an explicit selector. The usbfs-node spelling exists because a
bootloader-mode device has no hidraw node and 1532:110e is shared between
two families, so the node path is the only unique spelling."
```

---

### Task 2: CLI — `extract` and `update` use the shared rule

**Files:**
- Modify: `src/razerfw/cli/main.py` (delete `_select_device` at lines 90–103; rewire `_extract` and `_update`; update both parsers' help text)
- Test: `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing tests**

Add to `tests/cli/test_main.py` (after `test_extract_reports_when_no_firmware_known`):

```python
def test_update_with_two_devices_and_no_selector_lists_the_candidates(monkeypatch, capsys):
    """The strict rule, surfaced by the CLI: the refusal must list every
    candidate in a copy-pasteable form, via core/select.py's single wording."""
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x02A2, "Razer Ornata V3 X", Path("/dev/hidraw9")),
        DetectedDevice(0x1532, 0x0577, "BlackShark V3 Pro", Path("/dev/hidraw6")),
    ])
    code = cli.main(["update"])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert "1532:02a2" in err and "1532:0577" in err
    assert "/dev/hidraw6" in err


def test_update_with_a_selector_picks_among_two_devices(monkeypatch):
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x02A2, "Razer Ornata V3 X", Path("/dev/hidraw9"),
                       control_verified=True),
        DetectedDevice(0x1532, 0x0577, "BlackShark V3 Pro", Path("/dev/hidraw6")),
    ])
    monkeypatch.setattr("razerfw.openrazer.sysfs.battery_from_sysfs", lambda _d: None)
    seen = []
    monkeypatch.setattr("razerfw.core.update.run_update",
                        lambda index, device, entry, **kw: seen.append(device) or _FakeUpdateResult())
    code = cli.main(["update", "1532:02a2"])
    assert code == cli.EXIT_OK
    assert seen and seen[0].usb_id == "1532:02a2"
```

(`_FakeUpdateResult` already exists in this file; reuse it.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/python -m pytest "tests/cli/test_main.py::test_update_with_two_devices_and_no_selector_lists_the_candidates" "tests/cli/test_main.py::test_update_with_a_selector_picks_among_two_devices" -v`
Expected: FAIL — the first because today's message ("multiple devices present; pass a USB id or /dev/hidrawN") lists no candidates, so the `/dev/hidraw6` assertion fails.

- [ ] **Step 3: Rewire the CLI**

In `src/razerfw/cli/main.py`:

1. Add to the imports at the top:

```python
from razerfw.core.select import SELECTOR_FORMS, SelectionError, select_device
```

2. Delete the whole `_select_device` function (lines 90–103).

3. In `_extract`, replace:

```python
    device = _select_device(selector, devices)
    if device is None:
        return EXIT_ERROR
```

with:

```python
    try:
        device = select_device(devices, selector)
    except SelectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
```

4. In `_update`, replace:

```python
    device = _select_device(args.selector, devices)
    if device is None:
        return EXIT_ERROR
```

with:

```python
    try:
        device = select_device(devices, args.selector)
    except SelectionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
```

5. Update both parsers' selector help text so the new usbfs form is
   discoverable. In `main()`:

```python
    extract_parser.add_argument("selector", nargs="?", help=f"device to target: {SELECTOR_FORMS}")
```

and:

```python
    update_parser.add_argument("selector", nargs="?", help=f"device to target: {SELECTOR_FORMS}")
```

(these replace the existing `add_argument("selector", ...)` lines — same
argument, new help string only).

- [ ] **Step 4: Run the CLI test file**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py -v`
Expected: all PASS (no existing test asserts the old wording — verified while planning).

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/cli/main.py tests/cli/test_main.py
git commit -m "CLI: extract/update select devices through core/select.py

Same semantics as before (selector optional, strict on 2+ devices), but the
refusal now lists every candidate copy-pasteably and the wording lives in
one place. The help text gains the /dev/bus/usb/BBB/DDD form."
```

---

### Task 3: `check`'s bootloader hint becomes copy-pasteable

**Files:**
- Modify: `src/razerfw/cli/main.py` (`_check`, the `IN_BOOTLOADER` hint)
- Test: `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/cli/test_main.py` next to `test_exit_attention_when_in_bootloader`:

```python
def test_bootloader_hint_prints_the_exact_recover_command(monkeypatch, capsys):
    """Under the strict selection rule, `recover` needs a selector whenever a
    second device is connected -- so the hint must be the exact command, not
    just the command name."""
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.IN_BOOTLOADER).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.IN_BOOTLOADER, current=None)])
    main(["check"])
    assert "razerfw recover 1532:0576" in capsys.readouterr().err
```

(`result()`'s device is `1532:0576`; the hint uses whatever id the stranded
device actually reports.)

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py::test_bootloader_hint_prints_the_exact_recover_command -v`
Expected: FAIL — today's hint says ``Run `razerfw recover` to re-drive it.`` with no id.

- [ ] **Step 3: Implement**

In `_check` in `src/razerfw/cli/main.py`, replace:

```python
    if any(r.status is Status.IN_BOOTLOADER for r in results):
        print(
            "\nA device is in bootloader mode — a previous flash may have been "
            "interrupted. Run `razerfw recover` to re-drive it.",
            file=sys.stderr,
        )
```

with:

```python
    stranded = [r for r in results if r.status is Status.IN_BOOTLOADER]
    if stranded:
        print(
            "\nA device is in bootloader mode — a previous flash may have been "
            f"interrupted. Run `razerfw recover {stranded[0].device.usb_id}` "
            "to re-drive it.",
            file=sys.stderr,
        )
```

- [ ] **Step 4: Run the CLI test file**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py -v`
Expected: all PASS

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/cli/main.py tests/cli/test_main.py
git commit -m "check: print the exact recover command in the bootloader hint

Under the strict selection rule recover needs a selector whenever a second
device is connected, so 'run razerfw recover' stopped being copy-pasteable
advice at exactly the moment it is read."
```

---

### Task 4: `recover` gains the selector

**Files:**
- Modify: `src/razerfw/core/recover.py` (imports; `run_recover` and `_recover_locked` signatures; the device-finding block)
- Modify: `src/razerfw/cli/main.py` (`recover` parser; `_recover`)
- Test: `tests/core/test_recover.py`, `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing core tests**

Add to `tests/core/test_recover.py` after `test_refuses_when_no_device_is_in_bootloader_mode`:

```python
def test_two_devices_without_a_selector_are_refused(tmp_path):
    """The strict rule (maintainer decision, 2026-08-08): even though only one
    of these is in bootloader mode, an explicit selector is required."""
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x110E), device(0x02A2)])
    with pytest.raises(RecoverError, match="multiple devices"):
        run_recover(**kwargs)


def test_a_selector_picks_the_bootloader_among_two_devices(tmp_path):
    kwargs, driver, _calls = harness(tmp_path, bus=[device(0x110E), device(0x02A2)])
    kwargs["selector"] = "1532:110e"
    result = run_recover(**kwargs)
    assert result.flashed
    assert driver.image() == IMAGE


def test_a_selector_naming_an_application_mode_device_is_refused(tmp_path):
    """Selection never substitutes for eligibility: choosing a device that is
    not in bootloader mode is refused by name, before anything is opened."""
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x110E), device(0x02A2)])
    kwargs["selector"] = "1532:02a2"
    with pytest.raises(RecoverError, match="not in bootloader mode"):
        run_recover(**kwargs)
```

And **update one existing test's match** — the refusal wording changes now
that selection and eligibility are separate steps. In
`test_refuses_when_no_device_is_in_bootloader_mode`, change:

```python
    with pytest.raises(RecoverError, match="no device"):
```

to:

```python
    with pytest.raises(RecoverError, match="not in bootloader mode"):
```

(the harness's bus is a single application-mode device, so it is now
*selected* fine and refused as ineligible).

- [ ] **Step 2: Run to verify the new tests fail**

Run: `.venv/bin/python -m pytest tests/core/test_recover.py -v`
Expected: the three new tests FAIL (`run_recover() got an unexpected keyword argument 'selector'` for two of them; the strict-refusal test fails because today the bootloader is auto-found), and the updated match FAILS against the old "no device is in bootloader mode" message.

- [ ] **Step 3: Implement in `core/recover.py`**

1. Change the imports (top of file): replace

```python
from razerfw.core.bootloader import find_bootloader, wait_for_flashable_device, wait_for_usb_id
```

with

```python
from razerfw.core.bootloader import wait_for_flashable_device, wait_for_usb_id
from razerfw.core.select import SelectionError, select_device
from razerfw.index.resolver import is_bootloader_id
```

(`find_bootloader` stays in `core/bootloader.py` — `wait_for_bootloader`
still uses its predicate — but `recover` no longer calls it.)

2. Add `selector` to `run_recover`'s signature, after `confirm`:

```python
def run_recover(
    index: Index,
    *,
    allow_untested: bool,
    confirm: bool,
    selector: str | None = None,
    cache_dir: Path = DEFAULT_CACHE,
    ...
```

and thread it through the `_recover_locked(...)` call:

```python
        return _recover_locked(
            index, allow_untested=allow_untested, confirm=confirm,
            selector=selector,
            cache_dir=cache_dir, detect=detect, open_driver=open_driver,
            ...
```

3. Add `selector: str | None,` to `_recover_locked`'s keyword-only
   parameters (next to `confirm`).

4. In `_recover_locked`, replace:

```python
    device = find_bootloader(detect())
    if device is None:
        raise RecoverError(
            "no device is in bootloader mode; `recover` only re-drives a device "
            "that is already there and cannot put one into it"
        )
```

with:

```python
    # Selection first, eligibility second, as two separate refusals: the
    # strict rule (2+ devices always need a selector) lives in
    # `core/select.py`, and "the chosen device must actually be in bootloader
    # mode" stays here, where the command's own contract is enforced.
    try:
        device = select_device(detect(), selector)
    except SelectionError as exc:
        raise RecoverError(str(exc)) from exc
    if not is_bootloader_id(device.usb_id):
        raise RecoverError(
            f"{device.usb_id} is not in bootloader mode; `recover` only "
            "re-drives a device that is already there and cannot put one "
            "into it"
        )
```

- [ ] **Step 4: Run the core tests**

Run: `.venv/bin/python -m pytest tests/core/test_recover.py -v`
Expected: all PASS

- [ ] **Step 5: Write the failing CLI tests**

Add to `tests/cli/test_main.py` in the `# --- recover` section:

```python
def test_recover_threads_the_selector_through(monkeypatch):
    from razerfw.cli.main import main

    called = []

    class R:
        flashed = False
        message = "dry run"
        record_path = None

    monkeypatch.setattr("razerfw.core.recover.run_recover",
                        lambda **kw: called.append(kw) or R())
    main(["recover", "1532:110e"])
    assert called and called[0]["selector"] == "1532:110e"


def test_recover_without_a_selector_passes_none(monkeypatch):
    from razerfw.cli.main import main

    called = []

    class R:
        flashed = False
        message = "dry run"
        record_path = None

    monkeypatch.setattr("razerfw.core.recover.run_recover",
                        lambda **kw: called.append(kw) or R())
    main(["recover"])
    assert called and called[0]["selector"] is None
```

And **rewrite one stale existing test** —
`test_recover_on_an_unidentifiable_bootloader_refuses_clearly` monkeypatches
`recover_module.find_bootloader`, which `recover` no longer calls. Replace its
two `monkeypatch.setattr` calls with detection returning the unverified
bootloader device (same scenario, expressed through the real path):

```python
    monkeypatch.setattr(
        "razerfw.core.detect.detect_devices",
        lambda: [DetectedDevice(
            0x1532, 0x110D, "Razer Bootloader", Path("/dev/hidraw6"),
            control_verified=False,
        )],
    )
```

Everything else in that test (the `cli.main(["recover"])` call and the
assertions) stays as is. Note the test relies on the real
`verify_control_interface` leaving a hidraw device unverified — that is
unchanged behavior (`1532:110d` has no usbfs handle, so the verifier is a
no-op on it, exactly as `tests/core/test_recover.py` line 172 documents).

- [ ] **Step 6: Run to verify the new CLI tests fail**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py -v -k recover`
Expected: `test_recover_threads_the_selector_through` FAILS with `KeyError: 'selector'`; the rewritten stale test fails until Step 7 (argparse rejects the positional).

- [ ] **Step 7: Wire the CLI**

In `src/razerfw/cli/main.py`:

1. The `recover` parser: replace the comment block above it (the one claiming
   "`recover` takes no selector") and add the positional:

```python
    # `recover` selects like every other device-touching command (strict rule:
    # 2+ detected devices need an explicit selector), but selection never
    # substitutes for its own contract -- the chosen device must already be in
    # bootloader mode, checked in `run_recover`. A stranded device answers no
    # version queries, which is why the selector matches ids and node paths,
    # never anything read off the device.
    recover_parser = subparsers.add_parser(
        "recover", help="re-drive a flash on a device already in bootloader mode"
    )
    recover_parser.add_argument("selector", nargs="?", help=f"device to target: {SELECTOR_FORMS}")
```

2. In `_recover`, pass it through:

```python
        result = recover_module.run_recover(
            index=index,
            allow_untested=args.allow_untested,
            confirm=args.confirm_flash,
            selector=args.selector,
            progress=_progress_printer() if args.confirm_flash else None,
        )
```

- [ ] **Step 8: Run both test files**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py tests/core/test_recover.py -v`
Expected: all PASS

- [ ] **Step 9: Commit**

```bash
git add src/razerfw/core/recover.py src/razerfw/cli/main.py tests/core/test_recover.py tests/cli/test_main.py
git commit -m "recover: select the target like every other command

find_bootloader's auto-find is replaced by the shared strict rule plus an
explicit eligibility refusal: with a second device connected, recover now
requires a selector (which check's hint prints verbatim), and a selector
naming an application-mode device is refused by name rather than silently
ignored in favour of whatever bootloader is around."
```

---

### Task 5: `roundtrip` gains the selector, keeps the allowlist

**Files:**
- Modify: `src/razerfw/core/roundtrip.py` (imports; `run_roundtrip` and `_roundtrip_locked` signatures; the precondition block; `ROUNDTRIP_USB_ID`'s docstring)
- Modify: `src/razerfw/cli/main.py` (`roundtrip` parser; `_roundtrip`)
- Test: `tests/core/test_roundtrip.py`, `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing core tests**

Add to `tests/core/test_roundtrip.py` after
`test_refuses_any_device_that_is_not_the_expendable_one`:

```python
def test_two_devices_without_a_selector_are_refused(tmp_path):
    """The strict rule: even though only the Ornata is on the allowlist, a
    second connected device forces an explicit selector."""
    kwargs, state = harness(
        tmp_path, bus=[device(0x02A2), device(0x009C)]
    )
    with pytest.raises(RoundTripError, match="multiple devices"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


def test_a_selector_picks_the_expendable_device_among_two(tmp_path):
    kwargs, state = harness(
        tmp_path, bus=[device(0x02A2), device(0x009C)], selector="1532:02a2"
    )
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    assert state["entered"] == 1


def test_a_selector_naming_a_non_expendable_device_is_refused(tmp_path):
    """The selector chooses; the allowlist decides. Choosing the DeathAdder
    receiver explicitly must still be refused -- it was never declared
    expendable, and the selector is user input, which the allowlist by
    design is not."""
    kwargs, state = harness(
        tmp_path, bus=[device(0x02A2), device(0x009C)], selector="1532:009c"
    )
    with pytest.raises(RoundTripError, match="expendable"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0
```

⚠ `harness()`'s `detect()` closure only consults `bus` when it is not
`None` — with `bus` set, detection never flips to bootloader mode after
entry. `test_a_selector_picks_the_expendable_device_among_two` still passes
because `wait_bootloader`/`wait_application` are injected separately and do
not go through `detect()`. Do not "fix" the harness for this.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/python -m pytest tests/core/test_roundtrip.py -v -k "selector or two_devices"`
Expected: FAIL — `run_roundtrip() got an unexpected keyword argument 'selector'` for the two selector tests; the strict-refusal test fails because today the Ornata is found by constant and the 009C ignored.

- [ ] **Step 3: Implement in `core/roundtrip.py`**

1. Add the import (with the other `razerfw.core` imports):

```python
from razerfw.core.select import SelectionError, select_device
```

2. Extend `ROUNDTRIP_USB_ID`'s doc comment — append one line to the existing
   `#:` block:

```python
#: Since 2026-08-08 a selector may *choose* the target among connected
#: devices, but the chosen device must still match this constant -- the
#: selector is user input, which this allowlist by design is not.
ROUNDTRIP_USB_ID = "1532:02a2"
```

3. Add `selector` to `run_roundtrip`'s signature, after `confirm`:

```python
def run_roundtrip(
    index: Index,
    *,
    confirm: bool,
    selector: str | None = None,
    cache_dir: Path = DEFAULT_CACHE,
    ...
```

and thread it through the `_roundtrip_locked(...)` call:

```python
        return _roundtrip_locked(
            index, confirm=confirm, selector=selector, cache_dir=cache_dir,
            record_path=record_path,
            ...
```

4. Add `selector: str | None,` to `_roundtrip_locked`'s keyword-only
   parameters (next to `confirm`).

5. In `_roundtrip_locked`, replace the first precondition:

```python
    device = next((d for d in detect() if d.usb_id == ROUNDTRIP_USB_ID), None)
    if device is None:
        raise RoundTripError(
            f"no {ROUNDTRIP_USB_ID} on the bus. The round-trip runs on that "
            "device and no other -- it is the only one declared expendable."
        )
```

with:

```python
    # Selection chooses; the allowlist decides. These are different refusals
    # on purpose: `select_device` owns the strict 2+ rule and its wording,
    # and the expendable check stays here as this command's own contract --
    # the selector is user input, which the allowlist by design is not.
    try:
        device = select_device(detect(), selector)
    except SelectionError as exc:
        raise RoundTripError(str(exc)) from exc
    if device.usb_id != ROUNDTRIP_USB_ID:
        raise RoundTripError(
            f"{device.usb_id} is not declared expendable; the round-trip may "
            f"only target {ROUNDTRIP_USB_ID}."
        )
```

(The following `is_bootloader_id` / `control_verified` preconditions and
**everything after them are untouched.** In particular do not modify the
pause / lock / reopen machinery.)

6. Replace the index-entry lookup just below, keying off the selected device
   rather than the constant (equal by construction after the allowlist check,
   but the spec words it off the device):

```python
    entry = next((e for e in index.devices if e.usb_id == device.usb_id), None)
    if entry is None:
        raise RoundTripError(f"{device.usb_id} is not in the index")
```

- [ ] **Step 4: Run the core tests**

Run: `.venv/bin/python -m pytest tests/core/test_roundtrip.py -v`
Expected: all PASS — including `test_no_erase_or_program_is_reachable_from_this_module` (the AST test: `select_device` is not a forbidden name) and `test_refuses_any_device_that_is_not_the_expendable_one` (its single non-Ornata device is now selected fine and refused by the allowlist; its `match="expendable"` still matches).

- [ ] **Step 5: Write the failing CLI test**

Add to `tests/cli/test_main.py` next to the roundtrip tests:

```python
def test_roundtrip_threads_the_selector_through(monkeypatch):
    from razerfw.core import roundtrip as roundtrip_module

    called = []
    monkeypatch.setattr(
        roundtrip_module, "run_roundtrip",
        lambda **kw: called.append(kw) or roundtrip_module.RoundTripResult(
            entered=False, returned=False, bootloader_usb_id=None,
            reported_pid=None, record_path=Path("/tmp/roundtrip.md"),
        ),
    )
    main(["roundtrip", "1532:02a2"])
    assert called and called[0]["selector"] == "1532:02a2"
```

- [ ] **Step 6: Run to verify it fails**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py::test_roundtrip_threads_the_selector_through -v`
Expected: FAIL — argparse rejects the unexpected positional (exit via SystemExit).

- [ ] **Step 7: Wire the CLI**

In `src/razerfw/cli/main.py`:

1. Add the positional to the `roundtrip` parser (before its flags):

```python
    roundtrip_parser.add_argument("selector", nargs="?", help=f"device to target: {SELECTOR_FORMS}")
```

2. In `_roundtrip`, thread it through:

```python
        result = roundtrip_module.run_roundtrip(
            index=load_shipped_index(),
            confirm=args.confirm_bootloader_entry,
            selector=args.selector,
            pause=roundtrip_module._pause_for_operator if args.pause_in_bootloader else None,
        )
```

- [ ] **Step 8: Run both test files**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py tests/core/test_roundtrip.py -v`
Expected: all PASS

- [ ] **Step 9: Commit**

```bash
git add src/razerfw/core/roundtrip.py src/razerfw/cli/main.py tests/core/test_roundtrip.py tests/cli/test_main.py
git commit -m "roundtrip: selector chooses, the allowlist still decides

The selector brings roundtrip in line with every other device-touching
command, but ROUNDTRIP_USB_ID keeps its role unchanged: a module constant,
not index data, not user input. Locked decision 1's posture is preserved --
widened from implicit constant target to constant allowlist of size one,
with the maintainer's explicit approval (spec, 2026-08-08)."
```

---

### Task 6: Full suite, docs, wrap-up

**Files:**
- Modify: `CLAUDE.md` (Current state — the roundtrip/recover bullet points)
- Verify: whole test suite

- [ ] **Step 1: Run the whole suite**

Run: `cd /home/buga/Dev/openrazer-firmware-updater && .venv/bin/python -m pytest`
Expected: everything passes (624 pre-existing + the ~20 added here). If anything unrelated fails, stop and investigate before proceeding — do not paper over it.

- [ ] **Step 2: Update CLAUDE.md**

Two surgical edits in the Current state section:

1. In the `roundtrip` bullet ("Its target is `ROUNDTRIP_USB_ID`, a **module
constant** ..."), append one sentence:

```
    Since 2026-08-08 all four device-touching commands share one selection
    rule (`core/select.py`, strict: 2+ detected devices require an explicit
    selector; spec `docs/superpowers/specs/2026-08-08-device-selection-design.md`) --
    `roundtrip` and `recover` gained the same optional positional selector
    `update`/`extract` had, `roundtrip`'s constant now acts as an allowlist
    the selector cannot override, and `recover` refuses a selected device
    that is not in bootloader mode instead of auto-finding one.
```

2. `check`'s hint example: nothing in CLAUDE.md quotes the old hint text, so
no second edit is needed — verify with
`grep -n "re-drive" CLAUDE.md` (expect: no output; if it appears, update the
quote to include the usb id).

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md
git commit -m "Record the shared device-selection rule in CLAUDE.md

All four device-touching commands now select through core/select.py; the
strict 2+ rule, the roundtrip allowlist and recover's eligibility refusal
are the maintainer's 2026-08-08 decisions, spec'd in
docs/superpowers/specs/2026-08-08-device-selection-design.md."
```

---

## Self-Review (done while writing)

- **Spec coverage:** rules table → Task 1; three selector spellings → Task 1; CLI wiring + help text → Tasks 2/4/5; `check` hint → Task 3; `run_recover` changes incl. behavior change and `find_bootloader` retention → Task 4; `run_roundtrip` changes incl. allowlist and entry lookup → Task 5; testing section → each task's test steps; exit codes unchanged → no task touches them (SelectionError maps to the same exceptions/exit codes each command already used).
- **Placeholders:** none; every step carries its code.
- **Type consistency:** `select_device(devices, selector)` ordering and `SelectionError` usage identical across Tasks 1, 2, 4, 5; `selector: str | None = None` keyword in both core signatures; `SELECTOR_FORMS` used by all three parsers' help strings.
- **Known test-suite touchpoints:** `test_refuses_when_no_device_is_in_bootloader_mode` (match updated, Task 4), `test_recover_on_an_unidentifiable_bootloader_refuses_clearly` (rewritten off `find_bootloader`, Task 4), `test_refuses_any_device_that_is_not_the_expendable_one` (passes unchanged, Task 5), the no-erase AST test (passes unchanged, Task 5). No test asserts the old "multiple devices present" wording (checked: grep over tests/ found none).
