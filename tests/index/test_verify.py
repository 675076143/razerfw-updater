"""The shared verification core turns expected failures into Findings.

Every test here exists to prove a *non*-exception: one unreachable URL, one
unowned cache, one unassemblable blob must each become a `Finding` and let the
rest of the batch run. `razerfw index verify` and the PR CI job both iterate
the whole index, and an exception escaping any one entry hides every entry
after it -- the same isolation rule `run_check` follows for devices.
"""

import hashlib
import io
import struct
from dataclasses import replace
from http.client import IncompleteRead

import pytest

from razerfw.core.version import Version
from razerfw.fetch import assemble as assemble_module
from razerfw.fetch import extract as extract_module
from razerfw.fetch.cache import CacheError
from razerfw.fetch.dotnet_resources import read_resources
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
    FindingKind,
    changed_entries,
    verify_network_entry,
    verify_release_from_roots,
)
from tests.fetch.test_assemble import EOF_RECORD, hex_record, write_resources

#: Valid `.resources` magic followed by a `skipBytes` that runs off the end of
#: the file. The reader gets past the magic check and then blows up in
#: `struct.unpack_from` -- a `struct.error`, which is neither a `ResourceError`
#: nor an `OSError`.
CORRUPT_RESOURCES = struct.pack("<Iii", 0xBEEFCACE, 1, 0x7FFFFFF0)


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
    assert findings[0].kind is FindingKind.MISMATCH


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
    assert findings[0].kind is FindingKind.UNAVAILABLE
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
    assert findings[0].kind is FindingKind.UNAVAILABLE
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
    assert findings[0].kind is FindingKind.UNAVAILABLE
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
    assert findings[0].kind is FindingKind.UNAVAILABLE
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
    assert findings[0].kind is FindingKind.UNAVAILABLE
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


def test_a_re_uploaded_installer_is_not_verified_against_the_old_extract(tmp_path):
    """The unpack directory must be keyed by the updater's hash, not its version.

    `7z x -y -o<dest>` **merges** into an existing tree rather than replacing
    it, so a destination keyed by `(usb_id, version)` accumulates. Re-pinning
    the same version at a different installer -- the exact "re-uploaded
    installer" case this module exists to catch -- would then rebuild the blob
    from the *previous* installer's leftovers and report green. Content
    addressing makes that impossible by construction: different exe, different
    directory.
    """
    image = b"the firmware that used to ship"
    honest = b"installer one"
    replacement = b"installer two, same version, different bytes"
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    unpacked_into = []

    def carries_the_firmware(exe_path, dest_dir):
        unpacked_into.append(dest_dir)
        write_resources(dest_dir / "DeviceUpdater.resources", {"DevXFWData": image})

    def carries_nothing(exe_path, dest_dir):
        # The replacement archive simply does not hold the resources any more.
        # Nothing overwrites the previous tree's file; it just survives.
        unpacked_into.append(dest_dir)
        (dest_dir / "readme.txt").write_bytes(b"no firmware here")

    first = release(sha256=hashlib.sha256(honest).hexdigest(), blobs=(blob,))
    assert verify_network_entry(
        entry_with(first), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(honest), runner=carries_the_firmware,
    ) == []

    second = release(sha256=hashlib.sha256(replacement).hexdigest(), blobs=(blob,))
    findings = verify_network_entry(
        entry_with(second), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(replacement), runner=carries_nothing,
    )
    assert unpacked_into[0] != unpacked_into[1], "two installers shared one tree"
    assert len(findings) == 1
    # UNREBUILDABLE, never NOT_CHECKED: the one root here is the tree unpacked
    # from the pinned updater, so "nothing carries the keys" is a finding about
    # the download, not an absence of anything to check. Reporting it as
    # NOT_CHECKED would hand CI the value its documented mapping skips on, and
    # re-green this exact case.
    assert findings[0].kind is FindingKind.UNREBUILDABLE
    assert "does not contain the image the index promises" in findings[0].message


def test_a_network_verify_never_reports_not_checked(tmp_path):
    """The invariant behind the promotion, stated on its own so a refactor that
    reintroduces `NOT_CHECKED` here trips even if the scenario above changes.
    `NOT_CHECKED` means "nothing was available to check against", which cannot
    be true once an updater has been downloaded and unpacked."""
    payload = b"an exe with nothing useful in it"
    rel = release(sha256=hashlib.sha256(payload).hexdigest(),
                  blobs=(raw_blob("33" * 32),))
    findings = verify_network_entry(
        entry_with(rel), cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload),
        runner=lambda exe, dest: (dest / "setup.ini").write_bytes(b"[x]"),
    )
    assert findings
    assert all(f.kind is not FindingKind.NOT_CHECKED for f in findings)


