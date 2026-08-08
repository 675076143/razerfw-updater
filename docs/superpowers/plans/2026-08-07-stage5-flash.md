# Stage 5 Flash Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `razerfw`'s existing flash sequence safe to run once, and instrumented enough that the first run answers R2 instead of assuming it — without running it.

**Architecture:** `core/flash.py` already sequences erase → program × 309 → verify × 309 → exit and is not re-sequenced. Stage 5 adds a wall-clock budget for the one unretried command (erase), a non-destructive `DFUVerify` pre-flight before the point of no return, a flush-to-disk observation record shared with `roundtrip`, and a CLI flag that cannot be fat-fingered.

**Tech Stack:** Python 3.14, pytest, no runtime dependencies. All tests run with no hardware attached.

**Spec:** `docs/superpowers/specs/2026-08-07-razerfw-phase3b-stage5-flash-design.md`

⚠ **None of this runs against hardware. D3 is not approved.** Every task below is D1-class work: writing and testing code that is not executed against a device. Do not run `razerfw update`, `razerfw recover`, or `razerfw roundtrip --confirm-bootloader-entry` at any point.

**Baseline:** 554 tests passing. Verify before starting:

```bash
cd /home/buga/Dev/openrazer-firmware-updater
.venv/bin/python -m pytest -q
```

Expected: `554 passed`.

---

## File Structure

| File | Responsibility | Change |
|---|---|---|
| `src/razerfw/core/record.py` | The append-and-flush observation log, shared by roundtrip and flash | **Create** (moved out of `roundtrip.py`) |
| `src/razerfw/core/roundtrip.py` | Round-trip orchestration | Modify — import `Recorder` instead of defining it |
| `src/razerfw/drivers/base.py` | `RazerDriver` ABC | Modify — injectable `monotonic`, alongside the existing `sleep` |
| `src/razerfw/drivers/ornata.py` | Ornata DFU protocol | Modify — wall-clock budget on `_dfu_transact`, `_ERASE_BUDGET_S` |
| `src/razerfw/core/flash.py` | The write sequence | Modify — `observe` hook, durations, retry lines, walk summaries, `DFUVerify` pre-flight |
| `src/razerfw/core/bootloader.py` | Waits and chunking | Modify — `wait_for_flashable_device` |
| `src/razerfw/core/recover.py` | Drive a bootloader-mode device | Modify — own the `Recorder`, post-flash version confirmation |
| `src/razerfw/cli/main.py` | Thin CLI layer | Modify — `--confirm-flash`, reject `--confirm` |
| `tests/fakes/fake_bootloader.py` | DFU state machine as a `Transport` | Modify — `DFUExit` answers `status 0x01`, matching hardware |

---

### Task 1: Extract `Recorder` into its own module

The flash needs the same flush-to-disk log the round-trip has. It currently lives inside `core/roundtrip.py`. Move it; change no behaviour.

**Files:**
- Create: `src/razerfw/core/record.py`
- Modify: `src/razerfw/core/roundtrip.py`
- Create: `tests/core/test_record.py`

- [ ] **Step 1: Write the failing test**

Create `tests/core/test_record.py`:

```python
"""The observation record: append-and-flush, so nothing depends on the terminal.

Shared by `roundtrip` and the flash. The flash is the longer and more dangerous
of the two, and the one most likely to lose the terminal it was started from.
"""

from razerfw.core.record import Recorder


def test_each_note_is_on_disk_before_the_call_returns(tmp_path):
    """The whole point. The device being driven stops being a keyboard, and the
    next line may never be written."""
    record = Recorder(tmp_path / "obs.md", monotonic=iter([0.0, 1.0, 2.0]).__next__)
    record.note("first")
    assert "first" in (tmp_path / "obs.md").read_text()
    record.note("second")
    text = (tmp_path / "obs.md").read_text()
    assert "first" in text and "second" in text


def test_notes_carry_an_elapsed_timestamp(tmp_path):
    clock = iter([10.0, 10.5]).__next__
    record = Recorder(tmp_path / "obs.md", monotonic=clock)
    record.note("hello")
    assert "t+  0.500s" in (tmp_path / "obs.md").read_text()


def test_notes_are_also_kept_in_memory_for_the_result_object(tmp_path):
    record = Recorder(tmp_path / "obs.md", monotonic=iter([0.0, 1.0]).__next__)
    record.note("hello")
    assert len(record.notes) == 1 and "hello" in record.notes[0]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_record.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'razerfw.core.record'`

- [ ] **Step 3: Create the module**

Create `src/razerfw/core/record.py` with exactly the `Recorder` class currently in `src/razerfw/core/roundtrip.py` (lines 106–127), plus this module docstring:

```python
"""An append-and-flush observation log for operations that may lose their terminal.

Used by `core/roundtrip.py` and by the flash. Every line is written and flushed
as it happens rather than printed at the end, because the device being driven is
the operator's keyboard and after bootloader entry it stops being one.

The filename is timestamped by the caller so a second run cannot overwrite the
first, and ownership is restored to the invoking user -- these files are written
under sudo but have to be readable and pasteable afterwards without another
privilege escalation.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from razerfw.fetch.cache import restore_owner


class Recorder:
    """Append-and-flush observation log. Also prints, but never relies on it."""

    def __init__(self, path: Path, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self._monotonic = monotonic
        self._start = monotonic()
        self.notes: list[str] = []
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# razerfw observations\n\n")
        # Written under sudo, but the operator has to be able to read, edit and
        # paste this afterwards without another privilege escalation -- it is
        # the record that goes into docs/hardware-notes.md.
        restore_owner(path)

    def note(self, message: str) -> None:
        line = f"- `t+{self._monotonic() - self._start:7.3f}s`  {message}"
        self.notes.append(line)
        with self.path.open("a") as handle:
            handle.write(line + "\n")
            handle.flush()
        print(line, flush=True)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_record.py -q`
Expected: `3 passed`

- [ ] **Step 5: Remove the duplicate from `roundtrip.py`**

In `src/razerfw/core/roundtrip.py`, delete the entire `class Recorder:` block and add to the imports:

```python
from razerfw.core.record import Recorder
```

