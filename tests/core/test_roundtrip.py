"""`roundtrip`: enter the bootloader, identify, exit. Erase nothing.

Two kinds of test here. The ordinary ones check that the preconditions refuse
and that the sequence is what the spec describes. The ones that matter are
structural: that no erase or program can be reached from this command at all,
and that every observation is on disk before the step that might lose the
terminal.
"""

import hashlib
import re
from pathlib import Path

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.lock import LockHeld, process_lock
from razerfw.core.roundtrip import ROUNDTRIP_USB_ID, RoundTripError, run_roundtrip
from razerfw.core.version import Version
from razerfw.index.schema import Index
from razerfw.transport.base import TransportError
from razerfw.transport.usbfs import UsbfsDevice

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


def endpointless(pid=0x110E, *, verified=False):
    """A bootloader as detection really returns it: no hidraw node, a usbfs
    handle, and `control_verified=False` because the sweep is passive."""
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid,
        name="Razer device (no hidraw node; control-endpoint only)",
        hidraw_path=None, control_verified=verified,
        usbfs=UsbfsDevice(
            usb_id=f"1532:{pid:04x}", node=Path("/dev/bus/usb/001/007"),
            interface=0, bcd_device=0x02A2,
        ),
    )


class FakeTransport:
    """Stands in for `UsbfsTransport` -- only `close()` is exercised here."""

    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


class FakeBootloaderDriver:
    def __init__(self, reported_pid=0x02A2, exit_answers=False):
        self.reported_pid = reported_pid
        self.exit_answers = exit_answers
        self.exited = False
        self.transport = FakeTransport()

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
        verify_interface=lambda d: d,
        read_descriptor=lambda _d: None,
        sleep=lambda _seconds: None,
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


