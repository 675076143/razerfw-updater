from pathlib import Path

import pytest

from razerfw.cli.main import (
    EXIT_ATTENTION,
    EXIT_ERROR,
    EXIT_NO_DEVICES,
    EXIT_OK,
    EXIT_OUTDATED,
    format_table,
    main,
)
from razerfw.core.device import DetectedDevice
from razerfw.core.session import CheckResult, Status
from razerfw.core.version import Version


def result(status, current="1.02.00", latest="1.04.00"):
    return CheckResult(
        device=DetectedDevice(0x1532, 0x0576, "Razer Test Headset", Path("/dev/hidraw6")),
        entry=None,
        current=Version.parse(current) if current else None,
        latest=Version.parse(latest) if latest else None,
        status=status,
    )


def test_table_includes_device_name_and_versions():
    out = format_table([result(Status.OUTDATED)])
    assert "Razer Test Headset" in out
    # Rendered via str(Version), which is the raw vendor/device string
    # exactly as parsed -- "1.02.00"/"1.04.00" are shown unnormalized.
    assert "1.02.00" in out
    assert "1.04.00" in out
    assert "outdated" in out


def test_table_renders_missing_version_as_dash():
    out = format_table([result(Status.UNREADABLE, current=None)])
    assert "-" in out
    assert "unreadable" in out


def test_empty_results_says_no_devices():
    assert "No Razer devices found" in format_table([])


def test_exit_ok_when_all_current(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.UP_TO_DATE).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.UP_TO_DATE)])
    assert main(["check"]) == EXIT_OK


def test_exit_code_signals_outdated(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.OUTDATED).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.OUTDATED)])
    assert main(["check"]) == EXIT_OUTDATED


def test_exit_code_when_no_devices(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [])
    assert main(["check"]) == EXIT_NO_DEVICES


def test_exit_attention_when_unreadable(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.UNREADABLE).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.UNREADABLE, current=None)])
    assert main(["check"]) == EXIT_ATTENTION


def test_exit_attention_when_in_bootloader(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.IN_BOOTLOADER).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.IN_BOOTLOADER, current=None)])
    assert main(["check"]) == EXIT_ATTENTION


def test_bootloader_hint_prints_the_exact_recover_command(monkeypatch, capsys):
    """Under the strict selection rule, `recover` needs a selector whenever a
    second device is connected -- so the hint must be the exact command, not
    just the command name."""
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.IN_BOOTLOADER).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.IN_BOOTLOADER, current=None)])
    main(["check"])
    assert "razerfw recover /dev/hidraw6" in capsys.readouterr().err


def test_bootloader_hint_names_the_usbfs_node_not_the_shared_id(monkeypatch, capsys):
    """The real shape of a stranded device: no hidraw node, only usbfs.

    The hint used to print the bootloader USB id, which README.md and
    `core/select.py` both say is the wrong spelling for exactly this case --
    the Ornata and the DeathAdder receiver share bootloader PID `1532:110e`,
    so with two stranded devices the id matches both and `recover` refuses
    after telling the user to type it.
    """
    class _Usbfs:
        node = Path("/dev/bus/usb/001/013")

    stranded = CheckResult(
        device=DetectedDevice(0x1532, 0x110E, "Razer Device", None, usbfs=_Usbfs()),
        entry=None, current=None, latest=None, status=Status.IN_BOOTLOADER,
    )
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [stranded.device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [stranded])
    main(["check"])
    err = capsys.readouterr().err
    assert "razerfw recover /dev/bus/usb/001/013" in err
    assert "recover 1532:110e" not in err


def test_bootloader_hint_does_not_promise_a_recovery_that_may_refuse(monkeypatch, capsys):
    """`recover` refuses families with no reversed flash protocol, and `check`
    cannot know which family a stranded device belongs to.

    Bootloader PIDs are shared -- `1532:110e` is the Ornata's *and* the
    DeathAdder receiver's -- and only the bootloader's `identify` reply tells
    them apart, which is device I/O `check` is forbidden to do (constraint 5).
    The hint used to end "to re-drive it", i.e. a flat promise; on a `standard`
    or `kraken` device that promise is false, and the reader is someone whose
    device has stopped working.
    """
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.IN_BOOTLOADER).device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [result(Status.IN_BOOTLOADER, current=None)])
    main(["check"])
    err = capsys.readouterr().err
    assert "may be recoverable" in err
    assert "may refuse" in err
    assert "writes nothing" in err
    assert "to re-drive it" not in err


def test_outdated_outranks_unreadable_in_exit_code(monkeypatch):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.OUTDATED).device])
    monkeypatch.setattr(
        "razerfw.cli.main.run_check",
        lambda **_: [result(Status.OUTDATED), result(Status.UNREADABLE, current=None)],
    )
    assert main(["check"]) == EXIT_OUTDATED


def test_unexpected_error_becomes_clean_exit(monkeypatch, capsys):
    """An unexpected exception (which run_check deliberately lets propagate) must
    surface as a clean error exit, never a raw traceback dumped at the user."""
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [result(Status.OUTDATED).device])

    def boom(**_):
        raise RuntimeError("kaboom")

    monkeypatch.setattr("razerfw.cli.main.run_check", boom)
    assert main(["check"]) == EXIT_ERROR
    assert "kaboom" in capsys.readouterr().err


def test_extract_reports_when_no_firmware_known(monkeypatch, capsys):
    """Use a PID absent from the shipped index so this stays stable after Task 17
    lands a real firmware release for 1532:0576."""
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x0999, "Unknown Razer", Path("/dev/hidraw6"))
    ])
    code = cli.main(["extract"])
    assert code == cli.EXIT_ERROR
    assert "no firmware known" in capsys.readouterr().out


def test_table_shows_vendor_exact_version_strings():
    """LATEST displays Razer's exact version string, not a normalized form."""
    from razerfw.cli.main import format_table
    from razerfw.core.session import CheckResult, Status
    from razerfw.core.device import DetectedDevice
    from razerfw.core.version import Version
    from pathlib import Path

    result = CheckResult(
        device=DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev/hidraw6")),
        entry=None, current=Version.parse("1.0"), latest=Version.parse("1.02.00"),
        status=Status.OUTDATED,
    )
    table = format_table([result])
    assert "1.02.00" in table       # vendor-exact
    assert "1.2.0" not in table      # NOT normalized
    assert "1.0" in table            # the device's own reading, shown as-is


def _one_device(monkeypatch, product_id=0x02A2):
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, product_id, "Razer", Path("/dev/hidraw9"),
                       control_verified=True)
    ])
    monkeypatch.setattr("razerfw.openrazer.sysfs.battery_from_sysfs", lambda _d: None)


def test_update_is_a_dry_run_unless_confirmed(monkeypatch):
    """Safety invariant, at the CLI: there must be no way to enter a bootloader
    by *omitting* an argument. `--dry-run` used to be the flag here and
    `--confirm` the flag on `recover`; two commands that do nearly the same
    thing disagreeing about which way the default points is how muscle memory
    bricks a device."""
    from razerfw.cli.main import main

    _one_device(monkeypatch)
    called = []
    monkeypatch.setattr("razerfw.core.update.run_update",
                        lambda *a, **kw: called.append(kw) or _FakeUpdateResult())
    main(["update"])
    assert called and called[0]["confirm"] is False


