"""The shared verification core behind `razerfw index verify` and the PR CI job.

Expected failures become `Finding`s rather than exceptions so one bad entry
cannot hide the others -- the same isolation rule `run_check` follows for
devices. A contributor whose PR touches four entries needs to hear about all
four problems in one CI run, not the first one and a traceback.

`verify_release_from_roots` is the oracle's logic
(`tests/fetch/test_shipped_index_hashes.py`) made callable outside pytest, and
that test now runs through it, so there is exactly one implementation of "does
the indexed sha256 still describe what the vendor's updater produces". Network
verification wraps it in the rest of the loop: download the pinned URL, compare
the updater hash, unpack, then rebuild every resource blob and compare.

⚠ **This grants nothing.** A Finding-free verify says the index still matches
the vendor's bytes; it is not the authorization to write. That remains the
index sha256 checked in `core/payload.py` immediately before device I/O.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path

from razerfw.fetch.assemble import AssembleError, assemble_from_file, find_resources_file
from razerfw.fetch.cache import CacheError
from razerfw.fetch.download import _default_opener, download_firmware
from razerfw.fetch.errors import FetchError
from razerfw.fetch.extract import _default_runner, unpack_updater
from razerfw.index.schema import BlobSource, FirmwareRelease, IndexEntry

__all__ = [
    "Finding",
    "changed_entries",
    "verify_network_entry",
    "verify_release_from_roots",
]

#: Everything the cache layer can refuse with. `CacheError` is deliberately
#: named alongside `FetchError` rather than folded under it: `check_owner`
#: raises it to refuse writing firmware into a directory that is not the
#: invoking user's, which is a safety refusal, not a download that went wrong,
#: and it should stay a distinct type for anyone who later wants to tell them
#: apart. What matters here is only that neither escapes as an exception --
#: `CacheError` subclasses plain `Exception`, so catching `FetchError` alone
#: would let a `sudo` run against an unowned cache abort the whole batch on its
#: first entry.
_CACHE_AND_FETCH = (FetchError, CacheError)

#: Everything fetching a URL can fail with that is *not* a razerfw error.
#: Enumerated rather than caught as a bare `Exception`, because a real bug in
#: the assembler should still crash loudly -- only the failures a bad index
#: entry or a bad network day can produce belong in a Finding.
#:
#: - `OSError` covers urllib's `URLError`/`HTTPError`, TLS and connection
#:   resets, and every filesystem failure writing into the cache.
#: - `HTTPException` (`IncompleteRead`, `BadStatusLine`) is **not** an
#:   `OSError`: a vendor server that closes mid-body lands here.
#: - `ValueError` is what `urlopen` raises for a URL with no usable scheme, and
#:   `devices.yaml` does not validate the scheme -- so a contributor writing
#:   `example.com/u.exe` is a PR typo, and without this it is the one typo that
#:   aborts the whole CI batch instead of failing one line.
_TRANSPORT_FAILURES = (OSError, HTTPException, ValueError)


@dataclass(frozen=True)
class Finding:
    """One thing wrong with one index entry. Never raised, always collected."""

    usb_id: str
    message: str


def verify_release_from_roots(
    entry: IndexEntry,
    release: FirmwareRelease,
    roots: Sequence[Path],
) -> list[Finding]:
    """Check every resource blob's hash against already-extracted trees.

    Roots are searched in order and the first one carrying the blob's resource
    keys wins -- Razer reuses `DeviceUpdater.resources` across products, so the
    keys, not a filename, are what identify the right tree.

    Three outcomes per blob, and the difference between the first two is
    load-bearing for the oracle, which treats "not found" as a skip:

    - **no root carries the keys** -- nothing was checked. Reported so a caller
      can tell it apart from a pass, but it is not evidence of a bad index.
    - **a root carries the keys and the rebuild failed** -- a real finding. The
      bytes are there and the assembler could not turn them into an image.
    - **rebuilt, hash differs** -- the index no longer describes the vendor's
      output.
    """
    findings: list[Finding] = []
    for blob in release.blobs:
        if blob.source is not BlobSource.RESOURCE:
            # SFX blobs are plain file-hash checks, made by `verify_blob` at
            # extraction time; there is nothing to rebuild. None are indexed
            # today -- no Razer updater ships a usable .bin.
            continue
        finding = _verify_blob_from_roots(entry, blob, roots)
        if finding is not None:
            findings.append(finding)
    return findings


def _verify_blob_from_roots(entry, blob, roots: Sequence[Path]) -> Finding | None:
    for root in roots:
        if not root.is_dir():
            continue
        try:
            source = find_resources_file(root, blob)
        except AssembleError:
            # This tree does not carry the blob's keys (or carries them
            # ambiguously). Neither is this blob's problem -- try the next.
            continue
        try:
            image = assemble_from_file(source, blob)
        except (AssembleError, OSError) as exc:
            # The keys are right here and the image would not come out. That is
            # a real failure and must not be softened into "not found": the
            # oracle skips on not-found, so reporting it that way would turn an
            # assembler regression green.
            return Finding(
                entry.usb_id,
                f"blob {blob.role!r}: could not be rebuilt from {source}: {exc}",
            )
        reproduced = hashlib.sha256(image).hexdigest()
        if reproduced == blob.sha256.lower():
            return None
        return Finding(
            entry.usb_id,
            f"blob {blob.role!r}: rebuilt sha256 {reproduced} does not match "
            f"the indexed {blob.sha256.lower()}",
        )
    return Finding(
        entry.usb_id,
        f"blob {blob.role!r}: no root contains its resource keys "
        f"({blob.line_key or blob.sector_key or blob.key})",
    )


def verify_network_entry(
    entry: IndexEntry,
    cache_dir: Path,
    opener: Callable = _default_opener,
    runner: Callable = _default_runner,
) -> list[Finding]:
    """Download each pinned release and verify the updater and blob hashes.

    Every release is attempted even after an earlier one fails, and every
    failure mode below is a `Finding`: a dead or malformed vendor URL, a
    re-uploaded installer (`ChecksumMismatch`), a cache the invoking user does
    not own (`CacheError`), a 7z that will not open the file (`ExtractError`).
    """
    findings: list[Finding] = []
    for release in entry.firmware:
        findings.extend(_verify_one_release(entry, release, cache_dir, opener, runner))
    return findings


def _verify_one_release(entry, release, cache_dir, opener, runner) -> list[Finding]:
    where = f"release {release.version}"
    try:
        exe = download_firmware(
            release.url, release.sha256, cache_dir=cache_dir, opener=opener
        )
    except _CACHE_AND_FETCH as exc:
        return [Finding(entry.usb_id, f"{where}: updater sha256/download failed: {exc}")]
    except _TRANSPORT_FAILURES as exc:
        return [Finding(entry.usb_id, f"{where}: download failed: {exc}")]

    if not release.blobs:
        # Provenance tier: the pinned updater hash was the whole claim, and it
        # just held. Nothing to unpack.
        return []

    # Safe as a path component: `usb_id` is regex-gated to `xxxx:xxxx` and
    # `Version.raw` to dotted-numeric, so neither can carry a separator.
    dest = cache_dir / f"verify-{entry.usb_id.replace(':', '')}-{release.version}"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        unpack_updater(exe, dest, runner)
    except (*_CACHE_AND_FETCH, OSError) as exc:
        return [Finding(entry.usb_id, f"{where}: unpack failed: {exc}")]

    return verify_release_from_roots(entry, release, roots=[dest])


def changed_entries(
    old: Sequence[IndexEntry], new: Sequence[IndexEntry]
) -> list[IndexEntry]:
    """Entries in `new` that are absent from or different in `old`.

    What a PR job verifies. Removals are deliberately not reported: a deleted
    entry has nothing left to check against the vendor.
    """
    before = {entry.usb_id: entry for entry in old}
    return [entry for entry in new if before.get(entry.usb_id) != entry]
