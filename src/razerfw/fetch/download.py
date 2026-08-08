"""Download an official Razer updater .exe, verifying its sha256 as it streams.

Firmware is cached outside the repo (default ~/.cache/razerfw) and never
committed. A checksum mismatch is a hard failure with no override (CLAUDE.md).

`DEFAULT_CACHE` is re-exported from `fetch/cache.py`, which decides where that
is -- under `sudo` it is the *invoking* user's cache, not root's, so the copy a
rehearsal verifies is the copy a flash writes. Existing callers import it from
here, so it stays importable from here.
"""

from __future__ import annotations

import hashlib
import os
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
    caller already learned the hash (e.g. re-running contribute).
    """
    check_owner(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    restore_owner(cache_dir)

    if known_sha256 is not None:
        known = known_sha256.lower()
        cached = cache_dir / f"{known}.exe"
        if cached.exists() and _sha256(cached) == known:
            return cached, known

    tmp = cache_dir / ".unpinned.part"
    digest = hashlib.sha256()
    with opener(url) as stream, open(tmp, "wb") as out:
        while chunk := stream.read(_CHUNK):
            digest.update(chunk)
            out.write(chunk)

    final = cache_dir / f"{digest.hexdigest()}.exe"
    os.replace(tmp, final)
    restore_owner(final)
    return final, digest.hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