Also delete the now-unused `from razerfw.fetch.cache import restore_owner` import if nothing else in the file uses it (check with `grep -n restore_owner src/razerfw/core/roundtrip.py`).

- [ ] **Step 6: Run the full suite**

Run: `.venv/bin/python -m pytest -q`
Expected: `557 passed`

⚠ One roundtrip test asserts the record's header text. If a test fails on `# razerfw round-trip observations` vs `# razerfw observations`, update the **test** — the header is not load-bearing and one shared module should not carry two headers.

- [ ] **Step 7: Commit**

```bash
git add src/razerfw/core/record.py src/razerfw/core/roundtrip.py tests/core/test_record.py
git commit -m "Extract the observation Recorder so the flash can use it too

The round-trip has a flush-to-disk record and the flash does not, which is
backwards: the flash is longer, more dangerous, and far more likely to lose the
terminal it was started from. Pure move, no behaviour change."
```

---

### Task 2: Give `DFUErase` a wall-clock budget

`core/flash.py:62` calls `driver.erase()` with no outer retry — program and verify each get 10 attempts, erase gets only the driver's internal ~36 ms. It is the one unretried command and the one whose failure leaves a device with no image. Observed worst DFU-command duration: 378 ms.

**Files:**
- Modify: `src/razerfw/drivers/base.py` (add injectable clock)
- Modify: `src/razerfw/drivers/ornata.py`
- Modify: `tests/drivers/test_ornata.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/drivers/test_ornata.py`:

```python
def test_erase_keeps_polling_past_the_ordinary_attempt_limit():
    """R2: the ~36 ms per-command budget is the vendor's, measured on Windows'
    HID stack. DFUExit blocked EP0 for ~378 ms on ours. Erase is the one
    unretried command and the one whose failure leaves a device with no image,
    so it polls against a wall clock rather than an attempt count."""
    from razerfw.drivers.ornata import _ERASE_BUDGET_S

    clock = _FakeClock(step=0.1)
    # Busy for far longer than 5 polls x 2 ms, but well inside the budget.
    transport = _BusyThenSucceeds(busy_replies=50, command_id=0x01)
    driver = OrnataDriver(transport, sleep=lambda _s: None, monotonic=clock)

    driver.erase(0x2000, 0x6D18)

    assert transport.succeeded, "erase gave up inside the vendor's attempt count"
    assert _ERASE_BUDGET_S == 5.0


def test_erase_still_gives_up_when_the_budget_runs_out():
    """Generous is not infinite. A device that never answers must fail, so the
    caller can decline to exit the bootloader and leave it for `recover`."""
    clock = _FakeClock(step=1.0)  # 1 s per poll: the 5 s budget dies fast
    transport = _BusyThenSucceeds(busy_replies=10_000, command_id=0x01)
    driver = OrnataDriver(transport, sleep=lambda _s: None, monotonic=clock)

    with pytest.raises(DriverError, match="failed after"):
        driver.erase(0x2000, 0x6D18)


def test_commands_other_than_erase_keep_the_vendor_attempt_count():
    """618 program+verify commands on a generous timeout is a materially slower
    flash for no evidenced benefit. Only erase diverges."""
    clock = _FakeClock(step=0.001)
    transport = _BusyThenSucceeds(busy_replies=50, command_id=0x02)
    driver = OrnataDriver(transport, sleep=lambda _s: None, monotonic=clock)

    with pytest.raises(DriverError):
        driver.program(0x2000, b"\x00" * 64)
```

And these helpers at the top of the same file (after the existing imports):

```python
class _FakeClock:
    """A monotonic clock that advances a fixed step on every read."""

    def __init__(self, step: float) -> None:
        self.step = step
        self.now = 0.0

    def __call__(self) -> float:
        self.now += self.step
        return self.now


class _BusyThenSucceeds:
    """Answers BUSY `busy_replies` times, then success. Records that it got there."""

    def __init__(self, busy_replies: int, command_id: int) -> None:
        self.busy_replies = busy_replies
        self.command_id = command_id
        self.succeeded = False
        self._sent = None

    def send_feature_report(self, payload: bytes) -> None:
        self._sent = RazerReport.unpack(payload)

    def get_feature_report(self) -> bytes:
        status = 0x01
        if self.busy_replies <= 0:
            status, self.succeeded = 0x02, True
        self.busy_replies -= 1
        return RazerReport(
            status=status,
            command_class=0x10,
            command_id=self.command_id,
            data_size=self._sent.data_size,
            transaction_id=0x00,
        ).pack()

    def close(self) -> None:
        pass
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/drivers/test_ornata.py -k erase_keeps_polling -q`
Expected: FAIL — `TypeError: __init__() got an unexpected keyword argument 'monotonic'`

- [ ] **Step 3: Add the injectable clock to the base driver**

In `src/razerfw/drivers/base.py`, change `RazerDriver.__init__` to:

```python
    def __init__(
        self,
        transport: Transport,
        transaction_id: int | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transport = transport
        #: Injected so tests do not pay the real inter-report delay.
        self._sleep = sleep
        #: Injected for the same reason, and so a wall-clock budget is testable
        #: without one.
        self._monotonic = monotonic
        if transaction_id is not None:
            self.transaction_id = transaction_id
```

- [ ] **Step 4: Add the budget to the Ornata driver**

In `src/razerfw/drivers/ornata.py`, add near the other constants:

```python
#: Wall-clock ceiling for a single `DFUErase`, in seconds.
#:
#: ⚠ **A deliberate divergence from the vendor**, which gives every command the
#: same ~36 ms (3 sends x (2 ms + 5 polls x 2 ms)). Two reasons. First, the
#: conformance argument -- "Razer ships 36 ms and it works" -- was measured on
#: Windows' HID stack; on ours a `DFUExit` blocked EP0 for ~378 ms
#: (`docs/hardware-notes.md`, "The usbfs round-trip"). Second, the costs are not
#: symmetric:
#:
#:     too generous -> a progress bar stalls for a second
#:     too small    -> the erase fails, the device has no image, the tool stops
#:
#: 5.0 s is ~13x the worst DFU-command duration ever observed and ~140x the
#: assumed one -- uncomfortably generous on purpose, because the number it
#: hedges against does not exist yet. The first flash MEASURES it (every command
#: duration goes into the observation record) and that measurement replaces this
#: guess. Erase only: `DFUProgram` and `DFUVerify` keep the vendor's attempt
#: count, because 618 commands on a generous timeout is a slower flash for no
#: evidenced benefit.
_ERASE_BUDGET_S = 5.0
```

