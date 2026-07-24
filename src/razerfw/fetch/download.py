"""Download an official Razer updater .exe, verifying its sha256 as it streams.

Firmware is cached outside the repo (default ~/.cache/razerfw) and never
committed. A checksum mismatch is a hard failure with no override (CLAUDE.md).
"""

from __future__ import annotations

import hashlib
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import IO

from razerfw.fetch.errors import ChecksumMismatch

DEFAULT_CACHE = Path.home() / ".cache" / "razerfw"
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
    cache_dir.mkdir(parents=True, exist_ok=True)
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
    return final


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
