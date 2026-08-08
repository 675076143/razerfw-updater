"""`update`: enter the bootloader, then flash.

Almost every test here asserts a *refusal*, and that is the right ratio. The
happy path is one delegation to `recover`; the value of this module is the six
gates in front of it, each of which stands between a routine command and a
device that stops being a keyboard.

The recurring assertion is `entered == []`: whatever went wrong, the
irreversible command was not sent.
"""

import functools
import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.lock import LockHeld, process_lock
from razerfw.core.recover import run_recover as real_run_recover
from razerfw.core.update import UpdateError, run_update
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
  - name: "Razer BlackShark V3 Pro (USB)"
    usb_id: "1532:0576"
    driver: kraken
    trust: untested
    transaction_id: "0x3f"
    firmware:
      - version: "1.3.3"
        url: "https://example.invalid/b.exe"
        sha256: "{exe}"
        blobs:
          - role: headset
            sha256: "{img}"
            source: sfx
            transport: usb
            path: "FW/h.bin"
"""


def index_for(tmp_path, yaml=None):
    path = tmp_path / "d.yaml"
    path.write_text((yaml or YAML).format(exe="e" * 64, img=IMAGE_SHA))
    return Index.load(path)


def device(pid=0x02A2, *, verified=True):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Ornata V3 X",
        hidraw_path=Path("/dev/hidraw9"), control_verified=verified,
    )


class Recovered:
    flashed = True
    message = "wrote 19736 bytes; device returned as 1532:02a2"
    record_path = None


def harness(tmp_path, *, index=None, target=None, entry_usb_id="1532:02a2",
            image=IMAGE, **overrides):
    """Everything injected. Nothing here opens a node or touches a network."""
    blob_path = tmp_path / "fw.bin"
    blob_path.write_bytes(image)
    index = index or index_for(tmp_path)
    entry = next(e for e in index.devices if e.usb_id == entry_usb_id)

    events = {"entered": [], "stopped": 0, "started": 0, "recovered": 0}

    def enter(dev, ent):
        events["entered"].append(dev.usb_id)

    def recover(**_kwargs):
        events["recovered"] += 1
        return Recovered()

    kwargs = dict(
        index=index,
        device=target or device(),
        entry=entry,
        allow_untested=True,
        confirm=True,
        battery_percent=None,
        cache_dir=tmp_path,
        detect=lambda: [device(0x110E)],
        read_version=lambda _dev, _entry: Version.parse("2.0"),
        enter=enter,
        wait_bootloader=lambda **_kw: device(0x110E),
        recover=recover,
        download=lambda _url, _sha, _cache: tmp_path / "u.exe",
        extract=lambda _exe, _dest, blobs: [(blobs[0], blob_path)],
        stop=lambda: events.__setitem__("stopped", events["stopped"] + 1) or True,
        start=lambda: events.__setitem__("started", events["started"] + 1),
        # A real flock on a path the test owns; the default is /run/lock.
        lock=lambda: process_lock(tmp_path / "razerfw.lock"),
    )
    kwargs.update(overrides)
    return kwargs, events


# --- The happy path, such as it is ---


def test_enters_the_bootloader_then_delegates_the_flash_to_recover(tmp_path):
    """The spec's claim, as a test: `update` is `recover` with entry and a
    re-enumeration wait in front, and that is the whole difference. If this ever
    needs more than one delegation, stage 1's decomposition was wrong."""
    kwargs, events = harness(tmp_path)
    result = run_update(**kwargs)
    assert events["entered"] == ["1532:02a2"]
    assert events["recovered"] == 1
    assert result.flashed


def test_the_inner_recover_is_given_a_selector_naming_the_bootloader(tmp_path):
    """CRITICAL (found in review of the Task 4 commit): without a selector,
    the inner `select_device` refuses with "multiple devices present" the
    moment a second Razer device is on the bus -- and that refusal lands
    *after* the irreversible bootloader-entry command has already fired, not
    before it. The freshly-entered bootloader's usbfs node path is preferred
    as the selector because it is unique even if a second, already-stranded
    `1532:110e` device is also connected; the generic bootloader usb id would
    not distinguish the two."""
    captured = {}

    def recover(**kwargs):
        captured.update(kwargs)
        return Recovered()

    class FakeUsbfsHandle:
        node = "/dev/bus/usb/001/013"

    bootloader_with_node = DetectedDevice(
        0x1532, 0x110E, "Razer Bootloader", None, usbfs=FakeUsbfsHandle()
    )
    kwargs, _events = harness(
        tmp_path, recover=recover, wait_bootloader=lambda **_kw: bootloader_with_node
    )
    run_update(**kwargs)
    assert captured["selector"] == "/dev/bus/usb/001/013"


