"""The shared verification core turns expected failures into Findings.

Every test here exists to prove a *non*-exception: one unreachable URL, one
unowned cache, one unassemblable blob must each become a `Finding` and let the
rest of the batch run. `razerfw index verify` and the PR CI job both iterate
the whole index, and an exception escaping any one entry hides every entry
after it -- the same isolation rule `run_check` follows for devices.
"""

import hashlib
import io
from dataclasses import replace
from http.client import IncompleteRead

import pytest

from razerfw.core.version import Version
from razerfw.fetch import extract as extract_module
from razerfw.fetch.cache import CacheError
from razerfw.fetch.errors import ExtractError
from razerfw.index.schema import (
    Blob,
    BlobEncoding,
    BlobSource,
    BlobTransport,
    FirmwareRelease,
    IndexEntry,
    Trust,
)
from razerfw.index.verify import (
    Finding,
    changed_entries,
    verify_network_entry,
    verify_release_from_roots,
)
from tests.fetch.test_assemble import EOF_RECORD, hex_record, write_resources


def entry_with(*releases):
    return IndexEntry(
        name="Razer Test", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=tuple(releases), transaction_id=0x1F,
    )


def release(url="https://example.invalid/u.exe", sha256="00" * 32, blobs=(),
            version="1.00.00"):
    return FirmwareRelease(
        version=Version.parse(version), url=url, sha256=sha256, blobs=blobs,
    )


def raw_blob(sha256, key="DevXFWData"):
    return Blob(
        role="device", sha256=sha256, source=BlobSource.RESOURCE,
        transport=BlobTransport.USB, encoding=BlobEncoding.RAW, key=key,
    )


def hex_blob(sha256, line_key="DevXFWLine", count_key="DevXFWLineNum"):
    return Blob(
        role="device", sha256=sha256, source=BlobSource.RESOURCE,
        transport=BlobTransport.USB, encoding=BlobEncoding.INTEL_HEX_LINES,
        start_address=0x2000, line_key=line_key, count_key=count_key,
    )


# --- network verification ---------------------------------------------------


def test_network_verify_flags_a_hash_mismatch(tmp_path):
    payload = b"not what was pinned"
    rel = release(sha256="11" * 32)
    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
        runner=lambda exe, dest: None,
    )
    assert findings and "sha256" in findings[0].message
    assert findings[0].usb_id == "1532:aaaa"


def test_network_verify_passes_a_correct_provenance_pin(tmp_path):
    payload = b"the real exe"
    rel = release(sha256=hashlib.sha256(payload).hexdigest())
    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
        runner=lambda exe, dest: None,
    )
    assert findings == []


def test_network_verify_turns_an_unreachable_url_into_a_finding(tmp_path):
    """A dead vendor link is the single most likely thing CI finds, and it is
    an OSError (urllib's URLError), not a FetchError."""

    def refuse(url):
        raise OSError("nodename nor servname provided")

    findings = verify_network_entry(
        entry_with(release()), cache_dir=tmp_path, opener=refuse,
        runner=lambda exe, dest: None,
    )
    assert len(findings) == 1
    assert "download failed" in findings[0].message


def test_network_verify_turns_a_malformed_url_into_a_finding(tmp_path):
    """`devices.yaml` does not validate the URL's scheme, so a contributor can
    write `example.com/u.exe` and it loads fine. `urlopen` answers a bare
    `ValueError`, not a `URLError` -- so this is the one PR typo that would
    abort the entire CI batch on its first entry rather than fail one line."""

    def refuse(url):
        raise ValueError("unknown url type: 'example.com/u.exe'")

    findings = verify_network_entry(
        entry_with(release(url="example.com/u.exe")), cache_dir=tmp_path,
        opener=refuse, runner=lambda exe, dest: None,
    )
    assert len(findings) == 1
    assert "unknown url type" in findings[0].message


def test_network_verify_turns_a_truncated_response_into_a_finding(tmp_path):
    """`http.client.HTTPException` is not an `OSError`. A vendor server that
    closes mid-body is an ordinary flake, not a reason to stop verifying."""

    def refuse(url):
        raise IncompleteRead(b"half", 4096)

    findings = verify_network_entry(
        entry_with(release()), cache_dir=tmp_path, opener=refuse,
        runner=lambda exe, dest: None,
    )
    assert len(findings) == 1
    assert "download failed" in findings[0].message


