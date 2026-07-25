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
- **Blob hashes as shipped in the SFX** — ⚠ **these are STALE LEFTOVERS, not the
  v1.3.3 payloads**; see "The shipped `FW/*.bin` files are STALE LEFTOVERS" below.
  The real images are generated from resources at runtime; do **not** index these:
  - `FW/headsetslavefw.bin` → `80894e7f9ab4ba1b5dde5b888b4f1fcf1a303e48d18cd825e1a0cb0fc044017b`
    (1,449,952 B; **stale** — the v1.3.3 slave is 1,260,208 B / `93760262…`).
  - `FW/hapticfw.bin` → `e957ea37ac8c012f6b336b2db7a7b276b59fb155d40af50f2635b805607ca463`
    (raw ARM Cortex-M image; **not flashed for 576/577**, and unbacked by resources
    in this updater — also a leftover).

## ParseFWFile — resource extraction algorithm (phase 3a)

Decompiled from `RazerHeadsetFirmwareUpdater.exe` → `Razer_Common/UpdateInfo.cs`
(`ilspycmd` 10.1.1). The resource keys passed to `ParseFWFile` are **string
labels**, not identifiers, resolved against `BSUpdater.resources` (the standalone
`.NET` `.resources` file next to the exe, `Common.resfile`).

`ParseFWFile(fw_path, file_size_key, fw_sector_key)` assembles one image:

```csharp
long total = Convert.ToInt64(resourceSet.GetObject(file_size_key)); // e.g. "HS Slave FW Size"
long written = 0; int i = 0;
while (written < total) {
    byte[] chunk = (byte[])resourceSet.GetObject(fw_sector_key + i++); // "HS Slave FW Sector0", "…Sector1", …
    written += chunk.Length;
    binaryWriter.Write(chunk);          // concatenated, whole array each time
}
```

So each firmware image is the **concatenation of the `byte[]` resources keyed
`"<sector label>" + N` for `N = 0, 1, 2, …`**, appended in order until the running
byte total reaches the size declared by the size-label resource. The final chunk
is written whole (no truncation to `total`), so the file length ≥ `total`.

**The three images flashed for `0576/0577`** (selected in the `UpdateInfo`
constructor; the `Contains("577")&&Contains("576")` branch adds the slave):

| role | size label | sector label (prefix) | runtime output |
|---|---|---|---|
| `dongle` | `"DG FW Size"` | `"DG FW Sector"` | `FW/donglefw.bin` |
| `headset_master` | `"HS FW Size"` | `"HS FW Sector"` | `FW/headsetfw.bin` |
| `headset_slave` | `"HS Slave FW Size"` | `"HS Slave FW Sector"` | `FW/headsetslavefw.bin` |

(The Kraken V4 Pro `568/567` path additionally uses `"Haptic FW …"` and
`"Basestation MCU FW …"`; **not** used for our device.) The size/sector *labels*
above are what the index records as `size_key`/`sector_key`; the `+ N` sector
suffix is a reproduction detail (phase 3b).

### ⚠ The shipped `FW/*.bin` files are STALE LEFTOVERS (corrected 2026-07-25)

Phase 2 hashed the shipped `FW/headsetslavefw.bin` (`80894e7f…`, 1,449,952 B) and
indexed it as *the* headset-slave image, assuming it matched the v1.3.3 resources.
Reproducing `ParseFWFile` dynamically (`tools/extract-resources`) disproves that:

- The three sector families are **internally perfect** — each is contiguous from
  `0` and sums **byte-exact** to its declared size, with no sector past the size
  boundary (the extraction's correctness oracle; all three pass).
- The shipped `headsetslavefw.bin` is **1,449,952 B — matching no size resource**
  (`HS Slave FW Size` = 1,260,208) — and its bytes differ from the reproduction
  from byte 1. `ParseFWFile` writes whole chunks until it *reaches* the declared
  size, so it can overshoot by at most one ~1 KB chunk — never by ~185 KB.
- The shipped `hapticfw.bin` / `bsmcufw.bin` have **no backing sector resources at
  all** in this file (the `Haptic FW Sector*` / `Basestation MCU FW Sector*`
  families are empty) — they belong to the Kraken V4 `568/567` build.

At flash time the `UpdateInfo` constructor calls `ParseFWFile` for all three
images (`FileMode.Create`, overwriting) **before any flash**, so the leftovers are
never flashed. **The resource-derived images below — not the shipped `.bin` files
— are what v1.3.3 actually writes**, and are what the index records. (Part 3's
usbmon capture is the final arbiter: the on-wire firmware bytes will hash to these.
The old `80894e7f` was a stale-leftover hash and is superseded.)

### Reproduced image hashes (phase 3a, size-consistency-oracle-verified)

Reproduced by `tools/extract-resources` reading `BSUpdater.resources`; all three
pass the size-consistency oracle:

| role | runtime output | size (bytes) | sha256 |
|---|---|---|---|
| `headset_slave` | `headsetslavefw.bin` | 1,260,208 | `93760262c0f9703dd89e5b72d744213c63900f191c983da6407eb87ecedc29f0` |
| `dongle` | `donglefw.bin` | 1,193,920 | `82774c32ebeea497c785f8193793484ab361ccd228d72b332f0687915ef051f6` |
| `headset_master` | `headsetfw.bin` | 1,849,696 | `1d19230be121ce0d4c40a66e8f18b3e1fe239b908644ca47d708ce264d477b8b` |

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