def test_the_inner_recover_falls_back_to_the_usb_id_with_no_usbfs_node(tmp_path):
    """A bootloader reached over hidraw (or otherwise with no usbfs handle)
    has no node path to select by, so the usb id -- ambiguous only if a
    second stranded device of the exact same PID is also connected -- is the
    fallback."""
    captured = {}

    def recover(**kwargs):
        captured.update(kwargs)
        return Recovered()

    kwargs, _events = harness(
        tmp_path, recover=recover, wait_bootloader=lambda **_kw: device(0x110E)
    )
    run_update(**kwargs)
    assert captured["selector"] == "1532:110e"


def test_update_delegates_to_the_real_recover_with_a_bystander_device_present(tmp_path):
    """Integration-shaped, using the real `run_recover` rather than the
    harness's fake -- the exact scenario the CRITICAL fix addresses: after
    entry, a second, unrelated application-mode device (e.g. the
    maintainer's BlackShark) is also on the bus. Without the selector fix,
    `select_device` would refuse with "multiple devices present" here, at
    the worst possible moment. With it, the flash completes."""

    class FakeDriver:
        """A cooperative bootloader: stores what it is given, reads it back.
        Mirrors tests/core/test_recover.py's own FakeDriver."""

        def __init__(self, reported_pid=0x02A2):
            self.reported_pid = reported_pid
            self.memory = {}
            self.exited = False

        def identify_bootloader(self):
            return self.reported_pid

        def erase(self, start, end):
            self.memory.clear()

        def program(self, address, chunk):
            self.memory[address] = chunk

        def verify_region(self, address, length):
            return self.memory.get(address, b"\xff" * length)[:length]

        def exit_bootloader(self):
            self.exited = True

        def image(self):
            return b"".join(self.memory[a] for a in sorted(self.memory))

    driver = FakeDriver()
    bootloader = DetectedDevice(0x1532, 0x110E, "Razer Bootloader", None)
    bystander = DetectedDevice(
        0x1532, 0x0576, "Razer BlackShark V3 Pro (USB)",
        Path("/dev/hidraw6"), control_verified=True,
    )
    flashed_device = device(0x02A2)

    # `open_driver`/`verify_interface`/`wait`/`wait_flashable` stand in for
    # real device I/O, the same substitutions test_recover.py's own harness
    # makes for the real `run_recover`; everything else (selector,
    # detect, download, extract, allow_untested, confirm, read_version) flows
    # through from `_update_locked`'s real call, unmodified.
    real_recover = functools.partial(
        real_run_recover,
        open_driver=lambda _dev, _entry: driver,
        verify_interface=lambda d: replace(d, control_verified=True),
        wait=lambda _usb_id, **_kw: flashed_device,
        wait_flashable=lambda _usb_id, **_kw: flashed_device,
    )

    kwargs, _events = harness(
        tmp_path,
        recover=real_recover,
        wait_bootloader=lambda **_kw: bootloader,
        detect=lambda: [bootloader, bystander],
    )
    result = run_update(**kwargs)

    assert result.flashed
    assert driver.image() == IMAGE
    assert driver.exited


def test_update_result_carries_the_inner_recover_s_record_path(tmp_path):
    """`update` is a thin delegation to `recover` -- but before this fix
    `UpdateResult` had no `record_path` field at all, so the path the inner
    `recover` call opened its `Recorder` at was silently dropped even on a
    successful flash. `update` is the natural entry point for a *first* real
    flash (the device starts in application mode), so this was the one
    command most likely to be run first and least likely to say where its
    observations went."""
    expected_record_path = tmp_path / "flash-20260808-000000.md"

    class RecoveredWithRecord(Recovered):
        record_path = expected_record_path

    def recover(**_kwargs):
        return RecoveredWithRecord()

    kwargs, _events = harness(tmp_path, recover=recover)
    result = run_update(**kwargs)
    assert result.record_path == expected_record_path


