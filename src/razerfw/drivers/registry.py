"""Map an index entry's `driver` name to its implementing class."""

from __future__ import annotations

from razerfw.drivers.base import RazerDriver
from razerfw.drivers.kraken import KrakenDriver
from razerfw.drivers.ornata import OrnataDriver
from razerfw.drivers.standard import StandardDriver


class UnknownDriverError(Exception):
    """Raised when the index names a driver that does not exist."""


_DRIVERS: dict[str, type[RazerDriver]] = {
    "kraken": KrakenDriver,
    # Standard protocol plus the DFU commands. Reads identically to
    # `standard` -- it subclasses it -- so naming it in the index changes
    # nothing about `check` and makes the flash path reachable.
    "ornata": OrnataDriver,
    "standard": StandardDriver,
}


def driver_for(name: str) -> type[RazerDriver]:
    try:
        return _DRIVERS[name]
    except KeyError as exc:
        available = ", ".join(sorted(_DRIVERS))
        raise UnknownDriverError(
            f"unknown driver {name!r}; available drivers: {available}"
        ) from exc


def supports_bootloader_entry(driver_name: str) -> bool:
    """Has this family's flash protocol actually been reversed and implemented?

    `RazerDriver.enter_bootloader` raises `NotImplementedError`, so a family
    that has not overridden it has no flash path at all. Today only
    `OrnataDriver` has: `standard` (mice) and `kraken` (Airoha headsets) both
    answer False, which is what keeps every write path off the DeathAdder
    receiver and the BlackShark **structurally**, with no safety flag in index
    data that a contributor could set wrong.

    Lives here rather than in `core/update.py`, where it started, because it is
    a question about the driver registry and **both** write commands must ask
    it. `core/update.py` imports `core/recover.py` (update delegates the whole
    write sequence to it), so the two cannot share a helper defined in either.
    They can share this one.

    ⚠ Takes the driver *name*, not an `IndexEntry`, deliberately: this module
    must stay free of the index layer, exactly as `index/schema.py` stays free
    of the driver layer. Pass `entry.driver`.

    An unknown driver answers False. A name the registry cannot resolve is not
    a family with a flash path, and a write path must fail closed on it.
    """
    try:
        driver_class = driver_for(driver_name)
    except UnknownDriverError:
        return False
    return driver_class.enter_bootloader is not RazerDriver.enter_bootloader