def test_update_passes_confirm_through_and_warns(monkeypatch, capsys):
    from razerfw.cli.main import main

    _one_device(monkeypatch)
    called = []
    monkeypatch.setattr("razerfw.core.update.run_update",
                        lambda *a, **kw: called.append(kw) or _FakeUpdateResult())
    main(["update", "--confirm-flash"])
    assert called[0]["confirm"] is True
    assert "brick" in capsys.readouterr().out


def test_the_old_confirm_flag_is_rejected_and_names_its_replacement(monkeypatch, capsys):
    """Removed rather than aliased. A stale invocation from muscle memory or a
    copy-pasted note must fail loudly rather than erase something."""
    from razerfw.cli.main import main

    _one_device(monkeypatch)
    code = main(["update", "--confirm", "--allow-untested"])
    err = capsys.readouterr().err
    assert code != 0
    assert "--confirm-flash" in err
    assert "erases" in err.lower()


def _must_not_be_called(name):
    def raiser(*_a, **_kw):
        raise AssertionError(
            f"{name} must never be reached from an abbreviated confirm flag -- "
            "argparse (allow_abbrev=False) must reject it first. This stub is "
            "defense in depth: if the CLI's abbreviation guard ever regresses, "
            "this must fail loudly rather than let the test fall through to a "
            "real driver, a real lock file, or a real device."
        )

    return raiser


def test_confirm_flash_abbreviations_are_rejected_for_update(monkeypatch):
    """The literal `"--confirm"` check above does NOT close argparse's
    abbreviation matching -- `--conf`, `--c`, `--confirm-f` and `--confirm-`
    all resolve to `--confirm-flash` under argparse's default
    `allow_abbrev=True` without ever equaling the literal string the check
    looks for, so none of them would trip it. `allow_abbrev=False` on the
    `update` subparser is what actually closes this; without it every one of
    these would reach `run_update` with `confirm=True` instead of raising.

    `run_update` is stubbed to raise rather than left real: this test's job is
    to prove argparse stops the flag, not to additionally exercise (or, on a
    regression, actually run) the write path."""
    import pytest

    from razerfw.cli.main import main

    _one_device(monkeypatch)
    monkeypatch.setattr("razerfw.core.update.run_update", _must_not_be_called("run_update"))
    for flag in ("--conf", "--c", "--confirm-f", "--confirm-"):
        with pytest.raises(SystemExit):
            main(["update", flag])


def test_confirm_flash_abbreviations_are_rejected_for_recover(monkeypatch):
    """See test_confirm_flash_abbreviations_are_rejected_for_update -- same gap,
    same fix, `recover`'s parser. `run_recover` is stubbed for the same reason:
    without it, a regression here would fall through to the real
    `run_recover`, which calls the real `detect_devices()` by default."""
    import pytest

    from razerfw.cli.main import main

    monkeypatch.setattr("razerfw.core.recover.run_recover", _must_not_be_called("run_recover"))
    for flag in ("--conf", "--c", "--confirm-f", "--confirm-"):
        with pytest.raises(SystemExit):
            main(["recover", flag])


def test_confirm_bootloader_entry_abbreviations_are_rejected_for_roundtrip(monkeypatch):
    """Same hole, same fix, on the reversible-but-still-irreversible-if-stuck
    `roundtrip` flag: `--confirm-b`, `--confirm-bootloader` and `--c` must not
    resolve to `--confirm-bootloader-entry` by abbreviation. `run_roundtrip` is
    stubbed for the same reason as the two tests above -- a regression here
    would otherwise fall through to the real bootloader-entry path."""
    import pytest

    from razerfw.cli.main import main

    monkeypatch.setattr(
        "razerfw.core.roundtrip.run_roundtrip", _must_not_be_called("run_roundtrip")
    )
    for flag in ("--confirm-b", "--confirm-bootloader", "--c"):
        with pytest.raises(SystemExit):
            main(["roundtrip", flag])


def test_pause_in_bootloader_without_confirm_is_rejected(monkeypatch, capsys):
    """A dry run enters nothing, so `--pause-in-bootloader` alone would be
    pausing in a bootloader the device never entered. `run_roundtrip` is
    stubbed to raise -- this must be caught before the command ever runs, not
    merely produce a confusing dry-run log."""
    from razerfw.cli.main import main

    monkeypatch.setattr(
        "razerfw.core.roundtrip.run_roundtrip", _must_not_be_called("run_roundtrip")
    )
    code = main(["roundtrip", "--pause-in-bootloader"])
    err = capsys.readouterr().err
    assert code != 0
    assert "--confirm-bootloader-entry" in err


def test_pause_in_bootloader_reaches_run_roundtrip_with_confirm(monkeypatch):
    """With `--confirm-bootloader-entry` present too, the flag must actually
    reach `run_roundtrip` as a real (non-`None`) `pause` callable -- otherwise
    the CLI flag is wired to nothing."""
    from pathlib import Path

    from razerfw.cli.main import EXIT_OK, main
    from razerfw.core import roundtrip as roundtrip_module

    captured = {}

    def fake_run_roundtrip(**kwargs):
        captured.update(kwargs)
        return roundtrip_module.RoundTripResult(
            entered=True, returned=True, bootloader_usb_id="1532:110e",
            reported_pid=0x02A2, record_path=Path("/tmp/roundtrip.md"),
        )

    monkeypatch.setattr(roundtrip_module, "run_roundtrip", fake_run_roundtrip)
    code = main(["roundtrip", "--confirm-bootloader-entry", "--pause-in-bootloader"])
    assert code == EXIT_OK
    assert captured["pause"] is not None


def test_without_pause_in_bootloader_the_pause_kwarg_is_none(monkeypatch):
    """Regression guard alongside the test above: the flag being present must
    turn the pause on, and its absence must keep it off -- not always-on."""
    from pathlib import Path

    from razerfw.cli.main import EXIT_OK, main
    from razerfw.core import roundtrip as roundtrip_module

    captured = {}

    def fake_run_roundtrip(**kwargs):
        captured.update(kwargs)
        return roundtrip_module.RoundTripResult(
            entered=True, returned=True, bootloader_usb_id="1532:110e",
            reported_pid=0x02A2, record_path=Path("/tmp/roundtrip.md"),
        )

    monkeypatch.setattr(roundtrip_module, "run_roundtrip", fake_run_roundtrip)
    code = main(["roundtrip", "--confirm-bootloader-entry"])
    assert code == EXIT_OK
    assert captured["pause"] is None


def test_roundtrip_threads_the_selector_through(monkeypatch):
    from razerfw.core import roundtrip as roundtrip_module

    called = []
    monkeypatch.setattr(
        roundtrip_module, "run_roundtrip",
        lambda **kw: called.append(kw) or roundtrip_module.RoundTripResult(
            entered=False, returned=False, bootloader_usb_id=None,
            reported_pid=None, record_path=Path("/tmp/roundtrip.md"),
        ),
    )
    main(["roundtrip", "1532:02a2"])
    assert called and called[0]["selector"] == "1532:02a2"


