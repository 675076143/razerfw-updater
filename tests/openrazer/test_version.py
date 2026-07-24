from razerfw.core.version import Version
from razerfw.openrazer.version import parse_openrazer_version


def test_strips_leading_v():
    assert parse_openrazer_version("v1.0") == Version.parse("1.0")


def test_accepts_uppercase_v():
    assert parse_openrazer_version("V2.5") == Version.parse("2.5")


def test_accepts_no_prefix():
    assert parse_openrazer_version("1.0") == Version.parse("1.0")


def test_unparseable_returns_none():
    assert parse_openrazer_version("garbage") is None
    assert parse_openrazer_version("") is None
