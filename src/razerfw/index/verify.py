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
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from http.client import HTTPException
from pathlib import Path

from razerfw.fetch.assemble import (
    AssembleError,
    ambiguous_resources_message,
    assemble,
    find_resources_files,
    required_keys,
)
from razerfw.fetch.cache import CacheError
from razerfw.fetch.dotnet_resources import ResourceError, read_resources
from razerfw.fetch.download import _default_opener, download_firmware
from razerfw.fetch.draft import declared_pid, device_index_for_line_key
from razerfw.fetch.errors import ChecksumMismatch, FetchError
from razerfw.fetch.extract import _default_runner, unpack_updater
from razerfw.index.schema import (
    Blob,
    BlobEncoding,
    BlobSource,
    FirmwareRelease,
    IndexEntry,
)

__all__ = [
    "Finding",
    "FindingKind",
    "changed_entries",
    "verify_network_entry",
    "verify_release_from_roots",
]

#: razerfw's own refusals: the cache layer declining to be written to, and any
#: `FetchError` that is not the `ChecksumMismatch` split out at the call site.
#: These get different wording from a network failure because they are a
#: different thing to tell a contributor -- nothing is wrong with their PR.
#:
#: `CacheError` is named alongside `FetchError` rather than reparented under
#: it: `check_owner` raises it to refuse writing firmware into a directory that
#: is not the invoking user's, which is a safety refusal, not a download that
#: went wrong, and folding it into the generic fetch bucket would make it
#: catchable by accident. What matters here is only that neither escapes --
#: `CacheError` subclasses plain `Exception`, so catching `FetchError` alone
#: would let a `sudo` run against an unowned cache abort the whole batch on its
#: first entry.
_RAZERFW_REFUSALS = (FetchError, CacheError)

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

#: `Index.load` already gates this (`schema._require_sha256`), which is what
#: covers the real index and the other two sites that build a path out of a
#: digest. Repeated here because `Index.load` is not the only way to reach this
#: function -- the drafter and the tests construct `FirmwareRelease` directly,
#: and `pin` becomes a directory name a few lines below. Same reasoning as
#: `core/payload.py` re-checking a hash the fetch layer already checked: the
#: duplication is the point when the next step writes something.
_SHA256 = re.compile(r"[0-9a-f]{64}")


class FindingKind(StrEnum):
    """What sort of problem a `Finding` records.

    Two consumers branch on this today, and neither can be allowed to depend on
    the message text:

    - `cli/main.py::_verify_exit_code` exits non-zero for every kind *except*
      `NOT_CHECKED`, which is what makes "nothing was examined" different from
      "examined and fine". Get that mapping wrong and `index verify` reports
      success on a run that checked nothing.
    - the shipped-hash oracle skips on `NOT_CHECKED` and asserts on everything
      else.

    `cli/main.py` also prints `kind.value` verbatim so a CI job can grep a
    stable token, which makes these strings part of the module's contract:
    renaming one silently changes what downstream greps match.

    A `StrEnum` rather than a plain `Enum` so `Finding`'s `order=True` works --
    a plain `Enum` member cannot be compared with `<`, which `sorted()` reaches
    for as soon as two Findings tie on `usb_id` and `message`.
    """

    #: A pinned digest does not describe reality: the rebuilt image's hash, or
    #: the downloaded updater's, disagrees with the index -- or the pin is not
    #: a digest at all. Hard failure, and always the entry's fault.
    MISMATCH = "mismatch"
    #: The bytes are present and an image could not be produced from them --
    #: corrupt records, several candidate files we declined to guess between,
    #: an index entry that describes the layout incompletely, or an updater
    #: that does not contain the resources the entry promises. Hard failure,
    #: and not the same as having found nothing to look at.
    UNREBUILDABLE = "unrebuildable"
    #: The artifact could not be obtained or opened: dead or malformed URL,
    #: network trouble, a cache we may not write, no working unpacker. May be
    #: transient and may be nobody's fault.
    UNAVAILABLE = "unavailable"
    #: Nothing was checked, because nothing was available to check against --
    #: no *pre-existing local* tree carries this blob's keys. Only
    #: `verify_release_from_roots` called on cache roots can produce this, and
    #: it is the oracle's skip. A network verify never can: its one root is the
    #: tree it just unpacked from the pinned updater, so finding nothing there
    #: is `UNREBUILDABLE`, not an absence of evidence.
    NOT_CHECKED = "not_checked"


@dataclass(frozen=True, order=True)
class Finding:
    """One thing wrong with one index entry. Never raised, always collected.

    Frozen so it is hashable, and ordered so a caller can sort or de-duplicate
    a batch without discovering that `sorted()` raises `TypeError` on a frozen
    dataclass that only defines `==`. No consumer sorts them today; this is
    about the type being safe to use that way, not a claim that anything does.
    `kind` carries no default on purpose: a Finding whose category nobody
    considered is how an ambiguity refusal came to be reported as a skip.
    """

    usb_id: str
    message: str
    kind: FindingKind


