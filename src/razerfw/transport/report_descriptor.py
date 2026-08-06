"""Decide whether a HID interface is Razer's control channel.

A Razer mouse presents several HID interfaces -- the DeathAdder V2 X HyperSpeed
presents five -- and only one of them accepts the 90-byte control report that
carries firmware queries. Which one it is varies by device and by kernel
enumeration order, so we identify it from the interface's own report
descriptor rather than guessing an interface number: the control interface
declares a Feature item of exactly REPORT_SIZE bytes on a vendor-defined usage
page.

Parses only what that decision needs (usage page, report size, report count,
Feature main items) and ignores everything else, including collection
structure.
"""

from __future__ import annotations

from razerfw.transport.report import REPORT_SIZE

#: HID usage pages at or above 0xff00 are vendor-defined.
_VENDOR_USAGE_PAGE_MIN = 0xFF00
_CONTROL_REPORT_BITS = REPORT_SIZE * 8

# Short-item prefixes with the 2-bit size field masked off.
_TAG_USAGE_PAGE = 0x04  # global
_TAG_REPORT_SIZE = 0x74  # global
_TAG_REPORT_COUNT = 0x94  # global
_TAG_FEATURE = 0xB0  # main
_LONG_ITEM_PREFIX = 0xFE


def is_control_descriptor(descriptor: bytes) -> bool:
    """Report whether this descriptor declares Razer's 90-byte control report."""
    usage_page = report_size = report_count = 0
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
        elif tag == _TAG_FEATURE:
            if (
                usage_page >= _VENDOR_USAGE_PAGE_MIN
                and report_size * report_count == _CONTROL_REPORT_BITS
            ):
                return True

        index += 1 + length
    return False
