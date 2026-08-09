import pytest

from razerfw.core.version import Version
from razerfw.index.schema import (
    BlobEncoding,
    BlobSource,
    BlobTransport,
    Index,
    IndexError_,
    Trust,
)

VALID = """
schema_version: 1
devices:
  - name: "Razer Test Mouse"
    usb_id: "1532:0001"
    driver: mouse
    trust: untested
    bootloader_usb_id: null
    notes: "fixture"
    firmware:
      - version: "1.02.00"
        url: "https://example.invalid/a.exe"
        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        blobs:
          - role: main
            path: "Resources/fw.bin"
            sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
      - version: "1.04.00"
        url: "https://example.invalid/b.exe"
        sha256: "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
        blobs:
          - role: main
            path: "Resources/fw.bin"
            sha256: "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
"""


def test_loads_devices(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(VALID)
    index = Index.load(path)
    assert len(index.devices) == 1
    assert index.devices[0].name == "Razer Test Mouse"
    assert index.devices[0].driver == "mouse"
    assert index.devices[0].trust is Trust.UNTESTED


def test_latest_returns_highest_version_not_last_listed(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(VALID)
    entry = Index.load(path).devices[0]
    assert entry.latest.version == Version.parse("1.04.00")


def test_rejects_unknown_schema_version(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 99\ndevices: []\n")
    with pytest.raises(IndexError_, match="unsupported schema_version"):
        Index.load(path)


def test_rejects_malformed_usb_id(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "nope"\n'
        "    driver: mouse\n    trust: untested\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="malformed usb_id"):
        Index.load(path)


def test_rejects_unknown_trust_value(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: totally-fine\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="unknown trust"):
        Index.load(path)


def test_rejects_unparseable_firmware_version(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "not-a-version"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n        blobs: []\n'
    )
    with pytest.raises(IndexError_, match="unparseable firmware version"):
        Index.load(path)


def test_entry_with_no_firmware_has_no_latest(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: []\n"
    )
    assert Index.load(path).devices[0].latest is None


def test_missing_required_field_names_the_field(tmp_path):
    """A contributor who omits a key must get an actionable error, not a KeyError."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="missing required field 'name'"):
        Index.load(path)


def test_rejects_non_mapping_document(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("- just\n- a\n- list\n")
    with pytest.raises(IndexError_, match="top-level document must be a mapping"):
        Index.load(path)


def test_rejects_non_mapping_device_entry(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\ndevices:\n  - just-a-string\n")
    with pytest.raises(IndexError_, match="each device entry must be a mapping"):
        Index.load(path)


def test_rejects_missing_devices_key(tmp_path):
    """A missing `devices:` key is an editing mistake, not an empty index."""
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\n")
    with pytest.raises(IndexError_, match="missing required top-level"):
        Index.load(path)


def test_rejects_non_list_devices(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\ndevices: not-a-list\n")
    with pytest.raises(IndexError_, match="'devices' must be a list"):
        Index.load(path)


def test_rejects_non_list_firmware(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: not-a-list\n"
    )
    with pytest.raises(IndexError_, match="'firmware' must be a list"):
        Index.load(path)


def test_rejects_non_list_blobs(tmp_path):
    """Forgetting the '- ' on a single blob is a plausible hand-editing slip."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n        blobs:\n'
        '          role: main\n          path: "x"\n          sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n'
    )
    with pytest.raises(IndexError_, match="'blobs' must be a list"):
        Index.load(path)


def test_rejects_non_mapping_blob(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n        blobs:\n          - "path role sha256"\n'
    )
    with pytest.raises(IndexError_, match="each blob must be a mapping"):
        Index.load(path)


def test_require_str_rejects_non_mapping_directly(tmp_path):
    """_require_str must not rely on callers having type-checked for it."""
    from razerfw.index.schema import _require_str

    with pytest.raises(IndexError_, match="expected a mapping"):
        _require_str("not-a-dict", "role", tmp_path / "devices.yaml", "ctx")


def test_rejects_empty_mapping_firmware(tmp_path):
    """`or []` would coerce a wrong-type falsy value before the list check runs."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware: {}\n"
    )
    with pytest.raises(IndexError_, match="'firmware' must be a list"):
        Index.load(path)


def test_rejects_empty_mapping_blobs(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n        blobs: {}\n'
    )
    with pytest.raises(IndexError_, match="'blobs' must be a list"):
        Index.load(path)


def test_rejects_non_scalar_field_value(tmp_path):
    """A list where a string belongs must not silently stringify."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n        blobs:\n'
        '          - role: [a, b]\n            path: "x"\n            sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n'
    )
    with pytest.raises(IndexError_, match="must be a scalar"):
        Index.load(path)


def test_rejects_non_string_version(tmp_path):
    """An unquoted YAML version parses as a float and must not crash the loader."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        "      - version: 1.0\n"  # deliberately unquoted
        '        url: "https://example.invalid/a.exe"\n        sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n        blobs: []\n'
    )
    with pytest.raises(IndexError_, match="unparseable firmware version"):
        Index.load(path)


def test_bootloader_usb_id_is_normalised_lowercase(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        '    driver: mouse\n    trust: untested\n    bootloader_usb_id: "1532:0ABC"\n'
        "    firmware: []\n"
    )
    entry = Index.load(path).devices[0]
    assert entry.bootloader_usb_id == "1532:0abc"


def test_rejects_non_scalar_optional_field(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    notes: [a, b]\n    firmware: []\n"
    )
    with pytest.raises(IndexError_, match="must be a scalar"):
        Index.load(path)


def test_present_but_null_required_field_is_missing_not_none(tmp_path):
    """`sha256:` with no value must raise 'missing', not coerce to the string 'None'."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        "        sha256:\n        blobs: []\n"
    )
    with pytest.raises(IndexError_, match="missing required field 'sha256'"):
        Index.load(path)


def test_flash_usb_id_defaults_to_none_and_parses(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0577"\n'
        '    driver: kraken\n    trust: untested\n    flash_usb_id: "1532:0576"\n'
        "    firmware: []\n"
    )
    assert Index.load(path).devices[0].flash_usb_id == "1532:0576"


def test_flash_usb_id_absent_is_none(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0577"\n'
        "    driver: kraken\n    trust: untested\n    firmware: []\n"
    )
    assert Index.load(path).devices[0].flash_usb_id is None


@pytest.mark.parametrize("pin", [
    "../../../../../../tmp/pwned",   # the one that matters: escapes the cache
    "/etc/passwd",
    "ab/cd" + "e" * 59,
    "aa" * 31,                        # 62 -- too short
    "aa" * 33,                        # 66 -- too long
    "zz" * 32,                        # right length, not hex
    "aa" * 32 + "\n",                 # trailing newline: fullmatch must refuse
    "",
])
def test_rejects_a_release_sha256_that_is_not_a_digest(tmp_path, pin):
    """`sha256` is contributor-supplied data that becomes a **path component**
    -- `download.py` writes `{sha}.exe`, `core/payload.py` extracts into
    `{sha}.extracted`, `index/verify.py` unpacks into `verify-{sha}`. A PR
    pinning `../../..` steered all three out of the cache. Gated here so no
    later caller has to remember to."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        f'        sha256: "{pin}"\n        blobs: []\n'
    )
    with pytest.raises(IndexError_, match="is not a sha256 digest"):
        Index.load(path)


def test_rejects_a_blob_sha256_that_is_not_a_digest(tmp_path):
    """The blob digest is the write authorization itself (constraint 3), so it
    is gated by the same rule as the updater's."""
    with pytest.raises(IndexError_, match="is not a sha256 digest"):
        _index_with_blob(tmp_path, '          - role: main\n            path: "x"\n'
                                   '            sha256: "../../etc/shadow"\n')


@pytest.mark.parametrize("blob_path", [
    "../../outside.bin",
    "Resources/../../../etc/shadow",
    "..",
    "/etc/shadow",
    "",
])
def test_rejects_an_sfx_blob_path_that_escapes_the_extraction_directory(tmp_path, blob_path):
    """`verify_blob` does `dest_dir / blob.path`, so this string decides which
    file gets read and flashed. The declared sha256 is no defence: the same
    contributor chose both, so a hash of whatever is at `../../outside.bin`
    matches it perfectly."""
    with pytest.raises(IndexError_, match="must be a relative location"):
        _index_with_blob(tmp_path, '          - role: main\n'
                                   f'            path: "{blob_path}"\n'
                                   '            sha256: "' + "bb" * 32 + '"\n')


@pytest.mark.parametrize("blob_path", [
    "Resources/fw.bin",
    "fw.bin",
    "FW/sub dir/image.bin",
    "./Resources/fw.bin",
])
def test_accepts_a_legitimate_relative_blob_path(tmp_path, blob_path):
    index = _index_with_blob(tmp_path, '          - role: main\n'
                                       f'            path: "{blob_path}"\n'
                                       '            sha256: "' + "bb" * 32 + '"\n')
    assert index.devices[0].firmware[0].blobs[0].path == blob_path


def test_an_uppercase_pin_is_accepted_and_normalised(tmp_path):
    """Hex is hex. Rejecting `AA...` would be pedantry, but storing it
    unchanged leaves every comparison site needing its own `.lower()`."""
    path = tmp_path / "devices.yaml"
    path.write_text(
        'schema_version: 1\ndevices:\n  - name: X\n    usb_id: "1532:0001"\n'
        "    driver: mouse\n    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "' + "AB" * 32 + '"\n        blobs: []\n'
    )
    assert Index.load(path).devices[0].firmware[0].sha256 == "ab" * 32


def _index_with_blob(tmp_path, blob_yaml: str):
    path = tmp_path / "devices.yaml"
    path.write_text(
        "schema_version: 1\n"
        "devices:\n"
        '  - name: X\n    usb_id: "1532:0001"\n    driver: kraken\n'
        "    trust: untested\n    firmware:\n"
        '      - version: "1.0"\n        url: "https://example.invalid/a.exe"\n'
        '        sha256: "' + "aa" * 32 + '"\n'
        "        blobs:\n" + blob_yaml
    )
    return Index.load(path)


def test_sfx_blob_defaults_source_and_requires_path(tmp_path):
    index = _index_with_blob(
        tmp_path,
        '          - role: headset_slave\n'
        '            path: "FW/headsetslavefw.bin"\n'
        '            sha256: "' + "bb" * 32 + '"\n',
    )
    blob = index.devices[0].firmware[0].blobs[0]
    assert blob.source is BlobSource.SFX
    assert blob.path == "FW/headsetslavefw.bin"
    assert blob.size_key is None and blob.sector_key is None


def test_sfx_blob_missing_path_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'path'"):
        _index_with_blob(
            tmp_path,
            '          - role: headset_slave\n'
            '            sha256: "' + "bb" * 32 + '"\n',
        )


def test_concat_sectors_blob_parses_with_keys_and_no_path(tmp_path):
    index = _index_with_blob(
        tmp_path,
        '          - role: dongle\n'
        '            source: resource\n'
        '            encoding: concat_sectors\n'
        '            size_key: "DGFWSIZE"\n'
        '            sector_key: "DGFWSECTOR"\n'
        '            sha256: "' + "cc" * 32 + '"\n',
    )
    blob = index.devices[0].firmware[0].blobs[0]
    assert blob.source is BlobSource.RESOURCE
    assert blob.encoding is BlobEncoding.CONCAT_SECTORS
    assert blob.path is None
    assert blob.size_key == "DGFWSIZE"
    assert blob.sector_key == "DGFWSECTOR"
    assert blob.line_key is None and blob.count_key is None and blob.key is None


def test_concat_sectors_blob_missing_size_key_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'size_key'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: resource\n'
            '            encoding: concat_sectors\n'
            '            sector_key: "DGFWSECTOR"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_concat_sectors_blob_missing_sector_key_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'sector_key'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: resource\n'
            '            encoding: concat_sectors\n'
            '            size_key: "DGFWSIZE"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_intel_hex_lines_blob_parses(tmp_path):
    """The DeathAdder receiver image: N text resources, each one Intel-HEX line."""
    index = _index_with_blob(
        tmp_path,
        '          - role: receiver\n'
        '            source: resource\n'
        '            encoding: intel_hex_lines\n'
        '            line_key: "DockFWLine"\n'
        '            count_key: "DockFWLineNum"\n'
        '            start_address: "0x00010000"\n'
        '            sha256: "' + "cc" * 32 + '"\n',
    )
    blob = index.devices[0].firmware[0].blobs[0]
    assert blob.source is BlobSource.RESOURCE
    assert blob.encoding is BlobEncoding.INTEL_HEX_LINES
    assert blob.line_key == "DockFWLine"
    assert blob.count_key == "DockFWLineNum"
    assert blob.start_address == 0x00010000
    assert blob.path is None
    assert blob.size_key is None and blob.sector_key is None and blob.key is None


def test_intel_hex_lines_blob_missing_line_key_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'line_key'"):
        _index_with_blob(
            tmp_path,
            '          - role: receiver\n'
            '            source: resource\n'
            '            encoding: intel_hex_lines\n'
            '            count_key: "DockFWLineNum"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_intel_hex_lines_blob_missing_count_key_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'count_key'"):
        _index_with_blob(
            tmp_path,
            '          - role: receiver\n'
            '            source: resource\n'
            '            encoding: intel_hex_lines\n'
            '            line_key: "DockFWLine"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_raw_blob_parses(tmp_path):
    """The DeathAdder mouse images: one resource holding the image verbatim."""
    index = _index_with_blob(
        tmp_path,
        '          - role: mouse_app\n'
        '            source: resource\n'
        '            encoding: raw\n'
        '            key: "FWPKTData"\n'
        '            sha256: "' + "cc" * 32 + '"\n',
    )
    blob = index.devices[0].firmware[0].blobs[0]
    assert blob.encoding is BlobEncoding.RAW
    assert blob.key == "FWPKTData"
    assert blob.path is None
    assert blob.size_key is None and blob.sector_key is None
    assert blob.line_key is None and blob.count_key is None


def test_raw_blob_missing_key_raises(tmp_path):
    with pytest.raises(IndexError_, match="missing required field 'key'"):
        _index_with_blob(
            tmp_path,
            '          - role: mouse_app\n'
            '            source: resource\n'
            '            encoding: raw\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_resource_blob_without_encoding_raises(tmp_path):
    """encoding is never defaulted: a resource blob that does not say how its
    image is laid out is an author omission, not an implied concat_sectors."""
    with pytest.raises(IndexError_, match="missing required field 'encoding'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: resource\n'
            '            size_key: "DGFWSIZE"\n'
            '            sector_key: "DGFWSECTOR"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_unknown_blob_encoding_raises(tmp_path):
    with pytest.raises(IndexError_, match="unknown blob encoding 'zip'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: resource\n'
            '            encoding: zip\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_keys_from_another_encoding_are_rejected_not_ignored(tmp_path):
    """A raw blob carrying size_key means the author misread the format. Silently
    ignoring it would leave a plausible-looking but wrong index entry."""
    with pytest.raises(IndexError_, match="encoding 'raw' does not take field 'size_key'"):
        _index_with_blob(
            tmp_path,
            '          - role: mouse_app\n'
            '            source: resource\n'
            '            encoding: raw\n'
            '            key: "FWPKTData"\n'
            '            size_key: "DGFWSIZE"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_intel_hex_blob_carrying_sector_key_is_rejected(tmp_path):
    """The mismatch that motivated the discriminator: DockFWLineNum is a LINE
    count, not a byte size, so concat_sectors keys must not co-exist with it."""
    with pytest.raises(
        IndexError_, match="encoding 'intel_hex_lines' does not take field 'sector_key'"
    ):
        _index_with_blob(
            tmp_path,
            '          - role: receiver\n'
            '            source: resource\n'
            '            encoding: intel_hex_lines\n'
            '            line_key: "DockFWLine"\n'
            '            count_key: "DockFWLineNum"\n'
            '            sector_key: "DockFWSector"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_unknown_blob_source_raises(tmp_path):
    with pytest.raises(IndexError_, match="unknown blob source 'nope'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            source: nope\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_blob_transport_defaults_to_usb(tmp_path):
    """Blobs indexed before `transport` existed are all USB targets, so an
    omitted field must keep meaning USB rather than becoming unknown."""
    index = _index_with_blob(
        tmp_path,
        '          - role: headset_slave\n'
        '            path: "FW/headsetslavefw.bin"\n'
        '            sha256: "' + "bb" * 32 + '"\n',
    )
    assert index.devices[0].firmware[0].blobs[0].transport is BlobTransport.USB


def test_blob_transport_ble_parses(tmp_path):
    index = _index_with_blob(
        tmp_path,
        '          - role: mouse_app\n'
        '            source: resource\n'
        '            transport: ble\n'
        '            encoding: raw\n'
        '            key: "FWPKTData"\n'
        '            sha256: "' + "cc" * 32 + '"\n',
    )
    assert index.devices[0].firmware[0].blobs[0].transport is BlobTransport.BLE


def test_blob_transport_applies_to_sfx_blobs_too(tmp_path):
    """The discriminator is orthogonal to BlobSource -- an SFX-sourced file can
    just as easily be a BLE payload, so it must not be resource-only."""
    index = _index_with_blob(
        tmp_path,
        '          - role: mouse_app\n'
        '            transport: ble\n'
        '            path: "FW/mouse.bin"\n'
        '            sha256: "' + "cc" * 32 + '"\n',
    )
    assert index.devices[0].firmware[0].blobs[0].transport is BlobTransport.BLE


def test_unknown_blob_transport_raises(tmp_path):
    """An unrecognised bus is rejected, never silently defaulted to usb -- that
    default would authorise a USB write the author never asked for."""
    with pytest.raises(IndexError_, match="unknown blob transport 'i2c'"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            transport: i2c\n'
            '            path: "FW/dongle.bin"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def test_unknown_blob_transport_message_lists_the_valid_values(tmp_path):
    with pytest.raises(IndexError_, match="expected one of: usb, ble"):
        _index_with_blob(
            tmp_path,
            '          - role: dongle\n'
            '            transport: i2c\n'
            '            path: "FW/dongle.bin"\n'
            '            sha256: "' + "cc" * 32 + '"\n',
        )


def _write(tmp_path, body):
    path = tmp_path / "devices.yaml"
    path.write_text(body)
    return path


_MINIMAL = """
schema_version: 1
devices:
  - name: "Test Mouse"
    usb_id: "1532:009c"
    driver: standard
    trust: untested
    transaction_id: {tid}
    firmware: []
"""


def test_transaction_id_parses_a_quoted_hex_string(tmp_path):
    index = Index.load(_write(tmp_path, _MINIMAL.format(tid='"0x1f"')))
    assert index.devices[0].transaction_id == 0x1F


def test_rejects_an_unquoted_yaml_integer(tmp_path):
    """PyYAML resolves `0x1f` to int 31, discarding the base. Accepting ints
    would mean guessing which base the contributor meant."""
    with pytest.raises(IndexError_, match=r"must be a quoted hex byte"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid="0x1f")))


def test_unquoted_integer_error_shows_both_readings(tmp_path):
    with pytest.raises(IndexError_, match=r"YAML integer 31 \(= 0x1f\)"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid="0x1f")))


def test_rejects_a_hex_byte_without_the_0x_prefix(tmp_path):
    with pytest.raises(IndexError_, match="malformed transaction_id"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid='"1f"')))


def test_standard_driver_requires_a_transaction_id(tmp_path):
    body = _MINIMAL.format(tid='"0x1f"').replace('    transaction_id: "0x1f"\n', "")
    with pytest.raises(IndexError_, match="requires a transaction_id"):
        Index.load(_write(tmp_path, body))


def test_transaction_id_is_optional_for_other_drivers(tmp_path):
    body = _MINIMAL.format(tid='"0x1f"').replace("driver: standard", "driver: kraken")
    body = body.replace('    transaction_id: "0x1f"\n', "")
    assert Index.load(_write(tmp_path, body)).devices[0].transaction_id is None


def test_rejects_an_out_of_range_transaction_id(tmp_path):
    with pytest.raises(IndexError_, match="out of range"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid='"0x1ff"')))


def test_rejects_a_malformed_transaction_id(tmp_path):
    with pytest.raises(IndexError_, match="malformed transaction_id"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid='"zz"')))


