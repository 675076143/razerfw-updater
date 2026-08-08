"""Rebuilding firmware images from a Razer updater's .NET resources.

These tests build their own `.resources` files rather than shipping one:
constraint 1 forbids committing extracted updater contents, and a synthesised
table exercises the writer just as well.

⚠ **The real oracle is not here.** It is `test_shipped_index_hashes.py`, which
rebuilds every blob in the shipped index from the cached updaters and checks it
against the indexed sha256. That is the only place in this project where an
implementation has a definitively right answer available, and it is worth
knowing which file it lives in.
"""

import struct

import pytest

from razerfw.fetch.assemble import (
    AssembleError,
    _assemble_intel_hex,
    assemble,
    find_resources_files,
    intel_hex_image_and_span,
)
from razerfw.fetch.dotnet_resources import ResourceError, read_resources
from razerfw.index.schema import Blob, BlobEncoding, BlobSource

_TYPE_STRING = 0x01
_TYPE_INT32 = 0x08
_TYPE_BYTE_ARRAY = 0x20


def _7bit(value):
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def write_resources(path, values):
    """Write a minimal but real version-2 `.resources` file."""
    encoded = {}
    for name, value in values.items():
        if isinstance(value, str):
            body = bytes([_TYPE_STRING]) + _7bit(len(value.encode())) + value.encode()
        elif isinstance(value, bytes):
            body = bytes([_TYPE_BYTE_ARRAY]) + struct.pack("<i", len(value)) + value
        elif isinstance(value, int):
            body = bytes([_TYPE_INT32]) + struct.pack("<i", value)
        else:  # pragma: no cover - the tests only use these three
            raise TypeError(value)
        encoded[name] = body

    class_section = b"a-reader-name-we-skip"
    header = struct.pack("<Iiii", 0xBEEFCACE, 1, len(class_section), 0)[:12]
    header += class_section
    body = struct.pack("<iii", 2, len(encoded), 0)

    offset = len(header) + len(body)
    offset += -offset % 8
    padding = b"\x00" * (offset - len(header) - len(body))
    # name hashes (unused by the reader) + name positions + data section offset
    offset += 4 * len(encoded) * 2 + 4

    name_blob = bytearray()
    data_blob = bytearray()
    positions = []
    for name, value_bytes in encoded.items():
        positions.append(len(name_blob))
        utf16 = name.encode("utf-16-le")
        name_blob += _7bit(len(utf16)) + utf16 + struct.pack("<i", len(data_blob))
        data_blob += value_bytes

    data_section_offset = offset + len(name_blob)
    out = header + body + padding
    out += struct.pack(f"<{len(encoded)}i", *([0] * len(encoded)))
    out += struct.pack(f"<{len(encoded)}i", *positions)
    out += struct.pack("<i", data_section_offset)
    out += bytes(name_blob) + bytes(data_blob)
    path.write_bytes(out)
    return path


def hex_record(address, payload):
    body = bytes([len(payload), address >> 8 & 0xFF, address & 0xFF, 0x00]) + payload
    return ":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()


EOF_RECORD = ":00000001FF"
EXT_RECORD = ":020000040000FA"


def hex_blob(**overrides):
    fields = dict(
        role="keyboard", sha256="aa" * 32, source=BlobSource.RESOURCE,
        encoding=BlobEncoding.INTEL_HEX_LINES,
        line_key="FWLine", count_key="FWLineNum",
    )
    fields.update(overrides)
    return Blob(**fields)


# --- The reader ---


def test_reads_strings_integers_and_byte_arrays(tmp_path):
    path = write_resources(tmp_path / "x.resources",
                           {"s": "hello", "n": 1237, "b": bytes(range(8))})
    assert read_resources(path) == {"s": "hello", "n": 1237, "b": bytes(range(8))}


def test_rejects_a_file_that_is_not_a_resources_file(tmp_path):
    path = tmp_path / "x.resources"
    path.write_bytes(b"\x00" * 64)
    with pytest.raises(ResourceError, match="bad magic"):
        read_resources(path)


