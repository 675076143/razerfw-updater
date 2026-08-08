from pathlib import Path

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


def test_recover_on_an_unidentifiable_bootloader_refuses_clearly(monkeypatch, capsys):
    """A bootloader-mode device whose control interface was only guessed must be
    refused with a reason, not the misleading 'no firmware known' that plain
    update would give. Rewritten for phase 3b: recover no longer takes
    --dry-run (a dry run is the default) and finds the device itself."""
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core import recover as recover_module
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(
        recover_module, "find_bootloader",
        lambda _devices: DetectedDevice(
            0x1532, 0x110D, "Razer Bootloader", Path("/dev/hidraw6"),
            control_verified=False,
        ),
    )
    monkeypatch.setattr("razerfw.core.detect.detect_devices", lambda: [])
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


def test_recover_reports_a_refusal_without_a_traceback(monkeypatch, capsys):
    from razerfw.cli.main import main
    from razerfw.core.recover import RecoverError

    def boom(**_kw):
        raise RecoverError("no device is in bootloader mode")

    monkeypatch.setattr("razerfw.core.recover.run_recover", boom)
    code = main(["recover"])
    out = capsys.readouterr()
    assert code != 0
    assert "no device is in bootloader mode" in (out.out + out.err)
    assert "Traceback" not in (out.out + out.err)
