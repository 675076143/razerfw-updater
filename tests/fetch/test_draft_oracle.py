"""The drafter's oracle: re-derive the hand-RE'd Ornata blob entry exactly.

Same cache-dependency model as test_shipped_index_hashes.py: needs the real
extracted updater, skips without it. On a machine with the cache this MUST
pass -- if the drafter cannot reproduce the one entry known to be correct,
the feature does not ship.
"""

from pathlib import Path

import pytest

from razerfw.cli.main import load_shipped_index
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


@pytest.mark.skipif(
    not DEATHADDER_RESOURCES.exists(), reason="needs the cached DeathAdder updater"
)
@pytest.mark.parametrize("pid", ["009c", "009d", "0099"])
def test_the_drafter_refuses_the_ble_updater(pid):
    """The drafter hardcodes `transport: usb`, so it must never reach a BLE image.

    That hardcoding is only safe because the CustomerFWU2Point5 gate excludes
    the DeathAdder's `BLECustomerFWU` table, whose two images are Nordic Secure
    DFU over BLE and which razerfw must never push over USB (CLAUDE.md,
    "Index"). It uses a wholly different scheme (`Dock*`/`Mouse*`, no
    `DeviceNum`), so it is refused at the first gate -- this pins that, since
    an accidental widening of the gate would turn a refusal into a
    mis-transported write authorization.
    """
    resources = read_resources(DEATHADDER_RESOURCES)
    # Guard against the refusal being an empty/failed read rather than a real one.
    assert len(resources) > 100
    assert "DeviceNum" not in resources

    result = draft_blobs(resources, device_pid=pid)
    assert not isinstance(result, DraftResult)
    assert "family unknown" in result.reason
