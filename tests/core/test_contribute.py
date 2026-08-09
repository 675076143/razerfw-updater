"""run_contribute: verify-by-read is the recognition tier's whole proof, so the
reader must be the DIRECT hidraw reader -- the layered reader consults
OpenRazer first and can 'succeed' without ever exercising the contributed
driver/transaction-id pairing."""

import hashlib
import io
from pathlib import Path

import pytest

from razerfw.core.contribute import ContributeError, run_contribute
from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.index.schema import Index
from tests.fetch.test_assemble import write_resources
from tests.fetch.test_draft import family


def device(pid=0xAAAA):
    return DetectedDevice(
        vendor_id=0x1532, product_id=pid, name="Razer Test Thing",
        hidraw_path=Path("/dev/hidraw9"),
    )


def empty_index(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text("schema_version: 1\ndevices: []\n")
    return Index.load(path)


def read_ok(dev, entry):
    assert entry.driver == "standard"
    assert entry.transaction_id == 0x1F
    return Version.parse("1.00.00")


def loaded_entry(tmp_path, result, name="out.yaml"):
    """Round-trip the emitted YAML back through the real loader.

    Emitting text that `Index.load` rejects would waste a stranger's PR, so
    every emission test parses what it produced rather than reading it.
    """
    check = tmp_path / name
    check.write_text("schema_version: 1\ndevices:\n" + result.entry_yaml)
    return Index.load(check).devices[0]


def test_recognition_tier_emits_a_loadable_entry(tmp_path):
    result = run_contribute(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=None, updater_url=None, updater_version=None, draft=False,
        read_version=read_ok, cache_dir=tmp_path,
    )
    loaded = loaded_entry(tmp_path, result)
    assert loaded.usb_id == "1532:aaaa"
    assert loaded.driver == "standard"
    assert loaded.trust.value == "untested"
    assert loaded.firmware == ()
    assert result.report_path is None
    assert "1.00.00" in result.messages_text  # the verified read is reported


def test_wrong_tid_refuses_and_emits_nothing(tmp_path):
    from razerfw.drivers.base import DriverError

    def read_fail(dev, entry):
        raise DriverError("no clean reply")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x55,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_fail, cache_dir=tmp_path,
        )
    assert "transaction id" in str(excinfo.value)


def test_already_indexed_device_refuses(tmp_path):
    path = tmp_path / "devices.yaml"
    path.write_text(
        "schema_version: 1\n"
        "devices:\n"
        "  - name: Razer Test Thing\n"
        "    usb_id: \"1532:aaaa\"\n"
        "    driver: standard\n"
        "    transaction_id: \"0x1f\"\n"
        "    trust: untested\n"
        "    firmware: []\n"
    )
    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=Index.load(path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
        )
    assert "already indexed" in str(excinfo.value)


def test_provenance_tier_pins_and_reports(tmp_path):
    payload = b"fake exe"

    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "Something.dll").write_bytes(b"dll")

    result = run_contribute(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version="1.02.00", draft=False,
        read_version=read_ok, cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload), unpack=unpack,
    )
    loaded = loaded_entry(tmp_path, result)
    assert str(loaded.latest.version) == "1.02.00"
    assert loaded.latest.sha256 == hashlib.sha256(payload).hexdigest()
    assert loaded.latest.blobs == ()
    assert result.report_path is not None and result.report_path.exists()
    assert "Something.dll" in result.report_path.read_text()


def test_updater_without_version_or_family_metadata_errors(tmp_path):
    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "Something.dll").write_bytes(b"dll")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url="https://example.invalid/u.exe",
            updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
            opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
        )
    assert "--updater-version" in str(excinfo.value)


# --- refusals that must never reach the device -----------------------------


def test_no_devices_refuses(tmp_path):
    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
        )
    assert "no Razer devices" in str(excinfo.value)


def test_unselectable_device_refuses_with_the_shared_wording(tmp_path):
    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:beef", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
        )
    assert "no connected device matches" in str(excinfo.value)


def test_unknown_driver_refuses_before_touching_the_device(tmp_path):
    def read_never(dev, entry):
        raise AssertionError("must not read with a driver that does not exist")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="nosuchdriver", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_never, cache_dir=tmp_path,
        )
    assert "unknown driver" in str(excinfo.value)