def test_refuses_version_1_rather_than_guessing(tmp_path):
    """Version 1 stores values as BinaryFormatter payloads. This module is not
    going to grow a .NET deserializer, and a partial one would be worse."""
    path = write_resources(tmp_path / "x.resources", {"s": "hi"})
    raw = bytearray(path.read_bytes())
    version_offset = 12 + struct.unpack_from("<i", raw, 8)[0]
    struct.pack_into("<i", raw, version_offset, 1)
    path.write_bytes(raw)
    with pytest.raises(ResourceError, match="version 1"):
        read_resources(path)


# --- intel_hex_lines ---


def test_assembles_contiguous_hex_records_into_a_flat_image(tmp_path):
    payload = bytes(range(64))
    lines = [EXT_RECORD,
             hex_record(0x2000, payload[:32]),
             hex_record(0x2020, payload[32:]),
             EOF_RECORD]
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    assert assemble(values, hex_blob()) == payload


def test_assembles_an_image_larger_than_one_512_byte_block(tmp_path):
    """The writer buffers in 512-byte blocks and flushes them as they fill. An
    image that never crosses a block boundary would not exercise it at all."""
    payload = bytes((i * 7) % 256 for i in range(1500))
    lines = [EXT_RECORD]
    for offset in range(0, len(payload), 16):
        lines.append(hex_record(0x2000 + offset, payload[offset:offset + 16]))
    lines.append(EOF_RECORD)
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    assert assemble(values, hex_blob()) == payload


def test_rejects_a_record_that_fails_its_own_checksum(tmp_path):
    lines = [EXT_RECORD, hex_record(0x2000, b"\x01\x02"), EOF_RECORD]
    lines[1] = lines[1][:-2] + "00"
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    with pytest.raises(AssembleError, match="checksum"):
        assemble(values, hex_blob())


def test_rejects_a_gap_between_records(tmp_path):
    """razerfw only assembles contiguous images. A gap means the padded output
    would not equal the address span, and the bytes are no longer what the
    vendor would flash."""
    lines = [EXT_RECORD, hex_record(0x2000, b"\x01\x02"),
             hex_record(0x3000, b"\x03\x04"), EOF_RECORD]
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    with pytest.raises(AssembleError, match="gap"):
        assemble(values, hex_blob())


def test_rejects_a_line_count_that_disagrees_with_what_is_present(tmp_path):
    lines = [EXT_RECORD, hex_record(0x2000, b"\x01\x02"), EOF_RECORD]
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = 2
    with pytest.raises(AssembleError, match="lines but"):
        assemble(values, hex_blob())


def test_rejects_an_image_that_does_not_load_where_the_index_says(tmp_path):
    """The flash commands take absolute addresses. If the records disagree with
    `start_address`, one of them is wrong and neither is safe to write."""
    lines = [EXT_RECORD, hex_record(0x2000, b"\x01\x02"), EOF_RECORD]
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    with pytest.raises(AssembleError, match="loads at"):
        assemble(values, hex_blob(start_address=0x8000))


def test_intel_hex_image_and_span_returns_start_and_end():
    """The contribute drafter derives a blob's start_address from the records
    themselves, so it needs (image, start, end), not just the image. This must
    agree exactly with `_assemble_intel_hex`, which wraps it and adds only the
    blob.start_address cross-check."""
    payload = bytes(range(64))
    lines = [EXT_RECORD,
             hex_record(0x2000, payload[:32]),
             hex_record(0x2020, payload[32:]),
             EOF_RECORD]
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    blob = hex_blob()
    image, start, end = intel_hex_image_and_span(values, blob)
    assert image == _assemble_intel_hex(values, blob)
    assert end - start == len(image)
    assert start == 0x2000
    assert end == 0x2000 + len(payload)


