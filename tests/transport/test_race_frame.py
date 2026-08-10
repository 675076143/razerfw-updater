import pytest

from razerfw.transport import race_frame as rf


def test_rung1_golden_vector_role_agent():
    """The RE supplies a byte-exact oracle for the 0x1C07 version read."""
    report = rf.build_version_read_report(rf.ROLE_AGENT)
    expected = bytes.fromhex("0607000 5 5A 03 00 07 1C 00".replace(" ", "")) + bytes(52)
    assert report == expected
    assert len(report) == rf.REPORT_SIZE == 62


def test_partner_differs_only_in_final_payload_byte():
    agent = rf.build_version_read_report(rf.ROLE_AGENT)
    partner = rf.build_version_read_report(rf.ROLE_PARTNER)
    # Same header/frame; the only difference is the role payload byte at offset 9.
    assert agent[:9] == partner[:9]
    assert agent[9] == 0x00
    assert partner[9] == 0x01
    assert agent[10:] == partner[10:] == bytes(52)


def test_frame_race_id_reads_1c07_back():
    report = rf.build_version_read_report(rf.ROLE_AGENT)
    assert rf.frame_race_id(report) == 0x1C07


def test_allowlist_rejects_flash_opcodes_at_builder():
    for race_id in (0x0402, 0x0404, 0x1C02, 0x1C08, 0x1C0A, 0x1C06, 0x1C03):
        with pytest.raises(rf.RaceFrameError):
            rf.build_race_report(race_id, b"\x00")


def test_allowlist_builds_all_read_only_opcodes():
    # The allowlisted ids build; nothing else does.
    assert rf.build_race_report(0x1C07, b"\x00") == rf.build_version_read_report(0x00)
    assert rf.build_inquiry_report()
    assert rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x2000, length=0x1000
    )


def test_read_only_opcodes_is_exactly_the_three_read_ids():
    assert rf.READ_ONLY_OPCODES == frozenset({0x1C07, 0x1C00, 0x0431})


def test_0x0433_is_deliberately_absent_from_read_only():
    # Read-only in nature but unreadable in one report (its bitmap overflows);
    # shipping a builder for a reply we cannot parse would reintroduce the exact
    # silent-timeout confusion this ladder removes.
    assert 0x0433 not in rf.READ_ONLY_OPCODES


def test_read_only_and_destructive_are_disjoint():
    assert rf.READ_ONLY_OPCODES & rf.DESTRUCTIVE_OPCODES == frozenset()


def test_destructive_set_names_the_session_and_write_opcodes():
    assert rf.DESTRUCTIVE_OPCODES == frozenset(
        {0x1C08, 0x1C06, 0x0404, 0x0402, 0x1C02, 0x1C0A, 0x1C03}
    )


def test_inquiry_report_golden_vector():
    # Rung 2: RACE_FOTA_INQUIRY 0x1C00, payload [0x00], flash plane pt 0x15.
    report = rf.build_inquiry_report()
    expected = bytes.fromhex("060700155A0300001C00".replace(" ", "")) + bytes(52)
    assert report == expected
    assert len(report) == rf.REPORT_SIZE == 62
    assert rf.frame_race_id(report) == 0x1C00


def test_sha256_report_golden_vector_and_field_order():
    # Rung 4: [storage_type, role, addr u32 LE, len u32 LE], flash plane pt 0x15.
    report = rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x00002000, length=0x00001000
    )
    expected = bytes.fromhex(
        "06 10 00 15 5A 0C 00 31 04 01 00 00 20 00 00 00 10 00 00".replace(" ", "")
    ) + bytes(43)
    assert report == expected
    assert rf.frame_race_id(report) == 0x0431


def test_sha256_storage_type_is_required_no_default():
    # storage_type must be threaded from the rung-2 reply, never guessed.
    with pytest.raises(TypeError):
        rf.build_sha256_report(role=0x00, address=0x2000, length=0x1000)


def test_builder_accepts_all_three_read_ids():
    assert rf.build_race_report(0x1C07, b"\x00", packet_type=0x05)
    assert rf.build_race_report(0x1C00, b"\x00", packet_type=0x15)
    assert rf.build_race_report(0x0431, b"\x00" * 10, packet_type=0x15)


def test_builder_rejects_every_destructive_id():
    for race_id in sorted(rf.DESTRUCTIVE_OPCODES):
        with pytest.raises(rf.RaceFrameError):
            rf.build_race_report(race_id, b"\x00", packet_type=0x15)


