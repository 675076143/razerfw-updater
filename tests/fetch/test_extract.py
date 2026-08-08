import hashlib
import shutil
import subprocess

import pytest

from razerfw.fetch import extract
from razerfw.fetch.errors import ChecksumMismatch, ExtractError
from razerfw.fetch.extract import extract_firmware, unpack_updater, verify_blob
from razerfw.index.schema import Blob, BlobEncoding, BlobSource

BLOB_BYTES = b"headset firmware image"
BLOB_DIGEST = hashlib.sha256(BLOB_BYTES).hexdigest()


def _write_blob(dest, rel, data):
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def test_verify_blob_returns_path_on_match(tmp_path):
    _write_blob(tmp_path, "Resources/headset.bin", BLOB_BYTES)
    blob = Blob(role="headset", path="Resources/headset.bin", sha256=BLOB_DIGEST)
    assert verify_blob(tmp_path, blob) == tmp_path / "Resources/headset.bin"


def test_verify_blob_rejects_wrong_checksum(tmp_path):
    _write_blob(tmp_path, "Resources/headset.bin", BLOB_BYTES)
    blob = Blob(role="headset", path="Resources/headset.bin", sha256="00" * 32)
    with pytest.raises(ChecksumMismatch):
        verify_blob(tmp_path, blob)


def test_verify_blob_missing_file_raises(tmp_path):
    blob = Blob(role="headset", path="Resources/absent.bin", sha256=BLOB_DIGEST)
    with pytest.raises(ExtractError, match="not found"):
        verify_blob(tmp_path, blob)


def test_extract_uses_injected_runner_then_verifies(tmp_path):
    exe = tmp_path / "installer.exe"
    exe.write_bytes(b"sfx")
    dest = tmp_path / "out"

    def fake_runner(exe_path, dest_dir):
        _write_blob(dest_dir, "Resources/headset.bin", BLOB_BYTES)

    blob = Blob(role="headset", path="Resources/headset.bin", sha256=BLOB_DIGEST)
    result = extract_firmware(exe, dest, [blob], runner=fake_runner)
    assert result == [(blob, dest / "Resources/headset.bin")]


def test_verify_blob_refuses_a_resource_blob_with_no_resources_file(tmp_path):
    """Resource extraction works now, but it still cannot invent an updater. The
    failure must be a controlled ExtractError, not a raw TypeError from
    `dest_dir / None`."""
    blob = Blob(
        role="dongle", sha256="cc" * 32, source=BlobSource.RESOURCE,
        encoding=BlobEncoding.CONCAT_SECTORS,
        size_key="DG FW Size", sector_key="DG FW Sector",
    )
    with pytest.raises(ExtractError, match="no .resources file"):
        verify_blob(tmp_path, blob)


def test_verify_blob_refuses_a_resource_blob_with_no_encoding(tmp_path):
    """`encoding` is what says how the bytes are laid out. Without it there is
    nothing to do but guess, and guessing produces an image."""
    blob = Blob(role="dongle", sha256="cc" * 32, source=BlobSource.RESOURCE)
    with pytest.raises(ExtractError, match="no encoding"):
        verify_blob(tmp_path, blob)


def test_extract_firmware_rejects_resource_blob(tmp_path):
    """extract_firmware surfaces the same controlled error, not a TypeError."""
    exe = tmp_path / "installer.exe"
    exe.write_bytes(b"sfx")

    def fake_runner(exe_path, dest_dir):
        dest_dir.mkdir(parents=True, exist_ok=True)

    blob = Blob(
        role="dongle", sha256="cc" * 32, source=BlobSource.RESOURCE,
        size_key="DG FW Size", sector_key="DG FW Sector",
    )
    with pytest.raises(ExtractError):
        extract_firmware(exe, tmp_path / "out", [blob], runner=fake_runner)


def test_missing_unpacker_names_the_packages_to_install(tmp_path, monkeypatch):
    """The message is the only place a pipx user learns what to install.

    `7z` is a runtime dependency of the flash path that PyPI cannot declare,
    and this failure lands on the *dry run*, before `--confirm-flash` is even
    looked at -- so it is the first thing a fresh user hits after `check`. A
    bare "could not unpack" leaves them with nothing to act on.
    """
    monkeypatch.setattr(shutil, "which", lambda _tool: None)
    exe = tmp_path / "installer.exe"
    exe.write_bytes(b"sfx")
    with pytest.raises(ExtractError) as excinfo:
        extract_firmware(exe, tmp_path / "out", [])
    message = str(excinfo.value)
    assert "neither 7z nor innoextract is installed" in message
    assert "7zip" in message  # Arch
    assert "p7zip-full" in message  # Debian/Ubuntu