def test_full_confirm_flags_still_work_with_allow_abbrev_false(monkeypatch):
    """Sanity check alongside the abbreviation-rejection tests: turning off
    abbreviation matching must not accidentally reject the correctly spelled
    flags too."""
    from pathlib import Path

    from razerfw.cli.main import main

    _one_device(monkeypatch)
    monkeypatch.setattr("razerfw.core.update.run_update",
                        lambda *a, **kw: _FakeUpdateResult())
    assert main(["update", "--confirm-flash", "--allow-untested"]) == EXIT_OK

    class R:
        flashed = True
        message = "done"
        reported_usb_id = "1532:02a2"
        record_path = None

    monkeypatch.setattr("razerfw.core.recover.run_recover", lambda **kw: R())
    assert main(["recover", "--confirm-flash"]) == EXIT_OK

    from razerfw.core import roundtrip as roundtrip_module

    monkeypatch.setattr(
        roundtrip_module, "run_roundtrip",
        lambda **kw: roundtrip_module.RoundTripResult(
            entered=True, returned=True, bootloader_usb_id="1532:110e",
            reported_pid=0x02A2, record_path=Path("/tmp/roundtrip.md"),
        ),
    )
    assert main(["roundtrip", "--confirm-bootloader-entry"]) == EXIT_OK


def test_confirm_flash_is_what_actually_writes(monkeypatch, capsys):
    from razerfw.cli.main import main

    _one_device(monkeypatch)
    monkeypatch.setattr("razerfw.core.update.run_update",
                        lambda *a, **kw: _FakeUpdateResult())
    main(["update", "--confirm-flash", "--allow-untested"])
    assert "--confirm-flash" not in capsys.readouterr().err


def test_recover_takes_the_same_flag(capsys):
    from razerfw.cli.main import main

    code = main(["recover", "--confirm", "--allow-untested"])
    err = capsys.readouterr().err
    assert code != 0
    assert "--confirm-flash" in err


def test_update_no_longer_accepts_dry_run(monkeypatch):
    """Dropped rather than accepted-and-ignored, so a script carrying the old
    flag fails loudly instead of quietly meaning something new. argparse exits
    non-zero, which is the safe direction: nothing is written."""
    import pytest

    from razerfw.cli.main import main

    _one_device(monkeypatch)
    with pytest.raises(SystemExit):
        main(["update", "--dry-run"])


def test_update_points_a_bootloader_mode_device_at_recover(monkeypatch, capsys):
    """A stranded device resolves to no index entry, so without this it would be
    told "no firmware known" -- the least useful thing to say to someone whose
    keyboard has stopped being a keyboard."""
    from razerfw.cli import main as cli

    _one_device(monkeypatch, product_id=0x110E)
    code = cli.main(["update"])
    out = "".join(capsys.readouterr())
    assert code == cli.EXIT_ATTENTION
    assert "recover" in out and "no firmware known" not in out


def test_a_lock_it_cannot_take_is_reported_not_raised(monkeypatch, capsys):
    """`/run/lock` is root-owned, so an unprivileged run that gets this far
    fails to create the lockfile. That must read as a refusal with a reason,
    not as a traceback -- and it must never fall through into a device."""
    from razerfw.cli import main as cli
    from razerfw.core import lock

    _one_device(monkeypatch)
    monkeypatch.setattr(lock, "DEFAULT_LOCK",
                        Path("/proc/definitely-not-writable/razerfw.lock"))
    code = cli.main(["update"])
    out = "".join(capsys.readouterr())
    assert code == cli.EXIT_ATTENTION
    assert "lock" in out and "Traceback" not in out


def test_update_reports_a_refusal_without_a_traceback(monkeypatch, capsys):
    from razerfw.cli.main import main
    from razerfw.core.update import UpdateError

    _one_device(monkeypatch)

    def boom(*_a, **_kw):
        raise UpdateError("this device is already in bootloader mode")

    monkeypatch.setattr("razerfw.core.update.run_update", boom)
    code = main(["update"])
    out = "".join(capsys.readouterr())
    assert code != 0
    assert "already in bootloader mode" in out
    assert "Traceback" not in out


class _FakeUpdateResult:
    blocks: list[str] = []
    flashed = False
    message = "dry run"
    record_path = None


def test_update_with_two_devices_and_no_selector_lists_the_candidates(monkeypatch, capsys):
    """The strict rule, surfaced by the CLI: the refusal must list every
    candidate in a copy-pasteable form, via core/select.py's single wording."""
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x02A2, "Razer Ornata V3 X", Path("/dev/hidraw9")),
        DetectedDevice(0x1532, 0x0577, "BlackShark V3 Pro", Path("/dev/hidraw6")),
    ])
    code = cli.main(["update"])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert "1532:02a2" in err and "1532:0577" in err
    assert "/dev/hidraw6" in err


def test_update_with_a_selector_picks_among_two_devices(monkeypatch):
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x02A2, "Razer Ornata V3 X", Path("/dev/hidraw9"),
                       control_verified=True),
        DetectedDevice(0x1532, 0x0577, "BlackShark V3 Pro", Path("/dev/hidraw6")),
    ])
    monkeypatch.setattr("razerfw.openrazer.sysfs.battery_from_sysfs", lambda _d: None)
    seen = []
    monkeypatch.setattr("razerfw.core.update.run_update",
                        lambda index, device, entry, **kw: seen.append(device) or _FakeUpdateResult())
    code = cli.main(["update", "1532:02a2"])
    assert code == cli.EXIT_OK
    assert seen and seen[0].usb_id == "1532:02a2"


def test_recover_on_an_unidentifiable_bootloader_refuses_clearly(monkeypatch, capsys):
    """A bootloader-mode device whose control interface was only guessed must be
    refused with a reason, not the misleading 'no firmware known' that plain
    update would give. Rewritten for phase 3b: recover no longer takes
    --dry-run (a dry run is the default) and finds the device itself."""
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(
        "razerfw.core.detect.detect_devices",
        lambda: [DetectedDevice(
            0x1532, 0x110D, "Razer Bootloader", Path("/dev/hidraw6"),
            control_verified=False,
        )],
    )
    code = cli.main(["recover"])
    combined = "".join(capsys.readouterr())
    assert code == cli.EXIT_ATTENTION
    assert "control interface" in combined
    assert "no firmware known" not in combined


# --- recover: the phase 3b command ---


def test_recover_requires_an_explicit_confirm_flag(monkeypatch, capsys):
    """`--dry-run` is the default posture. There must be no way to write by
    omitting an argument."""
    from razerfw.cli.main import main

    called = []
    monkeypatch.setattr("razerfw.core.recover.run_recover",
                        lambda **kw: called.append(kw))
    main(["recover"])
    assert called and called[0]["confirm"] is False


def test_recover_passes_confirm_through(monkeypatch):
    from razerfw.cli.main import main

    called = []

    class R:
        flashed = True
        message = "done"
        reported_usb_id = "1532:02a2"
        record_path = None

    def fake(**kw):
        called.append(kw)
        return R()

    monkeypatch.setattr("razerfw.core.recover.run_recover", fake)
    main(["recover", "--confirm-flash"])
    assert called[0]["confirm"] is True


