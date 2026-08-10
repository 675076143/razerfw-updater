import hashlib

import pytest

from razerfw.drivers import race_ladder_probe as ladder
from razerfw.transport import race_frame as rf
from razerfw.transport.base import TransportError


class FakeLadderTransport:
    """Answers each rung from canned bytes. inquiry=None simulates a cold reject."""

    def __init__(self, *, inquiry, hashing="real", version="1.3.3.0"):
        self._inquiry = inquiry          # bytes reply, or None -> TransportError
        self._hashing = hashing          # "real" | "constant"
        self._version = version
        self.sent = []

    def send(self, report):
        rf.assert_allowed(report)        # mirror the real transport's guard
        self.sent.append(report)

    def read_reply(self, *, is_complete, timeout_s=2.0, interval_s=0.05):
        last = self.sent[-1]
        race_id = rf.frame_race_id(last)
        if race_id == rf.RACE_VERSION_READ:
            role = last[9]
            reply = rf.build_reply(status=0, role=role, data=self._version.encode())
        elif race_id == rf.RACE_FOTA_INQUIRY:
            if self._inquiry is None:
                raise TransportError("no reply (cold rejection)")
            reply = self._inquiry
        elif race_id == rf.RACE_PARTITION_SHA256:
            addr = int.from_bytes(last[11:15], "little")
            length = int.from_bytes(last[15:19], "little")
            if self._hashing == "constant":
                digest = bytes(32)
            else:
                digest = hashlib.sha256(f"{addr}:{length}".encode()).digest()
            reply = rf.build_sha256_reply(address=addr, length=length, digest=digest)
        else:  # pragma: no cover - allowlist blocks anything else
            raise AssertionError(race_id)
        if not is_complete(reply):
            # Mirror the real transport: the bytes survive the failure.
            exc = TransportError("reply not complete")
            exc.last_report = reply
            raise exc
        return reply

    def close(self):
        pass


def _good_inquiry():
    return rf.build_inquiry_reply(
        status=0x00, byte1=0x02, storage_type=0x01,
        address=0x00002000, length=0x00040000,
    )


def test_ladder_threads_geometry_into_rung4():
    t = FakeLadderTransport(inquiry=_good_inquiry())
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung2.ok
    assert result.rung2.fields["storage_type"] == 0x01
    assert result.rung2.fields["address"] == 0x00002000
    # rung 4 sent its storage_type/address from rung 2, never a default 0.
    sha_sends = [s for s in t.sent if rf.frame_race_id(s) == rf.RACE_PARTITION_SHA256]
    assert sha_sends and sha_sends[0][9] == 0x01  # storage_type payload byte 0


@pytest.mark.parametrize("inquiry,hashing,note", [
    (None, "real", "transport error / poll deadline"),
    (rf.build_inquiry_reply(status=0x05, byte1=0, storage_type=0,
                            address=0, length=0), "real", "non-zero status"),
])
def test_rung2_failure_shapes_stop_the_ladder(inquiry, hashing, note):
    t = FakeLadderTransport(inquiry=inquiry, hashing=hashing)
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung2.ok is False, note
    assert result.rung4 is None, "rung 4 must not run after a failed rung 2"
    # No SHA-256 frame was ever emitted.
    assert not any(rf.frame_race_id(s) == rf.RACE_PARTITION_SHA256 for s in t.sent)


def test_rung2_no_event_frame_is_a_failure_shape():
    ack_only = bytes([rf.HID_REPLY_REPORT_ID, 7, 0x00]) + bytes.fromhex(
        "05 5B 03 00 00 1C 00".replace(" ", ""))
    ack_only += bytes(rf.REPORT_SIZE - len(ack_only))
    t = FakeLadderTransport(inquiry=ack_only)
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung2.ok is False
    assert result.rung2.frames  # the frame list is recorded even on failure
    assert [f.race_type for f in result.rung2.frames] == [0x5B]  # the Gap-35 shape
    assert result.rung4 is None


def test_ladder_never_sends_a_destructive_opcode():
    t = FakeLadderTransport(inquiry=_good_inquiry())
    ladder.run_ladder(t, product_id=0x0577)
    for s in t.sent:
        assert rf.frame_race_id(s) in rf.READ_ONLY_OPCODES


def test_rung4_determinism_and_discrimination_pass_for_a_real_hasher():
    t = FakeLadderTransport(inquiry=_good_inquiry(), hashing="real")
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung4.ok is True
    assert result.rung4.fields["determinism"] is True
    assert result.rung4.fields["discrimination"] is True


def test_rung2_0x5b_geometry_reply_proceeds_to_rung4():
    # docs/re/airoha-flash-protocol.md's opcode book: 0x1C00's confirmed resp is
    # 0x5B. Before the fix, run_inquiry rejected this exact shape and rung 4 --
    # the point of this cycle -- never ran. This is that regression, pinned.
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x02, storage_type=0x01,
        address=0x00002000, length=0x00040000, race_type=0x5B,
    )
    t = FakeLadderTransport(inquiry=reply)
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung2.ok is True
    assert result.rung4 is not None


def test_rung4_constant_digest_fails_discrimination():
    t = FakeLadderTransport(inquiry=_good_inquiry(), hashing="constant")
    result = ladder.run_ladder(t, product_id=0x0577)
    assert result.rung4.fields["determinism"] is True    # constant is stable...
    assert result.rung4.fields["discrimination"] is False  # ...but cannot discriminate
    assert result.rung4.ok is False
