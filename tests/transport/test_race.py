import pytest

from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError
from razerfw.transport.race import RaceTransport, hidiocginput, hidiocsoutput


class FakeIoctl:
    """Records (request, buffer) calls; can be primed with GET_REPORT replies."""

    def __init__(self, input_replies=None, fail_on=None):
        self.calls = []
        self._input_replies = list(input_replies or [])
        self._fail_on = fail_on  # a request number to raise OSError on

    def __call__(self, fd, request, arg=None):
        self.calls.append((request, bytes(arg) if isinstance(arg, (bytes, bytearray)) else arg))
        if self._fail_on is not None and request == self._fail_on:
            raise OSError(5, "injected ioctl failure")
        # Emulate HIDIOCGINPUT filling the caller's buffer.
        if request == hidiocginput(rf.REPORT_SIZE) and isinstance(arg, bytearray):
            reply = self._input_replies.pop(0) if self._input_replies else bytes(rf.REPORT_SIZE)
            arg[: len(reply)] = reply
            return 0
        return 0


def make_transport(**kw):
    """Build a RaceTransport with all real I/O stubbed out."""
    descriptor = kw.pop("descriptor", None)
    if descriptor is None:
        # Minimal descriptor declaring report ID 0x06 as an Output report.
        descriptor = _descriptor_with_output_report_id(0x06)
    defaults = dict(
        ioctl=FakeIoctl(),
        opener=lambda path, flags: 7,  # fake fd
        closer=lambda fd: None,
        read_descriptor=lambda fd: descriptor,
        interrupt_out_present=lambda: False,
        sleep=lambda s: None,
        monotonic=_fake_clock(),
    )
    defaults.update(kw)
    return RaceTransport("/dev/hidraw2", **defaults)


def _fake_clock():
    t = [0.0]

    def now():
        t[0] += 0.01
        return t[0]

    return now


def _descriptor_with_output_report_id(report_id: int) -> bytes:
    # Usage Page (vendor 0xFF00), Report ID <id>, Report Size 8, Report Count 61,
    # Output. Enough for the gate's item walk.
    return bytes(
        [
            0x06, 0x00, 0xFF,  # Usage Page (0xFF00)
            0x85, report_id,   # Report ID
            0x75, 0x08,        # Report Size (8)
            0x95, 61,          # Report Count (61)
            0x91, 0x02,        # Output (Data,Var,Abs)
        ]
    )


def test_send_issues_hidiocsoutput_with_exact_bytes():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    report = rf.build_version_read_report(rf.ROLE_AGENT)
    t.send(report)
    # Last call is the SET_OUTPUT; find it.
    sets = [c for c in ioctl.calls if c[0] == hidiocsoutput(rf.REPORT_SIZE)]
    assert len(sets) == 1
    assert sets[0][1] == report


def test_send_ioctl_failure_raises_and_does_not_fall_back(monkeypatch):
    import os

    called = {"write": False}
    monkeypatch.setattr(os, "write", lambda *a, **k: called.__setitem__("write", True))
    ioctl = FakeIoctl(fail_on=hidiocsoutput(rf.REPORT_SIZE))
    t = make_transport(ioctl=ioctl)
    with pytest.raises(TransportError):
        t.send(rf.build_version_read_report(rf.ROLE_AGENT))
    assert called["write"] is False


def test_send_rechecks_opcode_before_any_ioctl():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    bad = bytearray(rf.build_version_read_report(rf.ROLE_AGENT))
    bad[7] = 0x08  # race_id -> 0x1C08
    with pytest.raises(rf.RaceFrameError):
        t.send(bytes(bad))
    assert not any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_endpoint_gate_refuses_interrupt_out_present():
    t = make_transport(interrupt_out_present=lambda: True)
    with pytest.raises(TransportError, match="interrupt OUT"):
        t.send(rf.build_version_read_report(rf.ROLE_AGENT))