def test_recover_threads_the_selector_through(monkeypatch):
    from razerfw.cli.main import main

    called = []

    class R:
        flashed = False
        message = "dry run"
        record_path = None

    monkeypatch.setattr("razerfw.core.recover.run_recover",
                        lambda **kw: called.append(kw) or R())
    main(["recover", "1532:110e"])
    assert called and called[0]["selector"] == "1532:110e"


def test_recover_without_a_selector_passes_none(monkeypatch):
    from razerfw.cli.main import main

    called = []

    class R:
        flashed = False
        message = "dry run"
        record_path = None

    monkeypatch.setattr("razerfw.core.recover.run_recover",
                        lambda **kw: called.append(kw) or R())
    main(["recover"])
    assert called and called[0]["selector"] is None


def test_recover_reports_a_refusal_without_a_traceback(monkeypatch, capsys):
    from razerfw.cli.main import main
    from razerfw.core.recover import RecoverError

    def boom(**_kw):
        raise RecoverError("1532:0576 is not in bootloader mode")

    monkeypatch.setattr("razerfw.core.recover.run_recover", boom)
    code = main(["recover"])
    out = capsys.readouterr()
    assert code != 0
    assert "1532:0576 is not in bootloader mode" in (out.out + out.err)
    assert "Traceback" not in (out.out + out.err)


# --- Item 2: the record path must be surfaced on every write-command outcome ---


def test_update_surfaces_the_record_path_on_success(monkeypatch, capsys):
    """`UpdateResult` used to have no `record_path` field at all, so `update`
    -- the natural entry point for a *first* real flash, since the device
    starts in application mode -- never told the operator where the
    observation record went, even on a clean flash."""
    from razerfw.cli.main import main

    _one_device(monkeypatch)

    class R:
        blocks: list[str] = []
        flashed = True
        message = "wrote 19736 bytes"
        record_path = Path("/tmp/flash-update-success.md")

    monkeypatch.setattr("razerfw.core.update.run_update", lambda *a, **kw: R())
    code = main(["update", "--confirm-flash", "--allow-untested"])
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "Observations: /tmp/flash-update-success.md" in out


def test_update_surfaces_the_record_path_on_a_failed_flash(monkeypatch, capsys):
    """A `FlashError`/`DriverError` raised out of `run_update` used to be
    caught only by `main()`'s generic top-level handler (`update`'s own
    `except` clause named only `UpdateError`/`LockError`), which prints just
    `error: {exc}` -- so on every failed flash the operator was never told
    where the record was, on exactly the run where it matters most."""
    from razerfw.cli.main import main
    from razerfw.core.flash import FlashError

    _one_device(monkeypatch)

    def boom(*_a, **_kw):
        exc = FlashError("verify mismatch at 0x00002000")
        exc.record_path = Path("/tmp/flash-update-failed.md")
        raise exc

    monkeypatch.setattr("razerfw.core.update.run_update", boom)
    code = main(["update", "--confirm-flash", "--allow-untested"])
    err = capsys.readouterr().err
    assert code == EXIT_ATTENTION
    assert "verify mismatch" in err
    assert "Observations: /tmp/flash-update-failed.md" in err


def test_recover_surfaces_the_record_path_on_a_failed_flash(monkeypatch, capsys):
    """Same gap as `update`'s, on `recover`'s own failure path: `_recover`'s
    `except` clause named only `RecoverError`/`LockError`, so a `FlashError`/
    `DriverError` fell through to `error: {exc}` with no record path."""
    from razerfw.cli.main import main
    from razerfw.core.flash import FlashError

    def boom(**_kw):
        exc = FlashError("the device stayed busy")
        exc.record_path = Path("/tmp/flash-recover-failed.md")
        raise exc

    monkeypatch.setattr("razerfw.core.recover.run_recover", boom)
    code = main(["recover", "--confirm-flash"])
    err = capsys.readouterr().err
    assert code == EXIT_ATTENTION
    assert "the device stayed busy" in err
    assert "Observations: /tmp/flash-recover-failed.md" in err


def test_a_failure_with_no_record_path_does_not_crash_the_cli(monkeypatch, capsys):
    """Most failures (a bad index entry, a locked device, a preflight refusal)
    happen before any `Recorder` exists at all -- the exception carries no
    `record_path` attribute in that case, and the CLI must not choke on the
    `getattr` or print a bogus 'Observations:' line for a record that was
    never opened."""
    from razerfw.cli.main import main
    from razerfw.drivers.base import DriverError

    _one_device(monkeypatch)

    def boom(*_a, **_kw):
        raise DriverError("the device never answered")

    monkeypatch.setattr("razerfw.core.update.run_update", boom)
    code = main(["update", "--confirm-flash", "--allow-untested"])
    err = capsys.readouterr().err
    assert code == EXIT_ATTENTION
    assert "the device never answered" in err
    assert "Observations" not in err


def test_an_unexpected_exception_with_a_record_path_still_surfaces_it(monkeypatch, capsys):
    """`core/recover.py` attaches `record_path` to *any* exception it re-raises
    from a failed write, not only `FlashError`/`DriverError` -- so a genuinely
    unexpected exception type from that path (a bug, not a modelled failure)
    must not lose the path by falling through `_update`'s
    `(FlashError, DriverError)` clause into `main()`'s generic top-level
    handler. That handler is the true backstop and must check for it too."""
    from razerfw.cli.main import main

    _one_device(monkeypatch)

    def boom(*_a, **_kw):
        exc = RuntimeError("something nobody modelled")
        exc.record_path = Path("/tmp/flash-unexpected.md")
        raise exc

    monkeypatch.setattr("razerfw.core.update.run_update", boom)
    code = main(["update", "--confirm-flash", "--allow-untested"])
    err = capsys.readouterr().err
    assert code == EXIT_ERROR
    assert "something nobody modelled" in err
    assert "Observations: /tmp/flash-unexpected.md" in err


def test_version_flag_prints_the_installed_version_and_exits_zero(capsys):
    """`--version` must identify the *build*, which is its whole reason to exist.

    A `startswith("razerfw ")` assertion is satisfied by the
    `razerfw (not installed)` fallback too, so it passes whether or not the flag
    does its job. Pin it to the distribution's real version instead."""
    from importlib.metadata import version as package_version

    installed = package_version("razerfw")

    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == f"razerfw {installed}"
    assert installed[0].isdigit()  # a version, not a placeholder


def test_version_flag_says_so_when_the_tree_is_not_installed(capsys, monkeypatch):
    """The fallback branch: a checkout with no distribution metadata.

    It must say it does not know the build rather than crash or invent one --
    and a bug report carrying this string is telling you the reporter ran from a
    source tree, which is itself the useful signal."""
    from importlib.metadata import PackageNotFoundError

    def missing(_name):
        raise PackageNotFoundError("razerfw")

    monkeypatch.setattr("razerfw.cli.main._package_version", missing)
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.strip() == "razerfw (not installed)"