- [ ] **Step 5: Make `_dfu_transact` budget-aware**

In `src/razerfw/drivers/ornata.py`, add this method to `OrnataDriver`:

```python
    def _poll_slots(self, poll_attempts: int, deadline: float | None):
        """Yield once per poll, bounded by an attempt count or a wall clock.

        Two bounding modes rather than one because they answer different
        questions. Ordinary commands keep the vendor's `getrepretry`, which is
        what conformance means here. `DFUErase` is bounded by time, because what
        we actually need to say about it is "wait long enough", and an attempt
        count only says that if you already know how long a poll takes.
        """
        poll = 0
        while True:
            if deadline is None:
                if poll >= poll_attempts:
                    return
            elif self._monotonic() >= deadline:
                return
            yield poll
            poll += 1
```

Change the `_dfu_transact` signature to:

```python
    def _dfu_transact(
        self,
        command_id: int,
        data_size: int,
        arguments: bytes = b"",
        poll_attempts: int = _POLL_ATTEMPTS,
        budget_s: float | None = None,
    ) -> RazerReport:
```

Immediately after `problem = "the device never answered"`, add:

```python
        deadline = None if budget_s is None else self._monotonic() + budget_s
```

Replace `for _poll in range(poll_attempts):` with:

```python
            for _poll in self._poll_slots(poll_attempts, deadline):
```

- [ ] **Step 6: Point `erase` at the budget**

In `src/razerfw/drivers/ornata.py`, change the body of `erase` so the transact call reads:

```python
        self._dfu_transact(
            COMMAND_ID_ERASE, data_size=8, arguments=arguments,
            budget_s=_ERASE_BUDGET_S,
        )
```

- [ ] **Step 7: Run the tests**

Run: `.venv/bin/python -m pytest tests/drivers/test_ornata.py -q`
Expected: all pass, including the three new ones.

Run: `.venv/bin/python -m pytest -q`
Expected: `560 passed`

- [ ] **Step 8: Commit**

```bash
git add src/razerfw/drivers/base.py src/razerfw/drivers/ornata.py tests/drivers/test_ornata.py
git commit -m "Give DFUErase a wall-clock budget instead of the vendor's attempt count

flash.py calls driver.erase() with no outer retry -- program and verify each get
10 attempts, erase gets only the driver's internal ~36 ms. It is the one
unretried command and the one whose failure leaves a device with no image.

The vendor's 36 ms was measured on Windows' HID stack. On ours a DFUExit blocked
EP0 for ~378 ms. The costs are asymmetric: too generous stalls a progress bar,
too small strands a device. 5 s, erase only; program and verify keep the vendor
count so the 618-command walk does not slow down."
```

---

### Task 3: Correct the fake bootloader's `DFUExit` model

The fake answers `DFUExit` with silence by default. Hardware answered `status 0x01` (BUSY) on a **successful** exit. The end-to-end test currently passes against a model we know to be wrong.

**Files:**
- Modify: `tests/fakes/fake_bootloader.py`
- Modify: `tests/core/test_flash_end_to_end.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/core/test_flash_end_to_end.py`:

```python
def test_a_busy_answer_to_dfuexit_is_not_treated_as_a_failure():
    """Observed 2026-08-07: the real bootloader answers DFUExit with status 0x01
    and exits correctly anyway. The RE predicted silence. Anything that gates on
    that byte would report a successful flash as failed and invite a retry that
    erases working firmware."""
    fake = FakeBootloader()
    driver = OrnataDriver(fake, sleep=lambda _s: None)

    reply = driver.exit_bootloader()

    assert fake.exited, "the device was never told to exit"
    assert reply is not None and reply.status == 0x01
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_flash_end_to_end.py -k busy_answer -q`
Expected: FAIL — `assert reply is not None` (the fake returns `None`)

- [ ] **Step 3: Correct the fake**

In `tests/fakes/fake_bootloader.py`, change the `answers_exit` parameter default from `False` to `True`, and change the exit branch (around line 257) to reply BUSY:

```python
        if request.command_id == COMMAND_ID_EXIT:
            self.exited = True
            # ⚠ Observed on hardware 2026-08-07: the real bootloader answers
            # DFUExit with status 0x01 (BUSY) and then exits correctly. The RE
            # predicted silence -- the vendor sets getrepretry = 1 because it
            # does not expect a reply at all. This is the ONE place the fake has
            # been corrected from an observation rather than from the RE, and
            # the divergence is the point: nothing may gate on this byte.
            return self._reply_to(request, status=_STATUS_BUSY) if self.answers_exit else None
```

Update the `answers_exit` docstring/comment where the parameter is declared to say it defaults to the observed behaviour and `False` reproduces the RE's prediction.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_flash_end_to_end.py -q`
Expected: all pass

Run: `.venv/bin/python -m pytest -q`
Expected: `561 passed`

⚠ If any existing test asserted `exit_bootloader() is None`, it encoded the wrong model. Change it to assert the status instead, and note why in the test docstring.

- [ ] **Step 5: Commit**

```bash
git add tests/fakes/fake_bootloader.py tests/core/test_flash_end_to_end.py
git commit -m "Correct the fake bootloader's DFUExit model from the hardware

The fake answered DFUExit with silence, matching the RE. Hardware answered
status 0x01 (BUSY) and exited correctly anyway. The end-to-end test has been
passing against a model we now know is wrong.

First time the fake has been corrected from an observation rather than from
reading the DLL, which is the only kind of correction that makes it more than a
regression harness."
```

---

### Task 4: Give `write_image` an observation hook with per-command durations

**Files:**
- Modify: `src/razerfw/core/flash.py`
- Modify: `tests/core/test_flash.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/core/test_flash.py`:

