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


def test_update_without_dry_run_refuses(monkeypatch, capsys):
    from pathlib import Path
    from razerfw.cli import main as cli
    from razerfw.core.device import DetectedDevice

    monkeypatch.setattr(cli, "detect_devices", lambda: [
        DetectedDevice(0x1532, 0x0576, "Razer BlackShark", Path("/dev/hidraw6"))
    ])
    code = cli.main(["update"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert "--dry-run" in captured.out + captured.err
