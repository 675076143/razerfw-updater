"""`recover`: re-drive a device that is already in bootloader mode.

The happy path matters less here than the refusals. Every test that asserts a
block is asserting that razerfw declines to write in a situation where writing
could leave the device worse than it found it.
"""

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest

from razerfw.core.device import DetectedDevice
from razerfw.core.lock import LockHeld, process_lock
from razerfw.core.recover import RecoverError, run_recover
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
    p = tmp_path / "d.yaml"
    p.write_text((yaml or YAML).format(exe="e" * 64, img=IMAGE_SHA))
    return Index.load(p)


def device(pid, *, verified=True):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer",
        hidraw_path=Path("/dev/hidraw9"), control_verified=verified,
    )


class FakeDriver:
    """A cooperative bootloader: stores what it is given, reads it back."""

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


def harness(tmp_path, *, bus=None, driver=None, image=IMAGE, version_after="2.01.00", **overrides):
    """Everything injected; nothing here opens a node or touches a network."""
    blob_path = tmp_path / "fw.bin"
    blob_path.write_bytes(image)
    driver = driver or FakeDriver()
    calls = {"stopped": 0, "started": 0}

    kwargs = dict(
        index=index_for(tmp_path),
        detect=lambda: bus if bus is not None else [device(0x110E)],
        open_driver=lambda _dev, _entry: driver,
        download=lambda _url, _sha, _cache: tmp_path / "u.exe",
        extract=lambda _exe, _dest, blobs: [(blobs[0], blob_path)],
        stop=lambda: calls.__setitem__("stopped", calls["stopped"] + 1) or True,
        start=lambda: calls.__setitem__("started", calls["started"] + 1),
        wait=lambda usb_id, **_: device(0x02A2),
        # A fake, not the real wait_for_flashable_device: this harness's `detect`
        # is a fixed closure that never reflects re-enumeration (it always
        # returns the bootloader device until a test overrides `bus`), so the
        # real one would poll for the full 50 s timeout against every test here.
        wait_flashable=lambda usb_id, **_: device(0x02A2),
        # Defaults to reporting the version the flash was meant to produce, so
        # existing tests that don't care about version confirmation see no
        # warning. Tests that do care override `version_after`.
        read_version=lambda _dev, _entry: Version.parse(version_after),
        # A real flock, on a path the test owns. The default is /run/lock, which
        # a test must not touch -- and which failing here proves is actually
        # taken rather than defaulted past.
        lock=lambda: process_lock(tmp_path / "razerfw.lock"),
        cache_dir=tmp_path,
        allow_untested=True,
        confirm=True,
    )
    kwargs.update(overrides)
    return kwargs, driver, calls


# --- Happy path ---


def test_writes_the_image_and_exits_the_bootloader(tmp_path):
    kwargs, driver, _calls = harness(tmp_path)
    result = run_recover(**kwargs)
    assert result.flashed
    assert driver.image() == IMAGE
    assert driver.exited


def test_manages_the_openrazer_daemon_around_the_write(tmp_path):
    kwargs, _driver, calls = harness(tmp_path)
    run_recover(**kwargs)
    assert calls == {"stopped": 1, "started": 1}


def test_restarts_the_daemon_even_when_the_write_fails(tmp_path):
    """A machine left with OpenRazer down is a bad outcome. It must be restored
    on the failure path too, not only the happy one."""
    class Failing(FakeDriver):
        def program(self, address, chunk):
            raise RuntimeError("boom")

    kwargs, _driver, calls = harness(tmp_path, driver=Failing())
    with pytest.raises(Exception):
        run_recover(**kwargs)
    assert calls["started"] == 1


# --- Refusals ---


def test_refuses_when_no_device_is_in_bootloader_mode(tmp_path):
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x02A2)])
    with pytest.raises(RecoverError, match="not in bootloader mode"):
        run_recover(**kwargs)