def test_assert_allowed_accepts_reads_rejects_destructive():
    # The transport calls assert_allowed on every send; it must mirror the builder.
    rf.assert_allowed(rf.build_inquiry_report())
    rf.assert_allowed(rf.build_sha256_report(
        storage_type=0x01, role=0x00, address=0x2000, length=0x1000))
    bad = bytearray(rf.build_inquiry_report())
    bad[7], bad[8] = 0x08, 0x1C  # race_id -> 0x1C08 by hand, bypassing the builder
    with pytest.raises(rf.RaceFrameError):
        rf.assert_allowed(bytes(bad))


def test_assert_allowed_rejects_handcrafted_other_opcode():
    # A report carrying 0x1C08 in its frame must be rejected by the guard, so the
    # transport boundary is protected even if the builder is bypassed.
    good = bytearray(rf.build_version_read_report(rf.ROLE_AGENT))
    # race_id LE lives at report offset 7..8 (03 -> frame off 5..6): flip to 0x1C08.
    good[7] = 0x08
    with pytest.raises(rf.RaceFrameError):
        rf.assert_allowed(bytes(good))


def test_assert_allowed_rejects_a_packed_second_frame_smuggling_session_open():
    # A single report can legitimately carry more than one RACE frame -- that is
    # why _select_event_frame exists on the reply side. assert_allowed must not
    # trust the fixed-offset "first frame's" opcode alone: nbytes here (0x0E)
    # claims to cover BOTH frames, so a naive check that only reads offset 7..8
    # would wave through a smuggled 0x1C08 session-open packed right after a
    # legitimate 0x1C07 read.
    report = (
        bytes([0x06, 0x0E, 0x00])
        + bytes.fromhex("055A0300071C00")  # frame 1: valid 0x1C07 request
        + bytes.fromhex("155A0300081C00")  # frame 2: smuggled 0x1C08 session-open
    )
    report += bytes(rf.REPORT_SIZE - len(report))
    assert len(report) == rf.REPORT_SIZE
    with pytest.raises(rf.RaceFrameError):
        rf.assert_allowed(report)


def test_assert_allowed_rejects_nonzero_bytes_after_the_declared_frame():
    # nbytes correctly names only the first (legitimate) frame's length, but the
    # bytes after it -- which should be zero padding -- carry a second, smuggled
    # frame. The nbytes-vs-packet_len check alone would not catch this.
    report = bytearray(rf.build_version_read_report(rf.ROLE_AGENT))
    smuggled = bytes.fromhex("155A0300081C00")  # a 0x1C08 session-open frame
    report[10 : 10 + len(smuggled)] = smuggled
    assert len(report) == rf.REPORT_SIZE
    with pytest.raises(rf.RaceFrameError):
        rf.assert_allowed(bytes(report))


def test_assert_allowed_accepts_every_legitimate_builder_output():
    rf.assert_allowed(rf.build_version_read_report(rf.ROLE_AGENT))
    rf.assert_allowed(rf.build_version_read_report(rf.ROLE_PARTNER))
    rf.assert_allowed(rf.build_inquiry_report())
    rf.assert_allowed(
        rf.build_sha256_report(storage_type=0x01, role=0x00, address=0x2000, length=0x1000)
    )


def test_assert_allowed_rejects_reply_shaped_report():
    # A reply (report ID 0x07, race_type 0x5D) is not a request this transport
    # may send; assert_allowed must reject it, not just the reply parser.
    reply = rf.build_reply(status=0x00, role=0x00, data=b"1.3.3")
    with pytest.raises(rf.RaceFrameError):
        rf.assert_allowed(reply)


def test_single_report_only_payload_over_mtu_raises():
    # A frame body over 59 bytes cannot fit one report; must raise, not truncate.
    with pytest.raises(rf.RaceFrameError, match="single report"):
        rf.build_race_report(0x1C07, b"\x00" * 60)


def test_parse_version_reply_round_trip():
    reply = rf.build_reply(status=0x00, role=0x00, data=b"1.3.3")
    parsed = rf.parse_version_reply(reply)
    assert parsed.status == 0x00
    assert parsed.role == 0x00
    assert parsed.text == "1.3.3"
    assert parsed.data == b"1.3.3"


