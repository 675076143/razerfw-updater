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

## Experimental wired DFU

The 2.00.03 updater lists PID2 and BCDPID_BL2 as 00AA, BLPID2 as
110E and BLVER2 as 2.0. Slot 1 belongs to the bundled receiver and
must never be used for the mouse. Neither receiver has a write path.

Static comparison with the Ornata updater found the same HID framing
in FWUpdaterDLL.dll (SHA-256
`c22de7a98718d4d16795e5b82f12a1b3278a604a0746d9aad34df3fa2c1bcd4a`).
EnterDeviceMode (RVA 29a0) sends class 00, command 04, transaction 00,
arguments 01 00. The managed workers call DFUErase (37b0), DFUProgram
(3910), DFUVerify (3a20) and DFUExit (3b40). The shared driver writes
[0x27000, 0x4c08c) in 2370 full 64-byte chunks and a 12-byte tail.

Dry runs for the two possible device states:

```sh
razerfw update 1532:00aa --allow-untested
razerfw recover 1532:110e --expect-device 1532:00aa --allow-untested
```

Recovery requires a reachable bootloader. Identify must report 00AA
before erase. A confirmed recovery rechecks the image, erases the entire
range and starts from byte zero. No exit is sent after a failed program
or comparison. If the mouse already returned to application mode, check
its version before considering another write. There is no rollback image.

Only application reads have been tested on hardware. Entry, Identify,
flash timing and recovery remain unverified on a physical mouse. Keep
the device untested pending hardware review. The extra `--confirm-flash`
flag enables destructive writes and can brick the mouse.