def test_two_devices_without_a_selector_are_refused(tmp_path):
    """The strict rule (maintainer decision, 2026-08-08): even though only one
    of these is in bootloader mode, an explicit selector is required."""
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x110E), device(0x02A2)])
    with pytest.raises(RecoverError, match="multiple devices"):
        run_recover(**kwargs)


def test_a_selector_picks_the_bootloader_among_two_devices(tmp_path):
    kwargs, driver, _calls = harness(tmp_path, bus=[device(0x110E), device(0x02A2)])
    kwargs["selector"] = "1532:110e"
    result = run_recover(**kwargs)
    assert result.flashed
    assert driver.image() == IMAGE


def test_a_selector_naming_an_application_mode_device_is_refused(tmp_path):
    """Selection never substitutes for eligibility: choosing a device that is
    not in bootloader mode is refused by name, before anything is opened."""
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x110E), device(0x02A2)])
    kwargs["selector"] = "1532:02a2"
    with pytest.raises(RecoverError, match="not in bootloader mode"):
        run_recover(**kwargs)


def test_refuses_when_the_bootloader_reports_an_unindexed_pid(tmp_path):
    """The identify reply is the only proof of which device this is. If it names
    something we have no firmware for, writing anything would be a guess."""
    kwargs, _driver, _calls = harness(tmp_path, driver=FakeDriver(reported_pid=0x1234))
    with pytest.raises(RecoverError, match="1532:1234"):
        run_recover(**kwargs)


def test_refuses_an_unverified_control_interface(tmp_path):
    """Safety invariant: a guessed interface is never a write target. This
    device has no usbfs handle, so the default verifier is a no-op and the
    flag stays False -- exercising the refusal without any device I/O."""
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x110E, verified=False)])
    with pytest.raises(RecoverError, match="control interface"):
        run_recover(**kwargs)


def test_a_usbfs_bootloader_is_verified_over_ep0_rather_than_refused(tmp_path):
    """Detection's usbfs sweep is passive -- it opens nothing -- so a
    bootloader-mode device always arrives control_verified=False. Refusing on
    that basis makes `recover` refuse the very device it exists to rescue,
    which the usbfs round-trip showed it would otherwise accept: the
    bootloader's descriptor declares the same 90-byte control report the
    application does."""
    bootloader = DetectedDevice(
        vendor_id=0x1532, product_id=0x110E, name="Razer device (no hidraw node)",
        hidraw_path=None, control_verified=False, usbfs=object(),
    )
    kwargs, _driver, _calls = harness(tmp_path, bus=[bootloader], confirm=False)
    # Stands in for core/access.py's verify_control_interface: one GET_DESCRIPTOR.
    kwargs["verify_interface"] = lambda d: replace(d, control_verified=True)

    result = run_recover(**kwargs)

    assert not result.flashed  # dry run
    assert "guessed" not in result.message


def test_a_bootloader_that_fails_verification_is_still_refused(tmp_path):
    """The check is not being removed, it is being made real. A device whose
    descriptor genuinely does not declare the control report must not be
    written to."""
    bootloader = DetectedDevice(
        vendor_id=0x1532, product_id=0x110E, name="Razer device (no hidraw node)",
        hidraw_path=None, control_verified=False, usbfs=object(),
    )
    kwargs, _driver, _calls = harness(tmp_path, bus=[bootloader], confirm=False)
    kwargs["verify_interface"] = lambda d: d  # verification did not settle it

    with pytest.raises(RecoverError, match="report descriptor"):
        run_recover(**kwargs)


def test_the_refusal_mentions_a_busy_interface_as_a_likely_cause(tmp_path):
    """Found on hardware (2026-08-08): `roundtrip --pause-in-bootloader` held
    the bootloader's usbfs interface claim, so a second terminal's `recover
    --allow-untested` hit exactly this refusal via `EBUSY`, not a bad
    descriptor. The message must say so, without weakening the tri-state
    wording that correctly declines to say which case occurred."""
    kwargs, _driver, _calls = harness(tmp_path, bus=[device(0x110E, verified=False)])
    with pytest.raises(RecoverError, match="control interface") as excinfo:
        run_recover(**kwargs)
    message = str(excinfo.value)
    assert "report descriptor" in message
    assert "EBUSY" in message
    assert "either" in message  # still declines to assert which case occurred