def test_a_device_in_bootloader_mode_refuses_and_says_so(tmp_path):
    """`1532:110e` answers no version query, so the read would fail with
    "the transaction id is likely wrong" -- sending someone whose keyboard has
    stopped being a keyboard off to re-read OpenRazer's source."""
    def read_never(dev, entry):
        raise AssertionError("a bootloader must never be read from")

    stranded = DetectedDevice(0x1532, 0x110E, "Razer Device", Path("/dev/hidraw9"))
    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[stranded], index=empty_index(tmp_path),
            selector="1532:110e", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_never, cache_dir=tmp_path,
        )
    assert "bootloader" in str(excinfo.value)
    assert "razerfw check" in str(excinfo.value)


def test_device_with_no_hidraw_node_refuses(tmp_path):
    headless = DetectedDevice(0x1532, 0xAAAA, "Razer Test Thing", None)
    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[headless], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_ok, cache_dir=tmp_path,
        )
    assert "hidraw" in str(excinfo.value)


def test_draft_without_an_updater_url_refuses_before_the_read(tmp_path):
    """An invocation error, so it must not cost a device read to discover."""
    def read_never(dev, entry):
        raise AssertionError("must not read for an invocation that cannot succeed")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=True,
            read_version=read_never, cache_dir=tmp_path,
        )
    assert "--updater-url" in str(excinfo.value)


def test_a_forgotten_sudo_is_not_diagnosed_as_a_wrong_transaction_id(tmp_path):
    """Every /dev/hidraw* is root-owned `crw-------`, so this is the single
    most likely first run of the command. Folded in with DriverError it was
    reported as "the driver or the transaction id is likely wrong", which
    sends a contributor off to re-read OpenRazer's source over a permission
    bit -- and buried the udev/sudo advice mid-sentence between two wrong
    diagnoses."""
    from razerfw.transport.base import TransportError

    def read_denied(dev, entry):
        raise TransportError(
            "cannot open /dev/hidraw9: Permission denied. Install "
            "packaging/udev/99-razerfw.rules and join the 'razerfw' group, "
            "or run with sudo."
        )

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_denied, cache_dir=tmp_path,
        )
    message = str(excinfo.value)
    assert "run with sudo" in message
    assert "not about what you passed" in message
    # The two wrong diagnoses, neither of which may appear.
    assert "transaction id is likely wrong" not in message
    assert "try the other drivers" not in message.lower()
    assert ".." not in message  # `...sudo.` + `. Nothing` used to collide


def test_a_device_that_answers_wrongly_is_still_blamed_on_the_pairing(tmp_path):
    from razerfw.drivers.base import DriverError

    def read_garbage(dev, entry):
        raise DriverError("status 0x00, no clean reply")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x55,
            name=None, updater_url=None, updater_version=None, draft=False,
            read_version=read_garbage, cache_dir=tmp_path,
        )
    message = str(excinfo.value)
    assert "0x55" in message
    assert "The device node opened fine" in message
    assert "kraken, ornata, standard" in message
    assert ".." not in message  # DriverError text carries no trailing stop


def test_a_dead_updater_url_is_a_refusal_not_a_traceback(tmp_path):
    def opener(url):
        raise OSError("Name or service not known")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url="https://example.invalid/u.exe",
            updater_version="1.02.00", draft=False,
            read_version=read_ok, cache_dir=tmp_path, opener=opener,
        )
    assert "download failed" in str(excinfo.value)


def _unpack_error(tmp_path, message):
    from razerfw.fetch.errors import ExtractError

    def unpack(exe_path, dest_dir, runner=None):
        raise ExtractError(message)

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url="https://example.invalid/u.exe",
            updater_version="1.02.00", draft=False,
            read_version=read_ok, cache_dir=tmp_path,
            opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
        )
    return str(excinfo.value)


def test_an_unopenable_updater_blames_the_url_not_the_cache(tmp_path):
    """`--updater-url` is contributor-supplied and a product page returns 200,
    so it downloads fine and then is not an archive -- the most likely mistake
    with this flag, and one that never reaches the download-failure branch.
    `extract.py`'s generic advice ("delete it from the cache and let razerfw
    download it again") is written for `index verify`, where the URL is pinned
    and known-good, and is wrong here."""
    message = _unpack_error(
        tmp_path,
        "could not unpack /cache/x.exe: 7z is installed but failed to open it. "
        "The file may be truncated or not the archive the index expects; "
        "delete it from the cache and let razerfw download it again.",
    )
    assert "unpack failed" in message
    assert "landing page" in message
    assert "--updater-url" in message