def test_rejects_a_boolean_transaction_id(tmp_path):
    """bool is a subclass of int, so `true` must be caught before the int branch
    or it is reported as an integer rather than as a wrong-typed field."""
    with pytest.raises(IndexError_, match="must be a hex byte, got bool"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid="true")))


@pytest.mark.parametrize("tid", ["80", '"80"'])
def test_rejects_the_forms_where_hex_and_decimal_disagree(tmp_path, tid):
    """The regression this schema exists to prevent: unquoted `80` is decimal 80
    (0x50) to YAML, while `"80"` read as hex is 0x80. Neither may parse, because
    a contributor cannot tell from the file which one they got."""
    with pytest.raises(IndexError_):
        Index.load(_write(tmp_path, _MINIMAL.format(tid=tid)))


def test_out_of_range_message_shows_both_representations(tmp_path):
    """Someone who typed 0x1ff should not be lectured about 511."""
    with pytest.raises(IndexError_, match=r"'0x1ff' \(= 511\) out of range"):
        Index.load(_write(tmp_path, _MINIMAL.format(tid='"0x1ff"')))


def test_validates_transaction_id_even_when_the_driver_does_not_require_it(tmp_path):
    """Optional does not mean unchecked: a present-but-garbage value must raise
    rather than being skipped for drivers outside _TRANSACTION_ID_REQUIRED."""
    body = _MINIMAL.format(tid='"zz"').replace("driver: standard", "driver: kraken")
    with pytest.raises(IndexError_, match="malformed transaction_id"):
        Index.load(_write(tmp_path, body))


