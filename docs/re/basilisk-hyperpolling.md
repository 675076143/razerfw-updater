# Basilisk V3 Pro and HyperPolling Wireless Dongle

## Read-only hardware results

Both devices were present simultaneously on Linux. OpenRazer 3.12.4
reported v1.1 on the wired mouse. On the separate receiver its 0x1f
query timed out (status 0x04) and sysfs returned v0.0. That transaction
targets the wireless peer. The receiver responds independently on 0xff.
See also the [routing definitions in freenapse](https://github.com/MatthewSaintBull/freenapse/blob/295771690dba4a7ab078297b9306d871a56f403c/src/protocol.rs#L23-L25).

| USB ID | Target | Transaction | 0x81, length 2 | 0x87, length 8 |
| --- | --- | --- | --- | --- |
| 1532:00aa | Wired mouse | 0x1f | 1.1 | 1.01.00 |
| 1532:00b3 | Receiver | 0xff | 2.1 | 2.01.00 |

The 0x87 responses echoed the transaction and command, with status
0x02 and valid checksums. Only the first three declared argument bytes
are interpreted. The mouse87 reader needs direct access to hidraw.

## Offline reconstruction

The index pins two historical November 2023 downloads from Razer.
Version comparisons refer only to these indexed releases.

| Updater resource | PID field | Version | Lines | Rebuilt bytes |
| --- | --- | --- | --- | --- |
| DeviceUpdater.resources, Dev2FWLine | PID2=00AA | 2.00.03 | 9486 | 151692 |
| BasiliskV3Pro.resources, DevFWLine | PID=00AA | 2.00.03 | 9486 | 151692 |
| HyperPollingWirelessDongle.resources, DevFWLine | PID=00B3 | 2.00.02 | 2499 | 39936 |
| HyperPollingWirelessDongle.resources, FlashFWLine | PID=00B3 | 2.00.02 | 3922 | 62692 |

The first updater also contains the bundled 00AB receiver in slot 1.
The second bundles seven resource tables. Both mouse images reproduce
the same SHA-256. The two 00B3 images have distinct hashes but share
base address 0x20000000. Their names describe vendor resource families
only. Neither their write sequence nor their destination is established.

Both packages name bootloader PID 110E, shared with unrelated hardware.
No device was switched into that mode. No bootloader or flash target is
registered. A future writer needs device-specific captures of the official
update, target identification across re-enumeration, and a recovery plan.
Do not downgrade a receiver reporting 2.01.00 to the indexed 2.00.02.
