from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.core.preflight import battery_block, trust_block, usb_cable_block, gather_blocks
from razerfw.index.schema import IndexEntry, Trust


def entry(flash_usb_id=None, trust=Trust.UNTESTED):
    return IndexEntry(
        name="Razer", usb_id="1532:0577", driver="kraken", trust=trust,
        bootloader_usb_id=None, notes="", firmware=(), flash_usb_id=flash_usb_id,
    )


def device(pid=0x0577):
    return DetectedDevice(0x1532, pid, "Razer", Path("/dev/hidraw6"))


def test_battery_below_threshold_blocks():
    assert "battery" in battery_block(30).lower()


def test_battery_at_threshold_passes():
    assert battery_block(50) is None


def test_battery_unknown_is_not_applicable():
    assert battery_block(None) is None


def test_untested_trust_blocks_without_flag():
    assert "untested" in trust_block(Trust.UNTESTED, allow_untested=False).lower()


def test_untested_trust_allowed_with_flag():
    assert trust_block(Trust.UNTESTED, allow_untested=True) is None


def test_verified_trust_never_blocks():
    assert trust_block(Trust.MAINTAINER_VERIFIED, allow_untested=False) is None


def test_usb_cable_gate_blocks_when_on_wrong_pid():
    reason = usb_cable_block(entry(flash_usb_id="1532:0576"), device(pid=0x0577))
    assert "usb cable" in reason.lower()


def test_usb_cable_gate_passes_on_correct_pid():
    assert usb_cable_block(entry(flash_usb_id="1532:0576"), device(pid=0x0576)) is None


def test_usb_cable_gate_not_applicable_without_flash_usb_id():
    assert usb_cable_block(entry(flash_usb_id=None), device(pid=0x0577)) is None


def test_gather_blocks_collects_every_reason():
    blocks = gather_blocks(
        entry(flash_usb_id="1532:0576", trust=Trust.UNTESTED),
        device(pid=0x0577),
        battery_percent=10,
        allow_untested=False,
    )
    assert len(blocks) == 3  # battery + trust + usb cable
