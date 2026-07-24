from pathlib import Path

from razerfw.core.device import DetectedDevice
from razerfw.core.version import Version
from razerfw.openrazer.dbus import firmware_from_dbus

DEVICE = DetectedDevice(0x1532, 0x0576, "Razer", Path("/dev/hidraw6"))

GET_DEVICES_ONE = '{"type":"as","data":[["ABC123"]]}'
GET_DEVICES_TWO = '{"type":"as","data":[["ABC123","DEF456"]]}'
GET_DEVICES_NONE = '{"type":"as","data":[[]]}'
GET_FIRMWARE = '{"type":"s","data":["v1.0"]}'


def fake_runner(responses):
    """responses: dict mapping the D-Bus method name (last arg) -> stdout string."""
    def run(args):
        method = args[-1]
        if method not in responses:
            raise FileNotFoundError("unexpected call")
        return responses[method]
    return run


def test_reads_firmware_for_single_device():
    run = fake_runner({"getDevices": GET_DEVICES_ONE, "getFirmware": GET_FIRMWARE})
    assert firmware_from_dbus(DEVICE, run=run) == Version.parse("1.0")


def test_calls_getfirmware_on_the_reported_serial():
    calls = []
    def run(args):
        calls.append(args)
        return GET_DEVICES_ONE if args[-1] == "getDevices" else GET_FIRMWARE
    firmware_from_dbus(DEVICE, run=run)
    firmware_call = next(c for c in calls if c[-1] == "getFirmware")
    assert "/org/razer/device/ABC123" in firmware_call
    assert "razer.device.misc" in firmware_call


def test_ambiguous_multiple_devices_returns_none():
    run = fake_runner({"getDevices": GET_DEVICES_TWO, "getFirmware": GET_FIRMWARE})
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_no_devices_returns_none():
    run = fake_runner({"getDevices": GET_DEVICES_NONE})
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_busctl_missing_returns_none():
    def run(args):
        raise FileNotFoundError("busctl")
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_unparseable_json_returns_none():
    run = fake_runner({"getDevices": "not json"})
    assert firmware_from_dbus(DEVICE, run=run) is None


def test_unparseable_firmware_string_returns_none():
    run = fake_runner({"getDevices": GET_DEVICES_ONE, "getFirmware": '{"type":"s","data":["garbage"]}'})
    assert firmware_from_dbus(DEVICE, run=run) is None
