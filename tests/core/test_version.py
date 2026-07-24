import pytest

from razerfw.core.version import Version


def test_parses_dotted_numeric():
    v = Version.parse("1.02.00")
    assert v is not None
    assert v.components == (1, 2, 0)


def test_str_returns_original_text():
    assert str(Version.parse("1.02.00")) == "1.02.00"


def test_unparseable_returns_none():
    assert Version.parse("") is None
    assert Version.parse("nonsense") is None
    assert Version.parse("1.x.0") is None


def test_compares_component_wise_not_lexically():
    # Lexical comparison would wrongly say "1.10" < "1.9"
    assert Version.parse("1.9") < Version.parse("1.10")


def test_missing_components_treated_as_zero():
    assert Version.parse("1.2") == Version.parse("1.2.0")
    assert Version.parse("2") > Version.parse("1.9.9")


def test_equality_ignores_zero_padding_differences():
    assert Version.parse("1.02.00") == Version.parse("1.2.0")


@pytest.mark.parametrize("older,newer", [("1.0.0", "1.0.1"), ("1.0.9", "1.1.0"), ("0.9", "1.0")])
def test_ordering(older, newer):
    assert Version.parse(older) < Version.parse(newer)


def test_equal_versions_have_equal_hash():
    assert hash(Version.parse("1.2")) == hash(Version.parse("1.2.0")) == hash(Version.parse("1.2.0.0"))


def test_version_usable_as_set_member():
    assert len({Version.parse("1.2"), Version.parse("1.2.0")}) == 1


def test_version_usable_as_dict_key():
    lookup = {Version.parse("1.2.0"): "found"}
    assert lookup[Version.parse("1.2")] == "found"


def test_parse_none_returns_none():
    assert Version.parse(None) is None


def test_absurdly_long_input_returns_none_rather_than_raising():
    """parse() must never raise. Python's int() rejects >4300-digit strings."""
    assert Version.parse("9" * 5000) is None


def test_padded_renders_to_width():
    assert Version.parse("1.0").padded(3) == "1.0.0"
    assert Version.parse("1.0.0").padded(3) == "1.0.0"


def test_padded_does_not_truncate_longer_versions():
    assert Version.parse("1.2.3.4").padded(3) == "1.2.3.4"
