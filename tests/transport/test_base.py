import pytest

from razerfw.transport.base import FakeTransport, Transport, TransportError


def test_fake_transport_satisfies_transport_protocol():
    """FakeTransport must be a structural Transport, or drivers tested against it
    would pass while diverging from the real HidrawTransport interface."""
    assert isinstance(FakeTransport(responses=[]), Transport)


def test_records_sent_reports():
    transport = FakeTransport(responses=[bytes(90)])
    transport.send_feature_report(bytes(90))
    assert len(transport.sent) == 1


def test_returns_queued_responses_in_order():
    first, second = bytes([1]) + bytes(89), bytes([2]) + bytes(89)
    transport = FakeTransport(responses=[first, second])
    assert transport.get_feature_report() == first
    assert transport.get_feature_report() == second


def test_raises_when_responses_exhausted():
    transport = FakeTransport(responses=[])
    with pytest.raises(TransportError, match="no queued response"):
        transport.get_feature_report()


def test_context_manager_marks_closed():
    with FakeTransport(responses=[]) as transport:
        assert not transport.closed
    assert transport.closed
