"""Download an official Razer updater .exe, verifying its sha256 as it streams.

Firmware is cached outside the repo (default ~/.cache/razerfw) and never
committed. A checksum mismatch is a hard failure with no override (CLAUDE.md).
`download_unpinned` is the one exception: trust-on-first-use for a vendor
updater nobody has pinned a hash for yet.

`DEFAULT_CACHE` is re-exported from `fetch/cache.py`, which decides where that
is -- under `sudo` it is the *invoking* user's cache, not root's, so the copy a
rehearsal verifies is the copy a flash writes. Existing callers import it from
here, so it stays importable from here.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO

from razerfw.fetch.cache import DEFAULT_CACHE, check_owner, restore_owner
from razerfw.fetch.errors import ChecksumMismatch

__all__ = ["DEFAULT_CACHE", "download_firmware", "download_unpinned"]

_CHUNK = 65536

#: An opener takes a URL and returns a readable binary stream.
Opener = Callable[[str], IO[bytes]]


def _default_opener(url: str) -> IO[bytes]:
    return urllib.request.urlopen(url)  # noqa: S310 - https-only URLs from the index


def download_firmware(
    url: str,
    expected_sha256: str,
    cache_dir: Path = DEFAULT_CACHE,
    opener: Opener = _default_opener,
) -> Path:
    """Return the path to the cached, checksum-verified .exe, downloading if needed."""
    expected = expected_sha256.lower()
    check_owner(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    restore_owner(cache_dir)
    final = cache_dir / f"{expected}.exe"

    if final.exists() and _sha256(final) == expected:
        return final

    tmp = cache_dir / f".{expected}.part"
    digest = hashlib.sha256()
    with opener(url) as stream, open(tmp, "wb") as out:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
            out.write(chunk)

    if digest.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise ChecksumMismatch(
            f"downloaded {url} sha256 {digest.hexdigest()} != expected {expected}"
        )

    os.replace(tmp, final)
    restore_owner(final)
    return final


def download_unpinned(
    url: str,
    cache_dir: Path = DEFAULT_CACHE,
    opener: Opener = _default_opener,
    known_sha256: str | None = None,
) -> tuple[Path, str]:
    """Download without a pinned hash and return (path, computed sha256).

    Trust-on-first-use for `razerfw contribute`: the very first pinning of a
    vendor updater has no expected hash yet. The computed digest is returned
    for the contributor to publish; CI re-downloads from the same URL later
    and compares. `known_sha256` short-circuits to the pinned path when the
    caller already learned the hash (e.g. re-running contribute) -- but if
    the cached file's content no longer matches it, that's stale or tampered
    state, not a fact to trust, so it re-downloads and returns the freshly
    computed digest instead of raising: TOFU has no earlier answer to be
    wrong against.
    """
    check_owner(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    restore_owner(cache_dir)

    if known_sha256 is not None:
        known = known_sha256.lower()
        cached = cache_dir / f"{known}.exe"
        if cached.exists() and _sha256(cached) == known:
            return cached, known

    # Unique per call: unlike download_firmware's `.{expected}.part`, there's
    # no hash yet to namespace this by, so a fixed name would let concurrent
    # `contribute` runs against the same cache_dir clobber each other's
    # in-flight download.
    fd, tmp_name = tempfile.mkstemp(dir=cache_dir, prefix=".unpinned-", suffix=".part")
    tmp = Path(tmp_name)
    digest = hashlib.sha256()
    try:
        with opener(url) as stream, os.fdopen(fd, "wb") as out:
            while chunk := stream.read(_CHUNK):
                digest.update(chunk)
                out.write(chunk)
        final = cache_dir / f"{digest.hexdigest()}.exe"
        os.replace(tmp, final)
    except BaseException:
        # Unlike the fixed name this replaced, a unique temp name is never
        # reused, so it would never self-heal by truncation on a later call --
        # any failure here (network, disk, or the rename itself) has to clean
        # up after itself or every failed attempt leaves permanent litter.
        # Once os.replace above has succeeded, tmp no longer exists, so this
        # is a harmless no-op on the success path.
        tmp.unlink(missing_ok=True)
        raise

    # mkstemp always creates 0600, ignoring umask, and restore_owner below only
    # ever chowns -- never chmods. Left alone that puts a mode-0600 file next
    # to download_firmware's 0644 ones in the same cache dir, and if the chown
    # fallback below is ever hit (its own docstring: failures are ignored),
    # this file stays root-owned *and* unreadable rather than just
    # root-owned. Match download_firmware's sibling files explicitly.
    os.chmod(final, 0o644)
    restore_owner(final)
    return final, digest.hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
