"""The write sequence: erase, program every chunk, verify every chunk, exit.

Mirrors the order Razer's `CustomerFWU2Point5` drives its background workers in
(`docs/re/ornata-v3-x-updater.md`, "The managed call order"). It takes a driver
rather than a transport, so the sequence is testable against a recording double
and the protocol details stay in `drivers/ornata.py`.

**Failure leaves the device in the bootloader, deliberately.** Every error path
here declines to call `exit_bootloader`. A device sitting in its bootloader is
reachable by `razerfw recover`; a device that was told to jump to a
half-written image is not. Razer's own updater does the same thing by
accident -- it pops a retry dialog and does nothing else -- and it is the right
behaviour for the wrong reason.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from razerfw.core.bootloader import iter_chunks
from razerfw.drivers.base import DriverError

#: Per-chunk attempts, matching `MAX_RETRY` in the 2025 updater. The 2022 mouse
#: build had no retry at all and aborted on the first failure.
#:
#: It applies to **both** the program walk and the verify walk, as it does in
#: `backgroundWorkerProgramFW` and `backgroundWorkerVerify`. Retrying only the
#: programs would fail a whole flash on one slow read-back, at the point where
#: the image on the device is already complete and correct.
MAX_CHUNK_ATTEMPTS = 10

#: Offsets from the image start read back before the erase. Four regions rather
#: than the whole image: this is a smoke test of the DFUVerify command, not a
#: dump -- the full read-back happens in the post-program verify walk anyway.
_PREFLIGHT_OFFSETS = (0x0000, 0x1000, 0x3000, 0x4D00)
_PREFLIGHT_LENGTH = 16

#: Appended to every failure raised from here. The single most useful thing an
#: operator can be told at this moment is that the device is not lost.
_RECOVERY_HINT = (
    "the device has been left in bootloader mode on purpose -- it was not told "
    "to start a half-written image. Re-run `razerfw recover 1532:110e "
    "--confirm-flash` to drive it again."
)


class FlashError(Exception):
    """Raised when the write sequence fails. The device stays in bootloader mode."""


def _fail(reason: str) -> FlashError:
    return FlashError(f"{reason}. {_RECOVERY_HINT}")


def _noop(_message: str) -> None:
    """Default observer. `recover`'s dry run and the tests pass nothing."""


def _observe_safely(observe: Callable[[str], None], message: str) -> None:
    """Call `observe(message)`, swallowing anything it raises.

    The observer is diagnostic; the flash is the operation. A diagnostic that
    can abort the operation it is describing is backwards -- and this is not
    hypothetical: `Recorder.note` (the real `observe` in production) ends in
    `print(..., flush=True)`, and `Recorder` exists precisely because a flash
    may lose the terminal it was started from. `print` to a closed terminal
    raises `BrokenPipeError`. Without this guard, that exception would
    propagate out of `_with_retries` from inside an `except DriverError`
    handler for an attempt that might have gone on to succeed -- killing a
    recoverable flash, and doing it without the `_fail`/`_RECOVERY_HINT`
    wrapping, so the operator sees a raw traceback instead of "re-run
    `razerfw recover`".

    Deliberately `except Exception`, not narrower: there is no exception from
    a logger that should be allowed to stop a flash mid-write. Deliberately
    not `BaseException`: a `KeyboardInterrupt` must still stop things.
    Deliberately silent on failure -- reporting the swallowed error would mean
    logging or printing again, which is the very thing that may be broken.
    Losing the record is the correct trade against losing the flash.
    """
    try:
        observe(message)
    except Exception:
        pass


def _timed(action, monotonic):
    """Run `action`, returning (result, elapsed_ms). The ms is the deliverable."""
    started = monotonic()
    result = action()
    return result, (monotonic() - started) * 1000.0


def _summarise(label: str, durations_ms: list[float], retries: int) -> str:
    """One line per walk: how many, how slow, and how often we had to ask twice.

    Individual retry lines (from `_with_retries`) say which chunk struggled;
    this says whether the walk as a whole was healthy -- the shape R2 actually
    needs, rather than 309 lines nobody reads.

    ⚠ **Must tolerate an empty `durations_ms`.** A completed walk can never
    produce one -- `write_image` refuses an empty image before either walk
    runs -- but a walk that fails on its *first* chunk produces exactly one:
    `write_image` emits a partial summary before re-raising, precisely so a
    mid-walk failure does not discard every duration collected so far, and if
    that failure lands on chunk 1 there is nothing to summarise yet. Without
    this guard, `min`/`max`/the mean division would raise `ValueError` from
    *inside* that failure path, masking the real error with a confusing one at
    the worst possible moment.
    """
    if not durations_ms:
        return f"{label}: 0 commands, {retries} retries"
    return (
        f"{label}: {len(durations_ms)} commands, "
        f"min {min(durations_ms):.0f} ms, max {max(durations_ms):.0f} ms, "
        f"mean {sum(durations_ms) / len(durations_ms):.0f} ms, {retries} retries"
    )


