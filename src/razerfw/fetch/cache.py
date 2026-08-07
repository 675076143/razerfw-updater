"""Where downloaded and rebuilt firmware lives, and who owns it.

`Path.home()` is the wrong answer for this tool. Flashing needs write access to
a hidraw node, and on a keyboard that means `sudo` — so the cache resolved to
`/root/.cache/razerfw` for the write path and `~/.cache/razerfw` for everything
else. Two caches, two downloads of the same installer, and — the reason this got
fixed rather than merely noticed — the abort plan tells the operator to run
`razerfw extract` first so a broken download is found early, which under those
rules **verified a different copy from the one the flash would use**. The one
preparation meant to catch a bad download could not catch it.

So: under `sudo`, the cache is the *invoking* user's, not root's.

Two consequences, both handled below:

- **Root then creates files in a user's directory.** They are handed back with
  `restore_owner` so a later unprivileged run is not locked out of its own
  cache by a root-owned file it cannot overwrite.
- **Root writes into a directory it does not own.** The cache is checked to
  belong to the invoking user before anything is written to it. ⚠ That closes
  the realistic case (a path that is not actually theirs); it is **not** a
  complete defence against a hostile local user racing symlinks into a
  world-writable home. Everything read back out is sha256-verified against the
  index before it reaches a device, so tampering is caught where it matters,
  but a root-owned write to an attacker-chosen path would still be a problem.
  A home directory another user can write to is outside what this defends.
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path


class CacheError(Exception):
    """Raised when the cache directory cannot be used safely."""


def invoking_user() -> tuple[str, int, int] | None:
    """The user behind `sudo`, as (name, uid, gid), or None if not under sudo."""
    name = os.environ.get("SUDO_USER")
    if not name or os.geteuid() != 0:
        return None
    try:
        entry = pwd.getpwnam(name)
    except KeyError:  # pragma: no cover - a SUDO_USER that does not exist
        return None
    if entry.pw_uid == 0:
        return None
    return name, entry.pw_uid, entry.pw_gid


def cache_root() -> Path:
    """The cache directory, resolved to the invoking user's home under `sudo`."""
    who = invoking_user()
    if who is None:
        return Path.home() / ".cache" / "razerfw"
    try:
        home = Path(pwd.getpwnam(who[0]).pw_dir)
    except KeyError:  # pragma: no cover - checked in invoking_user()
        return Path.home() / ".cache" / "razerfw"
    return home / ".cache" / "razerfw"


#: Resolved once at import. Every signature takes `cache_dir` explicitly, so
#: this is a default rather than a global anything reaches for.
DEFAULT_CACHE = cache_root()


def check_owner(path: Path) -> None:
    """Refuse to write into a cache that is not the invoking user's.

    Only meaningful when running as root under `sudo`: it catches the case where
    the path we resolved is not actually that user's directory.
    """
    who = invoking_user()
    if who is None or not path.exists():
        return
    owner = path.stat().st_uid
    if owner not in (who[1], 0):
        raise CacheError(
            f"{path} is owned by uid {owner}, not {who[0]} (uid {who[1]}) or root. "
            "razerfw will not write firmware into a directory that does not "
            "belong to the user who invoked it."
        )


def restore_owner(path: Path) -> None:
    """Hand a path we created under `sudo` back to the invoking user.

    Without this, a root-level flash leaves root-owned files in the user's cache
    and the next unprivileged `razerfw extract` cannot overwrite them. Failures
    are ignored: the cache is a convenience, and refusing to proceed because a
    `chown` did not take would be worse than a wrongly-owned file.
    """
    who = invoking_user()
    if who is None:
        return
    _, uid, gid = who
    targets = [path]
    if path.is_dir():
        for root, dirs, files in os.walk(path):
            targets.extend(Path(root) / name for name in dirs + files)
    for target in targets:
        try:
            os.chown(target, uid, gid, follow_symlinks=False)
        except OSError:
            continue