def test_a_missing_unpacker_is_not_blamed_on_the_url(tmp_path):
    """No 7z on the machine is about the operator's system, not their link;
    `extract.py` keeps its install hint in a constant so it is identifiable."""
    from razerfw.fetch.extract import _INSTALL_HINT

    message = _unpack_error(
        tmp_path,
        f"could not unpack /cache/x.exe: neither is installed. {_INSTALL_HINT}",
    )
    assert "unpack failed" in message
    assert "pacman -S 7zip" in message  # the install hint survives verbatim
    assert "landing page" not in message


# --- version derivation ----------------------------------------------------


def _run_with_resources(tmp_path, resources_by_name, **kwargs):
    def unpack(exe_path, dest_dir, runner=None):
        for name, values in resources_by_name.items():
            path = dest_dir / name
            path.parent.mkdir(parents=True, exist_ok=True)
            write_resources(path, values)

    call = dict(
        devices=[device(0x02A2)], index=empty_index(tmp_path),
        selector="1532:02a2", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version=None, draft=False,
        read_version=read_ok, cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
    )
    call.update(kwargs)
    return run_contribute(**call)


def test_the_version_comes_from_the_updaters_own_metadata(tmp_path):
    result = _run_with_resources(
        tmp_path, {"DeviceUpdater.resources": family(pid="02A2")}
    )
    assert str(loaded_entry(tmp_path, result).latest.version) == "2.01.00"
    assert "own metadata" in result.messages_text


def test_a_differently_spelled_updater_version_is_not_a_disagreement(tmp_path):
    """`2.1` and `2.01.00` are the same version; only the spelling differs.

    Comparing the raw strings would turn a contributor's honest reading of the
    vendor's download page into a refusal.
    """
    result = _run_with_resources(
        tmp_path, {"DeviceUpdater.resources": family(pid="02A2")},
        updater_version="2.1",
    )
    # The updater's own spelling wins: it is what the vendor shipped.
    assert str(loaded_entry(tmp_path, result).latest.version) == "2.01.00"


def test_an_updater_version_that_really_disagrees_refuses(tmp_path):
    with pytest.raises(ContributeError) as excinfo:
        _run_with_resources(
            tmp_path, {"DeviceUpdater.resources": family(pid="02A2")},
            updater_version="3.00.00",
        )
    assert "disagrees" in str(excinfo.value)


def test_a_pid_miss_names_the_wrong_updater_not_an_unknown_layout(tmp_path):
    """The layout is not unknown -- `parse_family` read `DeviceNum` and
    enumerated the PIDs perfectly well, and simply found none of them is this
    device. Almost always that means the wrong updater was downloaded, and
    telling that reader to reverse-engineer a format razerfw already fully
    understands is the worst available advice."""
    with pytest.raises(ContributeError) as excinfo:
        _run_with_resources(
            tmp_path, {"DeviceUpdater.resources": family(pid="02A2")},
            devices=[device(0xBBBB)], selector="1532:bbbb",
        )
    message = str(excinfo.value)
    assert "layout is unknown" not in message
    assert "no declared PID matches the connected device (bbbb)" in message
    assert "0294, 02A2" in message           # what it does declare
    assert "not the updater for your device" in message
    assert "--updater-version" in message    # and the escape hatch, second


def test_a_pid_miss_with_an_explicit_version_still_emits(tmp_path):
    """Criterion 3b: a named refusal, and the entry survives with blobs: []."""
    result = _run_with_resources(
        tmp_path, {"DeviceUpdater.resources": family(pid="02A2")},
        devices=[device(0xBBBB)], selector="1532:bbbb",
        updater_version="1.02.00", draft=True,
    )
    loaded = loaded_entry(tmp_path, result)
    assert str(loaded.latest.version) == "1.02.00"
    assert loaded.latest.blobs == ()
    assert "no declared PID matches" in result.messages_text


def test_an_unwritable_report_never_costs_the_entry(tmp_path):
    """The entry and every message exist only in memory until run_contribute
    returns, so raising here threw away the whole run's output -- after a
    download, an unpack and possibly a successful draft -- and replaced it
    with one bare errno. ENOSPC right after unpacking a large tree is the
    realistic trigger."""
    payload = b"fake exe"
    blocker = tmp_path / f"contribute-15320f1e-{hashlib.sha256(payload).hexdigest()}.md"
    blocker.mkdir()  # write_text onto a directory raises IsADirectoryError

    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "Something.dll").write_bytes(b"dll")

    result = run_contribute(
        devices=[device(0x0F1E)], index=empty_index(tmp_path),
        selector="1532:0f1e", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version="1.02.00", draft=False,
        read_version=read_ok, cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(payload), unpack=unpack,
    )
    assert result.report_path is None
    assert loaded_entry(tmp_path, result).latest.sha256 == (
        hashlib.sha256(payload).hexdigest()
    )
    assert "1.00.00" in result.messages_text  # the proof survived too
    (warning,) = result.warnings
    assert "report could not be written" in warning
    assert "entry below is unaffected" in warning