def _preflight_verify(
    driver,
    start_address: int,
    image_length: int,
    observe: Callable[[str], None],
    monotonic: Callable[[], float],
) -> None:
    """Read a handful of regions of the firmware already on the device, before
    anything is erased.

    `DFUVerify` is a read. Pointing it at the live image exercises the command
    while there is still an image to read, and costs milliseconds inside a run
    that was happening anyway -- this is one of only three DFU commands that
    had never been sent to hardware at all.

    ⚠ **The returned bytes are forensic only and must never be treated as a
    recovery image.** Constraint 3 forbids writing any blob whose sha256 is
    absent from the index, and the firmware currently on the device is not
    indexed and never will be. They go into the observation record as hex;
    they are deliberately not written anywhere that invites the mistake.

    ⚠ **A failure here does not abort the flash, on purpose.** The plan this
    was built from called for exactly that -- reasoned from
    `docs/re/ornata-v3-x-updater.md`'s uncertainty over whether `DFUVerify` is
    even defined before any `DFUProgram` in the same session, which is the
    state the pre-flight always runs in. **The first real flash (2026-08-08)
    settled that worry**: all four pre-flight reads succeeded, in 5 ms each,
    with real flash contents, before anything was erased. The policy of not
    aborting stands anyway, now on general grounds rather than that specific
    fear -- this call is forensic (see above), and a diagnostic able to abort
    the operation it is describing is backwards, the same reasoning behind
    `_observe_safely`. A failure here is recorded as a finding, not treated as
    a verdict, and the sequence proceeds to the erase regardless.

    ⚠ **Coverage, corrected 2026-08-08.** `tests/fakes/fake_bootloader.py`
    used to fail every `DFUVerify` for which nothing had been erased yet --
    exactly the state above -- an RE-derived guess that turned out to be
    wrong, since real pre-erase reads succeed. Every end-to-end test that
    reached `write_image` therefore used to exercise only the failure branch
    above, leaving the success branch (four clean reads and a `data.hex()`
    line) covered only at the unit level, against `RecordingDriver`. Now that
    the fake matches hardware, the end-to-end suite
    (`tests/core/test_flash_end_to_end.py`) exercises the success branch too;
    the unit-level test in `tests/core/test_flash.py` that sets
    `RecordingDriver.verify_failures` is what keeps the failure branch covered
    explicitly, rather than losing that case.
    """
    for offset in _PREFLIGHT_OFFSETS:
        if offset + _PREFLIGHT_LENGTH > image_length:
            continue
        address = start_address + offset
        try:
            data, elapsed_ms = _timed(
                lambda: driver.verify_region(address, _PREFLIGHT_LENGTH),  # noqa: B023
                monotonic,
            )
        except DriverError as exc:
            _observe_safely(
                observe,
                f"pre-flight DFUVerify {address:#010x} -> FINDING, not a verdict: "
                f"failed ({exc}) -- DFUVerify may be undefined before any "
                "DFUProgram in this session; continuing to the erase",
            )
            continue
        _observe_safely(
            observe,
            f"pre-flight DFUVerify {address:#010x} -> {data.hex()} in {elapsed_ms:.0f} ms",
        )


