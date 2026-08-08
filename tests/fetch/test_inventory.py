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


def test_large_family_members_are_not_leaked_into_scalar_metadata(tmp_path):
    """A short-but-numerous family (e.g. Intel-HEX lines) must not have a
    handful of its members show up individually just because they happen to
    be short strings -- that reads as if those particular members were
    singled out for a reason, when they are really just the family's length
    outliers. The family-count line already says everything a reader needs;
    the genuine scalar must still appear."""
    exe_dir = tmp_path / "extracted"
    exe_dir.mkdir()

    resources: dict[str, object] = {f"FooLine{i}": f":{i:02d}" for i in range(20)}
    resources["PID2"] = "02A2"  # genuine per-device scalar, family size 1

    text = inventory_markdown(exe_dir, resources_by_file={"R.resources": resources})

    assert "`FooLine` × 20" in text
    for i in range(20):
        assert f"FooLine{i} =" not in text
    assert "PID2 = '02A2'" in text or "PID2 = \"02A2\"" in text


def test_family_line_reports_a_sampled_value_type(tmp_path):
    exe_dir = tmp_path / "extracted"
    exe_dir.mkdir()

    text = inventory_markdown(
        exe_dir,
        resources_by_file={
            "R.resources": {
                "PID2": "02A2",
                "Sector0": b"\x01\x02",
                "Sector1": b"\x03\x04",
            },
        },
    )

    assert "`PID` × 1 (str)" in text
    assert "`Sector` × 2 (bytes)" in text