def test_passes_read_version_through_to_recover_for_post_flash_confirmation(tmp_path):
    """`run_update` already had a `read_version` parameter and used it for the
    pre-flash gate (step 5) -- but until this fix it stopped there: `recover`
    defaults its own `read_version` to `None`, meaning "skip the post-flash
    confirmation", and `update` never overrode that default. So the
    confirmation feature -- read the version back and warn if it is not what
    was just flashed -- never fired when the write was driven through
    `update`, which is the entry point for a device's very first flash (the
    one starting in application mode).

    Asserted two ways: `recover` actually receives a usable `read_version`
    (not `None`), and calling it produces a value that reaches
    `UpdateResult.message` -- so this is checking the plumbing works, not just
    that an argument was forwarded."""
    calls = []

    def recover(**kwargs):
        read_version = kwargs["read_version"]
        assert read_version is not None, (
            "recover would default to None and skip the confirmation entirely"
        )
        version = read_version(device(0x02A2), kwargs["index"].devices[0])
        calls.append(version)

        class Confirmed(Recovered):
            message = f"wrote 19736 bytes; version after flash: {version}"

        return Confirmed()

    kwargs, _events = harness(tmp_path, recover=recover)
    result = run_update(**kwargs)

    assert calls == [Version.parse("2.0")]
    assert "version after flash: 2.0" in result.message


def test_stops_the_daemon_before_entry_and_restarts_it_after(tmp_path):
    """Invariant 7. The daemon is down for the *whole* transition, not just the
    write: a poll landing on the entry command is as bad as one landing
    mid-flash."""
    order = []
    kwargs, _events = harness(
        tmp_path,
        stop=lambda: order.append("stop") or True,
        start=lambda: order.append("start"),
    )
    kwargs["enter"] = lambda _d, _e: order.append("enter")
    run_update(**kwargs)
    assert order == ["stop", "enter", "start"]


def test_restarts_the_daemon_even_when_entry_fails(tmp_path):
    """A machine left with OpenRazer down is a bad outcome. The restart is in a
    `finally` so a crash between entry and re-enumeration cannot cause one."""
    def boom(_device, _entry):
        raise RuntimeError("SET_FEATURE failed")

    kwargs, events = harness(tmp_path, enter=boom)
    with pytest.raises(RuntimeError):
        run_update(**kwargs)
    assert events["started"] == 1


# --- The dry run ---


def test_dry_run_never_enters_the_bootloader(tmp_path):
    kwargs, events = harness(tmp_path, confirm=False)
    result = run_update(**kwargs)
    assert events["entered"] == []
    assert events == {"entered": [], "stopped": 0, "started": 0, "recovered": 0}
    assert not result.flashed


def test_dry_run_still_reads_the_device_and_checksums_the_image(tmp_path):
    """A dry run is only worth something if it runs every step up to the
    irreversible one -- including the download, because the alternative is
    discovering a broken download with the device already in its bootloader."""
    kwargs, _events = harness(tmp_path, confirm=False)
    result = run_update(**kwargs)
    assert result.current == Version.parse("2.0")
    assert result.latest == Version.parse("2.01.00")
    assert "19736 bytes" in result.message and "0x00002000" in result.message


# --- Refusals: each of these leaves the device a keyboard ---


def test_refuses_a_device_that_is_already_in_bootloader_mode(tmp_path):
    """Invariant 6. Entering the bootloader from the bootloader is undefined,
    and the device cannot answer the version query this path depends on. The
    message has to name `recover`, because at that moment it is the only thing
    that helps."""
    kwargs, events = harness(tmp_path, target=device(0x110E))
    with pytest.raises(UpdateError, match="recover"):
        run_update(**kwargs)
    assert events["entered"] == []


def test_refuses_an_unverified_control_interface(tmp_path):
    """Invariant 3. A node picked by falling back to a guess is never a write
    target -- on the five-interface mouse the old lexicographic pick chose an
    interface that cannot even answer a firmware query."""
    kwargs, events = harness(tmp_path, target=device(verified=False))
    with pytest.raises(UpdateError, match="control interface"):
        run_update(**kwargs)
    assert events["entered"] == []


def test_refuses_a_family_whose_flash_protocol_is_not_reversed(tmp_path):
    """This is what keeps `update` away from the BlackShark (Airoha protocol
    unreversed, and the maintainer's daily-driver audio device) without putting
    a safety-relevant flag in index data: the driver either implements
    bootloader entry or it does not."""
    kwargs, events = harness(
        tmp_path, entry_usb_id="1532:0576",
        target=DetectedDevice(0x1532, 0x0576, "Razer BlackShark",
                              Path("/dev/hidraw6"), control_verified=True),
    )
    with pytest.raises(UpdateError, match="no flash protocol"):
        run_update(**kwargs)
    assert events["entered"] == []