def write_image(
    driver,
    image: bytes,
    start_address: int,
    *,
    progress: Callable[[int, int], None] | None = None,
    observe: Callable[[str], None] = _noop,
    # Deliberately a *different* clock from `OrnataDriver._monotonic`, which
    # times the 5 s DFUErase retry deadline and is behaviour-affecting. This
    # one is observation-only -- it exists to produce the record above, not to
    # gate anything -- so collapsing the two would couple the erase timeout to
    # how the flash is reported.
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """Erase, program, verify and exit. Raises `FlashError` without exiting."""
    if not image:
        raise ValueError("refusing to flash an empty image")

    chunks = list(iter_chunks(image, start_address))
    total = len(chunks)

    # The last read before the point of no return: the image is still intact
    # here, and after the erase there is nothing left to read it from.
    _preflight_verify(driver, start_address, len(image), observe, monotonic)

    # Not `_timed`: erase is the single command this module exists to
    # instrument for R2, and it is also the one command called directly
    # rather than through `_with_retries` -- so a failure here raises straight
    # out of `driver.erase`, and `_timed`'s `action()` would never return to
    # its own `(monotonic() - started) * 1000.0` line. Without the `except`
    # below, a failing erase would leave the record showing the four
    # pre-flight lines and then nothing -- no duration at all for the one
    # command whose timing this stage exists to measure, on exactly the run
    # (a real erase failure) where that number matters most.
    erase_started = monotonic()
    try:
        driver.erase(start_address, start_address + len(image))
    except Exception as exc:  # noqa: BLE001 - record duration + failure, then propagate unchanged
        erase_ms = (monotonic() - erase_started) * 1000.0
        _observe_safely(
            observe,
            f"DFUErase {start_address:#010x}..{start_address + len(image):#010x} "
            f"-> FAILED after {erase_ms:.0f} ms: {exc}",
        )
        raise
    erase_ms = (monotonic() - erase_started) * 1000.0
    _observe_safely(
        observe,
        f"DFUErase {start_address:#010x}..{start_address + len(image):#010x} "
        f"-> ok in {erase_ms:.0f} ms",
    )

    program_ms: list[float] = []
    program_retries = 0
    # A mid-walk failure (a chunk exhausting its retries) is a plausible first-
    # flash outcome, and it is exactly where R2 evidence matters. Without this
    # `try`, the durations for every chunk that *did* complete before the
    # failure are computed, held in `program_ms`, and then discarded when the
    # exception unwinds past the summary line below -- the record would show
    # the failing chunk's retry lines and nothing about how far the walk got
    # or how it was performing up to that point.
    try:
        for index, (address, payload) in enumerate(chunks, start=1):
            retries, elapsed = _timed(
                lambda: _program_with_retries(driver, address, payload, observe),  # noqa: B023
                monotonic,
            )
            program_ms.append(elapsed)
            program_retries += retries
            if progress is not None:
                progress(index, total)
    except Exception:  # noqa: BLE001 - emit what was collected, then propagate unchanged
        _observe_safely(
            observe,
            _summarise("program walk (PARTIAL -- stopped early)", program_ms, program_retries),
        )
        raise
    _observe_safely(observe, _summarise("program walk", program_ms, program_retries))

    verify_ms: list[float] = []
    verify_retries = 0
    # Same reasoning as the program walk above -- including for a *mismatch*
    # (raised directly below, not via a retry exhaustion), since the point of
    # the partial summary is "how far did the walk get and how was it
    # performing", which a mismatch answers just as much as a retry failure.
    try:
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
            # A *mismatch* is not retried, unlike a failed read-back. The vendor
            # draws the same line: it retries `VerifyFW` on a bad status, then does
            # a byte-for-byte compare whose result is final. A device that answered
            # cleanly and returned the wrong bytes has told us something, and asking
            # again would only launder it.
            if read_back != payload:
                raise _fail(
                    f"verify mismatch at {address:#010x}: the device did not store "
                    "what we wrote"
                )
    except Exception:  # noqa: BLE001 - emit what was collected, then propagate unchanged
        _observe_safely(
            observe,
            _summarise("verify walk (PARTIAL -- stopped early)", verify_ms, verify_retries),
        )
        raise
    _observe_safely(observe, _summarise("verify walk", verify_ms, verify_retries))

    _, exit_ms = _timed(driver.exit_bootloader, monotonic)
    _observe_safely(observe, f"DFUExit -> returned in {exit_ms:.0f} ms (status is never a gate)")


def _program_with_retries(driver, address: int, payload: bytes, observe=_noop) -> int:
    _, retries = _with_retries(
        lambda: driver.program(address, payload), f"programming {address:#010x}", observe
    )
    return retries


def _with_retries(action, description: str, observe=_noop) -> tuple[Any, int]:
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
            _observe_safely(
                observe, f"retry {attempt + 1}/{MAX_CHUNK_ATTEMPTS} {description}: {exc}"
            )
    raise _fail(f"{description} failed after {MAX_CHUNK_ATTEMPTS} attempts: {last}")
