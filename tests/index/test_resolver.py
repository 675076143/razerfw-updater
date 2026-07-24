from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.index.schema import Index
from razerfw.index.resolver import resolve

YAML = """
schema_version: 1
devices:
  - name: "Razer Test Mouse"
    usb_id: "1532:0001"
    driver: mouse
    trust: untested
    firmware: []
  - name: "Razer Test Keyboard"
    usb_id: "1532:0002"
    driver: keyboard
    trust: untested
    firmware: []
"""


def build_index(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(YAML)
    return Index.load(path)


def device(pid):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="x", hidraw_path=Path("/dev/hidraw0")
    )


def test_resolves_known_device(tmp_path):
    entry = resolve(build_index(tmp_path), device(0x0001))
    assert entry is not None
    assert entry.name == "Razer Test Mouse"


def test_resolves_correct_entry_among_several(tmp_path):
    """A multi-device index must return the matching entry, not just the first."""
    entry = resolve(build_index(tmp_path), device(0x0002))
    assert entry is not None
    assert entry.name == "Razer Test Keyboard"


def test_unknown_device_resolves_to_none(tmp_path):
    assert resolve(build_index(tmp_path), device(0xFFFF)) is None