```python
def test_every_phase_is_recorded_with_its_duration():
    """The first flash MEASURES R2 rather than assuming it. A record that says
    only 'erase ok' answers nothing; the duration is the whole point."""
    clock = _FakeClock(step=0.25)
    driver = RecordingDriver()
    lines = []

    write_image(driver, IMAGE, 0x2000, observe=lines.append, monotonic=clock)

    joined = "\n".join(lines)
    assert "DFUErase" in joined and "ms" in joined
    assert "DFUExit" in joined


def test_the_observer_is_optional():
    """`recover`'s dry run and every existing caller pass nothing."""
    driver = RecordingDriver()
    write_image(driver, IMAGE, 0x2000)
    assert "exit" in driver.kinds()
```

⚠ `RecordingDriver` (top of `tests/core/test_flash.py`) records `calls` as
**tuples** — `("erase", start, end)` — and exposes `kinds()` returning the first
element of each. Use `kinds()`, never string comparison on `calls`.

Add this helper to the same file:

```python
class _FakeClock:
    def __init__(self, step: float) -> None:
        self.step, self.now = step, 0.0

    def __call__(self) -> float:
        self.now += self.step
        return self.now
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -k duration -q`
Expected: FAIL — `TypeError: write_image() got an unexpected keyword argument 'observe'`

- [ ] **Step 3: Add the hook**

In `src/razerfw/core/flash.py`, add imports and a timing helper:

```python
import time


def _noop(_message: str) -> None:
    """Default observer. `recover`'s dry run and the tests pass nothing."""
```

Change the `write_image` signature to:

```python
def write_image(
    driver,
    image: bytes,
    start_address: int,
    *,
    progress: Callable[[int, int], None] | None = None,
    observe: Callable[[str], None] = _noop,
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
```

Add this helper alongside `_with_retries`:

```python
def _timed(action, monotonic):
    """Run `action`, returning (result, elapsed_ms). The ms is the deliverable."""
    started = monotonic()
    result = action()
    return result, (monotonic() - started) * 1000.0
```

Replace the bare erase call with:

```python
    _, erase_ms = _timed(
        lambda: driver.erase(start_address, start_address + len(image)), monotonic
    )
    observe(
        f"DFUErase {start_address:#010x}..{start_address + len(image):#010x} "
        f"-> ok in {erase_ms:.0f} ms"
    )
```

Replace the bare `driver.exit_bootloader()` at the end with:

```python
    _, exit_ms = _timed(driver.exit_bootloader, monotonic)
    observe(f"DFUExit -> returned in {exit_ms:.0f} ms (status is never a gate)")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/flash.py tests/core/test_flash.py
git commit -m "Record every flash phase with its duration

The first flash is the measurement that settles R2, and a record saying only
'erase ok' answers nothing. Optional observer so existing callers are unchanged."
```

---

### Task 5: Log every retry individually

A flash that completes after 40 retries is a different outcome from one that completes after none, and only the record can tell them apart afterwards. Retries are exactly what R2 is about.

**Files:**
- Modify: `src/razerfw/core/flash.py`
- Modify: `tests/core/test_flash.py`

- [ ] **Step 1: Write the failing test**

Add to `tests/core/test_flash.py`:

```python
def test_every_retry_is_recorded_individually():
    """A flash that completes after 40 retries and one that completes after none
    are different outcomes. Summaries hide that; the retry line is the signal R2
    is actually about."""
    driver = RecordingDriver()
    driver.program_failures = 3  # the existing counter on the double
    lines = []

    write_image(driver, IMAGE, 0x2000, observe=lines.append)

    retry_lines = [line for line in lines if "retry" in line.lower()]
    assert len(retry_lines) == 3, f"expected 3 retry lines, got {retry_lines}"
    assert "0x00002000" in retry_lines[0]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -k retry_is_recorded -q`
Expected: FAIL — `expected 3 retry lines, got []`

- [ ] **Step 3: Thread the observer into the retry loop**

In `src/razerfw/core/flash.py`, change `_with_retries` and `_program_with_retries`:

```python
def _with_retries(action, description: str, observe=_noop) -> tuple:
    """Run `action` up to `MAX_CHUNK_ATTEMPTS` times. Returns (result, retries).

    Every failed attempt is reported through `observe` as it happens, not
    summarised afterwards. R2 is a question about how long these commands take
    and how often they need asking twice; a count at the end cannot say which
    chunk struggled or what the device said.
    """
    last: Exception | None = None
    for attempt in range(MAX_CHUNK_ATTEMPTS):
        try:
            return action(), attempt
        except DriverError as exc:
            last = exc
            observe(f"retry {attempt + 1}/{MAX_CHUNK_ATTEMPTS} {description}: {exc}")
    raise _fail(f"{description} failed after {MAX_CHUNK_ATTEMPTS} attempts: {last}")


def _program_with_retries(driver, address: int, payload: bytes, observe=_noop) -> int:
    _, retries = _with_retries(
        lambda: driver.program(address, payload), f"programming {address:#010x}", observe
    )
    return retries
```

Update the two call sites in `write_image` to pass `observe` and to unpack the tuple from the verify call:

```python
        read_back, _retries = _with_retries(
            lambda: driver.verify_region(address, len(payload)),  # noqa: B023
            f"reading back {address:#010x}",
            observe,
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -q`
Expected: all pass

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/flash.py tests/core/test_flash.py
git commit -m "Log every flash retry individually, not as a summary count

A flash that completes after 40 retries is a different outcome from one that
completes after none, and R2 is precisely the question of which happened."
```

---

### Task 6: Summarise the two 309-chunk walks

618 one-line entries is a record nobody reads, and a record nobody reads is not a record.

**Files:**
- Modify: `src/razerfw/core/flash.py`
- Modify: `tests/core/test_flash.py`

- [ ] **Step 1: Write the failing test**

```python
def test_each_walk_ends_with_a_summary_of_command_durations():
    """618 individual lines is a record nobody reads. The summary is what turns
    the run into an answer about R2 rather than a wall of hex."""
    clock = _FakeClock(step=0.002)
    driver = RecordingDriver()
    lines = []

    write_image(driver, IMAGE, 0x2000, observe=lines.append, monotonic=clock)

    joined = "\n".join(lines)
    assert "program walk:" in joined
    assert "verify walk:" in joined
    assert "309 commands" in joined
    assert "min" in joined and "max" in joined and "mean" in joined
    assert "0 retries" in joined
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -k walk_ends_with -q`
Expected: FAIL — `assert 'program walk:' in joined`

- [ ] **Step 3: Add the summary helper and use it**

In `src/razerfw/core/flash.py`:

```python
def _summarise(label: str, durations_ms: list[float], retries: int) -> str:
    """One line per walk: how many, how slow, and how often we had to ask twice."""
    return (
        f"{label}: {len(durations_ms)} commands, "
        f"min {min(durations_ms):.0f} ms, max {max(durations_ms):.0f} ms, "
        f"mean {sum(durations_ms) / len(durations_ms):.0f} ms, {retries} retries"
    )
