# Hardware notes

Empirical findings from real devices. Update when new hardware is tested.

## Razer BlackShark V3 Pro

Presents two USB product IDs for the same physical headset, switching live with
connection mode:

- `1532:0576` — "BlackShark V3 Pro USB", USB-cable mode. **Flash target.**
- `1532:0577` — "BlackShark V3 Pro", 2.4 GHz wireless dongle mode.

- hidraw node: typically `/dev/hidraw6` (varies with re-enumeration).
- Interfaces 0–4: USB Audio Class. Interface 5: HID control channel.
- OpenRazer binds `razerkraken` to this device.

### Transaction ID

Probed with `tools/probe_transaction_id.py` on 2026-07-24.

**PID probed:** _pending — 0576 or 0577, whichever was connected_
**hidraw node:** _pending_

| Candidate | Result |
|---|---|
| 0x1F | _pending_ |
| 0xFF | _pending_ |
| 0x3F | _pending_ |
| 0x08 | _pending_ |

**Confirmed transaction ID:** _pending_
**Firmware version read:** _pending_

If the confirmed ID differs between the USB and wireless PIDs, record both.

### Bootloader

Unknown. Requires observing the device in bootloader mode (`lsusb -v`) to
determine its PID and whether it presents a standard USB DFU interface
(class 0xFE, subclass 0x01). See CLAUDE.md open questions.