@pytest.mark.parametrize("command", ["update", "recover", "roundtrip"])
def test_destructive_subcommand_help_carries_the_warning(command, capsys):
    """`--help` on a subcommand that touches hardware must warn there.

    The strong safety text used to live only in the module docstring (which is
    the *top-level* `--help`) and the README. Neither is on the path from
    typing `razerfw update --help` to pressing enter, which is exactly where a
    cautious user looks -- and that help printed a bare usage block.
    """
    with pytest.raises(SystemExit) as excinfo:
        main([command, "--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "WARNING" in out
    assert "brick" in out or "irreversible" in out


@pytest.mark.parametrize("command", ["update", "recover"])
def test_allow_untested_help_says_what_it_signs_you_up_for(command, capsys):
    """"permit an 'untested' index entry" described the mechanism and not the
    risk. The flag's whole meaning is "I accept being the first person ever to
    run this protocol against this hardware"; the help has to say so."""
    with pytest.raises(SystemExit):
        main([command, "--help"])
    out = capsys.readouterr().out
    assert "first person" in out
    assert "bricked device" in out


@pytest.mark.parametrize(
    "argv",
    [[], ["update"], ["recover"], ["roundtrip"], ["check"], ["extract"],
     ["index"], ["index", "verify"]],
)
def test_help_output_fits_a_standard_terminal(argv, capsys, monkeypatch):
    """Descriptions are printed verbatim (RawDescriptionHelpFormatter), so
    argparse will not rescue an over-long line the way it does for a reflowed
    one -- it just runs off an 80-column terminal. This pins the hand-wrapping
    that the formatter change made load-bearing."""
    import re

    monkeypatch.setenv("COLUMNS", "80")
    with pytest.raises(SystemExit):
        main([*argv, "--help"])
    # Python 3.14 colours argparse's help; the escape sequences occupy no
    # columns on a terminal, so measure what is actually rendered.
    for line in capsys.readouterr().out.splitlines():
        assert len(re.sub(r"\x1b\[[0-9;]*m", "", line)) <= 79, line


# --- `index verify` -----------------------------------------------------
#
# The seam every test below reaches for is `_network_findings`: it is the one
# function in this module that touches Razer's CDN, and nothing in the suite
# is allowed to. The clean-index test runs for real precisely because it does
# *not* pass `--network` -- schema validity is a pure parse of the shipped
# YAML.


def _finding(usb_id, message, kind):
    from razerfw.index.verify import Finding

    return Finding(usb_id, message, kind)


def test_index_verify_reports_clean_index(capsys):
    assert main(["index", "verify"]) == EXIT_OK
    assert "0 finding" in capsys.readouterr().out


def test_index_verify_network_prints_findings(monkeypatch, capsys):
    from razerfw.index.verify import FindingKind

    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [_finding("1532:aaaa", "boom", FindingKind.MISMATCH)],
    )
    assert main(["index", "verify", "--network"]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "1532:aaaa" in out and "boom" in out


def test_index_verify_prints_each_findings_kind(monkeypatch, capsys):
    """The kind travels to the reader, not just to the exit code.

    Task 12's CI job has to tell "the contributor pinned a hash that is wrong"
    apart from "Razer's CDN had a bad minute" -- and a job that decides that by
    matching message substrings starts lying the moment the wording drifts.
    """
    from razerfw.index.verify import FindingKind

    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [_finding("1532:aaaa", "boom", FindingKind.UNAVAILABLE)],
    )
    assert main(["index", "verify", "--network"]) == EXIT_ERROR
    assert "unavailable" in capsys.readouterr().out


def test_index_verify_summary_counts_by_kind(monkeypatch, capsys):
    """"4 finding(s)" is not actionable in a CI comment; the breakdown is."""
    from razerfw.index.verify import FindingKind

    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [
            _finding("1532:aaaa", "a", FindingKind.MISMATCH),
            _finding("1532:bbbb", "b", FindingKind.MISMATCH),
            _finding("1532:cccc", "c", FindingKind.UNAVAILABLE),
            _finding("1532:dddd", "d", FindingKind.NOT_CHECKED),
        ],
    )
    assert main(["index", "verify", "--network"]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "4 finding(s)" in out
    assert "2 mismatch" in out
    assert "1 unavailable" in out
    assert "1 not_checked" in out


def test_index_verify_not_checked_alone_does_not_fail_the_run(monkeypatch, capsys):
    """NOT_CHECKED means nothing was examined, which is not a failed check.

    Exiting non-zero on it would make CI red for a blob no cached updater
    covers -- the oracle's own skip -- and teach contributors to ignore the
    job. The finding is still printed; it just is not a verdict.
    """
    from razerfw.index.verify import FindingKind

    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [_finding("1532:aaaa", "nothing to compare", FindingKind.NOT_CHECKED)],
    )
    assert main(["index", "verify", "--network"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "nothing to compare" in out
    assert "1 not_checked" in out


def test_index_verify_fails_when_a_mismatch_joins_the_not_checked(monkeypatch):
    """One real mismatch is a failure however many skips it arrives with."""
    from razerfw.index.verify import FindingKind

    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [
            _finding("1532:aaaa", "nothing to compare", FindingKind.NOT_CHECKED),
            _finding("1532:bbbb", "hash differs", FindingKind.MISMATCH),
        ],
    )
    assert main(["index", "verify", "--network"]) == EXIT_ERROR


def _ornata():
    return DetectedDevice(
        vendor_id=0x1532, product_id=0x02A2, name="Razer Ornata V3 X",
        hidraw_path=Path("/dev/hidraw9"),
    )


def test_index_verify_device_reads_the_selected_device(monkeypatch, capsys):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [_ornata()])
    monkeypatch.setattr(
        "razerfw.cli.main.read_version_over_hidraw",
        lambda device, entry: Version.parse("2.01.00"),
    )
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_OK
    assert "2.01.00" in capsys.readouterr().out


def test_index_verify_device_read_failure_is_a_finding(monkeypatch, capsys):
    from razerfw.drivers.base import DriverError

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [_ornata()])

    def read_fail(device, entry):
        raise DriverError("no reply")

    monkeypatch.setattr("razerfw.cli.main.read_version_over_hidraw", read_fail)
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_ERROR
    assert "no reply" in capsys.readouterr().out


def test_index_verify_device_read_failure_is_unavailable_not_a_mismatch(monkeypatch, capsys):
    """A device that did not answer is not evidence that a hash is wrong.

    MISMATCH means "the index disagrees with reality"; a silent device means
    we obtained no reading at all -- unplugged mid-run, asleep, or a node we
    may not open. Filing it as a mismatch would point the finger at the entry.
    """
    from razerfw.drivers.base import DriverError

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [_ornata()])

    def read_fail(device, entry):
        raise DriverError("no reply")

    monkeypatch.setattr("razerfw.cli.main.read_version_over_hidraw", read_fail)
    main(["index", "verify", "--device", "1532:02a2"])
    assert "1 unavailable" in capsys.readouterr().out


def test_index_verify_device_names_an_unknown_driver_as_a_mismatch(monkeypatch, capsys):
    """The entry names a driver that does not exist: deterministic, and the
    index's fault. Unlike a silent device, re-running will never help."""
    from razerfw.drivers.registry import UnknownDriverError

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [_ornata()])

    def read_fail(device, entry):
        raise UnknownDriverError("no driver 'nope'")

    monkeypatch.setattr("razerfw.cli.main.read_version_over_hidraw", read_fail)
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_ERROR
    assert "1 mismatch" in capsys.readouterr().out


