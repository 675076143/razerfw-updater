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
