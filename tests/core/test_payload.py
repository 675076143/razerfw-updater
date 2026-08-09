"""Choosing which blob in a release gets written -- and refusing when it can't.

Every test here is asserting a refusal message, not a happy path: `payload.py`
is where constraint 3 (never write a blob whose sha256 is absent from the
index) is enforced, and a wrong or unhelpful refusal message is a support
burden even when the refusal itself is correct.
"""

import pytest

from razerfw.cli.main import load_shipped_index
from razerfw.core.payload import PayloadError, select_usb_blob
from razerfw.index.schema import IndexEntry, Trust


def test_empty_blobs_refusal_names_the_provenance_tier():
    """A release with no blobs at all is the contributor provenance tier, not a
    data error -- the refusal should say so instead of the generic transport
    message."""
    entry = IndexEntry(
        name="Razer Test", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="",
        firmware=(), transaction_id=0x1F,
    )
    with pytest.raises(PayloadError) as excinfo:
        select_usb_blob(entry, ())
    assert "provenance" in str(excinfo.value)
    assert "no flashable image is indexed" in str(excinfo.value)


def test_shipped_blackshark_release_is_refused_as_multi_image():
    """The BlackShark flashes three images; the flasher has no multi-image path
    and refusing is the safe default (guessing an order could brick it). This
    pins that the shipped release stays refused until a multi-image spec lands."""
    entry = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:0576"
    )
    with pytest.raises(PayloadError) as excinfo:
        select_usb_blob(entry, entry.latest.blobs)
    assert "multi-image" in str(excinfo.value)