def test_two_devices_without_a_selector_are_refused(tmp_path):
    """The strict rule: even though only the Ornata is on the allowlist, a
    second connected device forces an explicit selector."""
    kwargs, state = harness(
        tmp_path, bus=[device(0x02A2), device(0x009C)]
    )
    with pytest.raises(RoundTripError, match="multiple devices"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


def test_a_selector_picks_the_expendable_device_among_two(tmp_path):
    kwargs, state = harness(
        tmp_path, bus=[device(0x02A2), device(0x009C)], selector="1532:02a2"
    )
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    assert state["entered"] == 1


def test_a_selector_naming_a_non_expendable_device_is_refused(tmp_path):
    """The selector chooses; the allowlist decides. Choosing the DeathAdder
    receiver explicitly must still be refused -- it was never declared
    expendable, and the selector is user input, which the allowlist by
    design is not."""
    kwargs, state = harness(
        tmp_path, bus=[device(0x02A2), device(0x009C)], selector="1532:009c"
    )
    with pytest.raises(RoundTripError, match="expendable"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


@pytest.mark.parametrize("selector", [None, "1532:110e"])
def test_refuses_a_device_already_in_bootloader_mode(tmp_path, selector):
    """A bootloader-mode Ornata IS the expendable device, merely mid-recovery
    -- exactly the id an operator would copy out of a multiple-devices
    listing at incident time. It must be refused as "already in bootloader
    mode", not as "not declared expendable", which would read as the wrong
    refusal for the right device."""
    kwargs, state = harness(tmp_path, bus=[device(0x110E)], selector=selector)
    with pytest.raises(RoundTripError, match="already in bootloader mode"):
        run_roundtrip(**kwargs)
    assert state["entered"] == 0


def test_refuses_when_no_devices_are_on_the_bus(tmp_path):
    kwargs, state = harness(tmp_path, bus=[])
    with pytest.raises(RoundTripError, match="no Razer devices found"):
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
    have refused, because that is the sentence the operator needs.

    This is the *hidraw* case, where detection really did read the node's
    descriptor out of sysfs and it really did not declare the control report.
    The flag is an answer here. Contrast the usbfs case below."""
    def wait_bootloader(**_kwargs):
        return device(0x110E, verified=False)

    kwargs, _state = harness(tmp_path, wait_bootloader=wait_bootloader)
    run_roundtrip(**kwargs)
    assert "recover would REFUSE" in (tmp_path / "obs.md").read_text()


# --- R1: the bootloader's own report descriptor ---
#
# The two failures below cost a hardware run each, and neither shows up as a
# crash: one raises a false alarm at the worst possible moment, the other
# silently drops the answer the whole experiment exists to collect.

BOOTLOADER_DESCRIPTOR = bytes.fromhex("06004309a1010902150026ff007508955ab102c0")
OTHER_DEVICE_DESCRIPTOR = bytes([0x06, 0x00, 0xFF, 0x95, 0x5A, 0xB1, 0x01])


def sysfs_with_another_devices_descriptor(tmp_path):
    """A machine where the sysfs sweep has plenty to say -- and none of it is
    about the bootloader, which has no hidraw node at all."""
    node = tmp_path / "sys" / "hidraw6" / "device"
    node.mkdir(parents=True)
    (node / "report_descriptor").write_bytes(OTHER_DEVICE_DESCRIPTOR)


def test_the_bootloader_descriptor_is_read_over_ep0_not_left_to_the_hidraw_sweep(tmp_path):
    """The D2 round-trip's central finding is that a bootloader-mode Ornata has
    **no hidraw node**. A sysfs sweep therefore dumps every *other* device's
    descriptor, misses the only one that matters, and leaves a log that reads as
    complete. R1 -- whether `recover` would refuse the device it exists to
    rescue -- would be dropped on the floor at the one moment it is answerable,
    on an irreversible run that cannot be cheaply repeated."""
    sysfs_with_another_devices_descriptor(tmp_path)
    asked = []

    kwargs, _state = harness(
        tmp_path,
        wait_bootloader=lambda **_k: endpointless(),
        read_descriptor=lambda d: asked.append(d) or BOOTLOADER_DESCRIPTOR,
    )
    run_roundtrip(**kwargs)

    log = (tmp_path / "obs.md").read_text()
    assert BOOTLOADER_DESCRIPTOR.hex() in log, "the bootloader's own descriptor is missing"
    assert [d.usb_id for d in asked] == ["1532:110e"], "asked the wrong device"


def test_the_ep0_descriptor_is_captured_before_the_bootloader_is_touched(tmp_path):
    """Same reason the hidraw sweep runs first: an improvised recovery will not
    stop to collect it, and identify is the first thing that can go wrong."""
    kwargs, _state = harness(
        tmp_path,
        wait_bootloader=lambda **_k: endpointless(),
        read_descriptor=lambda _d: BOOTLOADER_DESCRIPTOR,
    )
    run_roundtrip(**kwargs)
    log = (tmp_path / "obs.md").read_text()
    assert log.index(BOOTLOADER_DESCRIPTOR.hex()) < log.index("identify (0x10/0x80)")


def test_an_unreadable_ep0_descriptor_is_recorded_rather_than_passed_over(tmp_path):
    """Silence here is indistinguishable from a device that has no usbfs handle,
    and the two mean different things about R1."""
    kwargs, _state = harness(
        tmp_path,
        wait_bootloader=lambda **_k: endpointless(),
        read_descriptor=lambda _d: None,
    )
    run_roundtrip(**kwargs)
    assert "EP0 descriptor unreadable" in (tmp_path / "obs.md").read_text()


def test_no_ep0_read_is_attempted_on_a_device_that_has_no_usbfs_handle(tmp_path):
    """Detection records no usbfs handle when a device has several HID
    interfaces, because picking one would be the guess that produced the
    `hidraw10` bug. There is nothing to open, so nothing may be opened."""
    asked = []
    kwargs, _state = harness(tmp_path, read_descriptor=lambda d: asked.append(d) or b"\x00")
    run_roundtrip(**kwargs)
    assert asked == []


# --- R1, the other half: the flag has to be settled before it is reported ---


def test_an_unchecked_bootloader_flag_is_not_reported_as_a_refusal(tmp_path):
    """Detection's usbfs sweep is deliberately passive -- it opens nothing -- so
    a usbfs device always arrives `control_verified=False`. Reporting that as
    "recover would REFUSE this" is a false alarm raised at the most alarming
    moment of the most expensive run this project makes."""
    kwargs, _state = harness(
        tmp_path,
        wait_bootloader=lambda **_k: endpointless(),
        verify_interface=lambda d: d,
        read_descriptor=lambda _d: None,
    )
    run_roundtrip(**kwargs)
    log = (tmp_path / "obs.md").read_text()
    assert "recover would REFUSE" not in log
    assert "UNANSWERED" in log


def test_the_flag_is_settled_over_ep0_before_it_is_logged(tmp_path):
    """`verify_control_interface` sends only GET_DESCRIPTOR, and it is the same
    call `recover` makes -- so what it answers here is what recover would
    answer, by construction rather than by re-implementing the check."""
    checked = []

    def verify(d):
        checked.append(d)
        from dataclasses import replace

        return replace(d, control_verified=True)

    kwargs, _state = harness(
        tmp_path, wait_bootloader=lambda **_k: endpointless(), verify_interface=verify,
        read_descriptor=lambda _d: BOOTLOADER_DESCRIPTOR,
    )
    run_roundtrip(**kwargs)

    log = (tmp_path / "obs.md").read_text()
    assert [d.usb_id for d in checked] == ["1532:110e"]
    assert "control_verified=True" in log
    assert "recover would accept" in log
    assert "REFUSE" not in log


def test_a_bootloader_whose_descriptor_was_read_and_failed_is_a_real_refusal(tmp_path):
    """Checked and failed, as opposed to never checked. This one *is* the R1
    answer, and it is the bad one: recover could not rescue this device."""
    kwargs, _state = harness(
        tmp_path, wait_bootloader=lambda **_k: endpointless(), verify_interface=lambda d: d,
        read_descriptor=lambda _d: BOOTLOADER_DESCRIPTOR,
    )
    run_roundtrip(**kwargs)
    log = (tmp_path / "obs.md").read_text()
    assert "recover would REFUSE" in log
    assert "UNANSWERED" not in log


def test_the_verified_device_is_the_one_that_gets_driven(tmp_path):
    """Settling the flag on a copy and then driving the stale original would
    make the log describe a device other than the one being spoken to."""
    driven = []

    def verify(d):
        from dataclasses import replace

        return replace(d, control_verified=True)

    kwargs, _state = harness(
        tmp_path, wait_bootloader=lambda **_k: endpointless(), verify_interface=verify,
        open_driver=lambda d, _e: driven.append(d) or FakeBootloaderDriver(),
    )
    run_roundtrip(**kwargs)
    assert [d.control_verified for d in driven] == [True]


# --- --pause-in-bootloader ---
#
# The window this flag creates between `identify` and `DFUExit`, so a second
# terminal can rehearse `recover --allow-untested` against a real
# bootloader-mode device. The Ctrl-C/EOFError cases are the ones that matter:
# get them wrong and the flag becomes a way to strand the device it exists to
# let people test recovering.


def test_pause_defaults_to_none_so_existing_behaviour_is_unchanged():
    """`None` is not just a default value here, it is a promise: every caller
    that does not know about this flag must keep getting the old, uninterrupted
    sequence. Pinning it as a test means a future refactor cannot quietly
    change it."""
    import inspect

    assert inspect.signature(run_roundtrip).parameters["pause"].default is None


def test_no_pause_injected_means_no_pause_and_dfuexit_still_runs(tmp_path):
    kwargs, _state = harness(tmp_path)
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    log = (tmp_path / "obs.md").read_text()
    assert "PAUSED" not in log
    assert "exit did not answer" in log  # DFUExit really was sent


def test_pause_is_called_between_identify_and_dfuexit(tmp_path):
    """Ordering, not just occurrence: the operator needs the identify result
    on screen before deciding, and DFUExit must not have gone out yet."""
    order = []

    class OrderedDriver(FakeBootloaderDriver):
        def identify_bootloader(self):
            order.append("identify")
            return super().identify_bootloader()

        def exit_bootloader(self):
            order.append("exit")
            return super().exit_bootloader()

    def pause():
        order.append("pause")

    kwargs, _state = harness(tmp_path, driver=OrderedDriver(), pause=pause)
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    assert order == ["identify", "pause", "exit"]


def test_keyboard_interrupt_during_the_pause_still_sends_dfuexit(tmp_path):
    """The important one. `KeyboardInterrupt` is a `BaseException`, invisible
    to the outer `except Exception` -- an operator who hits Ctrl-C while
    paused wants OUT, and out means DFUExit, not a device abandoned in the
    bootloader because the tool unwound past its own cleanup."""
    def pause():
        raise KeyboardInterrupt

    kwargs, _state = harness(tmp_path, pause=pause)
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    log = (tmp_path / "obs.md").read_text()
    assert "interrupted" in log.lower()
    assert "exit did not answer" in log  # DFUExit really was sent, not skipped


def test_eof_during_the_pause_also_proceeds_to_dfuexit(tmp_path):
    """Under sudo with piped/non-TTY stdin, `input()` raises `EOFError`
    immediately. That is the absence of an operator decision, not one, and
    must be equally harmless."""
    def pause():
        raise EOFError

    kwargs, _state = harness(tmp_path, pause=pause)
    result = run_roundtrip(**kwargs)
    assert result.entered and result.returned
    log = (tmp_path / "obs.md").read_text()
    assert "eof" in log.lower()
    assert "exit did not answer" in log


def test_pause_outcome_and_duration_reach_the_record(tmp_path):
    """The duration is the data that would settle whether the bootloader's
    observed self-exit at t+299s is an inactivity watchdog or an absolute
    timer -- it has to actually land in the persisted record, not just be
    computed and discarded."""
    def pause():
        pass

    kwargs, _state = harness(tmp_path, pause=pause)
    run_roundtrip(**kwargs)
    log = (tmp_path / "obs.md").read_text()
    assert re.search(r"pause ended after \d+\.\d+s: released by the operator", log)


def test_default_pause_implementation_blocks_on_stdin(monkeypatch):
    """The CLI's own default -- a smoke test that it prompts via `input()`
    rather than, say, sleeping or doing nothing."""
    from razerfw.core.roundtrip import _pause_for_operator

    calls = []
    monkeypatch.setattr("builtins.input", lambda *a: calls.append(a) or "")
    _pause_for_operator()
    assert calls


# --- the lock must not gate the pause, and must never gate DFUExit ---
#
# `--pause-in-bootloader` exists so a second terminal can run
# `recover --allow-untested` while this process idles in the bootloader.
# Shipped in 1c5b592, `run_roundtrip` held the process lock for that entire
# idle window, so the second terminal always found the lock taken and
# refused before ever touching the device -- found on hardware, at the cost
# of a real bootloader entry that produced nothing (2026-08-08). The lock
# must be released for the pause and best-effort re-acquired afterwards,
# and re-acquisition must never gate `DFUExit`.


class RecordingLock:
    """A lock double that proves *ordering* (release before pause,
    re-acquire after) rather than excluding anything. `events` is shared
    with whatever else records into the same list, so assertions can
    interleave lock and pause events. `fail_calls` is a set of 1-based call
    indices on which `__enter__` raises `LockHeld`, simulating a second
    process still holding the real lock."""

    def __init__(self, events, fail_calls=frozenset()):
        self.events = events
        self.fail_calls = fail_calls
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return _RecordingCM(self.events, self.calls, fail=self.calls in self.fail_calls)


class _RecordingCM:
    def __init__(self, events, index, fail):
        self.events = events
        self.index = index
        self.fail = fail

    def __enter__(self):
        if self.fail:
            self.events.append(f"enter-{self.index}-refused")
            raise LockHeld(f"fake lock held (call {self.index})")
        self.events.append(f"enter-{self.index}")
        return self

    def __exit__(self, *exc_info):
        self.events.append(f"exit-{self.index}")
        return False


def test_lock_is_released_before_pause_is_called(tmp_path):
    events = []
    lock = RecordingLock(events)

    def pause():
        events.append("pause")

    kwargs, _state = harness(tmp_path, pause=pause, lock=lock)
    run_roundtrip(**kwargs)

    assert events.index("exit-1") < events.index("pause"), events


def test_a_second_acquisition_succeeds_while_the_pause_is_in_progress(tmp_path):
    """The actual user-visible bug, tested directly rather than only via the
    release call: a second terminal's `recover --allow-untested` must be
    able to take the *real* lock during the pause window."""
    lock_path = tmp_path / "razerfw.lock"
    second_terminal_succeeded = []

    def pause():
        with process_lock(lock_path):
            second_terminal_succeeded.append(True)

    kwargs, _state = harness(tmp_path, pause=pause, lock=lambda: process_lock(lock_path))
    run_roundtrip(**kwargs)

    assert second_terminal_succeeded == [True]


def test_dfuexit_still_sent_when_reacquisition_after_the_pause_fails(tmp_path):
    """The stranding guard. Re-acquiring the lock must never gate `DFUExit`
    -- if this test is ever deleted or weakened, the flag can strand a
    device exactly the way the Ctrl-C handling was written to avoid."""
    events = []
    lock = RecordingLock(events, fail_calls={2})

    def pause():
        events.append("pause")

    driver = FakeBootloaderDriver()
    kwargs, _state = harness(tmp_path, pause=pause, lock=lock, driver=driver)
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert driver.exited
    log = (tmp_path / "obs.md").read_text()
    assert "NOT re-acquired" in log


def test_dfuexit_still_sent_when_pause_interrupts_and_reacquisition_fails(tmp_path):
    """Both failure modes together -- a panicking operator's Ctrl-C plus a
    second process that is still holding the lock when this one tries to
    take it back. That combination is what an operator plus a stuck second
    process actually produces."""
    events = []
    lock = RecordingLock(events, fail_calls={2})

    def pause():
        raise KeyboardInterrupt

    driver = FakeBootloaderDriver()
    kwargs, _state = harness(tmp_path, pause=pause, lock=lock, driver=driver)
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert driver.exited
    log = (tmp_path / "obs.md").read_text()
    assert "interrupted" in log.lower()
    assert "NOT re-acquired" in log


def test_with_no_pause_the_lock_is_acquired_once_and_never_released_early(tmp_path):
    """No behaviour change at all for the plain round-trip: one acquisition,
    one release, at the top and bottom respectively."""
    events = []
    lock = RecordingLock(events)

    kwargs, _state = harness(tmp_path, lock=lock)
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert lock.calls == 1
    assert events == ["enter-1", "exit-1"]


def test_lock_release_and_reacquire_are_both_recorded(tmp_path):
    """An operator reading the log after the fact needs to know whether a
    second terminal's lock message was expected."""
    def pause():
        pass

    kwargs, _state = harness(tmp_path, pause=pause)
    run_roundtrip(**kwargs)
    log = (tmp_path / "obs.md").read_text()
    assert "lock" in log.lower() and "released" in log.lower()
    assert "re-acquired" in log.lower()


# --- the device claim must be released too, not just the lock ---
#
# Releasing the lock alone (the previous fix) was not enough: `recover`'s
# `verify_control_interface` still has to claim the bootloader's usbfs
# interface itself, and `USBDEVFS_CLAIMINTERFACE` fails EBUSY while this
# process still holds it open -- found on hardware, at the cost of a second
# real bootloader entry that again produced nothing (2026-08-08). The device
# must be closed before the pause and re-opened after, and -- unlike the
# lock -- a failed re-open is not allowed to fall through silently, because
# without a transport there is no way to send `DFUExit` at all.


def test_device_is_released_before_pause_is_called_and_after_the_lock(tmp_path):
    """Both resources the second terminal needs -- the lock and the device --
    have to be free before `pause()` hands control to the operator, and the
    lock (cheap, already-proven code) is released first so a failure closing
    the device does not also leave the lock held."""
    events = []
    lock = RecordingLock(events)
    driver = FakeBootloaderDriver()
    real_close = driver.transport.close

    def recording_close():
        events.append("device-closed")
        real_close()

    driver.transport.close = recording_close

    def pause():
        events.append("pause")

    kwargs, _state = harness(tmp_path, pause=pause, lock=lock, driver=driver)
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert events.index("exit-1") < events.index("device-closed") < events.index("pause"), events
    assert driver.transport.closed == 1


def test_driver_is_reopened_after_pause_and_dfuexit_goes_to_the_new_one(tmp_path):
    """A stale, already-closed driver must never be the one asked to send
    `DFUExit` -- that would try to write to a transport this process itself
    just released."""
    drivers = [FakeBootloaderDriver(), FakeBootloaderDriver()]
    opened = []

    def open_driver(_device, _entry):
        driver = drivers[len(opened)]
        opened.append(driver)
        return driver

    kwargs, _state = harness(tmp_path, pause=lambda: None, open_driver=open_driver)
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert len(opened) == 2, "expected one open for identify, one re-open after the pause"
    assert drivers[0].exited is False, "DFUExit must not go to the pre-pause driver"
    assert drivers[1].exited is True, "DFUExit must go to the re-opened driver"


def test_reopen_retries_a_transient_failure_and_still_completes(tmp_path):
    """The operator's own `recover --allow-untested` releasing the interface
    is the expected shape of a first failure -- a race with pressing Enter,
    not a real problem. It must not be treated as fatal on the first try."""
    driver = FakeBootloaderDriver()
    calls = {"n": 0}

    def open_driver(_device, _entry):
        calls["n"] += 1
        if calls["n"] == 2:  # the first re-open attempt, right after the pause
            raise TransportError("EBUSY: interface still claimed")
        return driver

    sleeps = []
    kwargs, _state = harness(
        tmp_path, pause=lambda: None, open_driver=open_driver,
        sleep=lambda seconds: sleeps.append(seconds),
    )
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert driver.exited, "DFUExit must still be sent once the retry succeeds"
    assert calls["n"] == 3, "expected: initial open, one failed re-open, one successful re-open"
    assert sleeps, "a retry must actually wait between attempts"
    log = (tmp_path / "obs.md").read_text()
    assert "re-open attempt 1/" in log
    assert "EBUSY" in log


def test_reopen_that_never_succeeds_raises_with_intact_image_guidance(tmp_path):
    """The fatal path. A re-open that never succeeds must not be swallowed --
    it has to raise -- but the operator has to be told, calmly, that nothing
    was erased and the device should come back on its own."""
    from razerfw.core import roundtrip as roundtrip_module

    driver = FakeBootloaderDriver()
    calls = {"n": 0}

    def open_driver(_device, _entry):
        calls["n"] += 1
        if calls["n"] == 1:  # the pre-pause open, for identify -- must succeed
            return driver
        raise TransportError("EBUSY: interface still claimed")

    sleeps = []
    kwargs, _state = harness(
        tmp_path, pause=lambda: None, open_driver=open_driver,
        sleep=lambda seconds: sleeps.append(seconds),
    )

    with pytest.raises(RoundTripError, match="could not re-open"):
        run_roundtrip(**kwargs)

    assert not driver.exited, "DFUExit must never be sent without a re-opened transport"
    assert calls["n"] == 1 + roundtrip_module._DEVICE_REOPEN_ATTEMPTS
    assert len(sleeps) == roundtrip_module._DEVICE_REOPEN_ATTEMPTS - 1

    log = (tmp_path / "obs.md").read_text()
    assert "intact" in log
    assert "five minutes" in log
    assert "ornata-abort-plan.md" in log
    assert "DFUExit could" in log and "NOT be sent" in log


def test_keyboard_interrupt_during_device_reopen_retry_leaves_guidance_before_propagating(tmp_path):
    """The most predictable Ctrl-C in the whole command: the retry loop only
    runs once the re-open is already failing, which is exactly the moment an
    operator reaches for it. `KeyboardInterrupt` is a `BaseException` and
    bypasses the outer `except Exception`, so if the calm guidance is not
    recorded *inside* `_reopen_bootloader_driver`, it is never recorded at
    all -- the operator would see only "observations written to..." and have
    to guess what state their keyboard is in. This must NOT become a
    `RoundTripError`: the operator still gets real interrupt semantics."""
    driver = FakeBootloaderDriver()
    calls = {"n": 0}

    def open_driver(_device, _entry):
        calls["n"] += 1
        if calls["n"] == 1:  # the pre-pause open, for identify -- must succeed
            return driver
        raise TransportError("EBUSY: interface still claimed")

    def sleep(_seconds):
        raise KeyboardInterrupt

    kwargs, _state = harness(tmp_path, pause=lambda: None, open_driver=open_driver, sleep=sleep)

    with pytest.raises(KeyboardInterrupt):
        run_roundtrip(**kwargs)

    assert not driver.exited, "DFUExit must never be sent without a re-opened transport"
    log = (tmp_path / "obs.md").read_text()
    assert "intact" in log
    assert "five minutes" in log
    assert "ornata-abort-plan.md" in log
    assert "DFUExit could" in log and "NOT be sent" in log


def test_with_no_pause_the_driver_is_opened_once_and_never_closed_early(tmp_path):
    """No behaviour change at all for the plain round-trip: the device is
    opened exactly once, and never closed before `DFUExit` is sent."""
    driver = FakeBootloaderDriver()
    calls = {"n": 0}

    def open_driver(_device, _entry):
        calls["n"] += 1
        return driver

    kwargs, _state = harness(tmp_path, open_driver=open_driver)  # no pause
    result = run_roundtrip(**kwargs)

    assert result.entered and result.returned
    assert calls["n"] == 1
    assert driver.transport.closed == 0
    assert driver.exited


def test_the_defaults_delegate_to_core_access(tmp_path):
    """The injected seams exist for the tests; the real command must reach the
    one module that is allowed to choose a transport."""
    import inspect

    from razerfw.core import roundtrip

    for function in (roundtrip._verify_control_interface, roundtrip._read_ep0_descriptor):
        assert "razerfw.core.access" in inspect.getsource(function)
    signature = inspect.signature(run_roundtrip)
    assert signature.parameters["verify_interface"].default is roundtrip._verify_control_interface
    assert signature.parameters["read_descriptor"].default is roundtrip._read_ep0_descriptor