def test_network_verify_turns_an_unpack_failure_into_a_finding(tmp_path):
    payload = b"a truncated exe"
    rel = release(sha256=hashlib.sha256(payload).hexdigest(),
                  blobs=(raw_blob("33" * 32),))

    def refuse(exe_path, dest_dir):
        raise ExtractError("7z is installed but failed to open it")

    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload), runner=refuse,
    )
    assert len(findings) == 1
    assert "unpack failed" in findings[0].message


def test_network_verify_survives_a_cache_it_does_not_own(tmp_path, monkeypatch):
    """`unpack_updater` calls `check_owner`, which raises `CacheError` -- and
    `CacheError` is not a `FetchError`. Under `sudo` against a cache directory
    the invoking user does not own, a too-narrow `except FetchError` here would
    abort the whole batch on the first entry instead of recording one Finding,
    which is exactly the failure this module exists to prevent."""
    payload = b"an exe we may not unpack"
    rel = release(sha256=hashlib.sha256(payload).hexdigest(),
                  blobs=(raw_blob("33" * 32),))

    def refuse(path):
        raise CacheError(f"{path} is owned by uid 4242, not you")

    monkeypatch.setattr(extract_module, "check_owner", refuse)
    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
        runner=lambda exe, dest: None,
    )
    assert len(findings) == 1
    assert "owned by uid 4242" in findings[0].message


def test_network_verify_keeps_going_after_a_bad_release(tmp_path):
    """One broken release must not hide the next one. The whole point of
    Findings over exceptions is that a batch run reports every problem."""
    good = b"the real exe"
    bad = release(url="https://example.invalid/a.exe", sha256="11" * 32,
                  version="1.00.00")
    fine = release(url="https://example.invalid/b.exe",
                   sha256=hashlib.sha256(good).hexdigest(), version="2.00.00")
    worse = release(url="https://example.invalid/c.exe", sha256="22" * 32,
                    version="3.00.00")
    findings = verify_network_entry(
        entry_with(bad, fine, worse), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(good),
        runner=lambda exe, dest: None,
    )
    assert len(findings) == 2
    assert "1.00.00" in findings[0].message
    assert "3.00.00" in findings[1].message


def test_network_verify_rebuilds_blobs_from_what_it_unpacked(tmp_path):
    """The full oracle loop, offline: download, unpack, rebuild, compare."""
    payload = b"an exe carrying resources"
    image = b"\xa5" * 64
    rel = release(sha256=hashlib.sha256(payload).hexdigest(),
                  blobs=(raw_blob(hashlib.sha256(image).hexdigest()),))

    def unpack(exe_path, dest_dir):
        write_resources(dest_dir / "DeviceUpdater.resources", {"DevXFWData": image})

    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload), runner=unpack,
    )
    assert findings == []


# --- rebuilding from already-extracted trees --------------------------------


def test_release_blob_verify_from_roots_flags_wrong_hash(tmp_path):
    blob = hex_blob("22" * 32)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert findings and (
        "no root" in findings[0].message or "sha256" in findings[0].message
    )


def test_release_blob_verify_accepts_a_reproducible_hash(tmp_path):
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "DeviceUpdater.resources", {"DevXFWData": image})
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    rel = release(blobs=(blob,))
    assert verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path]) == []


def test_release_blob_verify_reports_a_rebuilt_hash_that_differs(tmp_path):
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "DeviceUpdater.resources", {"DevXFWData": image})
    blob = raw_blob("22" * 32)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert len(findings) == 1
    assert hashlib.sha256(image).hexdigest() in findings[0].message
    assert "does not match" in findings[0].message