@pytest.mark.parametrize("pin", ["../../../../../../tmp/pwned", "/etc/passwd",
                                 "ab/cd" + "e" * 59, "aa" * 31, "zz" * 32])
def test_a_pin_that_is_not_a_digest_never_becomes_a_path(tmp_path, pin):
    """`Index.load` gates this too, but `verify_network_entry` takes an
    `IndexEntry` object and the drafter builds those without going near
    `Index.load`. The pin becomes a directory name, so it is re-checked here
    for the same reason `core/payload.py` re-hashes what the fetch layer
    already hashed: the duplication is the point when a write follows."""
    cache = tmp_path / "cache"
    cache.mkdir()
    before = sorted(p.name for p in tmp_path.iterdir())

    def must_not_run(url):
        raise AssertionError("refused pins must not be downloaded")

    findings = verify_network_entry(
        entry_with(release(sha256=pin, blobs=(raw_blob("33" * 32),))),
        cache_dir=cache, opener=must_not_run, runner=lambda exe, dest: None,
    )
    assert len(findings) == 1
    assert findings[0].kind is FindingKind.MISMATCH
    assert "is not a sha256 digest" in findings[0].message
    assert list(cache.iterdir()) == [], "nothing may be created inside the cache"
    assert sorted(p.name for p in tmp_path.iterdir()) == before, \
        "nothing may be created outside the cache either"


def test_the_same_installer_reuses_its_extracted_tree(tmp_path):
    """The other half of content addressing: an unchanged index must not
    re-unpack every updater on every run. Same exe, same directory."""
    payload = b"an exe carrying resources"
    image = b"\xa5" * 64
    rel = release(sha256=hashlib.sha256(payload).hexdigest(),
                  blobs=(raw_blob(hashlib.sha256(image).hexdigest()),))
    unpacked_into = []

    def unpack(exe_path, dest_dir):
        unpacked_into.append(dest_dir)
        write_resources(dest_dir / "DeviceUpdater.resources", {"DevXFWData": image})

    for _ in range(2):
        assert verify_network_entry(
            entry_with(rel), cache_dir=tmp_path,
            opener=lambda url: io.BytesIO(payload), runner=unpack,
        ) == []
    assert unpacked_into[0] == unpacked_into[1]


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


# The plan's `test_release_blob_verify_from_roots_flags_wrong_hash` is
# deliberately absent. It passed an empty `tmp_path`, so no hash was ever
# rebuilt and the "sha256" half of its `or` was unreachable -- it asserted only
# the not-found path under a name promising a mismatch.
# `test_release_blob_verify_reports_a_rebuilt_hash_that_differs` and
# `test_release_blob_verify_names_the_missing_key` below cover both paths, each
# strictly and under an accurate name.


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
    assert findings[0].kind is FindingKind.MISMATCH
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
    assert findings[0].kind is FindingKind.UNREBUILDABLE
    assert "could not be rebuilt" in findings[0].message


def test_release_blob_verify_names_the_missing_key(tmp_path):
    blob = hex_blob("22" * 32)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert findings[0].kind is FindingKind.NOT_CHECKED
    assert "no root contains" in findings[0].message
    assert "DevXFWLine" in findings[0].message


def test_a_corrupt_resources_file_nearby_does_not_stop_the_good_one(tmp_path):
    """`find_resources_files` rglobs **every** `*.resources` under the root, so
    the file that has to be malformed is not the blob's own -- any stray one in
    an unpacked vendor tree will do. `read_resources`' header parse was
    unguarded, and `struct.error` is neither a `ResourceError` nor an
    `OSError`, so it escaped every catch between here and the caller."""
    (tmp_path / "stray.resources").write_bytes(CORRUPT_RESOURCES)
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "DeviceUpdater.resources", {"DevXFWData": image})
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    rel = release(blobs=(blob,))
    assert verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path]) == []


def test_a_corrupt_resources_file_alone_is_a_finding_not_a_crash(tmp_path):
    (tmp_path / "stray.resources").write_bytes(CORRUPT_RESOURCES)
    blob = raw_blob("22" * 32)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert len(findings) == 1
    assert findings[0].kind is FindingKind.NOT_CHECKED