# --- start_address: where a flashable image loads ---

_HEX_BLOB = """
schema_version: 1
devices:
  - name: "T"
    usb_id: "1532:0001"
    driver: ornata
    trust: untested
    firmware:
      - version: "1.0"
        url: "https://example.invalid/x.exe"
        sha256: "{sha}"
        blobs:
          - role: keyboard
            sha256: "{sha}"
            source: resource
            transport: usb
            encoding: intel_hex_lines
            line_key: "Dev2FWLine"
            count_key: "Dev2FWLineNum"
{extra}
"""

_SHA = "a" * 64


def _hex_blob_index(tmp_path, extra=""):
    p = tmp_path / "d.yaml"
    p.write_text(_HEX_BLOB.format(sha=_SHA, extra=extra))
    return Index.load(p)


def test_intel_hex_blob_requires_a_start_address(tmp_path):
    """DFUErase and DFUProgram take absolute addresses. Without this the entry
    passes every other validation and is still unflashable -- the flasher would
    have nowhere to put the image."""
    with pytest.raises(IndexError_, match="start_address"):
        _hex_blob_index(tmp_path)


def test_start_address_parses_as_hex(tmp_path):
    index = _hex_blob_index(tmp_path, '            start_address: "0x2000"')
    assert index.devices[0].latest.blobs[0].start_address == 0x2000


def test_start_address_must_be_quoted_and_0x_prefixed(tmp_path):
    """Same trap as transaction_id: PyYAML resolves an unquoted 0x2000 to the
    int 8192 and a bare "2000" is ambiguous between hex and decimal. Requiring
    the prefix in quoted text keeps the base out of the parser's hands -- and a
    wrong base here is an erase at the wrong address."""
    with pytest.raises(IndexError_, match="start_address"):
        _hex_blob_index(tmp_path, "            start_address: 0x2000")


def test_concat_sectors_blob_does_not_require_a_start_address(tmp_path):
    """The BlackShark's Airoha flash protocol is unreversed, so we do not know
    whether it takes a host-supplied load address. Requiring the field there
    would mean inventing one."""
    yaml = _HEX_BLOB.format(sha=_SHA, extra="").replace(
        "encoding: intel_hex_lines", "encoding: concat_sectors"
    ).replace(
        '            line_key: "Dev2FWLine"\n            count_key: "Dev2FWLineNum"',
        '            size_key: "S"\n            sector_key: "K"',
    )
    p = tmp_path / "c.yaml"
    p.write_text(yaml)
    assert Index.load(p).devices[0].latest.blobs[0].start_address is None
