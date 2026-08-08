from pathlib import Path

import pytest

from razerfw.core.bootloader import (
    BootloaderError,
    find_bootloader,
    iter_chunks,
    wait_for_flashable_device,
    wait_for_usb_id,
)
from razerfw.core.device import DetectedDevice

#: The real Ornata V3 X image geometry, from docs/re/ornata-v3-x-updater.md.
IMAGE_SIZE = 19_736
START_ADDRESS = 0x00002000


def device(pid, *, verified=True):
    return DetectedDevice(
        vendor_id=0x1532,
        product_id=pid,
        name="x",
        hidraw_path=Path("/dev/hidraw9"),
        control_verified=verified,
    )


# --- Chunking ---


def test_the_ornata_image_splits_into_309_chunks():
    """19,736 = 308 x 64 + 24. Off-by-one here writes the last 24 bytes to the
    wrong address or drops them entirely, and the device has no valid image."""
    chunks = list(iter_chunks(bytes(IMAGE_SIZE), START_ADDRESS))
    assert len(chunks) == 309


def test_chunk_addresses_start_at_the_image_base_and_step_by_64():
    chunks = list(iter_chunks(bytes(IMAGE_SIZE), START_ADDRESS))
    assert chunks[0][0] == 0x00002000
    assert chunks[1][0] == 0x00002040
    assert chunks[2][0] == 0x00002080


def test_the_final_chunk_is_short_and_at_the_documented_address():
    address, payload = list(iter_chunks(bytes(IMAGE_SIZE), START_ADDRESS))[-1]
    assert address == 0x00006D00
    assert len(payload) == 24


def test_chunks_reassemble_to_the_original_image():
    image = bytes((i * 7) % 256 for i in range(IMAGE_SIZE))
    assert b"".join(p for _a, p in iter_chunks(image, START_ADDRESS)) == image


def test_an_exactly_divisible_image_has_no_short_tail():
    chunks = list(iter_chunks(bytes(128), START_ADDRESS))
    assert [len(p) for _a, p in chunks] == [64, 64]


def test_an_empty_image_yields_no_chunks():
    assert list(iter_chunks(b"", START_ADDRESS)) == []


# --- Finding a device in bootloader mode ---


def test_find_bootloader_picks_the_vendor_declared_pid():
    found = find_bootloader([device(0x02A2), device(0x110E)])
    assert found is not None and found.product_id == 0x110E


def test_find_bootloader_returns_none_when_only_application_devices_present():
    assert find_bootloader([device(0x02A2)]) is None


def test_find_bootloader_returns_none_for_an_empty_bus():
    assert find_bootloader([]) is None


# --- Waiting for re-enumeration ---


class FakeClock:
    """Monotonic clock that only advances when something sleeps on it."""

    def __init__(self):
        self.now = 0.0

    def sleep(self, seconds):
        self.now += seconds

    def monotonic(self):
        return self.now


def test_wait_returns_immediately_when_the_device_is_already_present():
    clock = FakeClock()
    found = wait_for_usb_id(
        "1532:110e",
        detect=lambda: [device(0x110E)],
        timeout_s=5.0,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert found.product_id == 0x110E
    assert clock.now == 0.0


def test_wait_polls_until_the_device_appears():
    clock = FakeClock()
    buses = [[], [], [device(0x110E)]]

    found = wait_for_usb_id(
        "1532:110e",
        detect=lambda: buses.pop(0),
        timeout_s=5.0,
        poll_s=0.1,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert found.product_id == 0x110E
    assert clock.now == pytest.approx(0.2)


def test_wait_raises_a_named_error_on_timeout():
    """The message is the whole point of this function on the unhappy path -- it
    is what the operator reads while holding a device that may be stranded."""
    clock = FakeClock()
    with pytest.raises(BootloaderError, match="1532:110e"):
        wait_for_usb_id(
            "1532:110e",
            detect=lambda: [],
            timeout_s=0.5,
            poll_s=0.1,
            sleep=clock.sleep,
            monotonic=clock.monotonic,
        )


def test_wait_ignores_other_devices_on_the_bus():
    clock = FakeClock()
    with pytest.raises(BootloaderError):
        wait_for_usb_id(
            "1532:110e",
            detect=lambda: [device(0x02A2), device(0x0576)],
            timeout_s=0.3,
            poll_s=0.1,
            sleep=clock.sleep,
            monotonic=clock.monotonic,
        )


def test_wait_tolerates_detection_errors_while_the_bus_settles():
    """Devices re-enumerating make sysfs briefly inconsistent, and detection can
    raise OSError mid-transition. That is the normal case here, not an error --
    giving up on the first stumble would report a working flash as failed."""
    clock = FakeClock()
    attempts = []

    def flaky_detect():
        attempts.append(1)
        if len(attempts) < 3:
            raise OSError("No such file or directory")
        return [device(0x110E)]

    found = wait_for_usb_id(
        "1532:110e",
        detect=flaky_detect,
        timeout_s=5.0,
        poll_s=0.1,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert found.product_id == 0x110E


# --- Waiting for a *flashable* device (not just a present USB ID) ---


def test_waiting_for_a_flashable_device_ignores_one_with_no_node_yet():
    """Observed in the usbfs round-trip: `returned as 1532:02a2 on None`. The USB
    device enumerates before usbhid binds, so a wait on the PID alone returns a
    device nothing can talk to. A post-flash version read needs a node."""
    clock = FakeClock()
    states = iter([
        [DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=None, control_verified=False)],
        [DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=None, control_verified=False)],
        [DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=Path("/dev/hidraw9"),
                        control_verified=True)],
    ])

    found = wait_for_flashable_device(
        "1532:02a2", detect=lambda: next(states),
        sleep=clock.sleep, monotonic=clock.monotonic,
    )

    assert found.hidraw_path == Path("/dev/hidraw9")
    assert found.control_verified


def test_a_usbfs_only_device_never_satisfies_the_flashable_wait():
    """`reachable` would accept a usbfs handle. A version read for this family
    goes over hidraw, so the wait must prove the postcondition it exists for."""
    clock = FakeClock()
    usbfs_only = DetectedDevice(0x1532, 0x02A2, "n", hidraw_path=None,
                                 control_verified=False, usbfs=object())

    with pytest.raises(BootloaderError):
        wait_for_flashable_device(
            "1532:02a2", detect=lambda: [usbfs_only],
            sleep=clock.sleep, monotonic=clock.monotonic, timeout_s=0.5,
        )
