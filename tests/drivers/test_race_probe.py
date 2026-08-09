import pytest

from razerfw.drivers import race_probe
from razerfw.transport import race_frame as rf


class FakeRaceTransport:
    """Stands in for RaceTransport: records sends, replays a canned reply."""

    def __init__(self, reply=None, replies=None):
        self.sent = []
        self._replies = list(replies) if replies is not None else None
        self._reply = reply
        self.closed = False

    def send(self, report):
        rf.assert_allowed(report)  # mirror the real transport's guard
        self.sent.append(report)

    def read_reply(self, *, is_complete, timeout_s=2.0, interval_s=0.05):
        if self._replies is not None:
            reply = self._replies.pop(0)
        else:
            reply = self._reply
        if reply is None:
            from razerfw.transport.base import TransportError

            raise TransportError("no reply")
        if not is_complete(reply):
            from razerfw.transport.base import TransportError

            raise TransportError("reply not complete")
        return reply

    def close(self):
        self.closed = True


def test_probe_role_agent_returns_ascii_version():
    reply = rf.build_reply(status=0x00, role=0x00, data=b"1.3.3")
    t = FakeRaceTransport(reply=reply)
    result = race_probe.probe_role(t, rf.ROLE_AGENT)
    assert result.ok is True
    assert result.role == 0x00
    assert result.text == "1.3.3"
    # The sent report is the agent version read.
    assert t.sent == [rf.build_version_read_report(rf.ROLE_AGENT)]


def test_probe_role_partner_sends_role_byte_01():
    reply = rf.build_reply(status=0x00, role=0x01, data=b"2.0.1")
    t = FakeRaceTransport(reply=reply)
    result = race_probe.probe_role(t, rf.ROLE_PARTNER)
    assert result.ok is True
    assert result.text == "2.0.1"
    assert t.sent[0][9] == 0x01  # payload role byte


def test_probe_role_nonzero_status_is_failed_result_not_raised():
    reply = rf.build_reply(status=0x03, role=0x00, data=b"")
    t = FakeRaceTransport(reply=reply)
    result = race_probe.probe_role(t, rf.ROLE_AGENT)
    assert result.ok is False
    assert result.status == 0x03
    assert result.error is not None


def test_probe_role_transport_failure_is_captured():
    t = FakeRaceTransport(reply=None)  # read_reply raises
    result = race_probe.probe_role(t, rf.ROLE_AGENT)
    assert result.ok is False
    assert result.error is not None
    assert "reply" in result.error.lower() or "no reply" in result.error.lower()


def test_probe_device_headset_probes_both_roles():
    replies = [
        rf.build_reply(status=0x00, role=0x00, data=b"1.3.3"),
        rf.build_reply(status=0x00, role=0x01, data=b"1.3.3"),
    ]
    t = FakeRaceTransport(replies=replies)
    results = race_probe.probe_device(t, product_id=0x0576)
    assert [r.role for r in results] == [rf.ROLE_AGENT, rf.ROLE_PARTNER]
    assert all(r.ok for r in results)


def test_probe_device_dongle_probes_agent_only():
    t = FakeRaceTransport(reply=rf.build_reply(status=0x00, role=0x00, data=b"9.9"))
    results = race_probe.probe_device(t, product_id=0x0577)
    assert [r.role for r in results] == [rf.ROLE_AGENT]


def test_probe_device_one_role_failure_does_not_suppress_the_other():
    replies = [
        None,  # agent read raises
        rf.build_reply(status=0x00, role=0x01, data=b"1.3.3"),
    ]
    t = FakeRaceTransport(replies=replies)
    results = race_probe.probe_device(t, product_id=0x0576)
    assert results[0].ok is False
    assert results[1].ok is True
    assert results[1].text == "1.3.3"
