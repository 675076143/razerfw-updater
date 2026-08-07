"""Rebuild every shipped index blob from the real updaters and check its hash.

**This is the only oracle in the project.** Everything else about the flash path
is reasoned from a disassembly and pinned by tests that were written from the
same reading — they prove razerfw matches our beliefs, not that the beliefs are
right. Here the answer exists independently: the index carries sha256 values
produced by the C# `tools/extract-resources`, so a Python port either
reproduces them byte for byte or it does not.

It needs the cached updaters and **skips without them**, which is how CI runs.
That is a real limit, not a formality: on a machine with no cache the assembler
is covered only by `test_assemble.py`'s synthesised tables, which exercise the
code but cannot catch a misreading of the vendor's layout. Nothing is committed
either way (CLAUDE.md constraint 1) — the updaters live in `~/.cache/razerfw/`.

As of 2026-08-07 this covers **7 of 7** resource blobs: three `concat_sectors`
(BlackShark), two `raw` (the DeathAdder mouse's Nordic DFU pair), and two
`intel_hex_lines` (the DeathAdder receiver and the Ornata keyboard). All three
encodings, all three device families.
"""

import hashlib
from pathlib import Path

import pytest

from razerfw.cli.main import load_shipped_index
from razerfw.fetch.assemble import AssembleError, assemble_from_file, find_resources_file
from razerfw.index.schema import BlobSource

#: Where the updaters were unpacked. Searched in order; the first one carrying a
#: blob's resource keys wins. Several hold a `DeviceUpdater.resources` — Razer
#: reuses the name across products — so this cannot be a recursive glob over the
#: whole cache without becoming ambiguous.
CACHE_ROOTS = [
    Path.home() / ".cache/razerfw/updater-extracted",
    Path.home() / ".cache/razerfw/ornata-extracted",
    Path.home() / ".cache/razerfw/deathadder-extracted",
]


def resource_blobs():
    for entry in load_shipped_index().devices:
        for release in entry.firmware:
            for blob in release.blobs:
                if blob.source is BlobSource.RESOURCE:
                    yield pytest.param(blob, id=f"{entry.usb_id}-{blob.role}")


@pytest.mark.parametrize("blob", list(resource_blobs()))
def test_the_shipped_hash_is_reproducible_from_the_real_updater(blob):
    for root in CACHE_ROOTS:
        if not root.is_dir():
            continue
        try:
            source = find_resources_file(root, blob)
        except AssembleError:
            continue
        image = assemble_from_file(source, blob)
        digest = hashlib.sha256(image).hexdigest()
        assert digest == blob.sha256.lower(), (
            f"{blob.role}: rebuilt {len(image)} bytes hashing {digest}, but the "
            f"index says {blob.sha256.lower()}. The port does not reproduce what "
            "Razer's own code generates, and nothing may be flashed on it."
        )
        return
    pytest.skip(f"no cached updater carries {blob.role!r}; see this module's docstring")
