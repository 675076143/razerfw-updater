"""entry_to_yaml must round-trip through Index.load for every shipped entry.

PyYAML's SafeDumper already refuses to emit a bare scalar that would reload
as a different type -- an unquoted `0xff` comes out single-quoted, not bare
-- so these tests are not pinning quote style for its own sake. They exist to
catch dropped fields, wrong types, and shapes the shipped index happens not
to exercise (an empty-`blobs` release, an SFX-sourced blob with a `path`)
that a snapshot test would miss."""

from pathlib import Path

import yaml

from razerfw.cli.main import load_shipped_index
from razerfw.core.version import Version
from razerfw.index.emit import entry_to_yaml
from razerfw.index.schema import (
    Blob,
    BlobSource,
    FirmwareRelease,
    Index,
    IndexEntry,
    Trust,
)


def roundtrip(entry, tmp_path: Path):
    text = "schema_version: 1\ndevices:\n" + entry_to_yaml(entry)
    path = tmp_path / "devices.yaml"
    path.write_text(text)
    loaded = Index.load(path)
    assert len(loaded.devices) == 1
    return loaded.devices[0]


def test_every_shipped_entry_roundtrips(tmp_path):
    for entry in load_shipped_index().devices:
        assert roundtrip(entry, tmp_path) == entry


def test_emitted_yaml_is_a_list_item():
    entry = load_shipped_index().devices[0]
    text = entry_to_yaml(entry)
    assert text.startswith("  - ")


def test_hex_scalars_stay_strings(tmp_path):
    ornata = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:02a2"
    )
    raw = yaml.safe_load("devices:\n" + entry_to_yaml(ornata))["devices"][0]
    assert raw["transaction_id"] == "0xff"
    assert raw["firmware"][0]["blobs"][0]["start_address"] == "0x00002000"


def test_empty_blobs_roundtrips(tmp_path):
    """The provenance tier this whole plan exists for: a release with no
    blobs at all (Task 1's refusal message, Task 10's `contribute` output).
    No shipped entry has this shape, so it must be constructed by hand."""
    entry = IndexEntry(
        name="Test Provenance-Only Device",
        usb_id="1532:9999",
        driver="mouse",
        trust=Trust.UNTESTED,
        bootloader_usb_id=None,
        notes="",
        firmware=(
            FirmwareRelease(
                version=Version.parse("1.0.0"),
                url="https://example.invalid/fw.exe",
                sha256="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                blobs=(),
            ),
        ),
    )
    assert roundtrip(entry, tmp_path) == entry


def test_sfx_blob_with_path_roundtrips(tmp_path):
    """Every shipped blob is source: resource, so the default BlobSource.SFX
    branch (and its `path` field) has never actually run in a test. Uses a
    numeric-looking path to pin that PyYAML auto-quotes it correctly."""
    entry = IndexEntry(
        name="Test SFX Device",
        usb_id="1532:9998",
        driver="mouse",
        trust=Trust.UNTESTED,
        bootloader_usb_id=None,
        notes="",
        firmware=(
            FirmwareRelease(
                version=Version.parse("1.0.0"),
                url="https://example.invalid/fw.exe",
                sha256="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                blobs=(
                    Blob(
                        role="main",
                        sha256="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                        source=BlobSource.SFX,
                        path="0402",
                    ),
                ),
            ),
        ),
    )
    assert roundtrip(entry, tmp_path) == entry
