"""`roundtrip`: enter the bootloader, identify, exit. Erase nothing.

Two kinds of test here. The ordinary ones check that the preconditions refuse
and that the sequence is what the spec describes. The ones that matter are
structural: that no erase or program can be reached from this command at all,
and that every observation is on disk before the step that might lose the
terminal.
"""

import hashlib
from pathlib import Path

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.lock import process_lock
from razerfw.core.roundtrip import ROUNDTRIP_USB_ID, RoundTripError, run_roundtrip
from razerfw.core.version import Version
from razerfw.index.schema import Index

IMAGE = bytes((i * 31) % 256 for i in range(19_736))
IMAGE_SHA = hashlib.sha256(IMAGE).hexdigest()

YAML = """
schema_version: 1
devices:
  - name: "Razer Ornata V3 X"
    usb_id: "1532:02a2"
    driver: ornata
    trust: untested
    transaction_id: "0xff"
    flash_usb_id: "1532:02a2"
    firmware:
      - version: "2.01.00"
        url: "https://example.invalid/u.exe"
        sha256: "{exe}"
        blobs:
          - role: keyboard
            sha256: "{img}"
            source: resource
            transport: usb
            encoding: intel_hex_lines
            line_key: "Dev2FWLine"
            count_key: "Dev2FWLineNum"
            start_address: "0x00002000"
"""


def index_for(tmp_path, yaml=None):
    path = tmp_path / "d.yaml"
    path.write_text((yaml or YAML).format(exe="e" * 64, img=IMAGE_SHA))
    return Index.load(path)


def device(pid=0x02A2, *, verified=True):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Ornata V3 X",
        hidraw_path=Path(f"/dev/hidraw{pid & 0xF}"), control_verified=verified,
    )


class FakeBootloaderDriver:
    def __init__(self, reported_pid=0x02A2, exit_answers=False):
        self.reported_pid = reported_pid
        self.exit_answers = exit_answers
        self.exited = False

    def identify_bootloader(self):
        return self.reported_pid

    def exit_bootloader(self):
        self.exited = True
        return None if not self.exit_answers else _Reply()


class _Reply:
    status = 0x02


def harness(tmp_path, *, bus=None, driver=None, image=IMAGE, **overrides):
    """Everything injected. Nothing opens a node or touches a network."""
    blob_path = tmp_path / "fw.bin"
    blob_path.write_bytes(image)
    state = {"mode": "application", "entered": 0, "stopped": 0, "started": 0}

    def detect():
        if bus is not None:
            return bus
        if state["mode"] == "bootloader":
            return [device(0x110E)]
        return [device(0x02A2)]

    def enter(_device, _entry):
        state["entered"] += 1
        state["mode"] = "bootloader"
        return None

    def wait_bootloader(**_kwargs):
        return device(0x110E)

    def wait_application(_usb_id, **_kwargs):
        state["mode"] = "application"
        return device(0x02A2)

    kwargs = dict(
        index=index_for(tmp_path),
        confirm=True,
        cache_dir=tmp_path,
        record_path=tmp_path / "obs.md",
        detect=detect,
        read_version=lambda _d, _e: Version.parse("2.00.02"),
        enter=enter,
        open_driver=lambda _d, _e: driver or FakeBootloaderDriver(),
        wait_bootloader=wait_bootloader,
        wait_application=wait_application,
        download=lambda _url, _sha, _cache: tmp_path / "u.exe",
        extract=lambda _exe, _dest, blobs: [(blobs[0], blob_path)],
        stop=lambda: state.__setitem__("stopped", state["stopped"] + 1) or True,
        start=lambda: state.__setitem__("started", state["started"] + 1),
        lock=lambda: process_lock(tmp_path / "razerfw.lock"),
        hidraw_root=tmp_path / "sys",
    )
    kwargs.update(overrides)
    return kwargs, state


# --- The structural guarantee ---


def test_no_erase_or_program_is_reachable_from_this_module():
    """The spec's precondition, as a property of the syntax tree rather than a
    promise in a docstring. This command exists precisely because it is *not* a
    flash; if it could reach one, its entire safety argument collapses."""
    import ast

    source_path = Path(__file__).resolve().parents[2] / "src/razerfw/core/roundtrip.py"
    tree = ast.parse(source_path.read_text())

    forbidden = {"erase", "program", "write_image", "verify_region", "run_recover"}
    called = {
        node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    }
    assert not (called & forbidden), f"reachable: {called & forbidden}"

    imported = {
        alias.name for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names
    }
    assert not (imported & forbidden), f"imported: {imported & forbidden}"


def test_the_target_device_is_a_module_constant_not_index_data():
    """Whether `expendable` belongs in the index is an open question the
    maintainer has not decided. A command that sends the irreversible byte is
    the wrong place to pre-empt it, so the one device it will touch is pinned
    in code where a diff shows it."""
    assert ROUNDTRIP_USB_ID == "1532:02a2"


# --- Preconditions: each of these leaves the device a keyboard ---