def test_parse_version_reply_nonzero_status_is_surfaced_not_raised():
    reply = rf.build_reply(status=0x05, role=0x00, data=b"")
    parsed = rf.parse_version_reply(reply)
    assert parsed.status == 0x05
    assert parsed.ok is False


def test_parse_version_reply_rejects_wrong_report_id():
    reply = bytearray(rf.build_reply(status=0x00, role=0x00, data=b"x"))
    reply[0] = 0x04
    with pytest.raises(rf.RaceFrameError):
        rf.parse_version_reply(bytes(reply))


def test_parse_version_reply_rejects_wrong_race_type():
    # Response must be an event/notification 0x5D, not an ordinary 0x5B.
    reply = bytearray(rf.build_reply(status=0x00, role=0x00, data=b"x"))
    # race_type sits at frame offset 1 -> report offset 4.
    reply[4] = 0x5B
    with pytest.raises(rf.RaceFrameError):
        rf.parse_version_reply(bytes(reply))


def test_parse_version_reply_rejects_wrong_race_id():
    reply = bytearray(rf.build_reply(status=0x00, role=0x00, data=b"x"))
    reply[7] = 0x08  # race_id low byte -> 0x1C08
    with pytest.raises(rf.RaceFrameError):
        rf.parse_version_reply(bytes(reply))


def test_parse_version_reply_rejects_truncated_wrapper():
    with pytest.raises(rf.RaceFrameError):
        rf.parse_version_reply(b"\x06\x02\x00")


def test_looks_like_version_reply_predicate():
    good = rf.build_reply(status=0x00, role=0x00, data=b"1.0")
    assert rf.looks_like_version_reply(good) is True
    assert rf.looks_like_version_reply(bytes(62)) is False


def test_tx_and_reply_report_ids_are_different():
    """TX is report ID 0x06; the reply comes back under 0x07, not 0x06.

    The RE only ever established the transmit side (`parseTxDataToPacket` emits
    `movb $0x6`) and never covered which report ID the device answers under. The
    BlackShark's own report descriptor settles it: on vendor usage page 0xFF13
    the collection declares report ID 0x06 as Output (61 data bytes) and report
    ID 0x07 as Input (61 data bytes). Asking for 0x06 on the input side matches
    nothing -- which is exactly how the first hardware probe failed, silently,
    as a 2 s timeout. Unifying these two constants reintroduces that bug.
    """
    assert rf.HID_REPORT_ID == 0x06
    assert rf.HID_REPLY_REPORT_ID == 0x07
    assert rf.build_version_read_report(rf.ROLE_AGENT)[0] == rf.HID_REPORT_ID
    assert rf.build_reply(status=0x00, role=0x00, data=b"1.0")[0] == rf.HID_REPLY_REPORT_ID


#: Verbatim reply reports captured from a BlackShark V3 Pro (1532:0576) on
#: 2026-08-09 -- the first RACE traffic ever observed from this device.
_HW_AGENT_REPLY = bytes.fromhex(
    "07 17 00  05 5b 03 00 07 1c 00  05 5d 0c 00 07 1c 00 00 07"
    "  31 2e 33 2e 33 2e 30".replace(" ", "")
) + bytes(36)
_HW_PARTNER_REPLY = bytes.fromhex(
    "07 17 00  05 5b 03 00 07 1c 00  05 5d 0c 00 07 1c 00 01 07"
    "  31 2e 33 2e 33 2e 30".replace(" ", "")
) + bytes(36)


def test_hardware_reply_packs_an_ack_frame_before_the_event_frame():
    """A real reply carries TWO frames: an 0x5B ack, then the 0x5D event.

    The RE read the frame *builder* and never saw a live reply, so it did not
    know replies are packed. Parsing only the first frame rejects a valid answer
    as a wrong race_type, which the transport surfaces as a plain timeout --
    indistinguishable from a device that never answered. Captured from hardware.
    """
    assert len(_HW_AGENT_REPLY) == rf.REPORT_SIZE
    frames = _HW_AGENT_REPLY[3 : 3 + _HW_AGENT_REPLY[1]]
    assert frames[1] == 0x5B, "first frame is the acknowledgement"
    event = rf._select_event_frame(frames)
    assert event[1] == rf.RESP_TYPE_EVENT, "the 0x5D event is selected, not the ack"