```

In `write_image`, collect durations and retries in each walk and emit the summary after it. The program walk becomes:

```python
    program_ms: list[float] = []
    program_retries = 0
    for index, (address, payload) in enumerate(chunks, start=1):
        retries, elapsed = _timed(
            lambda: _program_with_retries(driver, address, payload, observe),  # noqa: B023
            monotonic,
        )
        program_ms.append(elapsed)
        program_retries += retries
        if progress is not None:
            progress(index, total)
    observe(_summarise("program walk", program_ms, program_retries))
```

And the verify walk:

```python
    verify_ms: list[float] = []
    verify_retries = 0
    for address, payload in chunks:
        (read_back, retries), elapsed = _timed(
            lambda: _with_retries(  # noqa: B023
                lambda: driver.verify_region(address, len(payload)),  # noqa: B023
                f"reading back {address:#010x}",
                observe,
            ),
            monotonic,
        )
        verify_ms.append(elapsed)
        verify_retries += retries
        if read_back != payload:
            raise _fail(
                f"verify mismatch at {address:#010x}: the device did not store "
                "what we wrote"
            )
    observe(_summarise("verify walk", verify_ms, verify_retries))
```

⚠ Keep the existing comment above the mismatch check — a mismatch is deliberately not retried, and that reasoning must not be lost in the edit.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/flash.py tests/core/test_flash.py
git commit -m "Summarise each 309-chunk walk with duration stats and retry count

618 individual lines is a record nobody reads. Individual retries are still
logged in full; the summary is what makes the run readable as an R2 answer."
```

---

### Task 7: The non-destructive `DFUVerify` pre-flight

`DFUVerify` is a read. Pointing it at the firmware **already on the device**, before the erase, converts "we hope the verify row is right" into "we watched it work" while the image is still intact.

**Files:**
- Modify: `src/razerfw/core/flash.py`
- Modify: `tests/core/test_flash.py`

- [ ] **Step 1: Write the failing test**

```python
def test_the_preflight_reads_the_live_image_before_erasing():
    """DFUVerify is a read. Running it against the firmware already on the device
    costs milliseconds and exercises the third DFU row while the image is still
    intact -- so a broken verify is found BEFORE the erase, not 309 programs
    later when the device has nothing on it."""
    driver = RecordingDriver()
    lines = []

    write_image(driver, IMAGE, 0x2000, observe=lines.append)

    kinds = driver.kinds()
    assert kinds[: kinds.index("erase")] == ["verify"] * 4


def test_a_failed_preflight_aborts_before_the_erase():
    """The abort is the whole value. At the moment of choosing, an unexplained
    failure of a DFU-mode read is a reason to stop, and stopping is free."""
    driver = RecordingDriver()
    driver.verify_failures = 99  # fails every read-back

    with pytest.raises(FlashError, match="pre-flight"):
        write_image(driver, IMAGE, 0x2000)

    assert "erase" not in driver.kinds(), "erased despite a failed pre-flight"
    assert "exit" not in driver.kinds()
```

⚠ `RecordingDriver` has `program_failures` but no verify equivalent. Add one —
in `tests/core/test_flash.py`, add `self.verify_failures = 0` to `__init__` and
put this at the top of `verify_region`:

```python
        if self.verify_failures:
            self.verify_failures -= 1
            raise DriverError("device returned status 0x03")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -k preflight -q`
Expected: FAIL — `assert 0 == 4`

- [ ] **Step 3: Implement the pre-flight**

In `src/razerfw/core/flash.py`, add the constant and function:

```python
#: Offsets from the image start read back before the erase. Four regions rather
#: than the whole image: this is a smoke test of the DFUVerify command, not a
#: dump -- the full read-back happens in the post-program verify walk anyway.
_PREFLIGHT_OFFSETS = (0x0000, 0x1000, 0x3000, 0x4D00)
_PREFLIGHT_LENGTH = 16


def _preflight_verify(driver, start_address: int, image_length: int, observe, monotonic) -> None:
    """Read back regions of the LIVE image, before anything is erased.

    ⚠ **The returned bytes are forensic only and must never be treated as a
    recovery image.** Constraint 3 forbids writing any blob whose sha256 is
    absent from the index, and the firmware currently on the device is not
    indexed and never will be. They go into the observation record as hex; they
    are deliberately not written anywhere that invites the mistake.

    ⚠ **A failure here is not proof the flash would have failed.** `DFUVerify`
    may be defined only after a `DFUProgram` in the same session. The abort is
    still right: at the moment of choosing, an unexplained failure of a DFU-mode
    read is a reason to stop, and stopping is free.
    """
    for offset in _PREFLIGHT_OFFSETS:
        address = start_address + offset
        if offset >= image_length:
            continue
        try:
            data, elapsed = _timed(
                lambda: driver.verify_region(address, _PREFLIGHT_LENGTH),  # noqa: B023
                monotonic,
            )
        except DriverError as exc:
            raise _fail(
                f"DFUVerify pre-flight failed at {address:#010x} ({exc}), so "
                "nothing was erased. The device still holds its original "
                "firmware. This is a finding to take away, not something to "
                "work around in the moment"
            ) from exc
        observe(
            f"pre-flight DFUVerify {address:#010x} -> {data.hex()} in {elapsed:.0f} ms"
        )
```

Call it in `write_image`, immediately before the erase:

```python
    # Before the point of no return. This is the last moment an abort is free.
    _preflight_verify(driver, start_address, len(image), observe, monotonic)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_flash.py -q`
Expected: all pass

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/flash.py tests/core/test_flash.py
git commit -m "Read back the live image over DFUVerify before erasing it