def verify_release_from_roots(
    entry: IndexEntry,
    release: FirmwareRelease,
    roots: Sequence[Path],
) -> list[Finding]:
    """Check every resource blob's hash against already-extracted trees.

    Roots are searched in order and the first one carrying the blob's resource
    keys wins -- Razer reuses `DeviceUpdater.resources` across products, so the
    keys, not a filename, are what identify the right tree.

    Four outcomes per blob, distinguished by `Finding.kind`, and the line
    between `NOT_CHECKED` and everything else is load-bearing: the oracle
    treats `NOT_CHECKED` as a skip, so anything misfiled under it turns the
    only oracle in the project green by not running.

    - **no root carries the keys** -- `NOT_CHECKED`. Nothing was examined.
    - **several files carry them** -- `UNREBUILDABLE`. The bytes are present
      and we declined to guess between candidates. A refusal, not an absence.
    - **the keys are there and the rebuild failed** -- `UNREBUILDABLE`.
    - **rebuilt, hash differs** -- `MISMATCH`.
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


def _names_another_device(
    entry: IndexEntry, blob: Blob, resources: dict[str, object], source: Path
) -> Finding | None:
    """Refuse an entry that pins a *sibling device's* image from the same updater.

    Everything else here checks that the bytes are what the index says. This
    checks that they are the bytes of the **right device**, which nothing else
    in the pipeline does:

    - `line_key`/`count_key` and `sha256` all come from the same contributor,
      so an entry for `1532:02a2` that points `line_key` at `Dev1FWLine` and
      pins *that* image's honest hash reproduces perfectly. Every hash check
      downstream agrees, because the hash is genuinely the hash of those bytes.
    - `select_usb_blob` then sees one USB blob with a load address, the family
      gate passes (the driver really is this entry's driver), and
      `fetch_verified_image`'s constraint-3 check passes for the same reason.

    The only thing left between a wrong-device image and a flash would be a
    human noticing `Dev1` against `Dev2` in a diff -- and the contribution flow
    invites editing exactly those lines, since the drafter emits `role: device`
    for a reviewer to rename.

    The updater declares the binding itself: image family `Dev<N>FWLine`
    belongs to the device whose product id is `PID<N>`. So the entry's own
    `usb_id` can be checked against the table rather than trusted. Blobs with
    no `Dev<N>` shape -- `DockFWLine`, sector families, raw keys, SFX paths --
    are single-device updaters with nothing to cross-check, and pass through.
    """
    index = device_index_for_line_key(blob.line_key)
    if blob.encoding is not BlobEncoding.INTEL_HEX_LINES or index is None:
        return None

    product = entry.usb_id.split(":")[-1]
    pid = declared_pid(resources, index)
    if pid is None:
        # A `Dev<N>` key in a table that declares no `PID<N>`: the binding this
        # check depends on is absent, so ownership cannot be established. Not a
        # pass -- unverifiable is not verified.
        return Finding(
            entry.usb_id,
            f"blob {blob.role!r}: line_key {blob.line_key!r} names device "
            f"{index} of this updater, but {source.name} declares no PID{index} "
            "to check that against, so which device this image belongs to "
            "cannot be established",
            FindingKind.UNREBUILDABLE,
        )
    if pid.lower() != product.lower():
        return Finding(
            entry.usb_id,
            f"blob {blob.role!r}: line_key {blob.line_key!r} names device "
            f"{index} of this updater, which declares PID{index}={pid}, but "
            f"this entry is for {entry.usb_id}. The entry would pin another "
            f"device's firmware image; use the Dev<N>FWLine family whose "
            f"PID<N> is {product}",
            FindingKind.MISMATCH,
        )
    return None


def _verify_blob_from_roots(
    entry: IndexEntry, blob: Blob, roots: Sequence[Path]
) -> Finding | None:
    try:
        # A property of the blob, not of any root: if the index describes this
        # image incompletely, no tree can rebuild it, so ask once and call it
        # what it is rather than reporting an absence from every root in turn.
        wanted = required_keys(blob)
    except AssembleError as exc:
        # `required_keys` already names the blob in its message.
        return Finding(entry.usb_id, str(exc), FindingKind.UNREBUILDABLE)

    matches: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        matches = find_resources_files(root, blob)
        if matches:
            break

    if not matches:
        return Finding(
            entry.usb_id,
            f"blob {blob.role!r}: no root contains its resource keys "
            f"({', '.join(sorted(wanted))})",
            FindingKind.NOT_CHECKED,
        )
    if len(matches) > 1:
        # One tree holding two files with the same keys: an updater shipping a
        # spare copy, or two products' resources unpacked over each other.
        # Declining to guess is right -- but reporting the refusal as
        # NOT_CHECKED would make the oracle skip instead of fail.
        return Finding(entry.usb_id, ambiguous_resources_message(blob, matches),
                       FindingKind.UNREBUILDABLE)

    source = matches[0]
    try:
        resources = read_resources(source)
    except (ResourceError, OSError) as exc:
        return Finding(
            entry.usb_id,
            f"blob {blob.role!r}: could not be rebuilt from {source}: {exc}",
            FindingKind.UNREBUILDABLE,
        )

    wrong_device = _names_another_device(entry, blob, resources, source)
    if wrong_device is not None:
        return wrong_device

    try:
        image = assemble(resources, blob)
    except (AssembleError, OSError) as exc:
        return Finding(
            entry.usb_id,
            f"blob {blob.role!r}: could not be rebuilt from {source}: {exc}",
            FindingKind.UNREBUILDABLE,
        )

    reproduced = hashlib.sha256(image).hexdigest()
    if reproduced == blob.sha256.lower():
        return None
    return Finding(
        entry.usb_id,
        f"blob {blob.role!r}: rebuilt sha256 {reproduced} does not match "
        f"the indexed {blob.sha256.lower()}",
        FindingKind.MISMATCH,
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


def _verify_one_release(
    entry: IndexEntry,
    release: FirmwareRelease,
    cache_dir: Path,
    opener: Callable,
    runner: Callable,
) -> list[Finding]:
    where = f"release {release.version}"
    pin = release.sha256.lower()
    if not _SHA256.fullmatch(pin):
        # `devices.yaml` types this field as a plain string, so "is it even a
        # digest" is a real thing to tell a contributor -- and it has to be
        # settled before `pin` is used as a path component below.
        return [Finding(entry.usb_id,
                        f"{where}: sha256 {release.sha256!r} is not a sha256 digest",
                        FindingKind.MISMATCH)]
    try:
        exe = download_firmware(
            release.url, release.sha256, cache_dir=cache_dir, opener=opener
        )
    except ChecksumMismatch as exc:
        # Split out from the rest of `FetchError`: this one says the vendor
        # re-uploaded the installer, which is the contributor's problem and the
        # whole point of pinning. An unowned cache or a missing 7z below is
        # neither, and CI needs to tell them apart.
        return [Finding(entry.usb_id, f"{where}: updater sha256 changed: {exc}",
                        FindingKind.MISMATCH)]
    except _RAZERFW_REFUSALS as exc:
        # razerfw declined, rather than the network failing. Worth saying so:
        # nothing is wrong with the entry and re-running will not help until
        # the operator fixes their cache.
        return [Finding(entry.usb_id, f"{where}: cannot use the cache: {exc}",
                        FindingKind.UNAVAILABLE)]
    except _TRANSPORT_FAILURES as exc:
        return [Finding(entry.usb_id, f"{where}: download failed: {exc}",
                        FindingKind.UNAVAILABLE)]

    if not release.blobs:
        # Provenance tier: the pinned updater hash was the whole claim, and it
        # just held. Nothing to unpack.
        return []

    # Keyed by the updater's **content**, not by (usb_id, version). The tree's
    # contents are decided by which exe was unpacked, so that is what the name
    # has to say. `7z x -y -o<dest>` merges into an existing directory rather
    # than replacing it, so a version-keyed name accumulates across installers:
    # re-pin the same version at a different exe whose archive no longer
    # carries the firmware resources, and the blob rebuilds from the previous
    # installer's leftovers and reports green -- the re-uploaded-installer case
    # this module exists to catch. Same exe means the same directory, so reuse
    # stays correct by construction and an unchanged index still does no work.
    # `pin` is gated to 64 hex above, so it is safe as a path component.
    dest = cache_dir / f"verify-{pin}"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        unpack_updater(exe, dest, runner)
    except (*_RAZERFW_REFUSALS, OSError) as exc:
        return [Finding(entry.usb_id, f"{where}: unpack failed: {exc}",
                        FindingKind.UNAVAILABLE)]

    return [_promote_not_checked(finding)
            for finding in verify_release_from_roots(entry, release, roots=[dest])]


def _promote_not_checked(finding: Finding) -> Finding:
    """`NOT_CHECKED` cannot mean "nothing to check against" on the network path.

    `verify_release_from_roots` reports `NOT_CHECKED` when no root carries a
    blob's keys, which for the oracle's pre-existing cache roots correctly
    means "no cached updater covers this, skip". Here the single root is the
    tree just unpacked **from the pinned updater itself**, so finding nothing
    in it is not an absence of evidence -- it is evidence: the download does
    not contain the image the index promises, which is exactly what a
    re-uploaded installer looks like.

    Leaving both meanings on one value would be a trap rather than an
    imprecision, because the documented consumer mapping is
    `NOT_CHECKED -> skip`. Promoted unconditionally here rather than behind a
    flag on `verify_release_from_roots`, so the two callers cannot be
    configured into agreeing.
    """
    if finding.kind is not FindingKind.NOT_CHECKED:
        return finding
    return replace(
        finding,
        message=(
            f"{finding.message}; that root is the pinned updater's own "
            "unpacked tree, so the download does not contain the image the "
            "index promises"
        ),
        kind=FindingKind.UNREBUILDABLE,
    )


def changed_entries(
    old: Sequence[IndexEntry], new: Sequence[IndexEntry]
) -> list[IndexEntry]:
    """Entries in `new` that are absent from or different in `old`.

    What a PR job verifies. Removals are deliberately not reported: a deleted
    entry has nothing left to check against the vendor.
    """
    before = {entry.usb_id: entry for entry in old}
    return [entry for entry in new if before.get(entry.usb_id) != entry]
