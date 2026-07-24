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

**PID probed:** 1532:0577 (wireless dongle mode, what was connected)
**hidraw node:** /dev/hidraw6

| Candidate | Result |
|---|---|
| 0x1F | `DriverError: device returned status 0x00, expected 0x02` |
| 0xFF | `DriverError: device returned status 0x00, expected 0x02` |
| 0x3F | `DriverError: device returned status 0x00, expected 0x02` |
| 0x08 | `DriverError: device returned status 0x00, expected 0x02` |

**Confirmed transaction ID:** none — the standard protocol is the wrong protocol
for this device (see below).
**Firmware version read (direct hidraw):** not achievable with the standard
protocol.
**Firmware version read (OpenRazer sysfs):** **`v1.0`** — confirmed 2026-07-24 via
`sudo cat .../firmware_version` and `sudo razerfw check`, which printed
`1532:0577  1.0  -  no firmware known`. This is the first end-to-end read of the
headset's firmware through the tool, via OpenRazer cooperation.

Note: the sysfs node is `root:root` `0440` on this machine, so the read needed
`sudo`. OpenRazer normally chowns its attributes to the `openrazer` group; that
did not happen here (possibly the wireless bind/unbind flapping). A follow-up
could ship a udev rule granting our group read on Razer `firmware_version`
attributes so `check` needs no elevation.

### Why the standard-protocol probe failed

Consistent `status 0x00` across every transaction ID (with a *valid checksum* —
otherwise it would be a checksum error) means the device echoed back an
unprocessed buffer: it never understood the request. The cause is not the
transaction ID — it is the whole report format.

The **Kraken / BlackShark family does not use the standard 90-byte
`command_class 0x00 / command 0x81` report.** OpenRazer's `razerkraken_driver.c`
reads firmware with a **custom `razer_kraken_request_report`**: report id `0x04`,
destination `0x20`, address `0x0030`, length `0x02`, **25 ms delay** after the
SET_REPORT before reading, and the value is displayed as `"v%x.%x"` (hex).

Consequences:
- Our `KrakenDriver` currently implements the *standard* protocol and therefore
  cannot read this device directly. It is effectively a "standard-protocol
  reader", misnamed; it would work for a device family that does speak the
  standard firmware command, but not for actual Kraken devices.
- Reading the BlackShark's firmware directly requires implementing the
  `razer_kraken_request_report` protocol above — deferred. Meanwhile the tool
  reads firmware via **OpenRazer cooperation** (D-Bus `getFirmware`, or the
  `firmware_version` sysfs node the `razerkraken` kernel driver populates). See
  CLAUDE.md constraint 6.

### OpenRazer state on the test machine (2026-07-24)

- Kernel `razerkraken` (3.12.1) is bound and *has* read the firmware
  (`.../0003:1532:0577.001A/firmware_version` exists, `0440` root-gated).
- OpenRazer **daemon** (3.12.1) is running but `razer.devices.getDevices()`
  returns `[]` — the wireless headset is rapidly bind/unbind flapping in the
  daemon log and never stably registers, so the clean D-Bus `getFirmware` route
  is not usable in this state. A daemon restart, or switching to the USB cable
  (`0576`, stabler), may make it register. The sysfs route works with `openrazer`
  group membership.

### Bootloader

Unknown. Requires observing the device in bootloader mode (`lsusb -v`) to
determine its PID and whether it presents a standard USB DFU interface
(class 0xFE, subclass 0x01). See CLAUDE.md open questions.