def test_two_files_carrying_the_same_keys_is_a_refusal_not_a_skip(tmp_path):
    """`find_resources_files` finding several matches means the bytes are
    present and we declined to guess between them. Reporting that as
    NOT_CHECKED would make the oracle skip -- silently, because Razer renames
    `DeviceUpdater.resources` between installers, so two cached trees are
    enough to trigger it."""
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "a.resources", {"DevXFWData": image})
    write_resources(tmp_path / "b.resources", {"DevXFWData": image})
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert len(findings) == 1
    assert findings[0].kind is FindingKind.UNREBUILDABLE
    assert "refusing to guess" in findings[0].message


def test_a_blob_the_index_describes_incompletely_is_unrebuildable(tmp_path):
    """No encoding means no way to lay the bytes out. That is the index being
    wrong, not the cache being empty, and it is true of every root."""
    blob = Blob(role="device", sha256="22" * 32, source=BlobSource.RESOURCE)
    rel = release(blobs=(blob,))
    findings = verify_release_from_roots(entry_with(rel), rel, roots=[tmp_path])
    assert len(findings) == 1
    assert findings[0].kind is FindingKind.UNREBUILDABLE


# --- which device's image is this? ------------------------------------------
#
# A two-device CustomerFWU2Point5 table: PID1/Dev1FWLine* belong to one product,
# PID2/Dev2FWLine* to another. Everything an entry says about *which* family to
# rebuild is contributor-supplied, so this is where an entry gets caught naming
# one device and pinning another's firmware.

DEV1_IMAGE_RECORDS = {"Dev1FWLineNum": 2,
                      "Dev1FWLine0": hex_record(0x2000, b"\x11" * 4),
                      "Dev1FWLine1": EOF_RECORD}
DEV2_IMAGE_RECORDS = {"Dev2FWLineNum": 2,
                      "Dev2FWLine0": hex_record(0x2000, b"\x22" * 4),
                      "Dev2FWLine1": EOF_RECORD}


def two_device_updater(tmp_path):
    """The real Ornata shape: PID1=0294, PID2=02A2, one line family each."""
    write_resources(tmp_path / "DeviceUpdater.resources",
                    {"DeviceNum": 2, "PID1": "0294", "PID2": "02A2",
                     **DEV1_IMAGE_RECORDS, **DEV2_IMAGE_RECORDS})


def dev_blob(index, sha256):
    return Blob(
        role="keyboard", sha256=sha256, source=BlobSource.RESOURCE,
        transport=BlobTransport.USB, encoding=BlobEncoding.INTEL_HEX_LINES,
        start_address=0x2000,
        line_key=f"Dev{index}FWLine", count_key=f"Dev{index}FWLineNum",
    )


def entry_for(usb_id, *releases):
    return IndexEntry(
        name="Razer Test", usb_id=usb_id, driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=tuple(releases), transaction_id=0x1F,
    )


def test_an_entry_pinning_a_sibling_devices_image_is_a_mismatch(tmp_path):
    """The one attack every other check in the pipeline waves through.

    `line_key` and `sha256` come from the same contributor, so an entry for
    02A2 that points at device 1's family and pins *that* image's honest hash
    rebuilds perfectly -- the hash really is the hash of those bytes, so the
    rebuild check, `fetch_verified_image`'s constraint-3 check and the family
    gate all agree. Only the updater's own `PID<N>` declaration can say the
    image belongs to a different product.
    """
    two_device_updater(tmp_path)
    stolen = hashlib.sha256(
        assemble_module.assemble(
            read_resources(tmp_path / "DeviceUpdater.resources"),
            dev_blob(1, "00" * 32),
        )
    ).hexdigest()

    rel = release(blobs=(dev_blob(1, stolen),))
    findings = verify_release_from_roots(entry_for("1532:02a2", rel), rel,
                                         roots=[tmp_path])
    assert len(findings) == 1
    assert findings[0].kind is FindingKind.MISMATCH
    assert "PID1=0294" in findings[0].message
    assert "another device's firmware image" in findings[0].message


def test_the_matching_device_index_verifies_clean(tmp_path):
    """The other half: the entry for 02A2 using device 2's family is correct
    and must not be caught by the cross-check."""
    two_device_updater(tmp_path)
    honest = hashlib.sha256(
        assemble_module.assemble(
            read_resources(tmp_path / "DeviceUpdater.resources"),
            dev_blob(2, "00" * 32),
        )
    ).hexdigest()
    rel = release(blobs=(dev_blob(2, honest),))
    assert verify_release_from_roots(entry_for("1532:02a2", rel), rel,
                                     roots=[tmp_path]) == []