def test_present_unpacker_that_fails_does_not_blame_a_missing_package(tmp_path, monkeypatch):
    """The other half of the same failure: a tool that is installed and cannot
    open the file is a broken download, not a missing dependency. Telling that
    user to install a package they already have sends them the wrong way."""
    monkeypatch.setattr(shutil, "which", lambda tool: "/usr/bin/7z" if tool == "7z" else None)

    def refuse(*_a, **_kw):
        raise subprocess.CalledProcessError(2, "7z")

    monkeypatch.setattr(subprocess, "run", refuse)
    exe = tmp_path / "installer.exe"
    exe.write_bytes(b"sfx")
    with pytest.raises(ExtractError) as excinfo:
        extract_firmware(exe, tmp_path / "out", [])
    message = str(excinfo.value)
    assert "7z is installed but failed to open it" in message
    assert "pacman" not in message


def test_unpack_updater_runs_runner_without_blob_claims(tmp_path):
    calls = []

    def runner(exe_path, dest_dir):
        calls.append((exe_path, dest_dir))
        (dest_dir / "some.file").write_bytes(b"x")

    dest = tmp_path / "out"
    dest.mkdir()
    unpack_updater(tmp_path / "u.exe", dest, runner=runner)
    assert calls == [(tmp_path / "u.exe", dest)]
    assert (dest / "some.file").exists()


def test_verify_blob_refuses_to_guess_between_two_matching_resources_files(tmp_path):
    """The flash path's half of the same refusal `index/verify.py` reports.

    `find_resources_files` returns every candidate and leaves the judgement to
    the caller; here the judgement must be to stop. Picking either file would
    be choosing at random which bytes to write to a device, and constraint 3
    does not permit a guess -- an ExtractError is the only correct answer.
    """
    from tests.fetch.test_assemble import write_resources

    write_resources(tmp_path / "a.resources", {"FWPKTData": b"one image"})
    write_resources(tmp_path / "b.resources", {"FWPKTData": b"another image"})
    blob = Blob(role="main", sha256="cc" * 32, source=BlobSource.RESOURCE,
                encoding=BlobEncoding.RAW, key="FWPKTData")
    with pytest.raises(ExtractError, match="refusing to guess"):
        verify_blob(tmp_path, blob)


def test_unpack_updater_restores_ownership_even_when_the_runner_raises(tmp_path, monkeypatch):
    """A failed unpack under `sudo` still leaves root-owned litter behind.

    7z writes as it goes, so a run that dies partway has already created files
    -- as root, owned by root, inside the invoking user's cache. Without the
    handback the next *unprivileged* `razerfw extract` cannot overwrite them
    and the operator is stuck behind a manual `chown` at the worst moment,
    which is precisely the failure `restore_owner` exists to prevent. The
    error path needs it more than the success path does. `restore_owner` is
    documented as failure-swallowing, so it is always safe to call here.
    """
    restored = []
    monkeypatch.setattr(extract, "restore_owner", restored.append)

    def die(exe_path, dest_dir):
        (dest_dir / "half-written.bin").write_bytes(b"partial")
        raise ExtractError("7z fell over halfway")

    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ExtractError):
        unpack_updater(tmp_path / "u.exe", dest, runner=die)
    assert restored == [dest]


@pytest.mark.skipif(not shutil.which("7z"), reason="7z not installed")
def test_real_7z_roundtrip(tmp_path):
    """Prove the default 7z runner actually unpacks an archive."""
    src = tmp_path / "src"
    _write_blob(src, "Resources/headset.bin", BLOB_BYTES)
    archive = tmp_path / "installer.7z"
    # Build with cwd=src so the archive stores "Resources/headset.bin" (a stable
    # relative path), matching the blob's index `path`.
    subprocess.run(["7z", "a", str(archive), "Resources"], cwd=src, check=True, capture_output=True)
    dest = tmp_path / "out"
    blob = Blob(role="headset", path="Resources/headset.bin", sha256=BLOB_DIGEST)
    result = extract_firmware(archive, dest, [blob])
    assert result[0][1].read_bytes() == BLOB_BYTES
