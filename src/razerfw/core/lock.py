"""A single-process advisory lock so two flashes can't run at once."""

from __future__ import annotations

import contextlib
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path

DEFAULT_LOCK = Path.home() / ".local" / "state" / "razerfw" / "razerfw.lock"


class LockHeld(Exception):
    """Raised when another razerfw process already holds the lock."""


@contextlib.contextmanager
def process_lock(path: Path = DEFAULT_LOCK) -> Iterator[None]:
    """Hold an exclusive flock for the duration of the block."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LockHeld(f"another razerfw process holds {path}") from exc
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