def test_refuses_an_untested_entry_without_the_opt_in(tmp_path):
    kwargs, _driver, _calls = harness(tmp_path, allow_untested=False)
    with pytest.raises(RecoverError, match="untested"):
        run_recover(**kwargs)


# --- The family gate ---
#
# `recover` used to have none, and that was a real hole rather than a
# theoretical one: `_bootloader_entry_stub` deliberately hands `open_driver`
# the *ornata* entry (a bootloader cannot name itself until it has been
# opened and asked), and nothing afterwards checked that the device the
# identify reply named belongs to that family. Since the Ornata and the
# DeathAdder receiver share bootloader PID 1532:110e, a stranded mouse
# receiver -- driver `standard`, no `enter_bootloader`, no reversed flash
# protocol -- got a full erase-and-rewrite driven by the keyboard's DFU
# commands. `check` prints the `recover` command for any stranded device, so
# it was a guided path, not an obscure one.

STANDARD_YAML = """
schema_version: 1
devices:
  - name: "Razer Ornata V3 X"
    usb_id: "1532:02a2"
    driver: ornata
    trust: maintainer-verified
    transaction_id: "0xff"
    firmware: []
  - name: "Razer DeathAdder V2 X HyperSpeed"
    usb_id: "1532:009c"
    driver: standard
    trust: maintainer-verified
    transaction_id: "0x1f"
    firmware:
      - version: "1.02.00"
        url: "https://example.invalid/u.exe"
        sha256: "{exe}"
        blobs:
          - role: receiver
            sha256: "{img}"
            source: resource
            transport: usb
            encoding: intel_hex_lines
            line_key: "DockFWLine"
            count_key: "DockFWLineNum"
            start_address: "0x00010000"
"""


def _standard_family_harness(tmp_path, **overrides):
    """A bootloader that identifies as the `standard`-driver mouse receiver.

    Everything else is set to *pass*: the entry is `maintainer-verified` so the
    trust gate cannot be what refuses, and its single blob is a well-formed USB
    Intel-HEX image whose hash matches, so `select_usb_blob` and the
    constraint-3 checksum cannot be what refuses either. Only the family gate
    is left.
    """
    kwargs, driver, calls = harness(
        tmp_path, driver=FakeDriver(reported_pid=0x009C), **overrides
    )
    kwargs["index"] = index_for(tmp_path, STANDARD_YAML)
    return kwargs, driver, calls


def test_refuses_a_family_with_no_flash_protocol(tmp_path):
    kwargs, driver, calls = _standard_family_harness(tmp_path)

    with pytest.raises(RecoverError, match="no flash protocol") as excinfo:
        run_recover(**kwargs)

    assert "'standard'" in str(excinfo.value)
    # Nothing was written and the daemon was never touched: the gate sits
    # ahead of both.
    assert driver.memory == {}
    assert not driver.exited
    assert calls == {"stopped": 0, "started": 0}


def test_the_family_gate_is_not_relaxed_by_allow_untested_or_confirm(tmp_path):
    """The one property that matters. `--allow-untested --confirm-flash` is the
    most permissive invocation `recover` has, and it must still refuse: this is
    a structural gate, not a trust tier."""
    kwargs, driver, _calls = _standard_family_harness(
        tmp_path, allow_untested=True, confirm=True
    )

    with pytest.raises(RecoverError, match="no flash protocol"):
        run_recover(**kwargs)

    assert driver.memory == {}


