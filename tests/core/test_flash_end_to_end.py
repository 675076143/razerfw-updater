"""The whole write path, against the fake bootloader.

Real `OrnataDriver`, real 91-byte framing, real `write_image` chunking, real
`run_recover` and `run_update` orchestration. The only fake is the device, and
`tests/fakes/fake_bootloader.py` explains at length why that means these tests
prove razerfw matches *our reading of* Razer's DLL rather than the device.

The cases chosen here are the ones that brick devices rather than the ones that
are easy to write.
"""

import hashlib
from pathlib import Path

import pytest

from razerfw.core.bootloader import wait_for_bootloader, wait_for_usb_id
from razerfw.core.device import DetectedDevice
from razerfw.core.flash import FlashError, write_image
from razerfw.core.recover import run_recover
from razerfw.core.update import run_update
from razerfw.core.version import Version
from razerfw.drivers.ornata import OrnataDriver
from razerfw.index.schema import Index
from tests.fakes.fake_bootloader import FakeBootloader, Mode

START = 0x00002000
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


def noop(_seconds):
    return None


def device(pid):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Ornata V3 X",
        hidraw_path=Path("/dev/hidraw9"), control_verified=True,
    )


def driver_over(fake):
    return OrnataDriver(fake, sleep=noop)


def index_for(tmp_path):
    path = tmp_path / "d.yaml"
    path.write_text(YAML.format(exe="e" * 64, img=IMAGE_SHA))
    return Index.load(path)


def wiring(tmp_path, fake, *, image=IMAGE):
    """`detect` follows the fake's mode, so re-enumeration is modelled for real."""
    blob_path = tmp_path / "fw.bin"
    blob_path.write_bytes(image)

    def detect():
        return [device(0x110E if fake.mode is Mode.BOOTLOADER else 0x02A2)]

    return dict(
        index=index_for(tmp_path),
        cache_dir=tmp_path,
        detect=detect,
        download=lambda _url, _sha, _cache: tmp_path / "u.exe",
        extract=lambda _exe, _dest, blobs: [(blobs[0], blob_path)],
        stop=lambda: None,
        start=lambda: None,
    )


# --- write_image against the state machine ---


def test_a_whole_image_is_erased_programmed_verified_and_exited():
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    write_image(driver_over(fake), IMAGE, START)
    assert fake.image() == IMAGE
    assert fake.erased == (START, START + len(IMAGE))
    assert fake.exited


def test_the_image_is_split_into_309_chunks_with_a_short_final_one():
    """19,736 = 308 x 64 + 24, so the last DFUProgram carries 24 bytes at
    0x6D00. An off-by-one here writes the tail of the firmware to the wrong
    address, which verifies fine chunk-by-chunk and boots into nothing."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    write_image(driver_over(fake), IMAGE, START)
    addresses = sorted(fake.memory)
    assert len(addresses) == 309
    assert addresses[0] == 0x2000 and addresses[-1] == 0x6D00
    assert len(fake.memory[0x6D00]) == 24
    assert fake.memory[0x6D00] == IMAGE[-24:]


def test_a_verify_before_any_erase_reads_blank_flash_not_a_failure():
    """Observed on hardware 2026-08-08 (the first successful flash):
    `write_image`'s own pre-flight `DFUVerify` reads -- run before the erase,
    exactly the state this test recreates -- all succeeded, in 5 ms each, with
    real flash contents. `FakeBootloader` used to fail every verify while
    `self.erased is None`, an RE-derived guess this observation disproved.
    Calling `verify_region` directly, before any erase, must now succeed and
    read as blank (`0xff`) -- hardware's own answer for a region nothing has
    written to yet."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    assert fake.erased is None
    assert driver_over(fake).verify_region(START, 16) == b"\xff" * 16


def test_the_erase_comes_before_the_first_program():
    """Programming un-erased flash is the classic way to write an image that
    verifies chunk-by-chunk and still does not run."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    write_image(driver_over(fake), IMAGE, START)
    ids = [command_id for _cls, command_id in fake.log]
    assert ids.index(0x01) < ids.index(0x02)


def test_a_program_reply_carrying_command_id_06_is_accepted():
    """The 2025 transport helper added this alias and a strict matcher would
    poll until the retry budget ran out -- which, mid-flash, means abandoning a
    half-written image. Whether this device uses it is unknown, so both work."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER, program_ack_id=0x06)
    write_image(driver_over(fake), IMAGE, START)
    assert fake.image() == IMAGE


