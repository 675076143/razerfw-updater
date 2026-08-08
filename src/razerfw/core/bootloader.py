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


def _wait_for(
    matches: Callable[[DetectedDevice], bool],
    description: str,
    *,
    detect: Callable[[], Iterable[DetectedDevice]],
    timeout_s: float,
    poll_s: float,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> DetectedDevice:
    """Poll `detect` until something matches, or raise `BootloaderError`.

    Detection errors are swallowed and retried: a device that is re-enumerating
    leaves sysfs briefly inconsistent, so an `OSError` mid-transition is the
    normal case here rather than a fault. Giving up on the first stumble would
    report a working transition as a failure -- and on this code path a spurious
    failure invites a retry that erases working firmware.
    """
    deadline = monotonic() + timeout_s
    while True:
        try:
            for device in detect():
                if matches(device):
                    return device
        except OSError:
            pass
        if monotonic() >= deadline:
            raise BootloaderError(f"no {description} appeared within {timeout_s:g}s")
        sleep(poll_s)


def wait_for_usb_id(
    usb_id: str,
    *,
    detect: Callable[[], Iterable[DetectedDevice]],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_s: float = DEFAULT_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> DetectedDevice:
    """Block until a device with `usb_id` appears, or raise `BootloaderError`."""
    wanted = usb_id.lower()
    return _wait_for(
        lambda device: device.usb_id == wanted,
        f"device with USB ID {wanted}",
        detect=detect, timeout_s=timeout_s, poll_s=poll_s,
        sleep=sleep, monotonic=monotonic,
    )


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


def wait_for_bootloader(
    *,
    detect: Callable[[], Iterable[DetectedDevice]],
    expected_usb_id: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    poll_s: float = DEFAULT_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> DetectedDevice:
    """Block until a device in bootloader mode appears.

    `expected_usb_id` is the index's `bootloader_usb_id` when it has one. It is
    `null` for every device shipped today, because the PID is vendor-declared and
    has never been observed on a bus -- so the fallback is `is_bootloader_id`,
    the generic Razer bootloader set. Being precise when the index knows and
    permissive when it does not is the difference between a flasher that works
    on the hardware we have and one that refuses to.
    """
    if expected_usb_id is not None:
        return wait_for_usb_id(
            expected_usb_id, detect=detect, timeout_s=timeout_s, poll_s=poll_s,
            sleep=sleep, monotonic=monotonic,
        )
    return _wait_for(
        lambda device: is_bootloader_id(device.usb_id),
        "device in bootloader mode",
        detect=detect, timeout_s=timeout_s, poll_s=poll_s,
        sleep=sleep, monotonic=monotonic,
    )