def test_preflight_blocks_stop_the_pipeline_before_any_network_io(tmp_path):
    def exploding_download(*_args):
        raise AssertionError("must not download when a gate blocks")

    kwargs, events = harness(tmp_path, battery_percent=10,
                             download=exploding_download)
    result = run_update(**kwargs)
    assert any("battery" in block for block in result.blocks)
    assert not result.flashed and events["entered"] == []


def test_refuses_when_the_version_cannot_be_read(tmp_path):
    """Flashing a device whose current firmware is unknown is flashing blind."""
    from razerfw.drivers.base import DriverError

    def unreadable(_device, _entry):
        raise DriverError("permission denied")

    kwargs, events = harness(tmp_path, read_version=unreadable)
    with pytest.raises(UpdateError, match="version"):
        run_update(**kwargs)
    assert events["entered"] == []


def test_does_not_flash_a_device_that_is_already_current(tmp_path):
    kwargs, events = harness(
        tmp_path, read_version=lambda _d, _e: Version.parse("2.1")
    )
    result = run_update(**kwargs)
    assert not result.flashed and events["entered"] == []
    assert "already on 2.1" in result.message


def test_refuses_when_the_image_does_not_match_the_index(tmp_path):
    """Constraint 3, and note *where* it lands: before entry, so a corrupt
    download leaves a working keyboard rather than a bootloader waiting for
    bytes we refuse to send."""
    kwargs, events = harness(tmp_path, image=IMAGE[:-1] + b"\x00")
    with pytest.raises(UpdateError, match="sha256"):
        run_update(**kwargs)
    assert events["entered"] == []


def test_never_writes_a_ble_blob_over_usb(tmp_path):
    """Invariant 2. The DeathAdder's mouse images are Nordic Secure DFU over
    GATT; pushing one down this path would write BLE firmware over HID."""
    kwargs, events = harness(tmp_path)
    kwargs["index"] = index_for(tmp_path, YAML.replace("transport: usb",
                                                       "transport: ble", 1))
    kwargs["entry"] = next(e for e in kwargs["index"].devices
                           if e.usb_id == "1532:02a2")
    with pytest.raises(UpdateError, match="usb"):
        run_update(**kwargs)
    assert events["entered"] == []


def test_refuses_while_another_razerfw_holds_the_lock(tmp_path):
    """Two processes driving one device is a brick scenario. The lock is taken
    before anything, including the version read -- a stray feature report landing
    mid-DFU-sequence is the hazard we stop the OpenRazer daemon for."""
    kwargs, events = harness(tmp_path)
    with process_lock(tmp_path / "razerfw.lock"):
        with pytest.raises(LockHeld):
            run_update(**kwargs)
    assert events["entered"] == []


def test_the_inner_recover_does_not_try_to_take_the_lock_again(tmp_path):
    """flock does not nest: a second acquire on a fresh descriptor from this
    same process fails exactly as another process's would. `update` holds the
    lock for the whole transition and hands `recover` a null one."""
    seen = {}
    kwargs, _events = harness(
        tmp_path, recover=lambda **kw: seen.update(kw) or Recovered()
    )
    run_update(**kwargs)
    with seen["lock"]():  # must be a no-op context, not a real flock
        pass
    assert seen["lock"] is not process_lock


# --- Invariant 5: the version gate never trusts OpenRazer ---


def test_the_default_version_reader_is_the_direct_hidraw_read(tmp_path, monkeypatch):
    """On this family D-Bus and sysfs both return a bogus `v0.0` on ~30% of
    reads and *succeed* doing it, so a flasher gating on the cascade decides to
    reflash an already-current device about one run in three -- silently, and in
    the unsafe direction. See `read_version_layered`'s warning."""
    from razerfw.core import session

    used = []
    monkeypatch.setattr(session, "read_version_over_hidraw",
                        lambda _d, _e: used.append("direct") or Version.parse("2.0"))
    monkeypatch.setattr(session, "read_version_layered",
                        lambda _d, _e: used.append("cascade") or Version.parse("2.0"))

    kwargs, _events = harness(tmp_path, confirm=False, read_version=None)
    run_update(**kwargs)
    assert used == ["direct"]


# --- The entry helper itself ---


def test_the_entry_helper_takes_no_mode_argument(tmp_path):
    """Invariant 1, at the one call site that reaches the driver. A helper that
    can be handed a mode is a helper that can be handed 0x01 by accident."""
    import inspect

    from razerfw.core.update import _enter_bootloader

    assert list(inspect.signature(_enter_bootloader).parameters) == ["device", "entry"]
