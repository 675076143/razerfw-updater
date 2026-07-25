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

from razerfw.fetch.errors import ChecksumMismatch, ExtractError
from razerfw.index.schema import Blob, BlobSource

#: A runner unpacks exe_path into dest_dir (or raises ExtractError).
Runner = Callable[[Path, Path], None]
_CHUNK = 65536


def _default_runner(exe_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for tool, args in (
        ("7z", ["7z", "x", "-y", f"-o{dest_dir}", str(exe_path)]),
        ("innoextract", ["innoextract", "-s", "-d", str(dest_dir), str(exe_path)]),
    ):
        if shutil.which(tool) is None:
            continue
        try:
            subprocess.run(args, check=True, capture_output=True)
            return
        except subprocess.CalledProcessError:
            continue
    raise ExtractError(f"could not unpack {exe_path} with 7z or innoextract")


def verify_blob(dest_dir: Path, blob: Blob) -> Path:
    """Return the verified path of one blob, or raise on mismatch/absence."""
    if blob.source is not BlobSource.SFX or blob.path is None:
        raise ExtractError(
            f"blob {blob.role!r} is {blob.source.value}-sourced and has no file in the "
            "updater SFX; resource extraction is not implemented until phase 3b"
        )
    path = dest_dir / blob.path
    if not path.is_file():
        raise ExtractError(f"blob {blob.role!r} not found at {blob.path!r} under {dest_dir}")
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    if digest.hexdigest() != blob.sha256.lower():
        raise ChecksumMismatch(
            f"blob {blob.role!r} sha256 {digest.hexdigest()} != expected {blob.sha256.lower()}"
        )
    return path


def extract_firmware(
    exe_path: Path,
    dest_dir: Path,
    blobs: list[Blob],
    runner: Runner = _default_runner,
) -> list[tuple[Blob, Path]]:
    """Unpack exe_path into dest_dir and return each (blob, verified path)."""
    runner(exe_path, dest_dir)
    return [(blob, verify_blob(dest_dir, blob)) for blob in blobs]
