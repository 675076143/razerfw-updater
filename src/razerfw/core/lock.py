"""A system-wide advisory lock, so two razerfw processes can't drive one device.

The thing this protects is a USB device, which is shared by the whole machine,
so the lock has to be machine-wide too. It used to live under `~/.local/state`,
which quietly failed to do that: on this hardware the keyboard's hidraw node is
root-only, so a flash runs under `sudo` while a `check` or a dry run runs as the
user -- two different `Path.home()`s, two different lockfiles, and no exclusion
between exactly the two processes most likely to collide.

`/run/lock` is the standard place for this and is cleared on reboot, so a lock
cannot outlive the process that took it. It is root-owned and not
world-writable, which is the trade: an unprivileged process cannot *create* the
lockfile. That is acceptable here because every operation that takes this lock
also needs write access to a hidraw node, which on the device this was written
for needs root anyway. Whoever creates the file makes it `0666`, so once it
exists a mixed root/user pair still excludes properly.

**It fails closed.** If the lock cannot be taken, the caller does not proceed --
a device operation running without knowing whether another one is in flight is
the situation this exists to prevent, and "carry on unlocked" would make the
lock decorative.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
from collections.abc import Iterator
from pathlib import Path

#: Machine-wide, and cleared on reboot by virtue of `/run` being a tmpfs.
DEFAULT_LOCK = Path("/run/lock/razerfw.lock")


class LockError(Exception):
    """Raised when the lock cannot be taken. The caller must not proceed."""


class LockHeld(LockError):
    """Raised when another razerfw process already holds the lock."""


@contextlib.contextmanager
def process_lock(path: Path | None = None) -> Iterator[None]:
    """Hold an exclusive flock for the duration of the block.

    `DEFAULT_LOCK` is read at call time rather than baked into the signature, so
    that the test suite can redirect it and never touch the real machine-wide
    lock -- which matters most in CI, where running as root would otherwise let
    the tests silently share it.
    """
    path = DEFAULT_LOCK if path is None else path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o666)
    except OSError as exc:
        raise LockError(
            f"cannot open the razerfw lock at {path}: {exc.strerror}. "
            "razerfw will not talk to a device without it, because it has no "
            "way to tell whether another razerfw is already doing so. Creating "
            "it the first time needs root."
        ) from exc
    try:
        # Whoever creates it makes it group/world writable, so a root-created
        # lock still excludes a later unprivileged run and vice versa. Fails
        # harmlessly when someone else owns the file -- they came through here
        # too, so it is already 0666.
        with contextlib.suppress(OSError):
            os.fchmod(fd, 0o666)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LockHeld(
                f"another razerfw process holds {path}. Wait for it to finish -- "
                "interrupting a flash is worse than waiting for one."
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)