def test_intel_hex_image_and_span_rejects_a_gap_between_records():
    """The drafter (Task 6) calls intel_hex_image_and_span directly, not
    assemble()/_assemble_intel_hex, so its rejections need to be exercised
    through the public function itself -- not only through the wrapper."""
    lines = [EXT_RECORD, hex_record(0x2000, b"\x01\x02"),
             hex_record(0x3000, b"\x03\x04"), EOF_RECORD]
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    with pytest.raises(AssembleError, match="gap"):
        intel_hex_image_and_span(values, hex_blob())


def _hex_lines(lines):
    values = {f"FWLine{i}": line for i, line in enumerate(lines)}
    values["FWLineNum"] = len(lines)
    return values


def test_rejects_a_record_that_lies_about_its_data_length():
    """`LL` must match the bytes actually present (`len(record) == LL + 5`).

    A record claiming more data than it carries used to pass validation and
    reach `_write_padded_image`, whose `int(line[...], 16)` then walked off the
    end of the string and raised ValueError out of a "validated" assembler.
    """
    body = bytes([8, 0x20, 0x00, 0x00]) + b"\x01\x02"  # says 8, carries 2
    bad = ":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()
    with pytest.raises(AssembleError, match="declares 8 data bytes but carries 2"):
        intel_hex_image_and_span(_hex_lines([bad, EOF_RECORD]), hex_blob())


def test_rejects_a_zero_length_extended_address_record():
    """`:00000004FC` is self-consistent and checksums correctly, so only the
    type-04 length rule catches it -- and the validator used to read record[5]
    on a 5-byte record, raising IndexError rather than AssembleError."""
    with pytest.raises(AssembleError, match="exactly 2"):
        intel_hex_image_and_span(
            _hex_lines([":00000004FC", hex_record(0x2000, b"\x01\x02"), EOF_RECORD]),
            hex_blob(),
        )


def test_rejects_an_extended_address_record_with_a_non_standard_length():
    """The validator and the writer disagree on where this field ends.

    `_validate_hex_records` reads the upper address from fixed offsets
    record[4:6]; `_write_padded_image` reads `count * 2` hex chars. A type-04
    record declaring 4 data bytes made them disagree, so the writer acted on an
    address jump the validator had approved -- assembling a ~16 MB image of
    padding that passed every check, with a sha256 computed over it. Unbounded
    at larger LL.
    """
    body = bytes([4, 0x00, 0x00, 0x04]) + bytes.fromhex("00000001")
    bad = ":" + (body + bytes([(-sum(body)) & 0xFF])).hex().upper()
    with pytest.raises(AssembleError, match="exactly 2"):
        intel_hex_image_and_span(
            _hex_lines([bad, hex_record(0x2000, b"\x01\x02"), EOF_RECORD]), hex_blob()
        )


def test_still_accepts_the_standard_two_byte_extended_address_record():
    """The guard above must not reject well-formed images: EXT_RECORD is one."""
    image, start, _end = intel_hex_image_and_span(
        _hex_lines([EXT_RECORD, hex_record(0x2000, b"\x01\x02"), EOF_RECORD]),
        hex_blob(),
    )
    assert image == b"\x01\x02"
    assert start == 0x2000


# --- concat_sectors ---


def sector_blob(**overrides):
    fields = dict(
        role="dongle", sha256="aa" * 32, source=BlobSource.RESOURCE,
        encoding=BlobEncoding.CONCAT_SECTORS,
        size_key="DG FW Size", sector_key="DG FW Sector",
    )
    fields.update(overrides)
    return Blob(**fields)


def test_concatenates_sectors_until_the_declared_size():
    values = {"DG FW Size": 6, "DG FW Sector0": b"abc", "DG FW Sector1": b"def"}
    assert assemble(values, sector_blob()) == b"abcdef"


def test_rejects_sectors_that_overshoot_the_declared_size():
    """The vendor writes each chunk whole rather than truncating, so an
    over-long final sector yields an image longer than declared. Trimming it
    would be inventing bytes Razer does not."""
    values = {"DG FW Size": 5, "DG FW Sector0": b"abc", "DG FW Sector1": b"def"}
    with pytest.raises(AssembleError, match="sum to 6"):
        assemble(values, sector_blob())