DFUVerify is a read. Pointing it at the firmware already on the device costs
milliseconds inside a run that was happening anyway and exercises the third DFU
row while the image is still intact -- so a broken verify surfaces before the
erase rather than 309 programs later.

The bytes are forensic only. Constraint 3 forbids ever writing them back, so
they go into the record as hex and nowhere that invites the mistake."
```

---

### Task 8: Settle `control_verified` at write time, not from detection

⚠ **This is a live bug, not only a spec item.** `_recover_locked` refuses any
device whose `control_verified` is False. Detection's usbfs sweep is passive, so
a bootloader-mode device **always** arrives False. As it stands, `recover`
refuses the exact device the round-trip proved it would accept — the recovery
path is unreachable in practice.

**Files:**
- Modify: `src/razerfw/core/recover.py`
- Modify: `tests/core/test_recover.py`

- [ ] **Step 1: Write the failing test**

```python
def test_a_usbfs_bootloader_is_verified_over_ep0_rather_than_refused(tmp_path):
    """Detection's usbfs sweep is passive -- it opens nothing -- so a
    bootloader-mode device always arrives control_verified=False. Refusing on
    that basis makes `recover` refuse the very device it exists to rescue, which
    the usbfs round-trip showed it would otherwise accept: the bootloader's
    descriptor declares the same 90-byte control report the application does."""
    bootloader = DetectedDevice(
        vendor_id=0x1532, product_id=0x110E, name="Razer device (no hidraw node)",
        hidraw_path=None, control_verified=False, usbfs=object(),
    )
    kwargs, _state = recover_harness(tmp_path, bus=[bootloader], confirm=False)
    # Stands in for core/access.py's verify_control_interface: one GET_DESCRIPTOR.
    kwargs["verify_interface"] = lambda d: replace(d, control_verified=True)

    result = run_recover(**kwargs)

    assert not result.flashed  # dry run
    assert "guessed" not in result.message


def test_a_bootloader_that_fails_verification_is_still_refused(tmp_path):
    """The check is not being removed, it is being made real. A device whose
    descriptor genuinely does not declare the control report must not be
    written to."""
    bootloader = DetectedDevice(
        vendor_id=0x1532, product_id=0x110E, name="Razer device (no hidraw node)",
        hidraw_path=None, control_verified=False, usbfs=object(),
    )
    kwargs, _state = recover_harness(tmp_path, bus=[bootloader], confirm=False)
    kwargs["verify_interface"] = lambda d: d  # verification did not settle it

    with pytest.raises(RecoverError, match="report descriptor"):
        run_recover(**kwargs)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_recover.py -k usbfs_bootloader -q`
Expected: FAIL — `TypeError: ... unexpected keyword argument 'verify_interface'`

- [ ] **Step 3: Add the injectable verifier**

In `src/razerfw/core/recover.py`, add the module-level default beside the existing `_open_driver`:

```python
def _verify_control_interface(device: DetectedDevice) -> DetectedDevice:
    """Default verifier. Imported lazily to keep this module hardware-free."""
    from razerfw.core.access import verify_control_interface

    return verify_control_interface(device)
```

Add `verify_interface=_verify_control_interface` to the signatures of
`run_recover` and `_recover_locked`, and pass it through.

- [ ] **Step 4: Use it before the refusal**

In `_recover_locked`, replace the existing `control_verified` guard with:

```python
    # Settle the flag before acting on it. Detection's usbfs sweep is
    # deliberately passive -- it opens nothing -- so a bootloader-mode device
    # always arrives False, and refusing on that basis would refuse the very
    # device this command exists to rescue. `verify_control_interface` sends one
    # standard GET_DESCRIPTOR; the usbfs round-trip confirmed the bootloader
    # declares the same 90-byte control report the application does.
    device = verify_interface(device)
    if not device.control_verified:
        raise RecoverError(
            f"{device.usb_id}: its report descriptor does not declare the "
            "standard 90-byte control report, so this is not a control "
            "interface; refusing to write to it"
        )
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_recover.py -q`
Expected: all pass

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add src/razerfw/core/recover.py tests/core/test_recover.py
git commit -m "Verify the bootloader's control interface instead of refusing it

recover refused any device with control_verified=False. Detection's usbfs sweep
is passive, so a bootloader-mode device always arrives False -- meaning recover
refused the exact device it exists to rescue, and the recovery path was
unreachable in practice.

It now settles the flag with one GET_DESCRIPTOR, the same call the round-trip
made. The refusal is not removed, it is made real: a descriptor that genuinely
does not declare the 90-byte control report is still a hard stop."
```

---

### Task 9: Wait for a *flashable* device, not just a present USB ID

The round-trip logged `returned as 1532:02a2 on None` — `wait_for_usb_id` matched the instant the USB device enumerated, ahead of `razerkbd` binding. A post-flash version read needs a node.

**Files:**
- Modify: `src/razerfw/core/bootloader.py`
- Modify: `tests/core/test_bootloader.py`

- [ ] **Step 1: Write the failing test**

```python
def test_waiting_for_a_flashable_device_ignores_one_with_no_node_yet():
    """Observed in the usbfs round-trip: `returned as 1532:02a2 on None`. The USB
    device enumerates before usbhid binds, so a wait on the PID alone returns a
    device nothing can talk to. A post-flash version read needs a node."""
    from razerfw.core.bootloader import wait_for_flashable_device

    states = iter([
        [DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=None, control_verified=False)],
        [DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=None, control_verified=False)],
        [DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=Path("/dev/hidraw9"),
                        control_verified=True)],
    ])

    found = wait_for_flashable_device(
        "1532:02a2", detect=lambda: next(states),
        sleep=lambda _s: None, monotonic=_clock(),
    )

    assert found.hidraw_path == Path("/dev/hidraw9")
    assert found.control_verified


def test_a_usbfs_only_device_never_satisfies_the_flashable_wait():
    """`reachable` would accept a usbfs handle. A version read for this family
    goes over hidraw, so the wait must prove the postcondition it exists for."""
    from razerfw.core.bootloader import BootloaderError, wait_for_flashable_device

    usbfs_only = DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=None,
                                control_verified=False, usbfs=object())

    with pytest.raises(BootloaderError):
        wait_for_flashable_device(
            "1532:02a2", detect=lambda: [usbfs_only],
            sleep=lambda _s: None, monotonic=_clock(), timeout_s=0.5,
        )
```