def test_release_blob_verify_searches_every_root_in_order(tmp_path):
    """Razer reuses `DeviceUpdater.resources` across products, so the cache
    holds one tree per updater and the blob's own keys pick the right one."""
    image = b"only in the second tree"
    (tmp_path / "first").mkdir()
    (tmp_path / "second").mkdir()
    write_resources(tmp_path / "first" / "Other.resources", {"Unrelated": b"x"})
    write_resources(tmp_path / "second" / "DeviceUpdater.resources",
                    {"DevXFWData": image})
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(
        entry_with(rel), rel,
        roots=[tmp_path / "absent", tmp_path / "first", tmp_path / "second"],
    )
    assert findings == []


def test_a_root_that_carries_the_keys_but_will_not_assemble_is_a_hard_finding(tmp_path):
    """Not "no root contains its resource keys" -- the keys are right there.

    The oracle treats a not-found Finding as a skip. If a blob whose records
    are corrupt were reported that way, a genuine assembler regression would
    turn the only oracle in the project green by skipping it.
    """
    write_resources(tmp_path / "DeviceUpdater.resources", {
        "DevXFWLineNum": 2,
        "DevXFWLine0": ":10200000" + "00" * 16 + "GG",  # not hex
        "DevXFWLine1": EOF_RECORD,
    })
    blob = hex_blob("22" * 32)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert len(findings) == 1
    assert "no root contains" not in findings[0].message
    assert "could not be rebuilt" in findings[0].message


def test_release_blob_verify_names_the_missing_key(tmp_path):
    blob = hex_blob("22" * 32)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert "no root contains" in findings[0].message
    assert "DevXFWLine" in findings[0].message


def test_release_blob_verify_ignores_sfx_blobs(tmp_path):
    """SFX blobs are plain file-hash checks that `verify_blob` makes at
    extraction time; there is nothing to rebuild and nothing to report."""
    blob = Blob(role="device", sha256="22" * 32, source=BlobSource.SFX,
                path="FW/device.bin")
    rel = release(blobs=(blob,))
    assert verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path]) == []


def test_release_blob_verify_reports_every_bad_blob_not_just_the_first(tmp_path):
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "DeviceUpdater.resources", {"DevXFWData": image})
    good = raw_blob(hashlib.sha256(image).hexdigest())
    bad_a = replace(good, role="a", sha256="22" * 32)
    bad_b = replace(good, role="b", sha256="33" * 32)
    rel = release(blobs=(bad_a, good, bad_b))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert [f.message.split(":")[0] for f in findings] == ["blob 'a'", "blob 'b'"]


def test_a_root_that_is_not_a_directory_is_skipped_not_an_error(tmp_path):
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "DeviceUpdater.resources", {"DevXFWData": image})
    stray = tmp_path / "a-file"
    stray.write_bytes(b"not a tree")
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    rel = release(blobs=(blob,))
    assert verify_release_from_roots(
        entry_with(rel), rel, roots=[stray, tmp_path]
    ) == []


# --- what CI needs to know changed ------------------------------------------


def test_changed_entries_reports_new_and_modified():
    old = entry_with()
    new_same = entry_with()
    modified = IndexEntry(
        name="Razer Test", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="changed",
        firmware=(), transaction_id=0x1F,
    )
    brand_new = IndexEntry(
        name="Razer New", usb_id="1532:bbbb", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=(), transaction_id=0x1F,
    )
    assert changed_entries([old], [new_same]) == []
    assert changed_entries([old], [modified]) == [modified]
    assert changed_entries([old], [new_same, brand_new]) == [brand_new]


def test_changed_entries_notices_a_new_release_on_an_existing_device():
    """The common PR shape: same device, one release appended."""
    old = entry_with(release(version="1.00.00"))
    new = entry_with(release(version="1.00.00"), release(version="2.00.00"))
    assert changed_entries([old], [new]) == [new]


def test_changed_entries_ignores_a_removal():
    """A deleted entry has nothing left to verify, so CI has nothing to run."""
    gone = entry_with()
    assert changed_entries([gone], []) == []


def test_finding_is_hashable_and_comparable():
    """CI de-duplicates and sorts these; a mutable record would not do."""
    assert Finding("1532:aaaa", "x") == Finding("1532:aaaa", "x")
    assert len({Finding("1532:aaaa", "x"), Finding("1532:aaaa", "x")}) == 1
    with pytest.raises(AttributeError):
        Finding("1532:aaaa", "x").message = "y"