def test_hardware_replies_decode_to_the_real_version():
    agent = rf.parse_version_reply(_HW_AGENT_REPLY)
    assert (agent.status, agent.role, agent.text, agent.ok) == (0x00, 0x00, "1.3.3.0", True)

    partner = rf.parse_version_reply(_HW_PARTNER_REPLY)
    assert (partner.status, partner.role, partner.text, partner.ok) == (
        0x00, 0x01, "1.3.3.0", True,
    )


def test_hardware_replies_satisfy_the_transport_poll_predicate():
    """These must pass `looks_like_version_reply`, or the poll loop times out."""
    assert rf.looks_like_version_reply(_HW_AGENT_REPLY) is True
    assert rf.looks_like_version_reply(_HW_PARTNER_REPLY) is True


def test_walk_frames_returns_ack_then_event_in_order():
    frames_region = _HW_AGENT_REPLY[3 : 3 + _HW_AGENT_REPLY[1]]
    walked = rf.walk_frames(frames_region)
    assert [f.race_type for f in walked] == [0x5B, rf.RESP_TYPE_EVENT]
    assert walked[0].packet_len == 3           # ack: payload 1 + 2
    assert walked[1].race_type == rf.RESP_TYPE_EVENT
    assert walked[1].raw[6:].startswith(b"\x00\x00\x07")  # status, role, data_len


def test_walk_frames_ack_only_yields_exactly_one_frame():
    # A lone 0x5B ack (the shape Gap 35 asks about) is one frame, not mistaken
    # for an event and not raised over.
    ack = bytes.fromhex("05 5B 03 00 00 1C 00".replace(" ", ""))
    walked = rf.walk_frames(ack)
    assert len(walked) == 1
    assert walked[0].race_type == 0x5B


def test_walk_frames_overrun_length_terminates_without_raising():
    # A frame declaring more payload than the buffer holds stops the walk cleanly.
    overrun = bytes.fromhex("05 5D 40 00 00 1C 00".replace(" ", ""))  # packet_len 0x40
    walked = rf.walk_frames(overrun)
    assert walked == []  # nothing fit; caller's own checks report the error


def test_select_event_frame_behaviour_unchanged():
    frames_region = _HW_AGENT_REPLY[3 : 3 + _HW_AGENT_REPLY[1]]
    event = rf._select_event_frame(frames_region)
    assert event[1] == rf.RESP_TYPE_EVENT


def test_inquiry_reply_round_trip():
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x02, storage_type=0x01,
        address=0x00002000, length=0x0004ED18,
    )
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.ok is True
    assert parsed.status == 0x00
    assert parsed.byte1_partition_id_or_count == 0x02  # raw, uninterpreted
    assert parsed.storage_type == 0x01
    assert parsed.address == 0x00002000
    assert parsed.length == 0x0004ED18
    assert [f.race_type for f in parsed.frames] == [rf.RESP_TYPE_EVENT]


def test_inquiry_reply_with_ack_parses_the_event_and_records_both_frames():
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x00, storage_type=0x01,
        address=0x2000, length=0x1000, with_ack=True,
    )
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.address == 0x2000
    assert [f.race_type for f in parsed.frames] == [0x5B, rf.RESP_TYPE_EVENT]


def test_inquiry_reply_nonzero_status_is_surfaced_not_raised():
    reply = rf.build_inquiry_reply(
        status=0x05, byte1=0, storage_type=0, address=0, length=0)
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.status == 0x05 and parsed.ok is False


def test_inquiry_reply_no_event_frame_raises():
    # An ack-only reply carries no 0x5D event for 0x1C00 -> clean RaceFrameError.
    ack_only = bytes([rf.HID_REPLY_REPORT_ID, 7, 0x00]) + bytes.fromhex(
        "05 5B 03 00 00 1C 00".replace(" ", "")
    )
    ack_only += bytes(rf.REPORT_SIZE - len(ack_only))
    with pytest.raises(rf.RaceFrameError):
        rf.parse_inquiry_reply(ack_only)


def test_sha256_reply_round_trip():
    digest = bytes(range(32))
    reply = rf.build_sha256_reply(address=0x00002000, length=0x1000, digest=digest)
    parsed = rf.parse_sha256_reply(reply)
    assert parsed.address_echo == 0x00002000
    assert parsed.length_echo == 0x1000
    assert parsed.digest == digest and len(parsed.digest) == 32


def test_sha256_reply_truncated_digest_raises():
    reply = bytearray(rf.build_sha256_reply(
        address=0x2000, length=0x1000, digest=bytes(32)))
    reply[1] = 12  # shrink the HID nbytes so the digest is cut off
    with pytest.raises(rf.RaceFrameError):
        rf.parse_sha256_reply(bytes(reply))


