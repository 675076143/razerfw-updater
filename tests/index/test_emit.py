"""entry_to_yaml must round-trip through Index.load for every shipped entry.

The quoting matters more than it looks: PyYAML resolves an unquoted `0xff` to
the integer 255 and the schema (correctly) rejects a non-string
transaction_id, so the emitter must force-quote every scalar that YAML 1.1
could reinterpret."""

from pathlib import Path

import yaml

from razerfw.cli.main import load_shipped_index
from razerfw.index.emit import entry_to_yaml
from razerfw.index.schema import Index


def roundtrip(entry, tmp_path: Path):
    text = "schema_version: 1\ndevices:\n" + entry_to_yaml(entry)
    path = tmp_path / "devices.yaml"
    path.write_text(text)
    loaded = Index.load(path)
    assert len(loaded.devices) == 1
    return loaded.devices[0]


def test_every_shipped_entry_roundtrips(tmp_path):
    for entry in load_shipped_index().devices:
        assert roundtrip(entry, tmp_path) == entry


def test_emitted_yaml_is_a_list_item():
    entry = load_shipped_index().devices[0]
    text = entry_to_yaml(entry)
    assert text.startswith("  - ")


def test_hex_scalars_stay_strings(tmp_path):
    ornata = next(
        d for d in load_shipped_index().devices if d.usb_id == "1532:02a2"
    )
    raw = yaml.safe_load("devices:\n" + entry_to_yaml(ornata))["devices"][0]
    assert raw["transaction_id"] == "0xff"
    assert raw["firmware"][0]["blobs"][0]["start_address"] == "0x00002000"