def test_a_line_family_with_no_declared_pid_cannot_be_confirmed(tmp_path):
    """A `Dev<N>` key in a table declaring no `PID<N>`: the binding the check
    rests on is absent, so ownership is unverifiable. Unverifiable is not
    verified -- passing here would be the whole check opted out of by an
    updater that happens to omit one key."""
    write_resources(tmp_path / "DeviceUpdater.resources", DEV1_IMAGE_RECORDS)
    image = assemble_module.assemble(
        read_resources(tmp_path / "DeviceUpdater.resources"), dev_blob(1, "00" * 32))
    rel = release(blobs=(dev_blob(1, hashlib.sha256(image).hexdigest()),))
    findings = verify_release_from_roots(entry_for("1532:02a2", rel), rel,
                                         roots=[tmp_path])
    assert len(findings) == 1
    assert findings[0].kind is FindingKind.UNREBUILDABLE
    assert "declares no PID1" in findings[0].message


@pytest.mark.parametrize("line_key,count_key", [
    ("DockFWLine", "DockFWLineNum"),   # the shipped DeathAdder receiver's shape
    ("FWLine", "FWLineNum"),
    ("Dev1FWLineExtra", "Dev1FWLineNum"),
])
def test_a_line_family_with_no_device_index_is_left_alone(tmp_path, line_key, count_key):
    """Single-device updaters have no sibling to confuse and no `PID<N>` table
    to check against. They must pass through, not become findings."""
    write_resources(tmp_path / "DeviceUpdater.resources", {
        count_key: 2, f"{line_key}0": hex_record(0x2000, b"\x33" * 4),
        f"{line_key}1": EOF_RECORD})
    blob = Blob(role="receiver", sha256="00" * 32, source=BlobSource.RESOURCE,
                encoding=BlobEncoding.INTEL_HEX_LINES, start_address=0x2000,
                line_key=line_key, count_key=count_key)
    image = assemble_module.assemble(
        read_resources(tmp_path / "DeviceUpdater.resources"), blob)
    rel = release(blobs=(replace(blob, sha256=hashlib.sha256(image).hexdigest()),))
    assert verify_release_from_roots(entry_for("1532:009c", rel), rel,
                                     roots=[tmp_path]) == []


def test_a_non_intel_hex_blob_is_never_pid_checked(tmp_path):
    """`Dev<N>` indexing is a property of the Intel-HEX line families only.
    Sector and raw blobs carry no device index and must not be gated on one."""
    image = b"firmware bytes, verbatim"
    write_resources(tmp_path / "DeviceUpdater.resources",
                    {"DevXFWData": image, "PID1": "0294"})
    blob = raw_blob(hashlib.sha256(image).hexdigest())
    rel = release(blobs=(blob,))
    assert verify_release_from_roots(entry_for("1532:02a2", rel), rel,
                                     roots=[tmp_path]) == []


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


def test_findings_can_be_deduplicated_and_sorted():
    """Pinned by calling them, not by asserting in prose that they work.

    No consumer sorts or de-duplicates a batch today -- `_verify_exit_code`
    branches on `kind` alone. This is about `Finding` being safe to use that
    way, since `sorted()` on a frozen dataclass that only defines `==` raises
    `TypeError` and nothing else here would notice."""
    one = Finding("1532:aaaa", "x", FindingKind.MISMATCH)
    same = Finding("1532:aaaa", "x", FindingKind.MISMATCH)
    other = Finding("1532:0009", "y", FindingKind.UNAVAILABLE)
    assert one == same
    assert len({one, same, other}) == 2
    assert sorted([one, other]) == [other, one]
    with pytest.raises(AttributeError):
        one.message = "y"


def test_findings_sort_even_when_only_their_kind_differs():
    """`order=True` compares every field in turn, so a plain `Enum` in the last
    position would make `sorted()` raise once the earlier fields tied."""
    same_text = [
        Finding("1532:aaaa", "x", FindingKind.UNREBUILDABLE),
        Finding("1532:aaaa", "x", FindingKind.MISMATCH),
    ]
    assert sorted(same_text) == list(reversed(same_text))


def test_finding_kind_requires_an_explicit_category():
    """No default: a Finding whose category nobody thought about is exactly the
    bug that made the ambiguity refusal read as a skip."""
    with pytest.raises(TypeError):
        Finding("1532:aaaa", "x")
