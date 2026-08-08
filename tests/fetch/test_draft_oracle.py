"""The drafter's oracle: re-derive the hand-RE'd Ornata blob entry exactly.

Same cache-dependency model as test_shipped_index_hashes.py: needs the real
extracted updater, skips without it. On a machine with the cache this MUST
pass -- if the drafter cannot reproduce the one entry known to be correct,
the feature does not ship.
"""

import hashlib
from pathlib import Path

import pytest

from razerfw.cli.main import load_shipped_index
from razerfw.fetch.assemble import _assemble_intel_hex
from razerfw.fetch.dotnet_resources import read_resources
from razerfw.fetch.draft import DraftResult, draft_blobs

ORNATA_RESOURCES = (
    Path.home() / ".cache/razerfw/ornata-extracted/DeviceUpdater.resources"
)
#: The DeathAdder's `BLECustomerFWU` table -- the one cached updater carrying
#: BLE images. See test_the_drafter_refuses_the_ble_updater below.
DEATHADDER_RESOURCES = (
    Path.home() / ".cache/razerfw/deathadder-extracted/DeviceUpdater.resources"
)
BLACKSHARK_RESOURCES = (
    Path.home() / ".cache/razerfw/updater-extracted/BSUpdater.resources"
)


@pytest.mark.skipif(
    not ORNATA_RESOURCES.exists(), reason="needs the cached Ornata updater"
)
def test_drafter_reproduces_the_ornata_entry():
    resources = read_resources(ORNATA_RESOURCES)
    result = draft_blobs(resources, device_pid="02a2")
    assert isinstance(result, DraftResult), getattr(result, "reason", None)

    shipped_entry = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:02a2"
    )
    shipped = shipped_entry.latest.blobs[0]
    (drafted,) = result.blobs

    assert drafted.line_key == shipped.line_key          # "Dev2FWLine"
    assert drafted.count_key == shipped.count_key        # "Dev2FWLineNum"
    assert drafted.start_address == shipped.start_address  # 0x00002000
    assert drafted.sha256 == shipped.sha256
    assert drafted.encoding is shipped.encoding
    assert drafted.source is shipped.source
    assert drafted.transport is shipped.transport
    assert str(result.version) == str(shipped_entry.latest.version)  # 2.01.00

    # `role` is deliberately not compared: it is human semantics ("keyboard")
    # the metadata does not encode; the drafter emits the neutral "device".

    # The drafted blob must survive the index-driven entry point that will
    # actually consume it -- `_assemble_intel_hex` adds a `start_address`
    # cross-check that `draft_blobs` never exercises on itself. Inside
    # `draft_blobs` the agreement is tautological, so only a round trip can
    # catch the two drifting apart.
    reassembled = _assemble_intel_hex(resources, drafted)
    assert hashlib.sha256(reassembled).hexdigest() == drafted.sha256


@pytest.mark.parametrize(
    "label, path, pids",
    [
        ("deathadder", DEATHADDER_RESOURCES, ["009c", "009d", "0099"]),
        ("blackshark", BLACKSHARK_RESOURCES, ["0576", "0577"]),
    ],
)
def test_the_drafter_refuses_the_other_cached_updaters(label, path, pids):
    """The drafter hardcodes `transport: usb`, so it must never reach a BLE image.

    The DeathAdder's `BLECustomerFWU` table is the one cached updater carrying
    BLE images -- two Nordic Secure DFU blobs razerfw must never push over USB
    (CLAUDE.md, "Index"). Both it and the BlackShark's `BSUpdater.resources`
    use wholly different schemes (`Dock*`/`Mouse*`, no `DeviceNum`), so both
    are refused at the first gate. Pinned here because an accidental widening
    of that gate would turn a refusal into a mis-transported write
    authorization -- and because the BLVER/FWType gate that now backs
    `_TRANSPORT` is only ever reached by tables that get past this one.
    """
    if not path.exists():
        pytest.skip(f"needs the cached {label} updater")
    resources = read_resources(path)
    # Guard against the refusal being an empty/failed read rather than a real one.
    assert len(resources) > 100
    assert "DeviceNum" not in resources

    for pid in pids:
        result = draft_blobs(resources, device_pid=pid)
        assert not isinstance(result, DraftResult)
        assert "family unknown" in result.reason
