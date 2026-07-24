# RE: Razer BlackShark V3 Pro Firmware Updater

Static reverse-engineering of Razer's official Windows updater, done for phase 2.
This is the primary input to the phase-3 flash plan. **No firmware blob or
extracted `.exe` content is committed** (CLAUDE.md constraint 1); only hashes and
findings live here.

## Source

- **Support page:** https://mysupport.razer.com/app/answers/detail/a_id/20270 —
  "Razer BlackShark V3 Pro Firmware Updater | RZ04-0540x", updater **v1.3.3_r1**
  (released 2026-04-28).
- **Download (via `rzr.to/w3v666` redirect):**
  `https://dl.razerzone.com/drivers/RazerBlackSharkV3Pro/win/921B878986E2A50082D70957AA53BE59/RazerBlackSharkV3Pro_05760577_FirmwareUpdater_v1.3.3_r1.exe`
- **`.exe` size:** 33,860,848 bytes.
- **`.exe` sha256:** `998f5f91764dbafa212ff4cfc2a4aebf80cc179042cc22ce2e05fff47e9080d4`
- The filename `..._05760577_...` encodes the two covered PIDs (0576 headset /
  0577 dongle).

## Packaging

- `file` reports **PE32 / Intel i386 Mono/.Net assembly** — managed .NET
  (Framework **v4.7.2**). Decompiled with `ilspycmd` 10.1.1 (dotnet-sdk 10).
- 7z unpacks it directly (SFX-style). Notable contents:
  - `RazerHeadsetFirmwareUpdater.exe` (1.36 MB, the .NET app; a `.pdb` ships too).
  - Native chipset libs: **`AirohaHidCoreDll.dll` / `AirohaHidCoreLib.{dll,lib}`**
    (the 105 MB `.lib`), **`FWUpdaterDLL.dll`**, `BillieProjectProtocolInterface.dll`,
    `AirohaPeqLibrary.dll`, `Crc32.NET.dll`, `log4net`.
  - `BSUpdater.resources` (4.5 MB) — **holds the firmware images and metadata**.
  - `FW/` — `headsetslavefw.bin` (1.4 MB), `hapticfw.bin` (99 KB),
    `bsmcufw.bin` (**0 bytes** — placeholder).

**Chipset:** the device is an **Airoha**-based headset ("Billie" project). The
actual flashing protocol is implemented in the native Airoha DLLs
(`FWUpdaterDLL.dll`, `AirohaHidCoreDll.dll`) — **not** in the .NET code. The .NET
app is orchestration only. Recovering the on-wire HID command sequence needs
Ghidra on those DLLs, or (phase 3) a dynamic USB capture of the updater running.

## Firmware version (the key finding)

Target versions are **string resources** in `BSUpdater.resources`, read by the
`UpdateInfo` constructor (`resourceSet.GetObject("Headset FW Version")` etc.),
not parsed from the `.bin` files. Extracted values:

| Resource key | Value |
|---|---|
| Headset FW Version | **1.3.3** |
| Dongle FW Version | **1.3.3** |
| Headset PID / VID | 0576 / 1532 |
| Dongle PID / VID | 0577 / 1532 |
| Is Headset Only | FALSE |
| Is Dummy Release | FALSE |

So **the latest firmware for the BlackShark V3 Pro is `1.3.3`** (headset and
dongle both). The maintainer's device currently reads **`1.0`** (via OpenRazer /
the Kraken EEPROM read), i.e. it is **outdated**.

### ⚠ Version-scheme caveat

OpenRazer reads firmware from EEPROM address `0x0030` as **2 BCD bytes**, rendered
`v%x.%x` → `1.0`. The updater instead reads the device version over the **Airoha
HID protocol** and compares it against the 3-part `1.3.3`, with a hardcoded quirk
(`OnCompareDeviceVersion`: a device reporting `"0.2.0"` is treated as `"1.1.1.0"`).
It is **not proven** that the EEPROM `0x0030` value and the Airoha-reported version
are the same field. Consequences:

- `check` will compare `1.0` (2-component) against `1.3.3` and report **outdated**
  — the *safe* direction (it surfaces an update; it never hides one).
- Whether the device is *truly* on pre-1.3.3 firmware, or whether OpenRazer's
  2-byte read is simply a coarser/different field than the updater's version, can
  only be settled by (a) the phase-3 dynamic capture reading the device version the
  updater's way, or (b) a flash + re-read. Tracked as a known issue.

## Flash architecture (from the .NET decompile)

`UpdateInfo` (in `Common.updateInfo`) drives everything:

- **Firmware images are embedded in `BSUpdater.resources`.** `ParseFWFile(path,
  sizeKey, sectorKey)` reads a size + payload from the resources and **writes the
  `.bin` out to `FW/` at runtime** (`FileMode.Create`). The `FW/*.bin` files
  shipped in the SFX are therefore partial/leftover — only `headsetslavefw.bin`
  is present as a real file; `donglefw.bin` and `headsetfw.bin` do **not** exist
  until the updater runs.
- **Per-device image set** (selected by PID in the constructor):
  - Always: `donglefw.bin` (`DGFWSIZE`/`DGFWSECTOR`) + `headsetfw.bin`
    (`HSFWSIZE`/`HSFWSECTOR`).
  - **576/577 (our device)**: additionally `headsetslavefw.bin`
    (`HS_SLV_FW_SIZE`/`HS_SLV_FW_SECTOR`). So the BlackShark V3 Pro flashes
    **three images: dongle + headset(master) + headset-slave**.
  - 568/567 (Kraken V4 Pro) also does `hapticfw.bin` + `bsmcufw.bin`; **not**
    used for 576/577.
- **Component version accessors** seen in the binary: `get_headset_target_version`,
  `get_dongle_target_version`, `get_haptic_target_version`,
  `get_basestation_target_version`, `GetMCUImageVersion` (native, reads a version
  from an MCU image), `OnCompareDeviceVersion`, `GetBootloaderVersion`.
- **Blob hashes as shipped in the SFX** (for the one real file; the resource-
  generated ones are not files until runtime):
  - `FW/headsetslavefw.bin` → `80894e7f9ab4ba1b5dde5b888b4f1fcf1a303e48d18cd825e1a0cb0fc044017b`
    (headset-slave image; ARM/encrypted payload).
  - `FW/hapticfw.bin` → `e957ea37ac8c012f6b336b2db7a7b276b59fb155d40af50f2635b805607ca463`
    (raw ARM Cortex-M image; **not flashed for 576/577**).

## Open questions for phase 3

- **The on-wire flash HID protocol** (bootloader entry, chunk/sector writes,
  verify) lives in the native `FWUpdaterDLL.dll` / `AirohaHidCoreDll.dll`. Needs
  Ghidra or a dynamic usbmon/tshark capture of the updater in a Windows VM.
- **Bootloader-mode PID** unknown (master spec guesses `1532:110D`) — confirm with
  `lsusb -v` when the device is in bootloader mode. `bootloader_usb_id` stays
  `null` in the index.
- **DFU vs proprietary HID** — undetermined; the Airoha stack is almost certainly
  proprietary HID, not standard USB DFU.
- **Resource-embedded firmware.** The dongle + headset-master images are generated
  from `BSUpdater.resources` by `ParseFWFile`. To index/flash them (constraint 3
  requires their sha256 in the index), phase 3 must reproduce `ParseFWFile`'s
  extraction from the resources and hash the results. Only `headsetslavefw.bin` is
  hashable as a shipped file today.
- **Version scheme** — resolve the EEPROM-`0x0030`-vs-Airoha-version question above.
