"""The inventory groups resource-key families so a 2,519-entry resource table
reads as a dozen lines, and hashes every extracted file."""

import hashlib

from razerfw.fetch.inventory import group_key_families, inventory_markdown


def test_group_key_families_collapses_numbered_runs():
    keys = ["Dev2FWLine0", "Dev2FWLine1", "Dev2FWLine2", "DeviceNum", "PID2"]
    groups = group_key_families(keys)
    assert groups["Dev2FWLine"] == 3
    assert groups["DeviceNum"] == 1
    assert groups["PID"] == 1  # trailing digits stripped: PID2 -> PID


def test_inventory_lists_files_and_resource_families(tmp_path):
    exe_dir = tmp_path / "extracted"
    exe_dir.mkdir()
    payload = b"binary"
    (exe_dir / "FWUpdaterDLL.dll").write_bytes(payload)

    text = inventory_markdown(
        exe_dir,
        resources_by_file={
            "DeviceUpdater.resources": {
                "DeviceNum": 2, "PID2": "02A2", "Dev2FWLine0": ":00",
            },
        },
    )
    assert "FWUpdaterDLL.dll" in text
    assert hashlib.sha256(payload).hexdigest() in text
    assert "Dev2FWLine" in text
    assert "PID2 = '02A2'" in text or "PID2 = \"02A2\"" in text