def test_endpoint_gate_accepts_interrupt_in_only():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl, interrupt_out_present=lambda: False)
    t.send(rf.build_version_read_report(rf.ROLE_AGENT))
    assert any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_descriptor_gate_refuses_missing_report_id_06():
    desc = _descriptor_with_output_report_id(0x04)  # wrong report ID
    t = make_transport(descriptor=desc)
    with pytest.raises(TransportError, match="0x06"):
        t.send(rf.build_version_read_report(rf.ROLE_AGENT))


def test_descriptor_gate_accepts_report_id_06_output():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    t.send(rf.build_version_read_report(rf.ROLE_AGENT))
    assert any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_read_reply_polls_until_complete():
    good = rf.build_reply(status=0x00, role=0x00, data=b"1.3.3")
    # First poll empty, second poll the real reply.
    ioctl = FakeIoctl(input_replies=[bytes(rf.REPORT_SIZE), good])
    t = make_transport(ioctl=ioctl)
    out = t.read_reply(is_complete=rf.looks_like_version_reply,
                       timeout_s=2.0, interval_s=0.05)
    assert out == good
    gets = [c for c in ioctl.calls if c[0] == hidiocginput(rf.REPORT_SIZE)]
    assert len(gets) == 2


def test_read_reply_times_out_when_never_complete():
    ioctl = FakeIoctl(input_replies=[])  # always returns zeros
    t = make_transport(ioctl=ioctl)
    with pytest.raises(TransportError, match="within"):
        t.read_reply(is_complete=rf.looks_like_version_reply,
                     timeout_s=0.2, interval_s=0.05)


def test_read_reply_timeout_attaches_the_last_polled_report():
    # An ack-only reply (or any reply that never satisfies is_complete) must not
    # vanish on timeout -- the bytes are exactly what a Gap-35 hardware run needs
    # to record. The last polled report is attached to the raised TransportError.
    last_polled = rf.build_reply(status=0x00, role=0x00, data=b"x")
    # Every poll returns the same bytes so whichever poll trips the deadline,
    # the last polled report is the one under test.
    ioctl = FakeIoctl(input_replies=[last_polled] * 20)
    t = make_transport(ioctl=ioctl)
    with pytest.raises(TransportError) as excinfo:
        t.read_reply(is_complete=lambda _report: False,
                     timeout_s=0.05, interval_s=0.05)
    assert excinfo.value.last_report == last_polled


def test_send_wrong_length_raises():
    t = make_transport()
    with pytest.raises(TransportError):
        t.send(b"\x06\x07\x00")


def test_send_accepts_inquiry_report():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    t.send(rf.build_inquiry_report())
    assert any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_send_accepts_sha256_report():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    t.send(rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x2000, length=0x1000))
    assert any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_send_still_rejects_handcrafted_session_open():
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    bad = bytearray(rf.build_inquiry_report())
    bad[7], bad[8] = 0x08, 0x1C  # -> 0x1C08 session-open, must never reach an ioctl
    with pytest.raises(rf.RaceFrameError):
        t.send(bytes(bad))
    assert not any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_send_rejects_packed_frame_smuggling_session_open():
    # A report whose nbytes header claims to cover two RACE frames -- a
    # legitimate 0x1C07 request followed by a smuggled 0x1C08 session-open --
    # must never reach an ioctl call, even though its "first" opcode at the
    # fixed offset is the allowed one.
    ioctl = FakeIoctl()
    t = make_transport(ioctl=ioctl)
    report = (
        bytes([0x06, 0x0E, 0x00])
        + bytes.fromhex("055A0300071C00")  # frame 1: valid 0x1C07 request
        + bytes.fromhex("155A0300081C00")  # frame 2: smuggled 0x1C08 session-open
    )
    report += bytes(rf.REPORT_SIZE - len(report))
    with pytest.raises(rf.RaceFrameError):
        t.send(report)
    assert not any(c[0] == hidiocsoutput(rf.REPORT_SIZE) for c in ioctl.calls)


def test_close_is_idempotent():
    closed = []
    t = make_transport(closer=lambda fd: closed.append(fd))
    t.close()
    t.close()
    assert closed == [7]
