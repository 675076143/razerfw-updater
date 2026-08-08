"""Orchestrate `razerfw contribute`: detect, verify by reading, pin, draft, emit.

Strictly read-only on hardware. The recognition tier's proof is one direct
version read with the contributed driver/transaction-id -- deliberately
`read_version_over_hidraw`, never the layered reader, because OpenRazer's
D-Bus/sysfs sources answer without exercising the contributed pairing at all
(and lie besides; see docs/known-issues.md).

Every refusal in this module is read by a stranger who has never seen the
codebase, so each one says what to do next. In particular a `DraftRefusal` is
rendered as prose and the run still succeeds: refusing to draft blobs is not
refusing to contribute, and the provenance tier it falls back to is a complete
and useful entry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from typing import Callable, Sequence

from razerfw.core.device import DetectedDevice
from razerfw.core.select import SelectionError, select_device
from razerfw.core.session import read_version_over_hidraw
from razerfw.core.version import Version
from razerfw.drivers.base import DriverError
from razerfw.drivers.registry import UnknownDriverError, driver_for
from razerfw.fetch.assemble import AssembleError, assemble
from razerfw.fetch.cache import CacheError, restore_owner
from razerfw.fetch.dotnet_resources import ResourceError, read_resources
from razerfw.fetch.download import download_unpinned
from razerfw.fetch.draft import DraftRefusal, FamilyInfo, draft_blobs, parse_family
from razerfw.fetch.errors import FetchError
from razerfw.fetch.extract import _INSTALL_HINT, unpack_updater
from razerfw.fetch.inventory import inventory_markdown
from razerfw.index.emit import entry_to_yaml
from razerfw.index.resolver import is_bootloader_id, resolve, resolve_bootloader
from razerfw.index.schema import Blob, FirmwareRelease, Index, IndexEntry, Trust
from razerfw.transport.base import TransportError

#: Everything fetching the updater can fail with that is not a razerfw refusal.
#: Enumerated rather than caught as a bare `Exception` so a genuine bug still
#: crashes loudly. Same three as `index/verify.py`, for the same reasons:
#: `OSError` covers urllib's `URLError`/`HTTPError` and the filesystem;
#: `HTTPException` (a server closing mid-body) is not an `OSError`; and
#: `ValueError` is what `urlopen` raises for a URL with no usable scheme,
#: which is exactly the typo a first-time contributor makes.
_FETCH_FAILURES = (OSError, HTTPException, ValueError, FetchError)

#: The note every contributed entry carries. It says what was actually proven,
#: which is one read -- not that the device flashes.
_VERIFIED_NOTE = (
    "Contributed via razerfw contribute; the driver/transaction-id pairing "
    "was verified by reading the version off the device."
)

#: Appended when blobs were drafted. The terminal warning scrolls away; the
#: reviewer reads `devices.yaml`, so the warning has to live in the entry.
_DRAFT_NOTE = (
    " The firmware blobs below were DRAFTED automatically from the updater's "
    "own metadata and have never been flash-tested; their role names are "
    "placeholders a reviewer must replace."
)


class ContributeError(Exception):
    """A refusal. Nothing has been written to any device, ever, by this module."""


@dataclass
class ContributeResult:
    entry_yaml: str
    report_path: Path | None
    messages: list[str] = field(default_factory=list)
    #: Things that went wrong *after* the contribution succeeded -- today only
    #: a report that could not be written. Separate from `messages` because
    #: those are the record of what was proven and are printed as `# ` comment
    #: lines that a contributor pipes straight into `devices.yaml`; a warning
    #: is for the human, belongs on stderr, and must not change the exit code.
    warnings: list[str] = field(default_factory=list)

    @property
    def messages_text(self) -> str:
        return "\n".join(self.messages)


def _sentence(exc: BaseException) -> str:
    """An exception's text as a sentence, safe to join our own prose onto.

    The transport's messages already end in a full stop and the drivers' do
    not, so a fixed `f"{exc}. "` produced `...or run with sudo.. Nothing was`
    for the single most common first-run failure, and a fixed `f"{exc} "`
    would run two sentences together for the other half.
    """
    text = str(exc).strip()
    return text if text.endswith((".", "!", "?")) else text + "."


@dataclass(frozen=True)
class _FamilyMatch:
    """One `.resources` file that declares the connected device."""

    name: str
    resources: dict[str, object]
    info: FamilyInfo


@dataclass(frozen=True)
class _Unpacked:
    """The unpacked updater tree and every resource table read out of it."""

    #: The updater's sha256 -- what both the tree and the report are named for.
    sha256: str
    dest: Path
    resources_by_file: dict[str, dict[str, object]]


def _candidate_entry(
    device: DetectedDevice, driver: str, transaction_id: int, name: str | None
) -> IndexEntry:
    return IndexEntry(
        name=name or device.name,
        usb_id=device.usb_id,
        driver=driver,
        trust=Trust.UNTESTED,
        bootloader_usb_id=None,
        notes=_VERIFIED_NOTE,
        firmware=(),
        transaction_id=transaction_id,
    )


def run_contribute(
    *,
    devices: Sequence[DetectedDevice],
    index: Index,
    selector: str,
    driver: str,
    transaction_id: int,
    name: str | None,
    updater_url: str | None,
    updater_version: str | None,
    draft: bool,
    cache_dir: Path,
    read_version: Callable = read_version_over_hidraw,
    opener: Callable | None = None,
    unpack: Callable = unpack_updater,
) -> ContributeResult:
    """Produce a ready-to-PR index entry for a device the index does not know.

    Ordered so that everything decidable from the invocation alone is decided
    before the device is touched: a stranger who mistyped a flag should not
    have to unplug and re-plug a keyboard to find that out.
    """
    # --- invocation errors: no device I/O, no network, no cache writes ---
    if draft and updater_url is None:
        raise ContributeError(
            "--draft-blobs needs --updater-url: blobs are drafted from the "
            "vendor updater's own metadata, so there is nothing to draft from "
            "without it. Drop --draft-blobs to contribute the recognition "
            "tier on its own -- that is a complete, useful entry."
        )
    requested_version: Version | None = None
    if updater_version is not None:
        requested_version = Version.parse(updater_version)
        if requested_version is None:
            raise ContributeError(
                f"unparseable --updater-version {updater_version!r}: it must "
                "be dotted decimal, exactly as the vendor writes it (for "
                "example 1.02.00). Nothing has been downloaded."
            )

    # --- picking the device ---
    if not devices:
        raise ContributeError(
            "no Razer devices detected. Plug the device in, and if it is "
            "connected check that you can read its hidraw node (contribute "
            "usually needs sudo)."
        )
    try:
        device = select_device(list(devices), selector)
    except SelectionError as exc:
        raise ContributeError(str(exc)) from exc

    # Before `resolve`, which matches `usb_id` only: a device stranded in its
    # bootloader presents a different PID, answers no version query, and would
    # otherwise be reported as a wrong transaction id -- sending a contributor
    # off to re-read OpenRazer's source over a problem that is not theirs.
    if is_bootloader_id(device.usb_id) or resolve_bootloader(index, device) is not None:
        raise ContributeError(
            f"{device.usb_id} is a Razer bootloader, not a device in normal "
            "operation -- a previous firmware flash may have been interrupted. "
            "A bootloader answers no version query, so there is nothing to "
            "verify against it. Run `razerfw check`, which prints the recovery "
            "command for it."
        )
    if resolve(index, device) is not None:
        raise ContributeError(
            f"{device.usb_id} is already indexed; contribute is for devices "
            "the index does not know. If its entry is wrong, open an issue or "
            "a PR editing that entry instead."
        )
    if device.hidraw_path is None:
        raise ContributeError(
            f"{device.usb_id} has no hidraw node, so contribute cannot verify "
            "a read against it -- Linux exposes this device over its control "
            "endpoint only, and razerfw has no read path there. Please open an "
            "issue with the output of `razerfw check` rather than a PR."
        )
    try:
        driver_for(driver)
    except UnknownDriverError as exc:
        raise ContributeError(
            f"{exc}. Pick the family driver that matches how OpenRazer talks "
            "to your device; see CONTRIBUTING.md."
        ) from exc

    entry = _candidate_entry(device, driver, transaction_id, name)
    messages: list[str] = []

    # --- the verification: one read, with exactly the contributed pairing ---
    #
    # The two failures are split because they mean opposite things and only
    # one of them is about the contribution. Every /dev/hidraw* node is
    # root-owned `crw-------`, so a forgotten `sudo` is the single most likely
    # first run of this command -- and folded into one handler it was reported
    # as "the driver or the transaction id is likely wrong", sending a
    # contributor off to re-read OpenRazer's source over a file permission.
    # Same class of harm the bootloader divert above prevents, on a far more
    # common cause.
    try:
        version = read_version(device, entry)
    except TransportError as exc:
        raise ContributeError(
            f"cannot reach {device.usb_id}: {_sentence(exc)} Nothing was "
            "written to the device. This is about access to the device node, "
            "not about what you passed: the driver and transaction id have "
            "not been tested yet, so there is nothing to change about them."
        ) from exc
    except DriverError as exc:
        raise ContributeError(
            f"{device.usb_id} did not answer a {driver} read at transaction "
            f"id 0x{transaction_id:02x}: {_sentence(exc)} Nothing was written "
            "to the device. The device node opened fine, so this is the "
            "driver or the transaction id: try the other drivers (kraken, "
            "ornata, standard) and the transaction id OpenRazer's driver for "
            "this family sends -- CONTRIBUTING.md says where to find it."
        ) from exc
    messages.append(
        f"verified: {device.usb_id} answered a {driver} read "
        f"(transaction id 0x{transaction_id:02x}) with version {version}"
    )

    unpacked: _Unpacked | None = None
    if updater_url is not None:
        entry, unpacked = _pin_provenance(
            entry, device, updater_url, requested_version, draft,
            cache_dir, opener, unpack, messages,
        )

    entry_yaml = entry_to_yaml(entry)
    warnings: list[str] = []
    report_path = (
        None if unpacked is None
        else _write_report(cache_dir, device, messages, entry_yaml, unpacked, warnings)
    )
    return ContributeResult(
        entry_yaml=entry_yaml, report_path=report_path, messages=messages,
        warnings=warnings,
    )


def _pin_provenance(
    entry: IndexEntry,
    device: DetectedDevice,
    updater_url: str,
    requested_version: Version | None,
    draft: bool,
    cache_dir: Path,
    opener: Callable | None,
    unpack: Callable,
    messages: list[str],
) -> tuple[IndexEntry, _Unpacked]:
    """Download the vendor updater, pin its hash, and optionally draft blobs."""
    # `opener` is threaded through rather than defaulted here so the real
    # default (`download_unpinned`'s urllib opener) stays in one place.
    kwargs: dict = {"cache_dir": cache_dir}
    if opener is not None:
        kwargs["opener"] = opener
    try:
        exe_path, exe_sha256 = download_unpinned(updater_url, **kwargs)
    except CacheError as exc:
        # razerfw declining, not the network failing -- and nothing about the
        # contribution is wrong, so say so rather than implying a bad URL.
        raise ContributeError(
            f"cannot use the cache: {exc}. Nothing is wrong with your device "
            "or the URL."
        ) from exc
    except _FETCH_FAILURES as exc:
        raise ContributeError(
            f"download failed: {updater_url}: {exc}. razerfw follows the URL "
            "exactly as given -- open it in a browser to check it is the "
            "installer itself and not a landing page."
        ) from exc
    messages.append(f"updater pinned: sha256 {exe_sha256}")

    unpacked = _unpack_and_read(exe_path, exe_sha256, cache_dir, unpack)
    pid = f"{device.product_id:04x}"
    matches, refusals = _match_families(unpacked.resources_by_file, pid)

    version = _release_version(matches, refusals, requested_version, messages)
    blobs = _draft(matches, refusals, pid, messages) if draft else ()

    release = FirmwareRelease(
        version=version, url=updater_url, sha256=exe_sha256, blobs=blobs,
    )
    entry = IndexEntry(
        name=entry.name, usb_id=entry.usb_id, driver=entry.driver,
        trust=entry.trust, bootloader_usb_id=entry.bootloader_usb_id,
        notes=entry.notes + (_DRAFT_NOTE if blobs else ""),
        firmware=(release,),
        flash_usb_id=entry.flash_usb_id, transaction_id=entry.transaction_id,
    )
    return entry, unpacked


def _unpack_and_read(
    exe_path: Path, exe_sha256: str, cache_dir: Path, unpack: Callable
) -> _Unpacked:
    """Unpack into a directory named after the updater's **content**.

    Keyed by the sha256 rather than by the device, and that is not a detail.
    `7z x -y -o<dest>` merges into an existing directory rather than replacing
    it, so a device-keyed name accumulates across installers: a second
    `contribute` run against a *different* updater would inventory -- and, with
    --draft-blobs, derive a write authorization from -- the previous
    installer's leftovers. Same trap `index verify` hit and fixed the same way.
    Same exe means the same directory, so reuse stays correct by construction.

    The digest comes straight from `hashlib` in `download_unpinned`, so it is
    64 lowercase hex characters by construction and safe as a path component
    (unlike `index/verify.py`'s, which comes out of contributor-supplied YAML
    and is gated there).
    """
    dest = cache_dir / f"contribute-{exe_sha256}"
    try:
        dest.mkdir(parents=True, exist_ok=True)
        # Hands back the empty directory we just created, and nothing else --
        # NOT the unpacked tree. `unpack_updater` does that itself, in a
        # `finally` that covers a partial unpack too.
        restore_owner(dest)
        unpack(exe_path, dest)
    except CacheError as exc:
        raise ContributeError(
            f"cannot use the cache: {exc}. Nothing is wrong with your device "
            "or the URL."
        ) from exc
    except (FetchError, OSError) as exc:
        # `_INSTALL_HINT` is the marker for "no unpacker on this machine",
        # which is about the operator's system and has nothing to do with the
        # URL -- `extract.py` keeps that text in a constant precisely so it is
        # identifiable rather than guessed at from prose. Everything else here
        # means the bytes at a *contributor-supplied* URL are not an archive,
        # and the generic message ends with `index verify`'s advice ("delete
        # it from the cache and let razerfw download it again"), which is
        # right when the URL is pinned and known-good and wrong when the whole
        # point is that the URL is unverified. A product page returns HTTP 200,
        # so it never reaches the download-failure branch -- this is the one
        # that has to say it.
        if _INSTALL_HINT in str(exc):
            raise ContributeError(f"unpack failed: {_sentence(exc)}") from exc
        raise ContributeError(
            "unpack failed -- razerfw could not open what that URL returned "
            "as an archive. Check --updater-url points at the installer .exe "
            "itself and not at a product or download landing page: a landing "
            f"page downloads successfully and then is not an archive. ({exc})"
        ) from exc

    resources_by_file: dict[str, dict[str, object]] = {}
    for path in sorted(dest.rglob("*.resources")):
        try:
            resources_by_file[str(path.relative_to(dest))] = read_resources(path)
        except (ResourceError, OSError):
            # An updater carries plenty of unrelated resource blobs and one
            # unreadable file must not hide the firmware one next to it.
            continue
    return _Unpacked(
        sha256=exe_sha256, dest=dest, resources_by_file=resources_by_file
    )


def _match_families(
    resources_by_file: dict[str, dict[str, object]], pid: str
) -> tuple[list[_FamilyMatch], dict[str, str]]:
    """Split the resource tables into those declaring `pid` and those refusing.

    Insertion order is the sorted path order from `_unpack_and_read`, so two
    runs over the same tree see the same thing in the same order.
    """
    matches: list[_FamilyMatch] = []
    refusals: dict[str, str] = {}
    for name, resources in resources_by_file.items():
        info = parse_family(resources, device_pid=pid)
        if isinstance(info, DraftRefusal):
            refusals[name] = info.reason
        else:
            matches.append(_FamilyMatch(name=name, resources=resources, info=info))
    return matches, refusals


def _release_version(
    matches: list[_FamilyMatch],
    refusals: dict[str, str],
    requested: Version | None,
    messages: list[str],
) -> Version:
    """The release version: the updater's own claim, or the contributor's.

    Never a mixture. When both are present they must *mean* the same version --
    compared as parsed `Version`s, not as strings, because `2.1` and `2.01.00`
    are the same release written two ways and refusing that would punish a
    contributor for reading the vendor's download page correctly.

    A refusal here ends the run, because a `FirmwareRelease` has nowhere to
    put "no version" and inventing one would be inventing provenance. That is
    the deliberate choice for a non-matching PID with no `--updater-version`:
    refuse, and say the likely cause is the wrong updater. With
    `--updater-version` supplied the same run emits normally with `blobs: []`,
    which is the provenance tier working as intended.
    """
    declared = {match.info.version for match in matches}
    if len(declared) == 1:
        metadata_version = matches[0].info.version
        if requested is not None and requested != metadata_version:
            raise ContributeError(
                f"--updater-version {requested} disagrees with the updater's "
                f"own metadata ({metadata_version}); nothing emitted. Drop the "
                "flag to take the updater's value, which is the one the vendor "
                "shipped."
            )
        messages.append(
            f"release version {metadata_version} came from the updater's own "
            f"metadata ({matches[0].name})"
        )
        return metadata_version

    if requested is None:
        raise ContributeError(_no_version_message(declared, refusals))
    # Deliberately not "the metadata declares none": with several disagreeing
    # tables it declares too many, and a message that says the opposite of
    # what the report right below it shows is worse than a vague one.
    messages.append(
        f"release version {requested} came from --updater-version; the "
        "updater's own metadata does not unambiguously declare one"
    )
    return requested


def _no_version_message(declared: set[Version], refusals: dict[str, str]) -> str:
    """Why no release version could be derived, in the reader's terms.

    This used to say "the updater's metadata layout is unknown" for every
    case, which is false in the most likely one: `parse_family` read
    `DeviceNum` and enumerated the PIDs perfectly well, and simply found that
    none of them is the connected device -- almost always because the wrong
    updater was downloaded. Pointing that reader at reverse-engineering a
    format razerfw already fully understands is the worst possible advice.
    `parse_family`'s own reasons name the real cause, so they are surfaced
    verbatim rather than paraphrased into something less true.
    """
    if len(declared) > 1:
        versions = ", ".join(sorted(str(version) for version in declared))
        return (
            "the updater's resource tables disagree about this device's "
            f"version ({versions}), so razerfw will not pick one; pass "
            "--updater-version with the version from Razer's download page. "
            "Nothing has been emitted."
        )
    if not refusals:
        return (
            "the updater contains no readable .NET resource tables, so it "
            "declares no version razerfw can read; pass --updater-version "
            "with the version from Razer's download page. Nothing has been "
            "emitted."
        )
    # Grouped by reason for the same reason `_draft` groups them: an updater
    # carries many unrelated resource blobs that all refuse identically.
    by_reason: dict[str, list[str]] = {}
    for name, reason in refusals.items():
        by_reason.setdefault(reason, []).append(name)
    detail = " ".join(
        f"({', '.join(names)}) {reason}" for reason, names in by_reason.items()
    )
    return (
        f"no release version could be derived. {detail} Either this is not "
        "the updater for your device -- check Razer's support page for your "
        "exact model -- or it is, and razerfw cannot read a version out of "
        "it, in which case pass --updater-version with the version from the "
        "download page. Nothing has been emitted."
    )


def _draft(
    matches: list[_FamilyMatch],
    refusals: dict[str, str],
    pid: str,
    messages: list[str],
) -> tuple[Blob, ...]:
    """Draft blob entries, or explain in prose why not.

    Never raises: a refusal to draft leaves a complete provenance-tier entry,
    and turning it into an exception would throw away a good contribution over
    an optional extra.
    """
    if len(matches) > 1:
        names = ", ".join(match.name for match in matches)
        messages.append(
            f"draft refused: {len(matches)} resource tables declare PID {pid} "
            f"({names}); a deterministic selection between them is impossible. "
            "Which one razerfw drafted from would come down to filename order "
            "rather than to anything the updater states, and a blob entry is a "
            "write authorization. No updater examined so far ships more than "
            "one resource table, so this is an unfamiliar layout: the "
            "inventory report is the starting point for a manual RE pass."
        )
        return ()
    if not matches:
        if not refusals:
            messages.append(
                "draft refused: the updater unpacked no readable .NET "
                ".resources files, so there is nothing to draft from. The "
                "inventory report lists what it did unpack."
            )
        # Grouped by reason: an updater carries many unrelated resource blobs
        # and they all refuse identically, which as one line per file would
        # bury the run's real output.
        by_reason: dict[str, list[str]] = {}
        for name, reason in refusals.items():
            by_reason.setdefault(reason, []).append(name)
        for reason, names in by_reason.items():
            messages.append(f"draft refused ({', '.join(names)}): {reason}")
        return ()

    match = matches[0]
    result = draft_blobs(match.resources, device_pid=pid)
    if isinstance(result, DraftRefusal):
        messages.append(f"draft refused ({match.name}): {result.reason}")
        return ()

    for blob in result.blobs:
        messages.append(f"DRAFT blob {blob.role!r}: {_blob_summary(match, blob)}")
    messages.append(
        "the DRAFT blobs above were derived from the updater's metadata and "
        "have never been flash-tested. A reviewer must treat them as write "
        f"authorizations, and must rename role {'device'!r} to what the image "
        "actually is -- the vendor metadata does not encode that."
    )
    return result.blobs


def _blob_summary(match: _FamilyMatch, blob: Blob) -> str:
    """A one-line description of a drafted image, byte length first.

    The length is the cheapest check a human reviewer has: "19,736 bytes" is
    recognisable at a glance in a way a sha256 never is, and a malformed record
    table shows up there long before anyone re-derives the hash.
    """
    try:
        size = f"{len(assemble(match.resources, blob)):,} bytes"
    except AssembleError:  # pragma: no cover - draft_blobs already assembled it
        size = "size unknown"
    where = (
        "" if blob.start_address is None
        else f", loads at 0x{blob.start_address:08x}"
    )
    return f"{size}{where}, sha256 {blob.sha256}"


def _write_report(
    cache_dir: Path,
    device: DetectedDevice,
    messages: list[str],
    entry_yaml: str,
    unpacked: _Unpacked,
    warnings: list[str],
) -> Path | None:
    """Write the markdown report a contributor attaches to their PR.

    It carries the emitted entry as well as the inventory, so the PR and the
    RE head start are one artifact rather than two things to keep in sync.

    Named for the device and the updater's **content**, not for the clock. A
    timestamp to the second is not unique enough: two runs against two
    different updaters in the same second silently overwrote each other, which
    is the one failure a contributor would not notice -- they would attach a
    report describing the other updater. Content-addressing also means
    re-running the same updater refreshes one file instead of littering the
    cache with near-identical copies. The clock still appears *inside* the
    report, where a human wants it and nothing depends on it.

    A failure to write it is a warning, never an exception. The report is a
    convenience; the entry is the product, and the entry plus every `message`
    proving it exists only in memory at this point -- `run_contribute` has not
    returned, so the CLI has printed nothing yet. Raising here therefore threw
    away the whole run's output, after a download, an unpack and possibly a
    successful draft, and replaced it with one bare errno. The realistic
    trigger is ENOSPC, and the moment the cache filesystem is most likely full
    is immediately after unpacking a several-hundred-megabyte tree into it.
    """
    usb = device.usb_id.replace(":", "")
    report_path = cache_dir / f"contribute-{usb}-{unpacked.sha256}.md"
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        report_path.write_text(
            f"# razerfw contribute report — {device.usb_id}\n\n"
            f"Generated {stamp}.\n\n"
            + "\n".join(f"- {message}" for message in messages)
            + "\n\n## Proposed index entry\n\n```yaml\n"
            + entry_yaml
            + "```\n\n"
            + inventory_markdown(unpacked.dest, unpacked.resources_by_file)
        )
    except OSError as exc:
        warnings.append(
            f"the inventory report could not be written to {report_path}: "
            f"{_sentence(exc)} The entry below is unaffected -- it is the part "
            "that matters, and it is complete. The report is a convenience for "
            "reviewers; re-run with a writable cache to produce it."
        )
        return None
    # Written by root under `sudo` (contribute needs it to open hidraw) into
    # the *invoking* user's cache, so hand it back -- otherwise the one file
    # the contributor has to attach to a PR is one they cannot delete.
    restore_owner(report_path)
    return report_path