def test_the_family_gate_precedes_the_trust_gate(tmp_path):
    """An `untested` entry of an unsupported family must hear the honest
    reason, not "re-run with --allow-untested" -- which would send someone
    holding a stranded device chasing a flag that cannot help them."""
    yaml = STANDARD_YAML.replace(
        'usb_id: "1532:009c"\n    driver: standard\n    trust: maintainer-verified',
        'usb_id: "1532:009c"\n    driver: standard\n    trust: untested',
    )
    kwargs, _driver, _calls = _standard_family_harness(tmp_path, allow_untested=False)
    kwargs["index"] = index_for(tmp_path, yaml)

    with pytest.raises(RecoverError) as excinfo:
        run_recover(**kwargs)

    assert "no flash protocol" in str(excinfo.value)
    assert "--allow-untested" not in str(excinfo.value)


def test_the_family_refusal_blames_razerfw_rather_than_the_operator(tmp_path):
    """This message is read by someone whose device is stuck. It has to say
    plainly that there is nothing to retry and nothing they did wrong, rather
    than reading like a usage error."""
    kwargs, _driver, _calls = _standard_family_harness(tmp_path)

    with pytest.raises(RecoverError) as excinfo:
        run_recover(**kwargs)

    message = str(excinfo.value)
    assert "not done anything wrong" in message
    assert "nothing to retry" in message
    assert "no flag changes this" in message
    # The accepted cost, stated rather than hidden.
    assert "no recovery path" in message


def test_the_supported_family_still_flashes(tmp_path):
    """The gate must not have closed the path it exists to protect."""
    kwargs, driver, _calls = harness(tmp_path)
    result = run_recover(**kwargs)
    assert result.flashed
    assert driver.image() == IMAGE


def test_refuses_when_the_extracted_image_does_not_match_the_index(tmp_path):
    """Constraint 3, re-checked immediately before the write rather than trusting
    the fetch layer's earlier check. No flag bypasses this."""
    kwargs, _driver, _calls = harness(tmp_path, image=IMAGE[:-1] + b"\x00")
    with pytest.raises(RecoverError, match="sha256"):
        run_recover(**kwargs)


def test_refuses_a_blob_with_no_load_address(tmp_path):
    yaml = YAML.replace('            start_address: "0x00002000"\n', "")
    yaml = yaml.replace("encoding: intel_hex_lines", "encoding: raw").replace(
        '            line_key: "Dev2FWLine"\n            count_key: "Dev2FWLineNum"\n',
        '            key: "K"\n',
    )
    kwargs, _driver, _calls = harness(tmp_path)
    kwargs["index"] = index_for(tmp_path, yaml)
    with pytest.raises(RecoverError, match="load address"):
        run_recover(**kwargs)


def test_never_writes_a_ble_blob_over_usb(tmp_path):
    """The DeathAdder's mouse images are Nordic Secure DFU over GATT. Pushing one
    down the USB HID path would write BLE firmware to a receiver."""
    yaml = YAML.replace("transport: usb", "transport: ble")
    kwargs, _driver, _calls = harness(tmp_path)
    kwargs["index"] = index_for(tmp_path, yaml)
    with pytest.raises(RecoverError, match="usb"):
        run_recover(**kwargs)


def test_refuses_while_another_razerfw_holds_the_lock(tmp_path):
    """Two processes driving one device is a brick scenario, and the lock is
    taken for the dry run too: a dry run sends a real feature report, and one
    landing mid-DFU-sequence is the hazard we stop the OpenRazer daemon for."""
    kwargs, driver, _calls = harness(tmp_path)
    with process_lock(tmp_path / "razerfw.lock"):
        with pytest.raises(LockHeld):
            run_recover(**kwargs)
    assert driver.memory == {}


# --- Dry run ---


def test_dry_run_stops_before_writing_anything(tmp_path):
    kwargs, driver, calls = harness(tmp_path, confirm=False)
    result = run_recover(**kwargs)
    assert not result.flashed
    assert driver.memory == {} and not driver.exited
    assert calls == {"stopped": 0, "started": 0}


def test_dry_run_still_identifies_and_verifies(tmp_path):
    """A dry run is only useful if it exercises everything up to the write."""
    kwargs, _driver, _calls = harness(tmp_path, confirm=False)
    result = run_recover(**kwargs)
    assert result.reported_usb_id == "1532:02a2"
    assert result.entry.usb_id == "1532:02a2"


