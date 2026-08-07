"""Device-family driver interface.

Adding hardware support means one new module here, one index entry, and one line
registering the class in `registry.py`'s `_DRIVERS` map — nothing in `resolver.py`
or `session.py`, which are driver-agnostic. If it takes more than that, the
abstraction is wrong.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable

from razerfw.core.version import Version
from razerfw.transport.base import Transport


class DriverError(Exception):
    """Raised when a device responds in a way the driver cannot interpret."""


class RazerDriver(ABC):
    #: Razer transaction ID this device family expects. Varies per family;
    #: determined empirically per device. See docs/hardware-notes.md.
    transaction_id: int = 0xFF

    def __init__(
        self,
        transport: Transport,
        transaction_id: int | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transport = transport
        #: Injected so tests do not pay the real inter-report delay.
        self._sleep = sleep
        #: Injected so a wall-clock budget (e.g. `OrnataDriver._ERASE_BUDGET_S`)
        #: can be driven by a fake clock in tests instead of the real one.
        self._monotonic = monotonic
        if transaction_id is not None:
            self.transaction_id = transaction_id

    @abstractmethod
    def read_version(self) -> Version:
        """Read the running firmware version. Read-only."""

    # --- Phase 3. Deliberately unimplemented; do not fill these in here. ---

    def enter_bootloader(self) -> None:
        raise NotImplementedError("flashing arrives in phase 3")

    def flash(self, image: bytes, progress: Callable[[int, int], None]) -> None:
        raise NotImplementedError("flashing arrives in phase 3")

    def verify(self, image: bytes) -> bool:
        raise NotImplementedError("flashing arrives in phase 3")

    def reset(self) -> None:
        raise NotImplementedError("flashing arrives in phase 3")