def test_a_verify_reply_overstating_its_length_is_clamped():
    """Razer's own code memcpy's a device-supplied length -- up to 255 -- out of
    a 91-byte frame into a 64-byte buffer. That is a real overflow in the vendor
    tool. A device reporting 255 must not make us read 255."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER, verify_overstates_length=True)
    write_image(driver_over(fake), IMAGE, START)  # must not raise
    assert fake.image() == IMAGE


def test_dfu_exit_never_answering_is_success():
    """The device reboots as it processes DFUExit and cannot answer; the vendor
    polls exactly once for that reason. Treating the silence as failure would
    report a good flash as failed and invite a destructive retry."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER, answers_exit=False)
    write_image(driver_over(fake), IMAGE, START)
    assert fake.exited


def test_a_busy_answer_to_dfuexit_is_not_treated_as_a_failure():
    """Observed 2026-08-07: the real bootloader answers DFUExit with status 0x01
    and exits correctly anyway. The RE predicted silence. Anything that gates on
    that byte would report a successful flash as failed and invite a retry that
    erases working firmware.

    Self-contained on purpose, rather than leaning on the fake's default: a
    dedicated fake/driver pair pins the exact byte the driver receives, and a
    second, independent fake/driver pair drives a whole flash through the same
    BUSY reply to show the byte is not just tolerated in isolation but really
    does not derail a flash."""
    exit_only = FakeBootloader(mode=Mode.BOOTLOADER)
    reply = OrnataDriver(exit_only, sleep=lambda _s: None).exit_bootloader()

    assert exit_only.exited, "the device was never told to exit"
    assert reply is not None and reply.status == 0x01

    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    write_image(driver_over(fake), IMAGE, START)

    assert fake.exited
    assert fake.image() == IMAGE, "a BUSY DFUExit must not abort the flash"


