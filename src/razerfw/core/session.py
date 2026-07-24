"""Orchestrate the read-only check pipeline: detect -> resolve -> read version."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.registry import UnknownDriverError, driver_for
from razerfw.index.resolver import is_bootloader_id, resolve, resolve_bootloader
from razerfw.index.schema import Index, IndexEntry
from razerfw.openrazer.sysfs import firmware_from_sysfs
from razerfw.transport.base import TransportError
from razerfw.transport.hidraw import HidrawTransport


class Status(Enum):
    UP_TO_DATE = "up-to-date"
    OUTDATED = "outdated"
    UNKNOWN_DEVICE = "unknown device"
    NO_FIRMWARE_KNOWN = "no firmware known"
    UNREADABLE = "unreadable"
    IN_BOOTLOADER = "IN BOOTLOADER"


@dataclass(frozen=True)
class CheckResult:
    device: DetectedDevice
    entry: IndexEntry | None
    current: Version | None
    latest: Version | None
    status: Status
    detail: str = ""


VersionReader = Callable[[DetectedDevice, IndexEntry], Version]


def read_version_over_hidraw(device: DetectedDevice, entry: IndexEntry) -> Version:
    """Read the version by talking to the device directly over hidraw.

    Works only for device families whose firmware-read protocol the matching
    driver implements. The Kraken/BlackShark family uses a non-standard report
    that our KrakenDriver does not speak, so for those this fails and the layered
    reader falls back to (or prefers) OpenRazer — see read_version_layered.
    """
    driver_class = driver_for(entry.driver)
    with HidrawTransport(device.hidraw_path) as transport:
        return driver_class(transport).read_version()


def read_version_layered(device: DetectedDevice, entry: IndexEntry) -> Version:
    """Default reader: cooperate with OpenRazer first, then fall back to hidraw.

    OpenRazer already implements per-family read protocols we otherwise couldn't
    (the Kraken family in particular), and reading through it avoids fighting the
    daemon's polling. We try its kernel `firmware_version` sysfs node first; if
    that can't help (OpenRazer absent, node root-gated, or unparseable) we fall
    back to a direct hidraw read for families whose protocol we do implement.

    A future D-Bus source (`getFirmware`) slots in ahead of the sysfs one once it
    can be validated on a machine whose OpenRazer daemon registers the device.
    """
    version = firmware_from_sysfs(device)
    if version is not None:
        return version
    return read_version_over_hidraw(device, entry)


def run_check(
    devices: Sequence[DetectedDevice],
    index: Index,
    read_version: VersionReader = read_version_layered,
) -> list[CheckResult]:
    """Check every device, isolating per-device failures.

    Every *expected* device-failure mode — a driver error, a transport/permission
    error, or an unknown driver — becomes an UNREADABLE status row rather than
    aborting the whole check, so one bad device can't hide the others. An
    unexpected exception (a genuine bug) is deliberately NOT swallowed: it
    propagates, and the CLI's top-level handler turns it into an error exit rather
    than this function hiding it as "unreadable"."""
    results = []
    for device in devices:
        # Bootloader mode first: the device presents a different PID and will
        # not answer standard queries, so never try to read a version from it.
        bootloader_entry = resolve_bootloader(index, device)
        if bootloader_entry is not None or is_bootloader_id(device.usb_id):
            results.append(
                CheckResult(
                    device,
                    bootloader_entry,
                    None,
                    None,
                    Status.IN_BOOTLOADER,
                    "device is in bootloader mode; a previous flash may have been interrupted",
                )
            )
            continue

        entry = resolve(index, device)
        if entry is None:
            results.append(
                CheckResult(device, None, None, None, Status.UNKNOWN_DEVICE)
            )
            continue

        latest_release = entry.latest
        latest = latest_release.version if latest_release else None

        try:
            current = read_version(device, entry)
        except (DriverError, TransportError, UnknownDriverError) as exc:
            results.append(
                CheckResult(device, entry, None, latest, Status.UNREADABLE, str(exc))
            )
            continue

        if latest is None:
            status = Status.NO_FIRMWARE_KNOWN
        elif current < latest:
            status = Status.OUTDATED
        else:
            status = Status.UP_TO_DATE

        results.append(CheckResult(device, entry, current, latest, status))

    return results