def test_index_verify_device_without_a_hidraw_node_is_a_finding(monkeypatch, capsys):
    """A bootloader-mode device has no hidraw node, and `os.open(None)` raises
    TypeError -- which the top-level guard would render as a baffling
    `error: ...`. Say what is actually going on instead."""
    stranded = DetectedDevice(0x1532, 0x02A2, "Razer Ornata V3 X", None)
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [stranded])

    def never(device, entry):
        raise AssertionError("must not attempt a read without a node")

    monkeypatch.setattr("razerfw.cli.main.read_version_over_hidraw", never)
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_ERROR
    assert "hidraw" in capsys.readouterr().out


def test_index_verify_device_selection_failure_is_an_exit_code(monkeypatch, capsys):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [])
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_ERROR
    assert "error" in capsys.readouterr().err


def test_index_verify_device_not_in_the_index_is_an_exit_code(monkeypatch, capsys):
    unknown = DetectedDevice(0x1532, 0x0999, "Unknown Razer", Path("/dev/hidraw6"))
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [unknown])
    assert main(["index", "verify", "--device", "1532:0999"]) == EXIT_ERROR
    assert "not in the index" in capsys.readouterr().err


def _git_repo_with_index(tmp_path, yaml_text):
    """A throwaway repo whose HEAD carries `yaml_text` as devices.yaml.

    `--changed-since` reads the *old* index out of git while the new one comes
    from the installed package, so a real commit is the only honest fixture.
    """
    import subprocess

    index_path = tmp_path / "src" / "razerfw" / "index"
    index_path.mkdir(parents=True)
    (index_path / "devices.yaml").write_text(yaml_text)
    for command in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "t@example.invalid"],
        ["git", "config", "user.name", "T"],
        ["git", "add", "-A"],
        ["git", "commit", "-qm", "old index"],
    ):
        subprocess.run(command, cwd=tmp_path, check=True, capture_output=True)
    return tmp_path


def test_index_verify_changed_since_reports_what_differs(tmp_path, monkeypatch, capsys):
    from razerfw.cli.main import load_shipped_index

    shipped = load_shipped_index()
    monkeypatch.chdir(_git_repo_with_index(tmp_path, "schema_version: 1\ndevices: []\n"))
    assert main(["index", "verify", "--changed-since", "HEAD"]) == EXIT_OK
    out = capsys.readouterr().out
    # Every shipped entry is new relative to an empty index.
    assert f"{len(shipped.devices)} entries changed since HEAD" in out


def test_index_verify_changed_since_narrows_what_network_checks(tmp_path, monkeypatch):
    """The point of the flag: an unrelated PR must not touch Razer's CDN.

    HEAD here carries a byte-identical copy of the shipped index, so nothing
    changed and `_network_findings` must be handed nothing to download.
    """
    from importlib.resources import files

    from razerfw.cli.main import load_shipped_index

    shipped = files("razerfw.index").joinpath("devices.yaml").read_text()
    monkeypatch.chdir(_git_repo_with_index(tmp_path, shipped))
    checked = []

    def record(entries):
        checked.extend(entries)
        return []

    monkeypatch.setattr("razerfw.cli.main._network_findings", record)
    assert main(["index", "verify", "--network", "--changed-since", "HEAD"]) == EXIT_OK
    assert checked == []
    # ...and not because the index is empty.
    assert load_shipped_index().devices


def test_index_verify_changed_since_outside_a_git_repo_is_an_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["index", "verify", "--changed-since", "HEAD"]) == EXIT_ERROR
    assert "error" in capsys.readouterr().err


def test_index_verify_changed_since_an_unparseable_old_index_is_an_exit_code(
    tmp_path, monkeypatch, capsys
):
    """`Index.load` raises on the old YAML too, and a crash there would be a
    traceback thrown at a contributor whose *previous* commit was fine."""
    monkeypatch.chdir(_git_repo_with_index(tmp_path, "devices: [oh, dear\n"))
    assert main(["index", "verify", "--changed-since", "HEAD"]) == EXIT_ERROR
    assert "HEAD" in capsys.readouterr().err


def test_index_verify_empty_device_selector_is_not_silence(monkeypatch, capsys):
    """`--device ""` must not be read as "no --device at all".

    Under a truthiness test it was: the command reported `0 finding(s)` and
    exited 0 having read nothing, telling a user who explicitly asked for a
    device check that their device was fine.
    """
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [_ornata()])

    def never(device, entry):
        raise AssertionError("an empty selector must not select anything")

    monkeypatch.setattr("razerfw.cli.main.read_version_over_hidraw", never)
    assert main(["index", "verify", "--device", ""]) == EXIT_ERROR
    assert "no connected device matches ''" in capsys.readouterr().err


def test_index_verify_empty_changed_since_never_reaches_the_network(monkeypatch, capsys):
    """`--changed-since ""` must not widen to the whole index.

    Task 12 interpolates `origin/${{ github.base_ref }}`, and `base_ref` is
    empty outside a pull_request trigger. Under a truthiness test the flag
    that exists to keep CI off Razer's CDN became a full-index sweep that
    passes green. Nor may it be left for git to reject: `git show :path` is
    git's syntax for the *staging area* and exits 0, so an empty ref would
    quietly diff against whatever is staged.
    """
    def never(entries):
        raise AssertionError("an empty ref must not reach the CDN")

    monkeypatch.setattr("razerfw.cli.main._network_findings", never)
    assert main(["index", "verify", "--network", "--changed-since", ""]) == EXIT_ERROR
    assert "empty string" in capsys.readouterr().err


def test_index_verify_changed_since_hands_the_network_only_what_changed(
    tmp_path, monkeypatch
):
    """The narrowing must be exact, not merely non-empty.

    Asserting only that an unchanged index checks nothing leaves the
    over-broad direction -- the one that hammers Razer's CDN on every
    unrelated PR -- passing. HEAD here differs from the shipped index in one
    entry's pinned sha256, so exactly that entry may be downloaded.
    """
    from importlib.resources import files

    import yaml

    data = yaml.safe_load(files("razerfw.index").joinpath("devices.yaml").read_text())
    for entry in data["devices"]:
        if entry["usb_id"] == "1532:02a2":
            entry["firmware"][0]["sha256"] = "0" * 64
    monkeypatch.chdir(_git_repo_with_index(tmp_path, yaml.safe_dump(data)))

    checked = []

    def record(entries):
        checked.extend(entries)
        return []

    monkeypatch.setattr("razerfw.cli.main._network_findings", record)
    assert main(["index", "verify", "--network", "--changed-since", "HEAD"]) == EXIT_OK
    assert [entry.usb_id for entry in checked] == ["1532:02a2"]


