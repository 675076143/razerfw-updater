from razerfw.transport.report_descriptor import declares_standard_control_report
from tests.fixtures.hid_descriptors import DEATHADDER_CONTROL, DEATHADDER_NOT_CONTROL

# Byte-exact tail of DEATHADDER_CONTROL: Usage Page (Vendor 0xff00), Usage 0x02,
# Logical Min 0, Max 1, Report Size 8, Report Count 90 (0x5a), Feature. Used to
# build the synthetic edge cases below, so they stay anchored to the real shape.
CONTROL_TAIL = bytes.fromhex("0600ff0902150025017508955ab101")
# Generic desktop mouse collection, no vendor feature report at all.
MOUSE_ONLY = bytes.fromhex("05010902a1010901a1008102c0c0")


def test_accepts_the_real_control_interface_descriptor():
    assert declares_standard_control_report(DEATHADDER_CONTROL) is True


def test_rejects_the_real_non_control_interface_descriptor():
    # Its vendor Feature item is 63 bytes, not 90.
    assert declares_standard_control_report(DEATHADDER_NOT_CONTROL) is False


def test_rejects_a_descriptor_with_no_vendor_feature_report():
    assert declares_standard_control_report(MOUSE_ONLY) is False


def test_rejects_an_empty_descriptor():
    assert declares_standard_control_report(b"") is False


def test_finds_the_control_report_when_it_is_not_the_first_collection():
    assert declares_standard_control_report(MOUSE_ONLY + CONTROL_TAIL) is True


def test_does_not_crash_on_a_truncated_item():
    # a Report Count item claiming two data bytes with only one present
    assert declares_standard_control_report(bytes.fromhex("0600ff9601")) is False


def test_skips_long_items_without_misreading_their_payload():
    # 0xfe long item: [prefix][data size][tag][data...]; its payload must not be
    # parsed as short items, or a stray 0xb1 inside it reads as a Feature.
    # The globals here would satisfy the control rule, so misparsing the payload
    # as a Feature main item is the difference between False and True.
    globals_ = bytes.fromhex("0600ff7508955a")  # vendor page, 8 bits x 90
    long_item = bytes([0xFE, 0x02, 0x00, 0xB1, 0x01])
    assert declares_standard_control_report(globals_ + long_item) is False


def test_tolerates_a_long_item_truncated_at_its_size_byte():
    assert declares_standard_control_report(bytes.fromhex("0600ff7508955afe")) is False


def test_tolerates_a_long_item_whose_size_overruns_the_buffer():
    # declares 255 payload bytes with none present; must stop, not crash
    assert declares_standard_control_report(bytes.fromhex("0600ff7508955afeff00")) is False


def test_pop_restores_the_globals_a_push_saved():
    """Push/Pop bracket the global item state; a Feature after the Pop sees the
    pre-Push geometry. Ignoring Pop leaves Report Count at 90 and false-positives."""
    descriptor = bytes.fromhex("0600ff75089501" "a4" "955a" "b4" "b102")
    assert declares_standard_control_report(descriptor) is False


def test_push_pop_still_matches_when_the_restored_globals_qualify():
    """The mirror of the above: Pop restoring a qualifying geometry must match."""
    descriptor = bytes.fromhex("0600ff7508955a" "a4" "9501" "b4" "b102")
    assert declares_standard_control_report(descriptor) is True


def test_rejects_a_usage_page_above_the_16_bit_vendor_range():
    """A 4-byte Usage Page of 0xffffffff is not a vendor page; a bare `>= 0xff00`
    test would wrongly accept it."""
    descriptor = bytes.fromhex("07ffffffff" "7508955ab101")
    assert declares_standard_control_report(descriptor) is False


def test_accepts_the_top_of_the_vendor_usage_page_range():
    descriptor = bytes.fromhex("06ffff" "7508955ab101")
    assert declares_standard_control_report(descriptor) is True
