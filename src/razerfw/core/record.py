"""An append-and-flush observation log for operations that may lose their terminal.

Used by `core/roundtrip.py` and by the flash. Every line is written and flushed
as it happens rather than printed at the end, because the device being driven is
the operator's keyboard and after bootloader entry it stops being one.

The filename is timestamped by the caller so a second run cannot overwrite the
first, and ownership is restored to the invoking user -- these files are written
under sudo but have to be readable and pasteable afterwards without another
privilege escalation.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from razerfw.fetch.cache import restore_owner


class Recorder:
    """Append-and-flush observation log. Also prints, but never relies on it."""

    def __init__(self, path: Path, monotonic: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self._monotonic = monotonic
        self._start = monotonic()
        self.notes: list[str] = []
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# razerfw observations\n\n")
        # Written under sudo, but the operator has to be able to read, edit and
        # paste this afterwards without another privilege escalation -- it is
        # the record that goes into docs/hardware-notes.md.
        restore_owner(path)

    def note(self, message: str) -> None:
        line = f"- `t+{self._monotonic() - self._start:7.3f}s`  {message}"
        self.notes.append(line)
        with self.path.open("a") as handle:
            handle.write(line + "\n")
            handle.flush()
        print(line, flush=True)
