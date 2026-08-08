"""The erase -> program -> verify -> exit sequence, against a recording driver.

These tests pin the *order and content* of the write sequence. They cannot
validate the protocol itself -- that comes from static RE of Razer's DLL and has
never been seen on a wire.
"""

import re

import pytest

from razerfw.core.flash import FlashError, write_image
from razerfw.drivers.base import DriverError
from razerfw.drivers.ornata import PACKET_LENGTH

START = 0x00002000

#: A full-size image, matching the real Ornata blob length used throughout this
#: file (309 chunks: 308 full 64-byte chunks + one 24-byte tail).
IMAGE = bytes(19_736)


class _FakeClock:
    def __init__(self, step: float) -> None:
        self.step, self.now = step, 0.0

    def __call__(self) -> float:
        self.now += self.step
        return self.now


class _VariableClock:
    """Like `_FakeClock`, but cycles through distinct durations instead of a
    single fixed step.

    `_timed` reads the clock exactly twice per command, back to back, with
    nothing else calling it in between. So: the clock's *odd* calls (the
    "start" reading of each `_timed`) advance by nothing, and its *even*
    calls (the "end" reading) advance by the next value from `durations_ms`,
    cycled. That makes the n-th `_timed` call's elapsed time exactly
    `durations_ms[(n - 1) % len(durations_ms)]` ms -- deterministic and
    traceable, unlike a fixed-step clock where every command is identical and
    min/max/mean collapse to one number.
    """

    def __init__(self, durations_ms: list[float]) -> None:
        self._durations_ms = durations_ms
        self._reads = 0
        self.now = 0.0

    def __call__(self) -> float:
        self._reads += 1
        if self._reads % 2 == 0:
            index = (self._reads // 2 - 1) % len(self._durations_ms)
            self.now += self._durations_ms[index] / 1000.0
        return self.now


class RecordingDriver:
    """Accepts the whole sequence and remembers it. Programs are stored so
    verify can answer from them, which is what a working device would do."""

    def __init__(self):
        self.calls = []
        self.memory = {}
        self.program_failures = 0
        self.verify_failures = 0
        self.corrupt_at = None
        #: Unlike `program_failures`/`verify_failures`, this isn't a retry
        #: counter -- `erase` is called directly, with no `_with_retries`
        #: wrapper, so there is nothing to retry through. Set to an exception
        #: instance to make the one and only `erase()` call raise it.
        self.erase_error: Exception | None = None

    def erase(self, start, end):
        if self.erase_error is not None:
            self.calls.append(("erase-failed", start, end))
            raise self.erase_error
        self.calls.append(("erase", start, end))
        self.memory.clear()

    def program(self, address, chunk):
        if self.program_failures:
            self.program_failures -= 1
            raise DriverError("device returned status 0x03")
        self.calls.append(("program", address, len(chunk)))
        self.memory[address] = chunk

    def verify_region(self, address, length):
        if self.verify_failures:
            self.verify_failures -= 1
            raise DriverError("device returned status 0x03")
        self.calls.append(("verify", address, length))
        stored = self.memory.get(address, b"\xff" * length)
        if self.corrupt_at == address:
            return bytes(length)
        return stored[:length]

    def exit_bootloader(self):
        self.calls.append(("exit",))

    def kinds(self):
        return [c[0] for c in self.calls]


def test_erases_the_exact_span_of_the_image():
    driver = RecordingDriver()
    write_image(driver, bytes(19_736), START)
    erase_index = driver.kinds().index("erase")
    assert driver.calls[erase_index] == ("erase", 0x00002000, 0x00006D18)


def test_runs_the_documented_phase_order():
    """A 128-byte image is only ever within reach of one pre-flight offset
    (`0x0000`; the next, `0x1000` = 4096, is past the end of the image), so
    exactly one `DFUVerify` precedes the erase."""
    driver = RecordingDriver()
    write_image(driver, bytes(128), START)
    assert driver.kinds() == [
        "verify",
        "erase",
        "program", "program",
        "verify", "verify",
        "exit",
    ]


def test_programs_every_chunk_of_the_real_image():
    """Not just `count("verify") == 309`: the full-size image also puts all
    four pre-flight offsets in range (see `_PREFLIGHT_OFFSETS`), so the raw
    "verify" count is 313, not 309. Split on the erase so the program-walk and
    verify-walk counts stay pinned at their real, chunk-derived value instead
    of quietly absorbing the pre-flight into the same number."""
    driver = RecordingDriver()
    write_image(driver, bytes(19_736), START)
    kinds = driver.kinds()
    erase_index = kinds.index("erase")
    assert kinds[:erase_index] == ["verify"] * 4
    assert kinds[erase_index:].count("program") == 309
    assert kinds[erase_index:].count("verify") == 309


def test_writes_the_image_bytes_faithfully():
    image = bytes((i * 13) % 256 for i in range(300))
    driver = RecordingDriver()
    write_image(driver, image, START)
    assert b"".join(driver.memory[a] for a in sorted(driver.memory)) == image


def test_exits_the_bootloader_last():
    driver = RecordingDriver()
    write_image(driver, bytes(64), START)
    assert driver.calls[-1] == ("exit",)


#: Deliberately not all-zero: the corruption double returns zeros, so an
#: all-zero image would make a "corrupted" read-back identical to the expected
#: one and the mismatch tests could never fail.
NONZERO_128 = bytes((i % 255) + 1 for i in range(128))


def test_a_verify_mismatch_does_not_exit_the_bootloader():
    """The whole point. Exiting to a bad image is how a device becomes
    unusable; staying in the bootloader is recoverable, because `recover` can
    drive it again. On failure we must leave the device where help can reach
    it."""
    driver = RecordingDriver()
    driver.corrupt_at = 0x00002040
    with pytest.raises(FlashError):
        write_image(driver, NONZERO_128, START)
    assert "exit" not in driver.kinds()


def test_a_verify_mismatch_names_recover_in_the_message():
    driver = RecordingDriver()
    driver.corrupt_at = START
    with pytest.raises(FlashError, match="recover"):
        write_image(driver, NONZERO_128[:64], START)


def test_retries_a_failing_program_chunk():
    """The 2025 updater retries each chunk up to 10 times; the 2022 mouse one
    aborted on the first failure. A transient failure must not end the flash."""
    driver = RecordingDriver()
    driver.program_failures = 3
    write_image(driver, bytes(64), START)
    assert driver.kinds().count("program") == 1


def test_gives_up_after_the_retry_budget_and_does_not_exit():
    driver = RecordingDriver()
    driver.program_failures = 99
    with pytest.raises(FlashError, match="recover"):
        write_image(driver, bytes(64), START)
    assert "exit" not in driver.kinds()


def test_reports_progress_per_chunk():
    driver = RecordingDriver()
    seen = []
    write_image(driver, bytes(19_736), START, progress=lambda done, total: seen.append((done, total)))
    assert seen[0] == (1, 309)
    assert seen[-1] == (309, 309)


def test_refuses_an_empty_image():
    """An empty image would erase the span and write nothing -- the one way to
    turn a working device into a blank one without any command failing."""
    with pytest.raises(ValueError, match="empty"):
        write_image(RecordingDriver(), b"", START)


def test_every_phase_is_recorded_with_its_duration():
    """The first flash MEASURES R2 rather than assuming it. A record that says
    only 'erase ok' answers nothing; the duration is the whole point.

    `_FakeClock(step=0.25)` advances 0.25 s on every read; `_timed` reads it
    twice per call, so each recorded phase spans exactly 250 ms. Pinning that
    number (not just the presence of "ms") is deliberate -- a template string
    formatted around a duration that was never actually measured would still
    contain "ms", and would pass a looser assertion."""
    clock = _FakeClock(step=0.25)
    driver = RecordingDriver()
    lines = []

    write_image(driver, IMAGE, START, observe=lines.append, monotonic=clock)

    joined = "\n".join(lines)
    assert "DFUErase" in joined and "DFUExit" in joined
    assert re.search(r"DFUErase .* -> ok in 250 ms", joined)
    assert re.search(r"DFUExit -> returned in 250 ms", joined)


def test_a_failing_erase_still_records_its_duration():
    """DFUErase is the single command this stage exists to instrument for R2,
    and its own failure is the one case that used to leave no timing at all:
    `driver.erase(...)` is called directly (not through `_with_retries`), so
    when it raised, the `_timed(...)`-then-observe line right after it was
    never reached -- the record showed the pre-flight lines and then nothing.
    That is backwards: a failed erase, on a real device, is exactly the run
    where the duration is most valuable."""
    clock = _FakeClock(step=0.25)
    driver = RecordingDriver()
    driver.erase_error = DriverError("device returned status 0x03")
    lines = []

    with pytest.raises(DriverError, match="status 0x03"):
        write_image(driver, IMAGE, START, observe=lines.append, monotonic=clock)

    joined = "\n".join(lines)
    assert "DFUErase" in joined
    assert re.search(r"DFUErase .* -> FAILED after 250 ms", joined)
    assert "status 0x03" in joined
    # Nothing past the erase ever ran.
    assert "program" not in driver.kinds() and "exit" not in driver.kinds()


def test_the_observer_is_optional():
    """`recover`'s dry run and every existing caller pass nothing."""
    driver = RecordingDriver()
    write_image(driver, IMAGE, START)
    assert "exit" in driver.kinds()


def test_every_retry_is_recorded_individually():
    """A flash that completes after 40 retries and one that completes after none
    are different outcomes. Summaries hide that; the retry line is the signal R2
    is actually about."""
    driver = RecordingDriver()
    driver.program_failures = 3  # the existing counter on the double
    lines = []

    write_image(driver, IMAGE, START, observe=lines.append)

    retry_lines = [line for line in lines if "retry" in line.lower()]
    assert len(retry_lines) == 3, f"expected 3 retry lines, got {retry_lines}"
    assert "0x00002000" in retry_lines[0]


class _FailsAtAddress(RecordingDriver):
    """Like `RecordingDriver`, but one specific chunk's `program()` always
    fails -- every attempt, not just a limited number of them -- so it
    exhausts the retry budget deterministically regardless of
    `MAX_CHUNK_ATTEMPTS`, unlike `program_failures` (a countdown that, set
    high enough to exhaust one chunk's retries, exhausts it on the *first*
    chunk rather than partway through the walk)."""

    def __init__(self, fail_address):
        super().__init__()
        self.fail_address = fail_address

    def program(self, address, chunk):
        if address == self.fail_address:
            raise DriverError("device returned status 0x03")
        super().program(address, chunk)


def test_a_mid_program_failure_still_summarises_the_chunks_that_completed():
    """Before this fix, a chunk exhausting its retries discarded every
    duration already collected for the chunks before it -- the record showed
    only the failing chunk's retry lines and nothing about how far the walk
    got or how it was performing. A mid-walk failure is a highly plausible
    first-flash outcome, and it is exactly where R2 evidence matters most."""
    driver = _FailsAtAddress(fail_address=START + 4 * PACKET_LENGTH)
    lines = []

    with pytest.raises(FlashError):
        write_image(driver, IMAGE, START, observe=lines.append)

    joined = "\n".join(lines)
    assert re.search(r"program walk \(PARTIAL[^)]*\): 4 commands", joined)
    # The walk never reached the verify phase.
    assert "verify walk" not in joined


def test_a_program_failure_on_the_first_chunk_still_emits_a_partial_summary():
    """`_summarise` must tolerate zero completed chunks -- a walk that fails on
    chunk 1 collects no durations at all, and an unguarded min()/max() would
    raise `ValueError` from *inside* the failure path, masking the real error
    with a confusing one at the worst possible moment."""
    driver = _FailsAtAddress(fail_address=START)
    lines = []

    with pytest.raises(FlashError):
        write_image(driver, IMAGE, START, observe=lines.append)

    joined = "\n".join(lines)
    assert "program walk (PARTIAL -- stopped early): 0 commands" in joined


def test_a_mid_verify_mismatch_still_summarises_the_chunks_verified_so_far():
    """Same reasoning as the program-walk tests above, for a verify *mismatch*
    -- raised directly, not via retry exhaustion -- to prove the partial
    summary covers both ways a walk can stop early.

    Needs a non-zero image: `RecordingDriver.corrupt_at` makes the read-back
    all zero bytes, which is indistinguishable from the real payload against
    the module's usual all-zero `IMAGE` fixture -- no mismatch would ever be
    detected."""
    nonzero_image = bytes((i * 31) % 256 for i in range(19_736))
    driver = RecordingDriver()
    driver.corrupt_at = START + 4 * PACKET_LENGTH
    lines = []

    with pytest.raises(FlashError, match="mismatch"):
        write_image(driver, nonzero_image, START, observe=lines.append)

    joined = "\n".join(lines)
    # The program walk ran to completion before the verify walk started.
    assert re.search(r"program walk: 309 commands", joined)
    assert re.search(r"verify walk \(PARTIAL[^)]*\): 5 commands", joined)


def test_each_walk_ends_with_a_summary_of_command_durations():
    """618 individual lines is a record nobody reads. The summary is what turns
    the run into an answer about R2 rather than a wall of hex.

    `_VariableClock([1, 2, 3])` cycles three distinct millisecond durations.
    309 is an exact multiple of the cycle length (309 = 3 x 103), so *any*
    309-long contiguous stretch of the cycle -- and the program and verify
    walks are two such stretches, at different phases -- contains exactly 103
    of each of 1, 2 and 3 ms, regardless of where the stretch starts. That
    pins genuinely distinct min/max/mean (1, 3 and 2 ms) instead of the single
    repeated value a fixed-step clock produces, so this test can actually
    fail if `_summarise` computes the wrong statistic from the wrong list.
    """
    clock = _VariableClock([1, 2, 3])
    driver = RecordingDriver()
    lines = []

    write_image(driver, IMAGE, START, observe=lines.append, monotonic=clock)

    joined = "\n".join(lines)
    assert (
        "program walk: 309 commands, min 1 ms, max 3 ms, mean 2 ms, 0 retries"
        in joined
    )
    assert (
        "verify walk: 309 commands, min 1 ms, max 3 ms, mean 2 ms, 0 retries"
        in joined
    )


def test_the_preflight_reads_the_live_image_before_erasing():
    """DFUVerify is a read. Running it against the firmware already on the device
    costs milliseconds and exercises the third DFU row while the image is still
    intact -- so a broken verify is found BEFORE the erase, not 309 programs
    later when the device has nothing on it."""
    driver = RecordingDriver()
    lines = []

    write_image(driver, IMAGE, START, observe=lines.append)

    kinds = driver.kinds()
    assert kinds[: kinds.index("erase")] == ["verify"] * 4


def test_a_failed_preflight_is_recorded_but_does_not_stop_the_flash():
    """The plan called for the pre-flight to abort the flash on failure. The
    maintainer overruled that: `tests/fakes/fake_bootloader.py` models
    `DFUVerify` as failing whenever nothing has been erased yet in this
    session -- i.e. exactly the state the pre-flight runs in, every time. An
    aborting pre-flight combined with that model means `write_image` could
    never complete a single flash on the device the fake was built from, real
    or not: stopping is not free if stopping is guaranteed.

    So a failed pre-flight read is not proof the flash would have failed --
    `DFUVerify` may simply be undefined until a `DFUProgram` has happened in
    the same session -- it is only proof that reading now, before any erase,
    did not work. The right response is to write that down as a finding and
    keep going: the erase, program and verify walks are unaffected by it, and
    they are the parts of the sequence that actually decide whether the flash
    worked.
    """
    driver = RecordingDriver()
    driver.verify_failures = 4  # exactly the pre-flight reads; the later walk is unaffected
    lines = []

    write_image(driver, IMAGE, START, observe=lines.append)

    assert "erase" in driver.kinds()
    assert "exit" in driver.kinds()

    joined = "\n".join(lines)
    assert "0x00002000" in joined  # start_address + the first pre-flight offset
    assert "finding" in joined.lower()
    assert "failed" in joined.lower() or "error" in joined.lower()


def test_a_broken_observer_cannot_abort_the_flash():
    """`Recorder.note` ends in `print(..., flush=True)`, and `Recorder` exists
    precisely because a flash may lose the terminal it was started from --
    which raises `BrokenPipeError` from that very print. An observer failing
    must not be able to turn a flash that would have succeeded into one that
    dies with a raw traceback instead of the recovery guidance."""

    def _exploding_observer(_message: str) -> None:
        raise BrokenPipeError("terminal is gone")

    driver = RecordingDriver()
    driver.program_failures = 3  # forces at least one retry-path observe call

    write_image(driver, IMAGE, START, observe=_exploding_observer)

    assert "exit" in driver.kinds()
