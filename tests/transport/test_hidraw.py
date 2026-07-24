import pytest

from razerfw.transport.base import TransportError
from razerfw.transport.hidraw import BUFFER_SIZE, HidrawTransport, _ioc, hidiocgfeature, hidiocsfeature


def test_ioc_packs_fields():
    # dir=3 (READ|WRITE), type='H', nr=0x06, size=91
    assert _ioc(3, ord("H"), 0x06, 91) == (3 << 30) | (91 << 16) | (ord("H") << 8) | 0x06


def test_set_feature_ioctl_number():
    assert hidiocsfeature(91) == _ioc(3, ord("H"), 0x06, 91)


def test_get_feature_ioctl_number():
    assert hidiocgfeature(91) == _ioc(3, ord("H"), 0x07, 91)


def test_buffer_is_report_plus_report_id_byte():
    assert BUFFER_SIZE == 91


def test_opening_missing_device_raises_transport_error(tmp_path):
    with pytest.raises(TransportError, match="cannot open"):
        HidrawTransport(tmp_path / "hidraw404")
