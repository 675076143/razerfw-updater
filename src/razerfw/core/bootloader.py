"""Finding, chunking for, and waiting on a device in bootloader mode.

Everything here is deliberately pure or injectable: chunking is arithmetic, and
the waits take their clock and their detector as arguments. That keeps the parts
that decide *what bytes go where* testable without hardware, which matters more
than usual on a code path whose failure mode is an unusable keyboard.

The device I/O itself lives in `drivers/ornata.py`. This module never opens a
node and never sends a report.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Iterator

from razerfw.core.device import DetectedDevice
from razerfw.drivers.ornata import PACKET_LENGTH
from razerfw.index.resolver import is_bootloader_id


class BootloaderError(Exception):
    """Raised when a bootloader-mode device cannot be found or does not return."""


#: How long to wait for a device to re-enumerate, in seconds. The vendor's
#: updater arms 50 s timers for both the enter-bootloader and exit-bootloader
#: transitions (`timerbllistener`, `timerexitbldetect`), so it expects this to
#: be slow. Erring long costs a stalled progress bar; erring short reports a
#: working device as lost, which is worse.
DEFAULT_TIMEOUT_S = 50.0
DEFAULT_POLL_S = 0.25


def iter_chunks(
    image: bytes,
    start_address: int,
    packet_length: int = PACKET_LENGTH,
) -> Iterator[tuple[int, bytes]]:
    """Split `image` into (address, payload) pairs for `DFUProgram`.

    The Ornata's 19,736-byte image becomes 308 full 64-byte chunks plus a final
    24-byte one at `0x6D00`, matching the vendor's `PACKLEN` walk.
    """
    for offset in range(0, len(image), packet_length):
        yield start_address + offset, image[offset : offset + packet_length]


def find_bootloader(devices: Iterable[DetectedDevice]) -> DetectedDevice | None:
    """Return the first device presenting a known Razer bootloader USB ID."""
    for device in devices:
        if is_bootloader_id(device.usb_id):
            return device
    return None


def wait_for_usb_id(
    usb_id: str,
    *,
    detect: Callable[[], Iterable[DetectedDevice]],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_s: float = DEFAULT_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> DetectedDevice:
    """Block until a device with `usb_id` appears, or raise `BootloaderError`.

    Detection errors are swallowed and retried: a device that is re-enumerating
    leaves sysfs briefly inconsistent, so an `OSError` mid-transition is the
    normal case here rather than a fault. Giving up on the first stumble would
    report a working transition as a failure -- and on this code path a spurious
    failure invites a retry that erases working firmware.
    """
    wanted = usb_id.lower()
    deadline = monotonic() + timeout_s
    while True:
        try:
            for device in detect():
                if device.usb_id == wanted:
                    return device
        except OSError:
            pass
        if monotonic() >= deadline:
            raise BootloaderError(
                f"no device with USB ID {wanted} appeared within {timeout_s:g}s"
            )
        sleep(poll_s)
