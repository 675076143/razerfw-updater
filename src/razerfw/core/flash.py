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

from collections.abc import Callable

from razerfw.core.bootloader import iter_chunks
from razerfw.drivers.base import DriverError

#: Per-chunk attempts, matching `MAX_RETRY` in the 2025 updater. The 2022 mouse
#: build had no retry at all and aborted on the first failure.
MAX_CHUNK_ATTEMPTS = 10

#: Appended to every failure raised from here. The single most useful thing an
#: operator can be told at this moment is that the device is not lost.
_RECOVERY_HINT = (
    "the device has been left in bootloader mode on purpose -- it was not told "
    "to start a half-written image. Re-run `razerfw recover` to drive it again."
)


class FlashError(Exception):
    """Raised when the write sequence fails. The device stays in bootloader mode."""


def _fail(reason: str) -> FlashError:
    return FlashError(f"{reason}. {_RECOVERY_HINT}")


def write_image(
    driver,
    image: bytes,
    start_address: int,
    *,
    progress: Callable[[int, int], None] | None = None,
) -> None:
    """Erase, program, verify and exit. Raises `FlashError` without exiting."""
    if not image:
        raise ValueError("refusing to flash an empty image")

    chunks = list(iter_chunks(image, start_address))
    total = len(chunks)

    driver.erase(start_address, start_address + len(image))

    for index, (address, payload) in enumerate(chunks, start=1):
        _program_with_retries(driver, address, payload)
        if progress is not None:
            progress(index, total)

    for address, payload in chunks:
        try:
            read_back = driver.verify_region(address, len(payload))
        except DriverError as exc:
            raise _fail(f"verify failed at {address:#010x}: {exc}") from exc
        if read_back != payload:
            raise _fail(
                f"verify mismatch at {address:#010x}: the device did not store "
                "what we wrote"
            )

    driver.exit_bootloader()


def _program_with_retries(driver, address: int, payload: bytes) -> None:
    last: Exception | None = None
    for _attempt in range(MAX_CHUNK_ATTEMPTS):
        try:
            driver.program(address, payload)
            return
        except DriverError as exc:
            last = exc
    raise _fail(
        f"programming {address:#010x} failed after {MAX_CHUNK_ATTEMPTS} "
        f"attempts: {last}"
    )