def test_index_verify_changed_since_says_entry_in_the_singular(tmp_path, monkeypatch, capsys):
    from importlib.resources import files

    import yaml

    data = yaml.safe_load(files("razerfw.index").joinpath("devices.yaml").read_text())
    for entry in data["devices"]:
        if entry["usb_id"] == "1532:02a2":
            entry["firmware"][0]["sha256"] = "0" * 64
    monkeypatch.chdir(_git_repo_with_index(tmp_path, yaml.safe_dump(data)))

    assert main(["index", "verify", "--changed-since", "HEAD"]) == EXIT_OK
    assert "1 entry changed since HEAD" in capsys.readouterr().out


def test_index_verify_device_in_bootloader_mode_is_not_absent_from_the_index(
    monkeypatch, capsys
):
    """A stranded Ornata presents 1532:110e, which `resolve` never matches.

    Reporting that as "not in the index" is false -- the entry is right
    there, carrying that very id as its `bootloader_usb_id` -- and it is the
    least useful thing to say to someone whose keyboard has stopped being a
    keyboard. `check` already prints the way out; so must this.
    """
    class _Usbfs:
        node = Path("/dev/bus/usb/001/013")

    stranded = DetectedDevice(0x1532, 0x110E, "Razer Device", None, usbfs=_Usbfs())
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [stranded])
    assert main(["index", "verify", "--device", "1532:110e"]) == EXIT_ERROR
    captured = capsys.readouterr()
    assert "not in the index" not in captured.err
    assert "razerfw recover /dev/bus/usb/001/013" in captured.err
    # The same hint as `check`'s, so it carries the same caveat: `recover`
    # refuses families with no reversed flash protocol, and this call site
    # cannot tell which family a shared bootloader PID belongs to either.
    assert "may refuse" in captured.err
    assert "bootloader mode" in captured.out
    assert "1 unavailable" in captured.out


def test_index_verify_bootloader_device_still_runs_the_network_half(monkeypatch, capsys):
    """A fact about the device must not cancel the checks that do not need it."""
    from razerfw.index.verify import FindingKind

    stranded = DetectedDevice(0x1532, 0x110E, "Razer Device", None)
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [stranded])
    monkeypatch.setattr(
        "razerfw.cli.main._network_findings",
        lambda entries: [_finding("1532:aaaa", "boom", FindingKind.MISMATCH)],
    )
    assert main(["index", "verify", "--device", "1532:110e", "--network"]) == EXIT_ERROR
    out = capsys.readouterr().out
    assert "boom" in out
    assert "1 mismatch" in out and "1 unavailable" in out


def test_index_verify_does_not_claim_an_entry_count_it_did_not_check(monkeypatch, capsys):
    """Without --network no pass ran over the entries, so no count is claimed.

    `--device --changed-since HEAD` on an unchanged index used to print
    `0 finding(s) in 0 entries checked` directly under a successful live
    read -- a summary contradicting the line above it.
    """
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [_ornata()])
    monkeypatch.setattr(
        "razerfw.cli.main.read_version_over_hidraw",
        lambda device, entry: Version.parse("2.01.00"),
    )
    assert main(["index", "verify", "--device", "1532:02a2"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "0 finding(s)" in out
    assert "entries checked" not in out


def test_contribute_requires_device_flag(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["contribute", "--driver", "standard", "--transaction-id", "0x1f"])
    assert excinfo.value.code == 2  # argparse: --device is required


def test_contribute_prints_entry_yaml(monkeypatch, capsys):
    from razerfw.core.contribute import ContributeResult

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    monkeypatch.setattr(
        "razerfw.cli.main._run_contribute",
        lambda args, devices: ContributeResult(
            entry_yaml="  - name: Fake\n", report_path=None,
            messages=["verified: fake"],
        ),
    )
    assert main([
        "contribute", "--device", "1532:aaaa",
        "--driver", "standard", "--transaction-id", "0x1f",
    ]) == EXIT_OK
    out = capsys.readouterr().out
    assert "- name: Fake" in out
    assert "verified: fake" in out


def test_contribute_reports_no_devices_without_calling_the_core(monkeypatch, capsys):
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [])
    monkeypatch.setattr(
        "razerfw.cli.main._run_contribute",
        lambda args, devices: pytest.fail("must not run with no devices"),
    )
    assert main([
        "contribute", "--device", "1532:aaaa",
        "--driver", "standard", "--transaction-id", "0x1f",
    ]) == EXIT_NO_DEVICES


def test_contribute_refusal_is_a_message_not_a_traceback(monkeypatch, capsys):
    from razerfw.core.contribute import ContributeError

    def boom(args, devices):
        raise ContributeError("version read failed -- try another driver")

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    monkeypatch.setattr("razerfw.cli.main._run_contribute", boom)
    assert main([
        "contribute", "--device", "1532:aaaa",
        "--driver", "standard", "--transaction-id", "0x1f",
    ]) == EXIT_ERROR
    assert "try another driver" in capsys.readouterr().err


@pytest.mark.parametrize("bad", ["1f", "0x", "0xzz", "0x1ff", "31"])
def test_contribute_rejects_a_transaction_id_that_is_not_a_hex_byte(
    monkeypatch, capsys, bad
):
    """The 0x is required so the base is unambiguous -- the same rule
    `devices.yaml` enforces, and for the same reason: a bare '80' reads as
    0x80 or as decimal 80, and the wrong byte means the device never answers.
    The message has to teach that, since a first-time contributor is the only
    person who will ever see it."""
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    assert main([
        "contribute", "--device", "1532:aaaa",
        "--driver", "standard", "--transaction-id", bad,
    ]) == EXIT_ERROR
    err = capsys.readouterr().err
    assert "--transaction-id" in err
    assert "0x1f" in err  # shows the shape it wants


def test_contribute_writes_the_entry_to_a_file_when_asked(monkeypatch, capsys, tmp_path):
    from razerfw.core.contribute import ContributeResult

    out_path = tmp_path / "entry.yaml"
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    monkeypatch.setattr(
        "razerfw.cli.main._run_contribute",
        lambda args, devices: ContributeResult(
            entry_yaml="  - name: Fake\n", report_path=None, messages=[],
        ),
    )
    assert main([
        "contribute", "--device", "1532:aaaa", "--driver", "standard",
        "--transaction-id", "0x1f", "-o", str(out_path),
    ]) == EXIT_OK
    assert out_path.read_text() == "  - name: Fake\n"
    assert "  - name: Fake" not in capsys.readouterr().out


def test_contribute_points_at_the_report_and_the_next_step(monkeypatch, capsys, tmp_path):
    from razerfw.core.contribute import ContributeResult

    report = tmp_path / "report.md"
    report.write_text("# report")
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    monkeypatch.setattr(
        "razerfw.cli.main._run_contribute",
        lambda args, devices: ContributeResult(
            entry_yaml="  - name: Fake\n", report_path=report, messages=[],
        ),
    )
    assert main([
        "contribute", "--device", "1532:aaaa",
        "--driver", "standard", "--transaction-id", "0x1f",
    ]) == EXIT_OK
    out = capsys.readouterr().out
    assert str(report) in out
    assert "razerfw index verify" in out
    assert "trust: untested" in out


def test_contribute_passes_the_parsed_transaction_id_through(monkeypatch):
    """`--transaction-id 0x1f` must reach the core as the int 31, not '0x1f'."""
    from razerfw.core import contribute as contribute_module

    seen = {}

    def fake_run_contribute(**kwargs):
        seen.update(kwargs)
        return contribute_module.ContributeResult(
            entry_yaml="", report_path=None, messages=[],
        )

    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: ["dev"])
    monkeypatch.setattr(contribute_module, "run_contribute", fake_run_contribute)
    assert main([
        "contribute", "--device", "1532:aaaa", "--driver", "standard",
        "--transaction-id", "0xFF", "--updater-url", "https://example.invalid/u.exe",
        "--updater-version", "1.02.00", "--draft-blobs", "--name", "Thing",
    ]) == EXIT_OK
    assert seen["transaction_id"] == 0xFF
    assert seen["selector"] == "1532:aaaa"
    assert seen["driver"] == "standard"
    assert seen["name"] == "Thing"
    assert seen["updater_url"] == "https://example.invalid/u.exe"
    assert seen["updater_version"] == "1.02.00"
    assert seen["draft"] is True
    assert seen["devices"] == ["dev"]


