"""Recognise Razer's standard 90-byte control report in a HID descriptor.

A Razer mouse presents several HID interfaces -- the DeathAdder V2 X HyperSpeed
presents five -- and only one of them accepts the 90-byte control report that
carries firmware queries. Which one it is varies by device and by kernel
enumeration order, so we identify it from the interface's own report descriptor
rather than guessing an interface number: the control interface declares a
Feature item of exactly REPORT_SIZE bytes on a vendor-defined usage page.

This answers one narrow question -- *does this interface declare the standard
90-byte Razer control report* -- not the broader "is this the control
interface". A False is therefore not necessarily a fault: the Kraken family
(BlackShark) speaks a 37-byte output report and is expected to declare no
90-byte vendor Feature item at all, so every Kraken interface should answer
False. That is *reasoned from the protocol, not observed* -- no BlackShark
report descriptor has been read, so a True from one would not be a bug here but
would invalidate the assumption downstream. See `_pick_control_node` in
core/detect.py for what that means.

Parses only what the decision needs (usage page, report size, report count,
Feature main items, and the Push/Pop global stack) and ignores everything
else, including collection structure. Delimiters (0xa8) are local items that
never affect report geometry, so they are ignored too.

Known limit: a qualifying Feature item declared under a Report ID would match
here, but `HidrawTransport` hardcodes a leading report-ID byte of 0x00. That is
deliberate -- no observed Razer control interface uses a non-zero report ID --
rather than an oversight. Revisit both together if one ever does.
"""

from __future__ import annotations

from razerfw.transport.report import REPORT_SIZE

#: HID usage pages 0xff00..0xffff are vendor-defined. The range is inclusive and
#: bounded: a 4-byte Usage Page item can carry a value far above 0xffff, which is
#: not a vendor page and must not match.
_VENDOR_USAGE_PAGE_MIN = 0xFF00
_VENDOR_USAGE_PAGE_MAX = 0xFFFF
_CONTROL_REPORT_BITS = REPORT_SIZE * 8

# Short-item prefixes with the 2-bit size field masked off.
_TAG_USAGE_PAGE = 0x04  # global
_TAG_REPORT_SIZE = 0x74  # global
_TAG_REPORT_COUNT = 0x94  # global
_TAG_PUSH = 0xA4  # global
_TAG_POP = 0xB4  # global
_TAG_FEATURE = 0xB0  # main
_LONG_ITEM_PREFIX = 0xFE


def declares_standard_control_report(descriptor: bytes) -> bool:
    """Report whether this descriptor declares Razer's 90-byte control report."""
    usage_page = report_size = report_count = 0
    saved: list[tuple[int, int, int]] = []
    index = 0
    while index < len(descriptor):
        prefix = descriptor[index]

        if prefix == _LONG_ITEM_PREFIX:
            # [prefix][data size][tag][data...]; skip it whole, never parse the
            # payload as short items.
            if index + 1 >= len(descriptor):
                return False
            index += 3 + descriptor[index + 1]
            continue

        length = prefix & 0x03
        if length == 3:  # the 2-bit size field encodes 4 bytes as 3
            length = 4
        data = descriptor[index + 1 : index + 1 + length]
        if len(data) != length:
            return False  # truncated descriptor; refuse rather than guess
        value = int.from_bytes(data, "little")

        tag = prefix & 0xFC
        if tag == _TAG_USAGE_PAGE:
            usage_page = value
        elif tag == _TAG_REPORT_SIZE:
            report_size = value
        elif tag == _TAG_REPORT_COUNT:
            report_count = value
        elif tag == _TAG_PUSH:
            saved.append((usage_page, report_size, report_count))
        elif tag == _TAG_POP:
            if saved:  # a stray Pop is malformed; keep the current state
                usage_page, report_size, report_count = saved.pop()
        elif tag == _TAG_FEATURE:
            if (
                _VENDOR_USAGE_PAGE_MIN <= usage_page <= _VENDOR_USAGE_PAGE_MAX
                and report_size * report_count == _CONTROL_REPORT_BITS
            ):
                return True

        index += 1 + length
    return False
