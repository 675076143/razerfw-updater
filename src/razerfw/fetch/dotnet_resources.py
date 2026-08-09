"""Read a .NET `.resources` file, because that is where the firmware lives.

No Razer updater ships a usable `.bin`. The images are generated at runtime from
a standalone .NET `.resources` blob embedded in the installer, so razerfw has to
read that format to obtain the bytes it would flash. Until phase 3b that was
done out-of-band by the C# `tools/extract-resources`, which meant the Python
write path could not actually produce an image for **any** indexed device --
every blob in the index is `source: resource`.

Only what is needed is parsed. The format's `version 2` layout stores primitive
values inline with a small type code, and every resource these updaters use is a
primitive: strings (Intel-HEX text lines), `byte[]` (firmware sectors), and
integers (sizes and counts). Anything else is reported as unsupported rather
than guessed at -- notably `version 1`, where values are BinaryFormatter
payloads, which is a deserializer this has no business containing.

Layout, from `System.Resources.ResourceReader`:

    int32   magic 0xBEEFCACE
    int32   header version
    int32   skipBytes         -- reader/set type names, skipped whole
    bytes   skipBytes
    int32   version           -- 2 here; 1 is refused
    int32   numResources
    int32   numTypes
    ...     numTypes type names, 7-bit-length-prefixed UTF-8
    pad     to an 8-byte boundary from the start of the file
    int32   nameHashes[numResources]
    int32   namePositions[numResources]
    int32   dataSectionOffset
    ---     the name section starts here
            each name: 7-bit-encoded *byte* length, UTF-16LE name, int32 data offset
    ---     data section: 7-bit-encoded type code, then the value
"""

from __future__ import annotations

import struct
from pathlib import Path

_MAGIC = 0xBEEFCACE

#: `ResourceTypeCode`. Only the ones these updaters actually use are decoded.
_TYPE_NULL = 0x00
_TYPE_STRING = 0x01
_TYPE_BYTE = 0x04
_TYPE_INT16 = 0x06
_TYPE_UINT16 = 0x07
_TYPE_INT32 = 0x08
_TYPE_UINT32 = 0x09
_TYPE_INT64 = 0x0A
_TYPE_UINT64 = 0x0B
_TYPE_BYTE_ARRAY = 0x20

_INTEGER_TYPES = {
    _TYPE_BYTE: ("<B", 1),
    _TYPE_INT16: ("<h", 2),
    _TYPE_UINT16: ("<H", 2),
    _TYPE_INT32: ("<i", 4),
    _TYPE_UINT32: ("<I", 4),
    _TYPE_INT64: ("<q", 8),
    _TYPE_UINT64: ("<Q", 8),
}


class ResourceError(Exception):
    """Raised when a `.resources` file cannot be read as we expect."""


def _read_7bit_int(data: bytes, offset: int) -> tuple[int, int]:
    """`BinaryReader.Read7BitEncodedInt`. Returns (value, next offset)."""
    value = shift = 0
    while True:
        if offset >= len(data):
            raise ResourceError("truncated 7-bit encoded integer")
        if shift > 28:
            raise ResourceError("malformed 7-bit encoded integer")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, offset
        shift += 7


def _read_value(data: bytes, offset: int, name: str):
    """Decode one primitive resource value at `offset`."""
    type_code, offset = _read_7bit_int(data, offset)

    if type_code == _TYPE_NULL:
        return None
    if type_code == _TYPE_STRING:
        length, offset = _read_7bit_int(data, offset)
        return data[offset : offset + length].decode("utf-8")
    if type_code == _TYPE_BYTE_ARRAY:
        (length,) = struct.unpack_from("<i", data, offset)
        offset += 4
        if length < 0:
            raise ResourceError(f"{name}: negative byte[] length {length}")
        return data[offset : offset + length]
    if type_code in _INTEGER_TYPES:
        fmt, size = _INTEGER_TYPES[type_code]
        return struct.unpack_from(fmt, data, offset)[0]

    # Deliberately not a guess. A user type here would be a BinaryFormatter
    # payload, and this module is not going to grow a deserializer.
    raise ResourceError(
        f"{name}: resource type code {type_code:#x} is not a primitive this "
        "reader decodes"
    )


def read_resources(path: Path) -> dict[str, object]:
    """Return every primitive resource in `path` as a name -> value mapping.

    Values that cannot be decoded are omitted rather than fatal, mirroring the
    C# extractor: an updater carries plenty of unrelated UI resources, and one
    undecodable icon must not stop us reading a firmware image.

    Every malformed-file failure leaves here as a `ResourceError`. The parse
    below reads offsets straight out of the file, so a corrupt header answers
    with `struct.error` (unpacking past the end), `UnicodeDecodeError` (an
    odd-length UTF-16 name) or `IndexError` -- none of which is a
    `ResourceError` or an `OSError`, and so none of which was caught by any
    caller between here and `razerfw index verify`. Callers must not have to
    know the parser's internals to guard against a bad file, and it matters
    beyond this file's own blob: `find_resources_files` rglobs **every**
    `*.resources` under a root, so one stray corrupt file anywhere in an
    unpacked vendor tree used to abort the whole verification run.
    """
    try:
        return _read_resources(path)
    except (struct.error, UnicodeDecodeError, IndexError) as exc:
        raise ResourceError(f"{path}: malformed .resources file: {exc}") from exc


def _read_resources(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    if len(data) < 12:
        raise ResourceError(f"{path}: too short to be a .resources file")

    magic, _header_version, skip_bytes = struct.unpack_from("<Iii", data, 0)
    if magic != _MAGIC:
        raise ResourceError(
            f"{path}: bad magic {magic:#x}, expected {_MAGIC:#x} -- not a "
            ".resources file"
        )

    offset = 12 + skip_bytes
    version, num_resources, num_types = struct.unpack_from("<iii", data, offset)
    offset += 12
    if version != 2:
        raise ResourceError(
            f"{path}: resource format version {version}; only version 2 is "
            "supported (version 1 stores values as BinaryFormatter payloads)"
        )

    for _ in range(num_types):
        length, offset = _read_7bit_int(data, offset)
        offset += length

    # Pad to an 8-byte boundary measured from the start of the file.
    offset += -offset % 8

    offset += 4 * num_resources  # name hashes, unused: we read every name anyway
    name_positions = struct.unpack_from(f"<{num_resources}i", data, offset)
    offset += 4 * num_resources
    (data_section_offset,) = struct.unpack_from("<i", data, offset)
    offset += 4
    name_section_offset = offset

    resources: dict[str, object] = {}
    for position in name_positions:
        cursor = name_section_offset + position
        byte_length, cursor = _read_7bit_int(data, cursor)
        name = data[cursor : cursor + byte_length].decode("utf-16-le")
        cursor += byte_length
        (value_offset,) = struct.unpack_from("<i", data, cursor)
        try:
            resources[name] = _read_value(data, data_section_offset + value_offset, name)
        except (ResourceError, struct.error, UnicodeDecodeError):
            continue
    return resources
