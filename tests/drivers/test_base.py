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
