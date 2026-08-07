"""Re-drive a device that is already in bootloader mode.

This is the *recovery* half of phase 3b, and it deliberately ships before the
flasher. It never puts a device into bootloader mode -- it can only help one
that is already there, whether because a flash was interrupted or because
something else left it stranded. See
`docs/superpowers/specs/2026-08-07-razerfw-phase3b-flasher-design.md`.

Every collaborator is injected, so the whole decision sequence -- which device,
which entry, which blob, whether to write at all -- is testable without
hardware, a network, or a daemon.

⚠ **Nothing here is authorised to run against a device.** The CLI keeps it
behind an explicit opt-in, and CLAUDE.md constraint 7 still stands.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from razerfw.core.bootloader import find_bootloader, wait_for_usb_id
from razerfw.core.device import DetectedDevice
from razerfw.core.flash import write_image
from razerfw.fetch.download import DEFAULT_CACHE, download_firmware
from razerfw.fetch.extract import extract_firmware
from razerfw.index.schema import Blob, BlobTransport, Index, IndexEntry, Trust
from razerfw.openrazer.daemon import start_daemon, stop_daemon


class RecoverError(Exception):
    """Raised when recovery cannot proceed. Nothing has been written."""


@dataclass(frozen=True)
class RecoverResult:
    device: DetectedDevice
    entry: IndexEntry
    reported_usb_id: str
    flashed: bool
    message: str


def _open_driver(device: DetectedDevice, entry: IndexEntry):
    """Default driver factory. Imported lazily to keep this module hardware-free."""
    from razerfw.drivers.registry import driver_for
    from razerfw.transport.hidraw import HidrawTransport

    return driver_for(entry.driver)(
        HidrawTransport(device.hidraw_path), transaction_id=entry.transaction_id
    )


def _usb_blob(entry: IndexEntry, blobs: tuple[Blob, ...]) -> Blob:
    """The single USB-writable blob, or a refusal.

    Filtering on transport is not optional bookkeeping: the DeathAdder's two
    mouse images are Nordic Secure DFU over GATT, and pushing one down this path
    would write BLE firmware to a receiver over HID.
    """
    usb = [b for b in blobs if b.transport is BlobTransport.USB]
    if not usb:
        raise RecoverError(
            f"{entry.usb_id}: no blob in this release is writable over usb "
            f"(found: {', '.join(b.transport.value for b in blobs) or 'none'})"
        )
    if len(usb) > 1:
        raise RecoverError(
            f"{entry.usb_id}: this release has {len(usb)} usb blobs "
            f"({', '.join(b.role for b in usb)}); multi-image recovery is not "
            "implemented, and guessing an order could brick the device"
        )
    blob = usb[0]
    if blob.start_address is None:
        raise RecoverError(
            f"{entry.usb_id}: blob {blob.role!r} has no load address, so there is "
            "nowhere to write it -- the flash commands take absolute addresses"
        )
    return blob


def run_recover(
    index: Index,
    *,
    allow_untested: bool,
    confirm: bool,
    cache_dir: Path = DEFAULT_CACHE,
    detect: Callable[[], list[DetectedDevice]] | None = None,
    open_driver: Callable[[DetectedDevice, IndexEntry], object] = _open_driver,
    download=download_firmware,
    extract=extract_firmware,
    stop=stop_daemon,
    start=start_daemon,
    wait=wait_for_usb_id,
    progress: Callable[[int, int], None] | None = None,
) -> RecoverResult:
    """Find a bootloader-mode device, confirm what it is, and re-flash it.

    With `confirm=False` every step runs except the write, which is what makes a
    dry run worth anything: it identifies the device, resolves the entry,
    downloads and checksums the image, and stops at the boundary.
    """
    if detect is None:  # pragma: no cover - the real detector needs a bus
        from razerfw.core.detect import detect_devices

        detect = detect_devices

    device = find_bootloader(detect())
    if device is None:
        raise RecoverError(
            "no device is in bootloader mode; `recover` only re-drives a device "
            "that is already there and cannot put one into it"
        )
    if not device.control_verified:
        raise RecoverError(
            f"{device.usb_id}: the control interface was guessed, not identified "
            "from its report descriptor; refusing to write to it"
        )

    driver = open_driver(device, _bootloader_entry_stub(index))
    reported_pid = driver.identify_bootloader()
    reported_usb_id = f"{device.vendor_id:04x}:{reported_pid:04x}"

    entry = next((e for e in index.devices if e.usb_id == reported_usb_id), None)
    if entry is None:
        raise RecoverError(
            f"the bootloader reports application id {reported_usb_id}, which is "
            "not in the index; refusing to write firmware we cannot identify"
        )
    if entry.trust is Trust.UNTESTED and not allow_untested:
        raise RecoverError(
            f"{entry.usb_id}: index entry is 'untested'; re-run with "
            "--allow-untested to proceed"
        )

    release = entry.latest
    if release is None:
        raise RecoverError(f"{entry.usb_id}: the index lists no firmware for this device")
    blob = _usb_blob(entry, release.blobs)

    exe = download(release.url, release.sha256, cache_dir)
    dest = cache_dir / f"{release.sha256.lower()}.extracted"
    extracted = dict(extract(exe, dest, [blob]))
    image = Path(extracted[blob]).read_bytes()

    # Constraint 3, re-checked here rather than trusted from the fetch layer.
    # This is the last point before bytes reach the device, and no flag bypasses
    # it -- a blob whose hash is absent from the index is never written.
    actual = hashlib.sha256(image).hexdigest()
    if actual != blob.sha256.lower():
        raise RecoverError(
            f"{entry.usb_id}: extracted image sha256 {actual} does not match the "
            f"index ({blob.sha256.lower()}); refusing to write"
        )

    if not confirm:
        return RecoverResult(
            device, entry, reported_usb_id, flashed=False,
            message=(
                f"dry run: would write {len(image)} bytes to {entry.usb_id} at "
                f"{blob.start_address:#010x}. Re-run with --confirm to write."
            ),
        )

    stop()
    try:
        write_image(driver, image, blob.start_address, progress=progress)
    finally:
        # Always, including on failure: a machine left with OpenRazer stopped is
        # a bad outcome, and the flash is over either way by this point.
        start()

    returned = wait(entry.usb_id, detect=detect)
    return RecoverResult(
        device, entry, reported_usb_id, flashed=True,
        message=f"wrote {len(image)} bytes; device returned as {returned.usb_id}",
    )


def _bootloader_entry_stub(index: Index) -> IndexEntry:
    """The entry used only to open a driver before we know which device this is.

    A bootloader-mode device cannot tell us its identity until we have already
    opened it and asked, so this is a genuine chicken-and-egg. Any entry naming a
    driver that speaks the DFU commands will do for the open; the real entry is
    resolved from the identify reply immediately afterwards and everything that
    matters keys off that. Deliberately not the *first* entry in the index --
    that would silently depend on file ordering.
    """
    for entry in index.devices:
        if entry.driver == "ornata":
            return entry
    raise RecoverError(
        "the index contains no entry using a driver that speaks the bootloader "
        "protocol, so there is no way to open a bootloader-mode device"
    )