def test_sha256_reply_rejects_wrong_race_id():
    reply = bytearray(rf.build_sha256_reply(
        address=0x2000, length=0x1000, digest=bytes(32)))
    # Corrupt the event frame's race_id low byte. It sits at report index 7:
    # [0]=report id, [1]=nbytes, [2]=channel, then the frame -> [3]=pt, [4]=race_type,
    # [5..6]=packet_len, [7..8]=race_id. Index it explicitly; do NOT search for the
    # byte value (see the correction note in the brief).
    assert reply[7] == 0x31, "race_id low byte not where expected"
    reply[7] = 0x00
    with pytest.raises(rf.RaceFrameError):
        rf.parse_sha256_reply(bytes(reply))


def test_looks_like_predicates():
    good2 = rf.build_inquiry_reply(status=0, byte1=0, storage_type=1,
                                   address=0x2000, length=0x1000)
    good4 = rf.build_sha256_reply(address=0x2000, length=0x1000, digest=bytes(32))
    assert rf.looks_like_inquiry_reply(good2) is True
    assert rf.looks_like_sha256_reply(good4) is True
    assert rf.looks_like_inquiry_reply(bytes(62)) is False
    assert rf.looks_like_sha256_reply(bytes(62)) is False


def test_inquiry_reply_accepts_0x5b_race_type():
    # docs/re/airoha-flash-protocol.md's opcode book (confidence: confirmed):
    # 0x1C00 (RaceFotaInquiry)'s resp is 0x5B, not 0x5D. The parser must accept
    # the reply shape the RE actually predicts, not just the one first guessed.
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x02, storage_type=0x01,
        address=0x00002000, length=0x0004ED18, race_type=0x5B,
    )
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.ok is True
    assert parsed.status == 0x00
    assert parsed.byte1_partition_id_or_count == 0x02
    assert parsed.storage_type == 0x01
    assert parsed.address == 0x00002000
    assert parsed.length == 0x0004ED18


def test_inquiry_reply_prefers_geometry_over_a_leading_0x5b_ack():
    # A reply could plausibly pack an 0x5B ack AND an 0x5B payload frame for the
    # same race_id -- 0x5B is both the observed ack race_type (rung 1) and now
    # the documented payload race_type (rung 2). Selection must go by race_id +
    # accepted type + size (prefer the larger, payload-bearing frame), never by
    # "first frame with a matching race_type".
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x00, storage_type=0x01,
        address=0x00002000, length=0x00040000, race_type=0x5B, with_ack=True,
    )
    parsed = rf.parse_inquiry_reply(reply)
    assert parsed.address == 0x00002000
    assert parsed.length == 0x00040000
    assert [f.race_type for f in parsed.frames] == [0x5B, 0x5B]
    assert [f.packet_len for f in parsed.frames] == [3, 13]  # ack, then geometry


def test_looks_like_inquiry_reply_true_for_0x5b_variant():
    reply = rf.build_inquiry_reply(
        status=0x00, byte1=0x00, storage_type=0x01,
        address=0x2000, length=0x1000, race_type=0x5B,
    )
    assert rf.looks_like_inquiry_reply(reply) is True


def test_sha256_reply_rejects_0x5b_carried_reply():
    # Rung 4's accepted set stays {0x5D} only -- hardware-proven, do not loosen.
    reply = bytearray(rf.build_sha256_reply(
        address=0x2000, length=0x1000, digest=bytes(32)))
    reply[4] = 0x5B  # event race_type: 0x5D -> 0x5B
    with pytest.raises(rf.RaceFrameError):
        rf.parse_sha256_reply(bytes(reply))


def test_unwrap_event_error_names_types_and_ids_present():
    # This message is what a human reads during the hardware run to decide what
    # happened -- it must name what race types/ids WERE present, not just "no
    # match". A sha256 reply carries no 0x1C00 frame at all.
    reply = rf.build_sha256_reply(address=0x2000, length=0x1000, digest=bytes(32))
    with pytest.raises(rf.RaceFrameError) as exc_info:
        rf.parse_inquiry_reply(reply)
    message = str(exc_info.value).lower()
    assert "0x1c00" in message  # what we wanted
    assert "0x0431" in message  # what was actually there
    assert "0x5d" in message    # its race_type