def test_a_device_that_answers_busy_before_every_reply_still_flashes():
    """The stage 3 conformance finding, end to end. razerfw used to send once,
    read once, and treat RAZER_CMD_BUSY as a hard failure -- so a device that
    said "still working" would fail its *erase*, and a keyboard that was fine a
    second earlier would be sitting in a bootloader with erased flash. This
    keyboard is already documented answering BUSY to a wait that is only
    slightly too short, and an erase has far less reason to finish in 2 ms than
    a version read does."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER, busy_replies=3)
    write_image(driver_over(fake), IMAGE, START)
    assert fake.image() == IMAGE
    assert fake.exited


def test_a_transient_verify_failure_does_not_fail_a_correct_flash():
    """The vendor retries VerifyFW up to ten times, exactly as it retries
    ProgramFW; razerfw retried only the programs. Failing the whole flash on one
    slow read-back would abandon an image that is already complete and correct
    on the device."""
    class Flaky(FakeBootloader):
        refusals = 3

        def _handle_bootloader(self, request):
            if request.command_id == 0x83 and self.refusals:
                self.refusals -= 1
                return self._reply_to(request, status=0x03)
            return super()._handle_bootloader(request)

    fake = Flaky(mode=Mode.BOOTLOADER)
    write_image(driver_over(fake), IMAGE, START)
    assert fake.exited and fake.refusals == 0


def test_a_mid_flash_failure_leaves_the_device_in_the_bootloader_and_says_so():
    """The single most useful thing an operator can be told at this moment is
    that the device is not lost. Every failure path declines to exit."""
    class Stubborn(FakeBootloader):
        def _handle_bootloader(self, request):
            if request.command_id == 0x02 and len(self.memory) > 100:
                return self._reply_to(request, status=0x03)
            return super()._handle_bootloader(request)

    fake = Stubborn(mode=Mode.BOOTLOADER)
    with pytest.raises(FlashError, match="recover"):
        write_image(driver_over(fake), IMAGE, START)
    assert not fake.exited


def test_a_verify_mismatch_is_caught_rather_than_reported_as_success():
    """A device that accepts every program and stores garbage is the failure
    mode the read-back exists for."""
    class Lying(FakeBootloader):
        def _handle_bootloader(self, request):
            if request.command_id == 0x83:
                return self._reply_to(
                    request, arguments=bytes([64]) + bytes(4) + bytes(64), data_size=5
                )
            return super()._handle_bootloader(request)

    fake = Lying(mode=Mode.BOOTLOADER)
    with pytest.raises(FlashError, match="did not store"):
        write_image(driver_over(fake), IMAGE, START)
    assert not fake.exited


# --- recover, end to end ---


def test_recover_drives_a_bootloader_mode_device_to_a_complete_image(tmp_path):
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    result = run_recover(
        allow_untested=True, confirm=True,
        open_driver=lambda _dev, _entry: driver_over(fake),
        wait=lambda usb_id, **kw: wait_for_usb_id(usb_id, sleep=noop, **kw),
        **wiring(tmp_path, fake),
    )
    assert result.flashed
    assert fake.image() == IMAGE
    assert result.reported_usb_id == "1532:02a2"


def test_recover_refuses_a_bootloader_that_names_a_device_we_have_no_firmware_for(tmp_path):
    """The identify reply is the only proof of which device this is."""
    from razerfw.core.recover import RecoverError

    fake = FakeBootloader(mode=Mode.BOOTLOADER, application_pid=0x1234)
    with pytest.raises(RecoverError, match="1532:1234"):
        run_recover(
            allow_untested=True, confirm=True,
            open_driver=lambda _dev, _entry: driver_over(fake),
            wait=lambda usb_id, **kw: wait_for_usb_id(usb_id, sleep=noop, **kw),
            **wiring(tmp_path, fake),
        )
    assert fake.memory == {}


# --- update, end to end: entry, re-enumeration, flash, return ---


def test_update_enters_the_bootloader_and_flashes_the_whole_image(tmp_path):
    """The complete stage-2 path with only the device faked: the entry command
    goes out in application mode, the fake switches PID, `wait_for_bootloader`
    sees the new one, and `recover` takes it from there."""
    fake = FakeBootloader(mode=Mode.APPLICATION, version=(2, 0))
    wired = wiring(tmp_path, fake)
    entry = next(e for e in wired["index"].devices if e.usb_id == "1532:02a2")

    result = run_update(
        wired["index"], device(0x02A2), entry,
        allow_untested=True, confirm=True,
        cache_dir=wired["cache_dir"], detect=wired["detect"],
        read_version=lambda _d, e: OrnataDriver(
            fake, transaction_id=e.transaction_id, sleep=noop
        ).read_version(),
        enter=lambda _d, _e: driver_over(fake).enter_bootloader(),
        wait_bootloader=lambda **kw: wait_for_bootloader(sleep=noop, **kw),
        recover=lambda **kw: run_recover(
            open_driver=lambda _dev, _entry: driver_over(fake),
            wait=lambda usb_id, **inner: wait_for_usb_id(usb_id, sleep=noop, **inner),
            **kw,
        ),
        download=wired["download"], extract=wired["extract"],
        stop=wired["stop"], start=wired["start"],
    )

    assert result.flashed
    assert fake.entered and fake.exited
    assert fake.image() == IMAGE
    assert fake.mode is Mode.APPLICATION  # DFUExit put it back
    assert result.current == Version.parse("2.0")


def test_update_sends_the_entry_command_before_any_dfu_command(tmp_path):
    """Ordering, asserted on the device's own log rather than on our call sites:
    class 0x00 / id 0x04 first, and nothing from the DFU class before it."""
    fake = FakeBootloader(mode=Mode.APPLICATION, version=(2, 0))
    wired = wiring(tmp_path, fake)
    entry = next(e for e in wired["index"].devices if e.usb_id == "1532:02a2")

    run_update(
        wired["index"], device(0x02A2), entry,
        allow_untested=True, confirm=True,
        cache_dir=wired["cache_dir"], detect=wired["detect"],
        read_version=lambda _d, _e: Version.parse("2.0"),
        enter=lambda _d, _e: driver_over(fake).enter_bootloader(),
        wait_bootloader=lambda **kw: wait_for_bootloader(sleep=noop, **kw),
        recover=lambda **kw: run_recover(
            open_driver=lambda _dev, _entry: driver_over(fake),
            wait=lambda usb_id, **inner: wait_for_usb_id(usb_id, sleep=noop, **inner),
            **kw,
        ),
        download=wired["download"], extract=wired["extract"],
        stop=wired["stop"], start=wired["start"],
    )

    first_dfu = next(i for i, (cls, _id) in enumerate(fake.log) if cls == 0x10)
    assert fake.log.index((0x00, 0x04)) < first_dfu


# --- The same flash, over the real EP0 transport -----------------------------
#
# Everything above drives the fake as a `Transport` directly, which exercises
# the protocol and never the framing. That is precisely how razerfw came to
# have no way of reaching a bootloader-mode device while 503 tests stayed
# green. These run the identical sequence through the real `UsbfsTransport`.


def usbfs_driver(fake, monkeypatch, descriptor=None):
    from razerfw.transport import usbfs as usbfs_module
    from razerfw.transport.usbfs import UsbfsDevice, UsbfsTransport
    from tests.fakes.fake_bootloader import usbfs_ioctl

    monkeypatch.setattr(usbfs_module.os, "open", lambda *_a, **_k: 7)
    monkeypatch.setattr(usbfs_module.os, "close", lambda _fd: None)
    device = UsbfsDevice("1532:110e", Path("/dev/bus/usb/001/015"), 0, bcd_device=0x02A2)
    transport = UsbfsTransport(device, ioctl=usbfs_ioctl(fake, descriptor))
    return OrnataDriver(transport, sleep=noop)


def test_a_whole_image_flashes_over_ep0_control_transfers(monkeypatch):
    """The real struct packing, the real wValue, the real 90-byte payload —
    with the same state machine behind them."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    write_image(usbfs_driver(fake, monkeypatch), IMAGE, START)
    assert fake.image() == IMAGE
    assert fake.exited