def test_rejects_a_sector_past_the_declared_size():
    values = {"DG FW Size": 6, "DG FW Sector0": b"abc", "DG FW Sector1": b"def",
              "DG FW Sector2": b"ghi"}
    with pytest.raises(AssembleError, match="past the declared size"):
        assemble(values, sector_blob())


def test_rejects_a_missing_sector():
    values = {"DG FW Size": 9, "DG FW Sector0": b"abc"}
    with pytest.raises(AssembleError, match="missing"):
        assemble(values, sector_blob())


# --- raw ---


def test_raw_returns_the_byte_array_verbatim():
    blob = Blob(role="mouse_app", sha256="aa" * 32, source=BlobSource.RESOURCE,
                encoding=BlobEncoding.RAW, key="FWPKTData")
    assert assemble({"FWPKTData": b"\x00\x01\x02"}, blob) == b"\x00\x01\x02"


def test_raw_rejects_a_resource_that_is_not_bytes():
    blob = Blob(role="mouse_app", sha256="aa" * 32, source=BlobSource.RESOURCE,
                encoding=BlobEncoding.RAW, key="FWPKTData")
    with pytest.raises(AssembleError, match="expected byte"):
        assemble({"FWPKTData": "not bytes"}, blob)


# --- locating the file ---


def test_finds_the_resources_file_by_the_keys_it_carries(tmp_path):
    """Chosen by content, not by a name in the index: the three updaters name
    theirs differently, and a new device should not need another index field."""
    (tmp_path / "sub").mkdir()
    write_resources(tmp_path / "unrelated.resources", {"Icon": b"\x00"})
    wanted = write_resources(tmp_path / "sub" / "DeviceUpdater.resources",
                             {"FWLine0": ":00000001FF", "FWLineNum": 1})
    assert find_resources_files(tmp_path, hex_blob()) == [wanted]


def test_reports_every_file_that_carries_the_same_keys(tmp_path):
    """Returned rather than refused here: "none" and "several" are unrelated
    situations and only the caller knows what each means to it. `extract.py`
    refuses; `index/verify.py` needs to tell a refusal apart from an absence,
    because an absence is what makes the oracle skip."""
    a = write_resources(tmp_path / "a.resources", {"FWLine0": ":00000001FF", "FWLineNum": 1})
    b = write_resources(tmp_path / "b.resources", {"FWLine0": ":00000001FF", "FWLineNum": 1})
    assert find_resources_files(tmp_path, hex_blob()) == [a, b]


def test_finds_nothing_rather_than_raising_when_no_file_carries_the_keys(tmp_path):
    write_resources(tmp_path / "unrelated.resources", {"Icon": b"\x00"})
    assert find_resources_files(tmp_path, hex_blob()) == []


def test_a_malformed_resources_file_is_skipped_not_fatal(tmp_path):
    """`read_resources` parses offsets straight out of the file, so a corrupt
    header used to answer with `struct.error` -- neither a `ResourceError` nor
    an `OSError`, and so caught by nobody. One stray bad file anywhere under a
    root aborted the whole verification run."""
    (tmp_path / "stray.resources").write_bytes(struct.pack("<Iii", 0xBEEFCACE, 1, 0x7FFFFFF0))
    wanted = write_resources(tmp_path / "good.resources",
                             {"FWLine0": ":00000001FF", "FWLineNum": 1})
    assert find_resources_files(tmp_path, hex_blob()) == [wanted]


def test_read_resources_reports_a_corrupt_header_as_a_resource_error(tmp_path):
    path = tmp_path / "x.resources"
    path.write_bytes(struct.pack("<Iii", 0xBEEFCACE, 1, 0x7FFFFFF0))
    with pytest.raises(ResourceError, match="malformed .resources file"):
        read_resources(path)
