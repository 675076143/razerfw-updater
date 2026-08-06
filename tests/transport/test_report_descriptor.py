from razerfw.transport.report_descriptor import is_control_descriptor

# Usage Page (Vendor 0xff00), Usage 0x02, Logical Min 0, Max 1, Report Size 8,
# Report Count 90 (0x5a), Feature -- copied from the tail of the real
# DeathAdder V2 X HyperSpeed control interface's descriptor (hidraw6).
CONTROL = bytes.fromhex("0600ff0902150025017508955ab101")
# Same shape but report count 0x3f (63 bytes) -- the device's other interfaces.
NOT_CONTROL = bytes.fromhex("0600ff0902150026ff007508953fb102")
# Generic desktop mouse collection, no vendor feature report at all.
MOUSE_ONLY = bytes.fromhex("05010902a1010901a1008102c0c0")


def test_accepts_a_90_byte_vendor_feature_report():
    assert is_control_descriptor(CONTROL) is True


def test_rejects_a_vendor_feature_report_of_the_wrong_size():
    assert is_control_descriptor(NOT_CONTROL) is False


def test_rejects_a_descriptor_with_no_vendor_feature_report():
    assert is_control_descriptor(MOUSE_ONLY) is False


def test_rejects_an_empty_descriptor():
    assert is_control_descriptor(b"") is False


def test_finds_the_control_report_when_it_is_not_the_first_collection():
    assert is_control_descriptor(MOUSE_ONLY + CONTROL) is True


def test_does_not_crash_on_a_truncated_item():
    # a Report Count item claiming two data bytes with only one present
    assert is_control_descriptor(bytes.fromhex("0600ff9601")) is False


def test_skips_long_items_without_misreading_their_payload():
    # 0xfe long item: [prefix][data size][tag][data...]; its payload must not be
    # parsed as short items, or a stray 0xb1 inside it reads as a Feature.
    # The globals here would satisfy the control rule, so misparsing the payload
    # as a Feature main item is the difference between False and True.
    globals_ = bytes.fromhex("0600ff7508955a")  # vendor page, 8 bits x 90
    long_item = bytes([0xFE, 0x02, 0x00, 0xB1, 0x01])
    assert is_control_descriptor(globals_ + long_item) is False


def test_tolerates_a_long_item_truncated_at_its_size_byte():
    assert is_control_descriptor(bytes.fromhex("0600ff7508955afe")) is False
