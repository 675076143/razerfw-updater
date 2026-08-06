"""Real HID report descriptors, captured byte-for-byte from live hardware.

These are HID *descriptors* -- the interface's self-description of its report
layout, emitted by the device's ROM and readable unprivileged from
/sys/class/hidraw/hidrawN/device/report_descriptor. They carry no firmware
payload, so committing them does not touch constraint 1.

Captured 2026-08-06 from a Razer DeathAdder V2 X HyperSpeed receiver
(1532:009c). Node numbers move across re-enumeration; the stable identity is
the resolved device name, recorded per constant.

    $ cat /sys/class/hidraw/hidraw6/device/report_descriptor | xxd -p
"""

from __future__ import annotations

#: hidraw6 -> 0003:1532:009C.000F, 94 bytes. THE control interface: a mouse
#: collection followed by a vendor-page (0xff00) Feature item of 8 bits x 90
#: (`06 00ff 0902 1500 2501 7508 955a b101`) -- the 90-byte Razer control report.
DEATHADDER_CONTROL = bytes.fromhex(
    "05010902a1010901a100050919012905150025017501950581027501950381030600"
    "ff0940750895021581257f8102050109381581257f75089501810609300931160080"
    "26ff7f751095028106c00600ff0902150025017508955ab101c0"
)

#: hidraw10 -> 0003:1532:009C.0012, 325 bytes. NOT the control interface. Its
#: vendor-page Feature item is 8 bits x 0x3f (63 bytes) and sits under Report ID
#: 0x07 (`8507 0600ff 1500 26ff00 0902 7508 953f b102`), so it must be rejected.
#: This is the real shape the device presents -- report IDs and all -- rather
#: than a hand-written approximation of it.
DEATHADDER_NOT_CONTROL = bytes.fromhex(
    "05590901a10185010902a1020903150027ffff000075109501b10309040905090609"
    "070908150027ffffff7f75209505b103c085020920a1020921150027ffff00007510"
    "9501b102c085030922a1020921150027ffff000075109501b1020923092409250927"
    "0926150027ffffff7f75209505b10209280929092a092c092d150026ff0075089505"
    "b102c085040950a102090309551500250875089502b1020921150027ffff00007510"
    "9508b102095109520953095109520953095109520953095109520953095109520953"
    "095109520953095109520953095109520953150026ff0075089518b102c085050960"
    "a10209551500250875089501b10209610962150027ffff000075109502b102095109"
    "520953150026ff0075089503b102c085060970a10209711500250175089501b102c0"
    "85070600ff150026ff0009027508953fb102c0"
)