def test_the_bootloader_identifies_itself_over_ep0(monkeypatch):
    """`0x10`/`0x80` — one of the two commands that have still never reached a
    real device. This is as close as CI can get to sending it."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    assert usbfs_driver(fake, monkeypatch).identify_bootloader() == 0x02A2


def test_the_transport_does_not_smuggle_a_report_id_byte_onto_the_wire(monkeypatch):
    """The fake asserts a 90-byte report. hidraw's leading 0x00 belongs to
    hidraw; if it reached EP0 every field would be shifted by one and the fake
    would refuse the frame outright."""
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    usbfs_driver(fake, monkeypatch).erase(START, START + len(IMAGE))
    assert fake.erased == (START, START + len(IMAGE))


def test_a_busy_bootloader_is_polled_past_over_ep0_too(monkeypatch):
    fake = FakeBootloader(mode=Mode.BOOTLOADER, busy_replies=3)
    write_image(usbfs_driver(fake, monkeypatch), IMAGE, START)
    assert fake.image() == IMAGE


def test_the_ep0_report_descriptor_is_what_marks_the_interface_verified(monkeypatch):
    """`control_verified` for a device with no bound driver. The bootloader's
    real descriptor is 22 bytes and has never been read — this pins the
    mechanism, not its contents."""
    from razerfw.transport.report_descriptor import declares_standard_control_report
    from razerfw.transport.usbfs import UsbfsDevice, UsbfsTransport
    from razerfw.transport import usbfs as usbfs_module
    from tests.fakes.fake_bootloader import usbfs_ioctl

    monkeypatch.setattr(usbfs_module.os, "open", lambda *_a, **_k: 7)
    monkeypatch.setattr(usbfs_module.os, "close", lambda _fd: None)
    fake = FakeBootloader(mode=Mode.BOOTLOADER)
    device = UsbfsDevice("1532:110e", Path("/dev/bus/usb/001/015"), 0)

    with UsbfsTransport(device, ioctl=usbfs_ioctl(fake)) as transport:
        assert declares_standard_control_report(transport.read_report_descriptor())

    plain = bytes([0x05, 0x01, 0x09, 0x06, 0x75, 0x08, 0x95, 0x08, 0xB1, 0x01])
    with UsbfsTransport(device, ioctl=usbfs_ioctl(fake, plain)) as transport:
        assert not declares_standard_control_report(transport.read_report_descriptor())
