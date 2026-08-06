import pytest

from razerfw.core.version import Version
from razerfw.drivers.base import RazerDriver
from razerfw.transport.base import FakeTransport


class StubDriver(RazerDriver):
    def read_version(self) -> Version:
        return Version.parse("1.00")


def make():
    return StubDriver(FakeTransport(responses=[]))


def test_subclass_must_implement_read_version():
    with pytest.raises(TypeError, match="read_version"):
        RazerDriver(FakeTransport(responses=[]))  # abstract


def test_default_transaction_id_is_0xff():
    assert RazerDriver.transaction_id == 0xFF


def test_driver_holds_its_transport():
    transport = FakeTransport(responses=[])
    assert StubDriver(transport).transport is transport


def test_instance_falls_back_to_the_class_transaction_id():
    assert StubDriver(FakeTransport()).transaction_id == StubDriver.transaction_id


def test_instance_transaction_id_overrides_the_class_default():
    driver = StubDriver(FakeTransport(), 0x1F)
    assert driver.transaction_id == 0x1F
    assert StubDriver.transaction_id == 0xFF  # the class default is not mutated


def test_transaction_id_zero_is_an_override_not_an_absent_value():
    # 0x00 is falsy; the constructor must test against None, not truthiness
    assert StubDriver(FakeTransport(), 0x00).transaction_id == 0x00


@pytest.mark.parametrize("method,args", [
    ("enter_bootloader", ()),
    ("flash", (b"", lambda done, total: None)),
    ("verify", (b"",)),
    ("reset", ()),
])
def test_flashing_methods_are_not_implemented_in_phase_1(method, args):
    """Phase 1 ships no flashing code. If this test starts failing, someone
    implemented flashing outside its phase."""
    with pytest.raises(NotImplementedError, match="phase 3"):
        getattr(make(), method)(*args)