def test_a_hostile_device_name_round_trips_through_the_emitter(tmp_path):
    """The USB product string is attacker-controlled and lands in YAML. A name
    that closes the document and opens a new one must come back as itself, not
    as structure."""
    hostile = "Razer\n---\ndevices: []\n"
    result = run_contribute(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=hostile, updater_url=None, updater_version=None, draft=False,
        read_version=read_ok, cache_dir=tmp_path,
    )
    check = tmp_path / "hostile.yaml"
    check.write_text("schema_version: 1\ndevices:\n" + result.entry_yaml)
    loaded = Index.load(check)
    assert len(loaded.devices) == 1          # the injected document did not take
    assert loaded.devices[0].name == hostile


def test_an_unparseable_updater_version_refuses(tmp_path):
    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "Something.dll").write_bytes(b"dll")

    with pytest.raises(ContributeError) as excinfo:
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url="https://example.invalid/u.exe",
            updater_version="v1.2-beta", draft=False,
            read_version=read_ok, cache_dir=tmp_path,
            opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
        )
    assert "v1.2-beta" in str(excinfo.value)


def test_an_unparseable_updater_version_refuses_before_downloading(tmp_path):
    """A malformed flag is an invocation error, not something to learn after
    pulling 40 MB off Razer's CDN."""
    def opener(url):
        raise AssertionError("must not download for an invocation that cannot succeed")

    with pytest.raises(ContributeError):
        run_contribute(
            devices=[device()], index=empty_index(tmp_path),
            selector="1532:aaaa", driver="standard", transaction_id=0x1F,
            name=None, updater_url="https://example.invalid/u.exe",
            updater_version="v1.2-beta", draft=False,
            read_version=read_ok, cache_dir=tmp_path, opener=opener,
        )


# --- extraction directories are keyed by content ---------------------------


def test_two_updaters_do_not_share_one_extraction_directory(tmp_path):
    """`7z x -y -o<dest>` merges into an existing tree rather than replacing it.

    Keyed by usb_id, a second `contribute` run against a different updater
    would inventory -- and draft from -- the first updater's leftovers. Same
    bug Task 8 fixed in `index verify`; the fix is the same, key on content.

    The report name has the same problem for the same reason: a timestamp to
    the second is not unique, so two runs in one second overwrote each other
    and the contributor attached a report describing the other updater.
    """
    def unpack_named(marker):
        def unpack(exe_path, dest_dir, runner=None):
            (dest_dir / marker).write_bytes(b"x")
        return unpack

    common = dict(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version="1.02.00", draft=False,
        read_version=read_ok, cache_dir=tmp_path,
    )
    first = run_contribute(
        **common, opener=lambda url: io.BytesIO(b"first exe"),
        unpack=unpack_named("First.dll"),
    )
    second = run_contribute(
        **common, opener=lambda url: io.BytesIO(b"second exe"),
        unpack=unpack_named("Second.dll"),
    )
    assert first.report_path != second.report_path
    assert "First.dll" in first.report_path.read_text()
    report = second.report_path.read_text()
    assert "Second.dll" in report
    assert "First.dll" not in report


def test_re_running_against_the_same_updater_reuses_its_directory(tmp_path):
    """Content-addressing must not mean re-unpacking on every run."""
    seen = []

    def unpack(exe_path, dest_dir, runner=None):
        seen.append(dest_dir)
        (dest_dir / "Something.dll").write_bytes(b"dll")

    common = dict(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version="1.02.00", draft=False,
        read_version=read_ok, cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
    )
    run_contribute(**common)
    run_contribute(**common)
    assert seen[0] == seen[1]


# --- drafting --------------------------------------------------------------