def test_refuses_any_device_that_is_not_the_expendable_one(tmp_path):
    kwargs, state = harness(tmp_path, bus=[device(0x009C)])
    with pytest.raises(RoundTripError, match="expendable"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


def test_refuses_an_unverified_control_interface(tmp_path):
    kwargs, state = harness(tmp_path, bus=[device(0x02A2, verified=False)])
    with pytest.raises(RoundTripError, match="control interface"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


def test_refuses_without_a_verified_image_on_disk(tmp_path):
    """It writes nothing, so this looks pedantic. It is not: if the device
    refuses to come back, flashing is the only way out, and that is not the
    moment to discover the download is broken."""
    kwargs, state = harness(tmp_path, image=IMAGE[:-1] + b"\x00")
    with pytest.raises(RoundTripError, match="sha256"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


def test_refuses_while_another_razerfw_holds_the_lock(tmp_path):
    kwargs, state = harness(tmp_path)
    with process_lock(tmp_path / "razerfw.lock"):
        with pytest.raises(Exception):
            run_roundtrip(**kwargs)
    assert state["entered"] == 0


# --- The dry run ---


def test_dry_run_checks_everything_and_enters_nothing(tmp_path):
    kwargs, state = harness(tmp_path, confirm=False)
    result = run_roundtrip(**kwargs)
    assert not result.entered
    assert state == {"mode": "application", "entered": 0, "stopped": 0, "started": 0}
    assert "verified on disk" in (tmp_path / "obs.md").read_text()


# --- The sequence ---


def test_enters_identifies_and_returns(tmp_path):
    kwargs, state = harness(tmp_path)
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    assert result.bootloader_usb_id == "1532:110e"
    assert result.reported_pid == 0x02A2
    assert state == {"mode": "application", "entered": 1, "stopped": 1, "started": 1}


def test_captures_the_bootloader_descriptors_before_touching_it(tmp_path):
    """R1, and the reason this command exists at all beyond the spec's four
    questions. `recover` refuses a device whose control interface was guessed,
    so if the bootloader declares its feature report differently, recover would
    refuse the very device it exists to rescue. Capture it first, while there is
    still an exit path -- an improvised recovery will not stop to collect it."""
    sysfs = tmp_path / "sys" / "hidraw9" / "device"
    sysfs.mkdir(parents=True)
    (sysfs / "report_descriptor").write_bytes(bytes([0x06, 0x00, 0xFF, 0x95, 0x5A]))

    kwargs, _state = harness(tmp_path)
    run_roundtrip(**kwargs)
    log = (tmp_path / "obs.md").read_text()
    assert "0600ff955a" in log
    assert log.index("bootloader report descriptors") < log.index("identify (0x10/0x80)")


def test_records_whether_the_exit_command_answered(tmp_path):
    """One of the four questions. `DFUExit` polls once because the device
    reboots and cannot answer -- but whether it ever does has never been seen."""
    kwargs, _state = harness(tmp_path)
    run_roundtrip(**kwargs)
    assert "exit did not answer" in (tmp_path / "obs.md").read_text()


def test_observations_are_on_disk_before_the_irreversible_step(tmp_path):
    """The device being driven is the operator's keyboard, and after entry it
    stops being one. Nothing may depend on the terminal surviving."""
    written = []

    def enter(_device, _entry):
        written.append((tmp_path / "obs.md").read_text())
        return None

    kwargs, _state = harness(tmp_path, enter=enter)
    run_roundtrip(**kwargs)
    assert "verified on disk" in written[0]
    assert "report descriptors" in written[0]


def test_restarts_the_daemon_and_records_the_failure_when_it_does_not_come_back(tmp_path):
    from razerfw.core.bootloader import BootloaderError

    def never_returns(_usb_id, **_kwargs):
        raise BootloaderError("no device with USB ID 1532:02a2 appeared within 50s")

    kwargs, state = harness(tmp_path, wait_application=never_returns)
    with pytest.raises(BootloaderError):
        run_roundtrip(**kwargs)
    assert state["started"] == 1
    log = (tmp_path / "obs.md").read_text()
    assert "abort-plan" in log and "recover" in log


def test_an_unexpected_identify_reply_is_recorded_loudly(tmp_path):
    kwargs, _state = harness(tmp_path, driver=FakeBootloaderDriver(reported_pid=0x1234))
    result = run_roundtrip(**kwargs)
    assert result.reported_pid == 0x1234
    assert "UNEXPECTED" in (tmp_path / "obs.md").read_text()


def test_a_daemon_that_was_not_running_is_not_restarted(tmp_path):
    """stop_daemon returning False means nothing was stopped -- the machine
    was found without a daemon and must be left that way. Starting one here
    could crash it into the input-group bug and confuse the operator."""
    kwargs, state = harness(
        tmp_path, stop=lambda: state_stop(state), start=lambda: state_start(state)
    )
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    assert state["started"] == 0
    assert "was not running" in (tmp_path / "obs.md").read_text()


def state_stop(state):
    state["stopped"] += 1
    return False


def state_start(state):
    state["started"] += 1


def test_a_restart_failure_never_changes_the_roundtrip_outcome(tmp_path):
    """Misreporting a successful round-trip as failed invites a destructive
    retry. The restart failure is recorded, not raised."""
    def broken_start():
        raise RuntimeError("Failed to connect to bus")

    kwargs, _state = harness(tmp_path, start=broken_start)
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    assert "could not restart openrazer-daemon" in (tmp_path / "obs.md").read_text()


def test_a_bootloader_with_a_guessed_interface_is_flagged_as_the_r1_case(tmp_path):
    """It does not refuse -- identify is a read, and this is the observation the
    experiment is for -- but the log has to say plainly that `recover` would
    have refused, because that is the sentence the operator needs."""
    def wait_bootloader(**_kwargs):
        return device(0x110E, verified=False)

    kwargs, _state = harness(tmp_path, wait_bootloader=wait_bootloader)
    run_roundtrip(**kwargs)
    assert "recover would REFUSE" in (tmp_path / "obs.md").read_text()