⚠ `_clock()` is a helper returning a monotonic callable that advances; if `tests/core/test_bootloader.py` already has one, reuse it rather than adding a second.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_bootloader.py -k flashable -q`
Expected: FAIL — `ImportError: cannot import name 'wait_for_flashable_device'`

- [ ] **Step 3: Implement it**

In `src/razerfw/core/bootloader.py`:

```python
def wait_for_flashable_device(
    usb_id: str,
    *,
    detect: Callable[[], Iterable[DetectedDevice]],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_s: float = DEFAULT_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> DetectedDevice:
    """Block until `usb_id` appears **and can actually be talked to**.

    ⚠ Not the same as `wait_for_usb_id`, and the difference cost an observation.
    The usbfs round-trip logged `returned as 1532:02a2 on None`: the USB device
    enumerates roughly half a second before `usbhid`/`razerkbd` bind, so a wait
    on the PID alone hands back a device with no hidraw node. `recover` gets
    away with it today because it only puts `returned.usb_id` in a message.
    Reading a version needs a node.

    Deliberately stricter than `DetectedDevice.reachable`, which a usbfs handle
    satisfies: a version read for this family goes over hidraw. The wait proves
    the postcondition it exists for, rather than one that merely correlates.
    """
    wanted = usb_id.lower()
    return _wait_for(
        lambda device: (
            device.usb_id == wanted
            and device.hidraw_path is not None
            and device.control_verified
        ),
        f"device with USB ID {wanted} and a verified control interface",
        detect=detect, timeout_s=timeout_s, poll_s=poll_s,
        sleep=sleep, monotonic=monotonic,
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_bootloader.py -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/bootloader.py tests/core/test_bootloader.py
git commit -m "Add wait_for_flashable_device: a PID on the bus is not a usable device

The usbfs round-trip logged 'returned as 1532:02a2 on None' -- the USB device
enumerates before usbhid binds, so waiting on the PID alone returns something
nothing can talk to. Harmless while recover only quotes the usb_id; not harmless
once the flash confirms itself with a version read."
```

---

### Task 10: Confirm the flash landed, and record the whole run

**Files:**
- Modify: `src/razerfw/core/recover.py`
- Modify: `tests/core/test_recover.py`

- [ ] **Step 1: Write the failing test**

```python
def test_a_confirmed_flash_writes_a_record_and_confirms_the_new_version(tmp_path):
    """The flash is longer and more dangerous than the round-trip, and more
    likely to lose its terminal. It gets the same flush-to-disk record -- and it
    checks that what it wrote is what the device now reports."""
    kwargs, state = recover_harness(tmp_path, confirm=True)
    result = run_recover(**kwargs)

    assert result.flashed
    record = next(tmp_path.glob("flash-*.md")).read_text()
    assert "DFUErase" in record
    assert "pre-flight DFUVerify" in record
    assert "version after flash" in record


def test_an_unexpected_version_after_a_clean_flash_is_reported_but_not_a_failure(tmp_path):
    """309 programs and 309 verifies that all passed, then a surprising version,
    is a puzzle -- not a brick. The operator must not be pushed toward a
    destructive retry."""
    kwargs, state = recover_harness(tmp_path, confirm=True, version_after="1.99.99")
    result = run_recover(**kwargs)

    assert result.flashed
    assert "unexpected" in result.message.lower()
```

⚠ `recover_harness` must inject `read_version` and a `record_path`/`cache_dir` under `tmp_path`. Extend the existing harness in `tests/core/test_recover.py` rather than writing a second one.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/core/test_recover.py -k writes_a_record -q`
Expected: FAIL — `StopIteration` from `next(tmp_path.glob("flash-*.md"))`

- [ ] **Step 3: Wire the record and the confirmation into `recover`**

In `src/razerfw/core/recover.py`, add imports:

```python
from datetime import datetime

from razerfw.core.bootloader import wait_for_flashable_device
from razerfw.core.record import Recorder
```

Add `read_version` and `record_path` parameters to `run_recover` and `_recover_locked`, defaulting to `None`. In `_recover_locked`, immediately before `stopped_daemon = stop()`:

```python
    # Timestamped so a second run cannot overwrite the first, and opened before
    # the erase so a flash that dies at the point of no return still leaves the
    # operator everything known up to it.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    record = Recorder(record_path or cache_dir / f"flash-{stamp}.md")
    record.note(f"target {entry.usb_id} on {device.hidraw_path or device.usbfs}")
    record.note(f"image {len(image)} bytes, sha256 {blob.sha256.lower()}, verified on disk")
```

Pass `observe=record.note` to `write_image`:

```python
        write_image(driver, image, blob.start_address, progress=progress, observe=record.note)
```

Replace the `returned = wait(...)` line and the result construction with:

```python
    returned = wait(entry.usb_id, detect=detect)
    record.note(f"returned as {returned.usb_id}")

    version_note = ""
    if read_version is not None:
        try:
            reachable = wait_for_flashable_device(entry.usb_id, detect=detect)
            version = read_version(reachable, entry)
            record.note(f"version after flash: {version}")
            if str(version) not in (release.version, str(release.version)):
                version_note = (
                    f"; WARNING: unexpected version after a clean flash: read "
                    f"{version}, expected {release.version}. Every chunk "
                    "programmed and verified, so this is a puzzle rather than a "
                    "brick -- do NOT retry the flash on the strength of it"
                )
        except Exception as exc:  # noqa: BLE001 - a failed confirmation is not a failed flash
            record.note(f"version after flash could not be read: {exc}")

    return RecoverResult(
        device, entry, reported_usb_id, flashed=True,
        message=(
            f"wrote {len(image)} bytes; device returned as {returned.usb_id}"
            f"{restart_warning}{version_note}"
        ),
    )
```

⚠ Note the known truncation: razerfw reads two version bytes, so a device on `2.01.00` reads back as `2.1`. The comparison must not treat that as a mismatch — compare on major and minor only if the index version has a patch component. If the existing `Version` comparison already handles this, use it rather than hand-rolling string comparison.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/core/test_recover.py -q`
Expected: all pass

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/core/recover.py tests/core/test_recover.py
git commit -m "Record the flash to disk and confirm the version it wrote

Same flush-to-disk record the round-trip has, opened before the erase so a flash
that dies at the point of no return still leaves everything known up to it.

An unexpected version after 309 clean programs and 309 clean verifies is
reported loudly but is not a failure: it is a puzzle, and the operator must not
be pushed toward a destructive retry by the exit code."
```

---

### Task 11: Rename `--confirm` to `--confirm-flash`

`roundtrip` guards a *reversible* operation with `--confirm-bootloader-entry`. `update --confirm` — the genuinely destructive one — has the least distinctive flag in the CLI. That is backwards.

**Files:**
- Modify: `src/razerfw/cli/main.py`
- Modify: `tests/cli/test_main.py`

- [ ] **Step 1: Write the failing test**

```python
def test_the_old_confirm_flag_is_rejected_and_names_its_replacement():
    """Removed rather than aliased. A stale invocation from muscle memory or a
    copy-pasted note must fail loudly rather than erase something."""
    result = run_cli(["update", "--confirm", "--allow-untested"])
    assert result.exit_code != 0
    assert "--confirm-flash" in result.stderr
    assert "erases" in result.stderr.lower()


def test_confirm_flash_is_what_actually_writes():
    result = run_cli(["update", "--confirm-flash", "--allow-untested"])
    assert "--confirm-flash" not in result.stderr


def test_recover_takes_the_same_flag():
    result = run_cli(["recover", "--confirm", "--allow-untested"])
    assert result.exit_code != 0
    assert "--confirm-flash" in result.stderr
```

⚠ Use whatever CLI invocation helper `tests/cli/test_main.py` already has instead of inventing `run_cli`; if there is none, invoke `razerfw.cli.main.main(argv)` directly and capture with pytest's `capsys`.

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py -k confirm -q`
Expected: FAIL — the old flag is accepted

- [ ] **Step 3: Change the parsers**

In `src/razerfw/cli/main.py`, for **both** `update_parser` and `recover_parser`, replace the `--confirm` argument with:

```python
    update_parser.add_argument(
        "--confirm-flash", action="store_true",
        help="actually write firmware. Without this the command is a dry run.",
    )
```

(and the same for `recover_parser`). Then add a rejection for the old flag before parsing, in `main`:

```python
    # Removed, not aliased. The flag for an irreversible act must be impossible
    # to reach by fat-fingering a shorter one, and a stale invocation from
    # muscle memory or a copy-pasted note has to fail loudly rather than erase
    # something. `roundtrip` guards a *reversible* operation more carefully than
    # this command used to.
    if "--confirm" in argv:
        print(
            "error: unrecognized argument '--confirm'.\n"
            "  Did you mean --confirm-flash? It erases the device.",
            file=sys.stderr,
        )
        return 2
```

Update every `args.confirm` reference in `_update` and `_recover` to `args.confirm_flash`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py -q`
Expected: all pass

Run: `.venv/bin/python -m pytest -q`
Expected: all pass

- [ ] **Step 5: Commit**

```bash
git add src/razerfw/cli/main.py tests/cli/test_main.py
git commit -m "Rename --confirm to --confirm-flash; remove the old flag, do not alias it

roundtrip guards a reversible operation with --confirm-bootloader-entry, chosen
to share no prefix with anything shorter. update --confirm -- the genuinely
destructive command -- had the least distinctive flag in the CLI.

Removed rather than aliased on purpose: a stale invocation must fail loudly
rather than erase something."
```

---

### Task 12: Update the documents read under stress

The flag rename makes the abort plan, the runbook and CLAUDE.md briefly wrong. Those are read during incidents.

**Files:**
- Modify: `docs/ornata-abort-plan.md`
- Modify: `docs/ornata-d2-runbook.md`
- Modify: `CLAUDE.md`
- Modify: `src/razerfw/core/flash.py` (the `_RECOVERY_HINT` string)

- [ ] **Step 1: Find every occurrence**

```bash
grep -rn -- "--confirm\b" docs/ CLAUDE.md src/ README.md 2>/dev/null
```

- [ ] **Step 2: Replace each with `--confirm-flash`**

Including `_RECOVERY_HINT` in `src/razerfw/core/flash.py`, which currently says "Re-run `razerfw recover`" — make it name the flag explicitly, since it is read at the worst possible moment.

- [ ] **Step 3: Add the stage 5 changes to CLAUDE.md's write-path section**

Record: the erase budget divergence and why; the DFUVerify pre-flight and that its bytes are forensic only; `wait_for_flashable_device` and the race it fixes; that the fake bootloader's `DFUExit` model has been corrected from hardware.

- [ ] **Step 4: Verify nothing stale remains**

```bash
grep -rn -- "--confirm\b" docs/ CLAUDE.md src/ | grep -v "confirm-flash\|confirm-bootloader-entry"
```

Expected: no output.

- [ ] **Step 5: Run the full suite and commit**

```bash
.venv/bin/python -m pytest -q
git add -A
git commit -m "Update the incident docs for --confirm-flash and stage 5

The abort plan and the runbook are read under stress. A flag rename that leaves
them wrong is worse than no rename."
```

---

## Definition of done

- [ ] All tests pass with no hardware attached.
- [ ] `grep -rn -- "--confirm\b" docs/ CLAUDE.md src/ | grep -v confirm-flash | grep -v confirm-bootloader-entry` returns nothing **that is a stale invocation or a user-facing string**. As written this grep is unachievable and should not be run literally: it also matches `cli/main.py`'s rejection message and comments (which must keep saying `--confirm` — that is the string being rejected), this plan's own record of Task 11's rename, and the design specs' historical record of what was decided. Those are correct and must not be edited to satisfy the grep. Everything else — actual commands an operator would type, and strings razerfw prints — must not survive.
- [ ] `_ERASE_BUDGET_S` is a module constant with the divergence documented at its definition.
- [ ] The pre-flight cannot be skipped by any flag.
- [ ] `recover` verifies a usbfs bootloader's interface rather than refusing it — without this the recovery path is unreachable and the flash has no net.
- [ ] The record is opened before the erase — asserted by a test, not by inspection.
- [ ] Nothing in this plan has been run against hardware. **D3 remains untaken.**