# --- The flash record and post-flash version confirmation ---


def test_a_confirmed_flash_writes_a_record_and_confirms_the_new_version(tmp_path):
    """The flash is longer and more dangerous than the round-trip, and more
    likely to lose its terminal. It gets the same flush-to-disk record -- and it
    checks that what it wrote is what the device now reports."""
    kwargs, _driver, _calls = harness(tmp_path, confirm=True)
    result = run_recover(**kwargs)

    assert result.flashed
    record = next(tmp_path.glob("flash-*.md")).read_text()
    assert "DFUErase" in record
    assert "pre-flight DFUVerify" in record
    assert "version after flash" in record


def test_an_unexpected_version_after_a_clean_flash_is_reported_but_not_a_failure(tmp_path):
    """309 programs and 309 verifies that all passed, then a surprising version,
    is a puzzle -- not a brick. The operator must not be pushed toward a
    destructive retry."""
    kwargs, _driver, _calls = harness(tmp_path, confirm=True, version_after="1.99.99")
    result = run_recover(**kwargs)

    assert result.flashed
    assert "unexpected" in result.message.lower()


def test_a_two_byte_version_read_is_not_an_unexpected_version(tmp_path):
    """razerfw's version read for this family returns only two bytes (M.NN), so
    a device on the index's target "2.01.00" reads back as "2.1" -- not a typo,
    a truncation. `Version` right-pads the shorter side with zeros before
    comparing ((2, 1) vs (2, 1, 0), both pad to (2, 1, 0)), so this must compare
    equal and raise no warning. A naive string comparison ("2.1" != "2.01.00")
    would flag every single clean flash on this family as unexpected."""
    kwargs, _driver, _calls = harness(tmp_path, confirm=True, version_after="2.1")
    result = run_recover(**kwargs)

    assert result.flashed
    assert "unexpected" not in result.message.lower()


def test_a_flash_that_dies_mid_write_still_leaves_the_pre_erase_record(tmp_path):
    """The stage 5 DoD, asserted directly rather than by inspection: 'the record
    is opened before the erase'. The point of opening it early is that a flash
    which dies at the point of no return still leaves the operator everything
    known up to that moment -- and the only way to prove that is a run that
    never completes.

    This is strictly stronger than asserting "DFUErase" is in a *successful*
    record (see test_a_confirmed_flash_writes_a_record_and_confirms_the_new_
    version above): a `Recorder` opened only after `write_image` returns would
    also satisfy that assertion on the happy path, while leaving no file at all
    here, because `write_image` never returns in this test.

    It also covers the af3515f fix in the same run, since they share a fixture
    (a driver that fails mid-program, after the erase): the failure reason and
    the "left in bootloader mode deliberately" reassurance must both reach the
    record before the exception unwinds past it, not just the traceback the
    caller sees.
    """

    class FailsMidProgram(FakeDriver):
        def program(self, address, chunk):
            raise RuntimeError("simulated mid-write failure")

    kwargs, _driver, calls = harness(tmp_path, driver=FailsMidProgram())

    with pytest.raises(RuntimeError, match="simulated mid-write failure"):
        run_recover(**kwargs)

    # The flash is over either way by the time this raises; a machine left with
    # OpenRazer stopped is a bad outcome regardless of which path got here.
    assert calls == {"stopped": 1, "started": 1}

    record_files = list(tmp_path.glob("flash-*.md"))
    assert len(record_files) == 1
    record = record_files[0].read_text()

    # Everything known before the point of no return -- the property the early
    # open exists for.
    assert "target " in record
    assert "sha256" in record
    assert "DFUErase" in record

    # The failure reason, and the reassurance that recovery is still possible --
    # on substance, not exact prose, so a wording change doesn't break this.
    assert "simulated mid-write failure" in record
    assert "bootloader mode" in record
