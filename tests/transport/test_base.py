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


def test_records_sent_output_reports():
    transport = FakeTransport(input_reports=[bytes(37)])
    transport.send_output_report(bytes([0x04, 0x20]))
    assert transport.sent_output == [bytes([0x04, 0x20])]


def test_replays_input_reports_in_order():
    first, second = bytes([1]) + bytes(36), bytes([2]) + bytes(36)
    transport = FakeTransport(input_reports=[first, second])
    assert transport.read_input_report(37, 1.0) == first
    assert transport.read_input_report(37, 1.0) == second


def test_read_input_report_raises_when_exhausted():
    transport = FakeTransport(input_reports=[])
    with pytest.raises(TransportError, match="no queued input report"):
        transport.read_input_report(37, 1.0)


def test_fake_transport_still_satisfies_transport_protocol_with_new_methods():
    assert isinstance(FakeTransport(), Transport)
