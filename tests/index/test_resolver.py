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


from razerfw.index.resolver import resolve_bootloader

YAML_WITH_BOOTLOADER = """
schema_version: 1
devices:
  - name: "Razer Test Mouse"
    usb_id: "1532:0001"
    driver: mouse
    trust: untested
    bootloader_usb_id: "1532:0002"
    firmware: []
"""


def test_resolves_device_by_its_bootloader_id(tmp_path):
    path = tmp_path / "bl.yaml"
    path.write_text(YAML_WITH_BOOTLOADER)
    entry = resolve_bootloader(Index.load(path), device(0x0002))
    assert entry is not None
    assert entry.name == "Razer Test Mouse"


def test_normal_id_is_not_a_bootloader_match(tmp_path):
    path = tmp_path / "bl.yaml"
    path.write_text(YAML_WITH_BOOTLOADER)
    assert resolve_bootloader(Index.load(path), device(0x0001)) is None


def test_null_bootloader_id_never_matches(tmp_path):
    assert resolve_bootloader(build_index(tmp_path), device(0x0001)) is None


from razerfw.index.resolver import is_bootloader_id


def test_110e_is_recognised_as_a_bootloader():
    """The PID Razer's own updater declares for the devices we can flash.

    `1532:110E` is `BLPID` in both the Ornata V3 X and DeathAdder receiver
    updaters' resources (docs/re/ornata-v3-x-updater.md). Neither device carries
    a `bootloader_usb_id` in the index -- the value is vendor-declared and has
    never been observed on a bus -- so `resolve_bootloader` cannot match it and
    this set is the *only* thing that would identify a stranded device. Getting
    it wrong means `check` reports `unknown device` at the one moment the user
    most needs to be told the device is in bootloader mode.
    """
    assert is_bootloader_id("1532:110e")


def test_110d_is_still_recognised_as_a_bootloader():
    """A real generic Razer bootloader ID, just not the one our devices use.

    It predates the RE and was the master spec's guess for this project's
    devices. That guess was wrong, but the ID itself is not, so removing it
    would narrow detection for no reason.
    """
    assert is_bootloader_id("1532:110d")


def test_bootloader_ids_match_case_insensitively():
    assert is_bootloader_id("1532:110E")


def test_an_application_mode_id_is_not_a_bootloader():
    assert not is_bootloader_id("1532:02a2")