def _fake_contribute(monkeypatch, **overrides):
    """Stub `_run_contribute` with a real, loadable entry."""
    from razerfw.core.contribute import ContributeResult
    from razerfw.index.emit import entry_to_yaml
    from razerfw.index.schema import IndexEntry, Trust

    entry_yaml = entry_to_yaml(IndexEntry(
        name="Razer Test Thing", usb_id="1532:aaaa", driver="standard",
        trust=Trust.UNTESTED, bootloader_usb_id=None, notes="contributed",
        firmware=(), transaction_id=0x1F,
    ))
    fields = dict(entry_yaml=entry_yaml, report_path=None, messages=["verified: fake"])
    fields.update(overrides)
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [object()])
    monkeypatch.setattr(
        "razerfw.cli.main._run_contribute",
        lambda args, devices: ContributeResult(**fields),
    )
    return fields["entry_yaml"]


def _contribute_argv(*extra):
    return [
        "contribute", "--device", "1532:aaaa", "--driver", "standard",
        "--transaction-id", "0x1f", *extra,
    ]


def test_contribute_stdout_appends_straight_into_devices_yaml(monkeypatch, capsys, tmp_path):
    """Everything on stdout is either the entry or a `# ` comment, so the whole
    stream concatenates onto devices.yaml and still loads. The prefixes are
    load-bearing -- one bare print() would break the affordance silently."""
    from razerfw.index.schema import Index

    _fake_contribute(monkeypatch, report_path=tmp_path / "report.md")
    assert main(_contribute_argv()) == EXIT_OK
    target = tmp_path / "devices.yaml"
    target.write_text("schema_version: 1\ndevices:\n" + capsys.readouterr().out)
    loaded = Index.load(target)
    assert [entry.usb_id for entry in loaded.devices] == ["1532:aaaa"]


def test_contribute_warnings_go_to_stderr_and_keep_the_exit_code(monkeypatch, capsys):
    """A report that could not be written did not stop the contribution, and
    it must not pollute the pipeable stdout either."""
    _fake_contribute(monkeypatch, warnings=["the inventory report could not be written"])
    assert main(_contribute_argv()) == EXIT_OK
    captured = capsys.readouterr()
    assert "contribute: the inventory report could not be written" in captured.err
    assert "inventory report" not in captured.out


def test_contribute_falls_back_to_stdout_when_the_output_path_is_unwritable(
    monkeypatch, capsys, tmp_path
):
    """`-o ~/entries/new.yaml` with no `entries/` is an ordinary typo, and it
    used to surface as `error: [Errno 2] ...` -- which reads as a razerfw bug
    -- while destroying the entry the run had just earned."""
    entry_yaml = _fake_contribute(monkeypatch)
    missing = tmp_path / "nope" / "entry.yaml"
    assert main(_contribute_argv("-o", str(missing))) == EXIT_OK
    captured = capsys.readouterr()
    assert "contribute: could not write the entry to" in captured.err
    assert "nothing has been lost" in captured.err
    assert entry_yaml in captured.out
    assert "razerfw index verify" in captured.out  # the next steps still print


def test_contribute_says_when_the_output_file_was_overwritten(monkeypatch, capsys, tmp_path):
    entry_yaml = _fake_contribute(monkeypatch)
    out_path = tmp_path / "entry.yaml"
    out_path.write_text("an earlier run's entry\n")
    assert main(_contribute_argv("-o", str(out_path))) == EXIT_OK
    assert "overwrote the existing file" in capsys.readouterr().out
    assert out_path.read_text() == entry_yaml


def test_contribute_does_not_claim_an_overwrite_for_a_new_file(monkeypatch, capsys, tmp_path):
    _fake_contribute(monkeypatch)
    out_path = tmp_path / "fresh.yaml"
    assert main(_contribute_argv("-o", str(out_path))) == EXIT_OK
    out = capsys.readouterr().out
    assert f"# entry written to {out_path}\n" in out
    assert "overwrote" not in out


def test_check_hints_contribute_for_unknown_devices(monkeypatch, capsys):
    unknown = result(Status.UNKNOWN_DEVICE, current=None, latest=None)
    monkeypatch.setattr("razerfw.cli.main.detect_devices", lambda: [unknown.device])
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [unknown])
    main(["check"])
    err = capsys.readouterr().err
    assert "razerfw contribute" in err
    assert unknown.device.usb_id in err


def test_check_hints_contribute_for_every_unknown_device(monkeypatch, capsys):
    """Unlike the bootloader hint (first-only, because a shared bootloader PID
    makes a `recover` selector genuinely ambiguous across devices), each
    `contribute --device ... --driver ... --transaction-id ...` command is
    fully self-contained per device -- nothing makes naming more than one of
    them ambiguous, so the hint must not silently drop the second device."""
    first = result(Status.UNKNOWN_DEVICE, current=None, latest=None)
    second = CheckResult(
        device=DetectedDevice(0x1532, 0x0578, "Razer Test Mouse", Path("/dev/hidraw7")),
        entry=None, current=None, latest=None, status=Status.UNKNOWN_DEVICE,
    )
    monkeypatch.setattr(
        "razerfw.cli.main.detect_devices", lambda: [first.device, second.device]
    )
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: [first, second])
    main(["check"])
    err = capsys.readouterr().err
    assert first.device.usb_id in err
    assert second.device.usb_id in err
    assert err.count("razerfw contribute --device") == 2


def test_check_caps_unknown_device_hints_and_says_how_many_more(monkeypatch, capsys):
    """A machine with many unindexed devices should not get a wall of
    near-identical command lines -- cap the individual hints and summarize
    the rest."""
    results = [
        CheckResult(
            device=DetectedDevice(0x1532, 0x0570 + i, f"Razer Test Device {i}", Path(f"/dev/hidraw{i}")),
            entry=None, current=None, latest=None, status=Status.UNKNOWN_DEVICE,
        )
        for i in range(7)
    ]
    monkeypatch.setattr(
        "razerfw.cli.main.detect_devices", lambda: [r.device for r in results]
    )
    monkeypatch.setattr("razerfw.cli.main.run_check", lambda **_: results)
    main(["check"])
    err = capsys.readouterr().err
    assert err.count("razerfw contribute --device") == 5
    assert "and 2 more" in err
