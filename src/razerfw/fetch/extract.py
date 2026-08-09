"""Unpack a Razer updater SFX and verify each firmware blob against the index.

Shells out to 7z (innoextract fallback) through an injectable runner so tests
never depend on a real archive. A blob whose sha256 is absent from the index can
never be produced here — verification is against the index value (CLAUDE.md).
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from razerfw.fetch.cache import check_owner, restore_owner
from razerfw.fetch.errors import ChecksumMismatch, ExtractError
from razerfw.index.schema import Blob, BlobSource

#: A runner unpacks exe_path into dest_dir (or raises ExtractError).
Runner = Callable[[Path, Path], None]
_CHUNK = 65536

#: `7z` is a hard runtime dependency of the flash path and PyPI cannot express
#: it, so this message is the only place a `pipx install razerfw` user is ever
#: told what to install. It fires on the *dry run* too -- before any
#: `--confirm-flash` check -- so it is the first thing a stranger hits after
#: `check`, and "could not unpack" with no package name leaves them nowhere.
_INSTALL_HINT = (
    "razerfw shells out to one of them to open Razer's updater .exe, and a "
    "Python package cannot install a system tool for you. Arch: "
    "`pacman -S 7zip`; Debian/Ubuntu: `apt install p7zip-full`; otherwise "
    "install either 7-Zip or `innoextract` from your distribution."
)


def _default_runner(exe_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    tried = []
    for tool, args in (
        ("7z", ["7z", "x", "-y", f"-o{dest_dir}", str(exe_path)]),
        ("innoextract", ["innoextract", "-s", "-d", str(dest_dir), str(exe_path)]),
    ):
        if shutil.which(tool) is None:
            continue
        tried.append(tool)
        try:
            subprocess.run(args, check=True, capture_output=True)
            return
        except subprocess.CalledProcessError:
            continue
    # Two very different failures used to share one message. "Neither is
    # installed" is a two-second fix by someone who is told which package;
    # "both are installed and both refused the file" is a bug report. Saying
    # which one happened is the whole point of naming the tools found.
    if not tried:
        raise ExtractError(
            f"could not unpack {exe_path}: neither 7z nor innoextract is "
            f"installed. {_INSTALL_HINT}"
        )
    raise ExtractError(
        f"could not unpack {exe_path}: {' and '.join(tried)} "
        f"{'is' if len(tried) == 1 else 'are'} installed but failed to open "
        "it. The file may be truncated or not the archive the index expects; "
        "delete it from the cache and let razerfw download it again."
    )


def _materialise_resource(dest_dir: Path, blob: Blob) -> Path:
    """Rebuild a resource-sourced image and write it into `dest_dir`.

    No Razer updater ships a usable `.bin`, so for every blob in the index this
    is where the bytes come from. Regenerated on each call rather than cached,
    which is also what the vendor does -- `ParseFWFile` opens its output
    `FileMode.Create` before every flash.
    """
    from razerfw.fetch.assemble import (
        AssembleError,
        ambiguous_resources_message,
        assemble_from_file,
        find_resources_files,
        required_keys,
    )

    try:
        matches = find_resources_files(dest_dir, blob)
        if not matches:
            raise ExtractError(
                f"blob {blob.role!r}: no .resources file under {dest_dir} "
                f"carries {', '.join(sorted(required_keys(blob)))}"
            )
        if len(matches) > 1:
            raise ExtractError(ambiguous_resources_message(blob, matches))
        image = assemble_from_file(matches[0], blob)
    except AssembleError as exc:
        raise ExtractError(str(exc)) from exc

    # Prefixed so it can never collide with a file the vendor shipped -- the
    # BlackShark's own `FW/*.bin` are stale leftovers and must not be confused
    # with what we generate.
    path = dest_dir / f"razerfw-{blob.role}.bin"
    path.write_bytes(image)
    restore_owner(path)
    return path


def verify_blob(dest_dir: Path, blob: Blob) -> Path:
    """Return the verified path of one blob, or raise on mismatch/absence.

    The sha256 check below is constraint 3 and applies identically whether the
    bytes came out of the SFX or were rebuilt from the updater's resources. A
    rebuilt image is not trusted because we rebuilt it; it is trusted because it
    hashes to what the index says.
    """
    if blob.source is BlobSource.RESOURCE:
        path = _materialise_resource(dest_dir, blob)
    elif blob.source is BlobSource.SFX and blob.path is not None:
        path = dest_dir / blob.path
        if not path.is_file():
            raise ExtractError(
                f"blob {blob.role!r} not found at {blob.path!r} under {dest_dir}"
            )
    else:
        raise ExtractError(
            f"blob {blob.role!r} is {blob.source.value}-sourced but carries no way "
            "to locate its bytes"
        )
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    if digest.hexdigest() != blob.sha256.lower():
        raise ChecksumMismatch(
            f"blob {blob.role!r} sha256 {digest.hexdigest()} != expected {blob.sha256.lower()}"
        )
    return path


def unpack_updater(
    exe_path: Path,
    dest_dir: Path,
    runner: Runner = _default_runner,
) -> None:
    """Unpack the updater with no blob expectations.

    `extract_firmware` verifies declared blobs as it goes; `contribute` has no
    blobs yet -- it unpacks to inventory what is there.
    """
    check_owner(dest_dir)
    try:
        runner(exe_path, dest_dir)
    finally:
        # The unpack creates a whole tree; hand it back before anything is
        # written into it, so a later unprivileged run is not locked out of its
        # own cache. In a `finally` because the *failed* unpack needs this more
        # than the successful one does: 7z writes as it goes, so a run that
        # dies partway has already created root-owned files inside the invoking
        # user's cache, and leaving them there strands the next unprivileged
        # `razerfw extract` behind a manual `chown`. `restore_owner` swallows
        # its own failures by design, so it cannot mask the error propagating
        # out of the runner.
        restore_owner(dest_dir)


def extract_firmware(
    exe_path: Path,
    dest_dir: Path,
    blobs: list[Blob],
    runner: Runner = _default_runner,
) -> list[tuple[Blob, Path]]:
    """Unpack exe_path into dest_dir and return each (blob, verified path)."""
    unpack_updater(exe_path, dest_dir, runner)
    return [(blob, verify_blob(dest_dir, blob)) for blob in blobs]
