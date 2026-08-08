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
        """Append `message` to `notes`, then try to put it on disk and on screen.

        The in-memory append happens first and unconditionally, so a caller
        reading `.notes` afterwards sees everything that was ever noted, even if
        every I/O attempt below failed.

        The disk write and the `print` are wrapped in one broad `except
        Exception`, not narrower. `Recorder` exists precisely for operations
        that may lose the terminal they were started from -- a flash outliving
        its shell, an `EnterDeviceMode` that never comes back -- so `print` to a
        closed stdout raising `BrokenPipeError` here is not hypothetical, it is
        the exact scenario this class was built to survive. A logging call that
        can abort the operation it is merely describing would defeat the class's
        own purpose: every caller (`roundtrip`, the flash) is mid-sequence when
        it calls `note`, often between a destructive step and the one that
        undoes it, and a broken pipe is not a reason to abandon a device in that
        state. `except Exception`, not `BaseException`: a `KeyboardInterrupt`
        must still be able to stop things.

        Deliberately silent on failure -- reporting the swallowed error would
        mean printing or writing again, which is the very thing that may be
        broken. Losing this one line of the record is the correct trade against
        losing the operation it was describing.
        """
        line = f"- `t+{self._monotonic() - self._start:7.3f}s`  {message}"
        self.notes.append(line)
        try:
            with self.path.open("a") as handle:
                handle.write(line + "\n")
                handle.flush()
            print(line, flush=True)
        except Exception:
            pass