def test_drafted_blobs_report_their_byte_length_and_the_role_placeholder(tmp_path):
    result = _run_with_resources(
        tmp_path, {"DeviceUpdater.resources": family(pid="02A2")}, draft=True,
    )
    loaded = loaded_entry(tmp_path, result)
    (blob,) = loaded.latest.blobs
    assert blob.sha256 == hashlib.sha256(b"\x01\x02\x03\x04").hexdigest()
    assert blob.role == "device"
    text = result.messages_text
    assert "4 bytes" in text          # cheapest sanity check a reviewer has
    assert blob.sha256 in text
    assert "rename" in text           # 'device' is a placeholder, not a bug
    # The reviewer reads devices.yaml, not this terminal, so the warning has
    # to travel in the entry itself too.
    assert "DRAFT" in loaded.notes


def test_a_draft_refusal_is_prose_and_the_entry_is_still_emitted(tmp_path):
    """A refusal to draft is not a refusal to contribute: the provenance tier
    is still a complete, useful entry."""
    result = _run_with_resources(
        tmp_path,
        {"DeviceUpdater.resources": family(pid="02A2", **{"BLVER2": "1.0"})},
        draft=True,
    )
    loaded = loaded_entry(tmp_path, result)
    assert loaded.latest.blobs == ()
    assert "draft refused" in result.messages_text
    assert "BLVER2" in result.messages_text  # the drafter's own reason, verbatim
    assert "DRAFT" not in loaded.notes


def test_an_unknown_updater_family_refuses_to_draft_but_still_inventories(tmp_path):
    result = _run_with_resources(
        tmp_path, {"Other.resources": {"Unrelated": "x"}},
        draft=True, updater_version="1.02.00",
    )
    assert loaded_entry(tmp_path, result).latest.blobs == ()
    assert "draft refused" in result.messages_text
    assert "Other.resources" in result.report_path.read_text()


def test_two_resources_files_claiming_the_device_refuse_to_draft(tmp_path):
    """Not a shape any examined updater has -- every cached real one ships a
    single `.resources` -- which is exactly why razerfw refuses rather than
    picks. Whichever table it drafted from would be decided by filename
    ordering rather than by anything the updater states, and a blob entry is a
    write authorization. This guards an unfamiliar layout, and the cost of the
    refusal is one flag the contributor did not have to pass anyway.

    (An earlier version of this docstring claimed the DeathAdder's updater
    carries a sibling BLE table. It does not: its `Mouse*` BLE keys live in
    the same file, that table declares no `DeviceNum`, and `parse_family`
    refuses it, so it can never be a second match. Determinism is the whole
    argument here; nothing rests on a transport claim.)"""
    result = _run_with_resources(
        tmp_path,
        {
            "A.resources": family(pid="02A2"),
            "B.resources": family(pid="02A2", n=1, device_num=1),
        },
        draft=True,
    )
    assert loaded_entry(tmp_path, result).latest.blobs == ()
    assert "draft refused" in result.messages_text
    assert "A.resources" in result.messages_text
    assert "B.resources" in result.messages_text


def test_two_disagreeing_resources_files_will_not_pick_a_version(tmp_path):
    with pytest.raises(ContributeError) as excinfo:
        _run_with_resources(
            tmp_path,
            {
                "A.resources": family(pid="02A2"),
                "B.resources": family(
                    pid="02A2", n=1, device_num=1, **{"DevFWVer1": "3.00.00"}
                ),
            },
        )
    assert "--updater-version" in str(excinfo.value)


def test_a_corrupt_resources_file_does_not_stop_the_good_one(tmp_path):
    def unpack(exe_path, dest_dir, runner=None):
        (dest_dir / "bad.resources").write_bytes(b"\xce\xca\xef\xbe" + b"\x00" * 8)
        write_resources(dest_dir / "DeviceUpdater.resources", family(pid="02A2"))

    result = run_contribute(
        devices=[device(0x02A2)], index=empty_index(tmp_path),
        selector="1532:02a2", driver="standard", transaction_id=0x1F,
        name=None, updater_url="https://example.invalid/u.exe",
        updater_version=None, draft=True,
        read_version=read_ok, cache_dir=tmp_path,
        opener=lambda url: io.BytesIO(b"fake exe"), unpack=unpack,
    )
    assert len(loaded_entry(tmp_path, result).latest.blobs) == 1


# --- naming ----------------------------------------------------------------


def test_the_name_override_wins_over_the_usb_product_string(tmp_path):
    result = run_contribute(
        devices=[device()], index=empty_index(tmp_path),
        selector="1532:aaaa", driver="standard", transaction_id=0x1F,
        name="Razer Ornata V4", updater_url=None, updater_version=None,
        draft=False, read_version=read_ok, cache_dir=tmp_path,
    )
    assert loaded_entry(tmp_path, result).name == "Razer Ornata V4"
