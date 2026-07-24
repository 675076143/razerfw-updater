import pytest

from importlib.resources import files

from razerfw.drivers.kraken import KrakenDriver
from razerfw.drivers.registry import UnknownDriverError, driver_for
from razerfw.index.schema import Index


def test_resolves_kraken_by_name():
    assert driver_for("kraken") is KrakenDriver


def test_unknown_driver_name_raises():
    with pytest.raises(UnknownDriverError, match="nosuchdriver"):
        driver_for("nosuchdriver")


def test_error_lists_available_drivers():
    with pytest.raises(UnknownDriverError, match="available drivers"):
        driver_for("nosuchdriver")


def test_every_shipped_driver_name_resolves():
    """Every `driver:` in the shipped index must map to a real driver, or `check`
    would raise UnknownDriverError at runtime instead of at test time. Catches a
    typo like `driver: krakn` in devices.yaml."""
    index = Index.load(files("razerfw.index").joinpath("devices.yaml"))
    for entry in index.devices:
        assert driver_for(entry.driver) is not None
