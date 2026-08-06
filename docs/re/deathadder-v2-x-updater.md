# RE: Razer DeathAdder V2 X HyperSpeed Firmware Updater

Static reverse-engineering of Razer's official Windows updater for the mouse,
done for phase 3a. Sibling of `docs/re/blackshark-v3-updater.md` — but the two
devices share almost nothing: different chipsets, different transports, different
embedding of the firmware. **No firmware blob or extracted `.exe` content is
committed** (CLAUDE.md constraint 1); only hashes and findings live here.

Confidence is marked throughout. **Read directly** = observed in the decompiled
IL or in a resource value. **Inferred** = a reasonable reading that the managed
layer does not prove; most of those need Ghidra on `FWUpdaterDLL.dll` or a
dynamic capture.

## Source

- **Support page:** https://mysupport.razer.com/app/answers/detail/a_id/20121 —
  "Razer DeathAdder V2 X HyperSpeed Firmware Updater | RZ01-0413", updater
  **v1.02.00_r2** (released 2025-07-09).
- **Download (via `rzr.to/ksj3q1` redirect):**
  `https://dl.razerzone.com/drivers/DeathAdderV2XHyperSpeed/win/D56D9059862EEB8B933A9483B9E21E76/DeathAdderV2XHyperSpeed_009C009D_FirmwareUpdater_v1.02.00_r2.exe`
- **`.exe` size:** 4,519,544 bytes.
- **`.exe` sha256:** `bc58639e38149002d0dd456f925701fa0b4935c4750cc436a5e81b35fa8a06f2`
- The filename `..._009C009D_...` encodes the two covered PIDs — `009C` receiver
  and `009D` mouse. (Read directly: both appear as `DockPID` / `MousePID`
  resources.)

## Packaging

`file` reports **PE32 / Intel i386 Mono/.Net assembly**; 7z unpacks it directly
(SFX-style). Decompiled with `ilspycmd` 10.1.1 (dotnet-sdk 10) — no obfuscation,
no packing, decompiles cleanly to a single ~500 KB `.cs`.

| File | Size (B) | sha256 | Role |
|---|---|---|---|
| `BLECustomerFWU.exe` | 2,838,016 | `2962ae2a6e1a26988b5238de680055c6a51d4320d10ac5e2b137af044a611271` | The .NET WinForms app. Namespace **`AtherisCustomerFWU`** — a generic Razer BLE-mouse updater shell reused across products. |
| `DeviceUpdater.resources` | 349,058 | `1133b16f20f77fce424ebfc4560e03f4855594cd67ec722b6ded63e6950c21d3` | **Holds both firmware images and all device metadata** (2,988 entries). |
| `FWUpdaterDLL.dll` | 6,647,296 | `5389180cd95ac6aa8c73c72ec523a2631187219a5b0a2f22de4e1dfc2ff24a16` | Native USB/HID flash library, **PE32 i386**, 34 exports. |
| `System.Runtime.WindowsRuntime.dll` | 28,216 | `d402f33db69b806348097c9b3241c8c6567416be1cf2d991fa2a21360f3b7820` | WinRT interop shim — the BLE half runs on `Windows.Devices.Bluetooth`. |
| `CustomProgressBar.dll` | 10,240 | `d478ce354ef8d712156a6c78906e6d6acaf60326a65fa3f8278ae1cc0c477a0d` | UI only. |
| `<locale>\BLECustomerFWU.resources.dll` | 16–26 KB | — | Satellite string resources (de, es, fr, ja, ko, pt-BR, ru, zh-CHT, zh-CN). |

**No `.bin` files ship at all.** Both firmware images are generated at runtime
from `DeviceUpdater.resources`, so the BlackShark's "stale leftover `.bin`" trap
**does not exist here** — there is nothing stale to mistake for the payload.

### ⚠ This is a *different* `FWUpdaterDLL.dll` from the BlackShark's

Same filename, unrelated build: the BlackShark's is 38,912 B **PE32+ x86-64**
(`f344bcfa…`); this one is 6,647,296 B **PE32 i386** (`5389180c…`), built
2022-03-11. One Ghidra pass will not cover both families. (Read directly.)

## Firmware version (the key finding)

Target versions are **string resources** in `DeviceUpdater.resources`, read by the
`UpdateInfo` constructor. There are **two independent devices with two independent
versions**, both currently `1.02.00`:

| Resource key | Value | Meaning |
|---|---|---|
| `ProductName` | `DeathAdder V2 X HyperSpeed` | |
| `DockVID` / `DockPID` | `1532` / `009C` | The 2.4 GHz HyperSpeed **receiver**, over USB HID |
| `DockBLVID` / `DockBLPID` | `1532` / `110E` | The receiver's **bootloader-mode USB ID** |
| `DockBCDPID_BL` | `009C` | `bcdDevice` used to disambiguate products sharing the bootloader PID |
| `DockBLVer` | `2` | Bootloader protocol generation (selects the `DFUErase`/`DFUProgram`/`DFUVerify`/`DFUExit` path) |
| `DockDevType` | `4` | Passed as the `devtype` byte to `GetFWVersion` |
| `DockReportType` | `4` | Report type for the app-mode HID handle (bootloader uses `12`) |
| `DockFeatureReportLen` | `91` | **90-byte Razer report + 1 report-ID byte** |
| `DockNXPFWVer` / `DockNXPFWType` | **`1.02.00`** / `1` | Receiver firmware target |
| `UpdateNXP` / `UpdateFlash` | `True` / `False` | Only one receiver image; the second ("flash") image family is unused here |
| `MouseVID` / `MousePID` | `068E` / **`009D`** | The **mouse**, over Bluetooth LE |
| `MouseFWVer` / `MouseFWVer2` | **`1.02.00`** / `1.01.00` | Mouse firmware target (`…2` unused, `ChipTypeCount` = 1) |
| `MouseDfuNam` | `DfuDAV2X` | Name the mouse advertises in DFU/bootloader mode |
| `MouseFWType` / `MouseDevType` | `4` / `0` | |
| `ChipTypeCount` | `1` | One mouse image (the `…2` resource family is dead here) |
| `DummyUpdater` | `False` | Not a stub release |

So **the latest firmware for both halves of the DeathAdder V2 X HyperSpeed is
`1.02.00`**. The receiver on this machine reads **`1.0`** via OpenRazer (all three
razerfw read sources agree — see `docs/hardware-notes.md`), i.e. it is
**outdated**.

### What is PID `009D`? — **answered: it is the mouse itself, over Bluetooth LE**

Read directly. `009D` is `MousePID`, and the branch
`GetMousePID() == "009D"` selects the UI strings
`wirelessUSBdongle` + `DeathAdderV2XHyperSpeedmouse`
("● Razer DeathAdder V2 X HyperSpeed mouse"). It is **not a USB PID**: it is the
PID field of the mouse's BLE **PnP ID**, used only to match Windows' WinRT device
ID string when enumerating GATT services:

```csharp
if (!id.Contains(GetMouseVID()) || !id.Contains(GetMousePID())) continue;
```

The paired `MouseVID` is **`068E`, not Razer's `1532`** (read directly). That is
what the mouse reports in its BLE PnP ID characteristic; the USB side of the
product is `1532` throughout. Why `068E` is unexplained — **not investigated**;
it does not matter for razerfw, which has no BLE path.

Consequence for razerfw: **`009D` will never appear on a USB bus**, so it must not
be indexed as a USB ID. OpenRazer not knowing it is correct, not a gap.

### ⚠ Version-scheme caveat (the open question, narrowed but not closed)

The receiver's current version is read as (read directly, `DeviceInterface.GetDevFWVer`):

```csharp
byte[] array = new byte[9];
if (2 == GetFWVersion(handle, array, devtype))          // devtype = DockDevType = 4
    return $"{array[0]:D}.{array[1]:D2}.{array[2]:D2}";  // nxp   → "1.02.00"
    // the non-nxp ("flash") variant instead uses array[4], array[5], array[6]
```

and compared with a plain `string.Compare(current, "1.02.00") < 0`.

- The handle is opened with `OpenDevice(0x1532, 0x009C, 0, 0, reporttype: 4,
  featurelen: 91, 0, 0)` — **91 = Razer's standard 90-byte control report plus a
  report-ID byte**, the same channel OpenRazer and razerfw's `StandardDriver` use.
  So the updater and razerfw are almost certainly reading **the same device over
  the same transport**. (Inferred — the actual HID transaction happens inside
  `FWUpdaterDLL.dll`; the managed layer never builds a report.)
- **Three bytes vs two.** The updater renders `array[0..2]` as `M.NN.PP`;
  OpenRazer renders two bytes as `v%d.%d`. A device at `1.02.00` would read `1.2`
  under OpenRazer, not `1.0` — so the observed `1.0` is consistent with the
  receiver genuinely being on `1.00.xx`, and `check` reporting outdated is
  **probably correct on the merits**, not merely correct in the safe direction.
  This is stronger than the BlackShark's situation, where the two versions came
  from unrelated protocols. **But it is still inferred**: that OpenRazer's two
  bytes are `array[0]`/`array[1]` of the same field is not proven, and the meaning
  of the third byte is unknown.
- **`devtype` is a selector.** `GetFWVersion` takes a device-type byte
  (`4` here, `7` routes to an entirely different PS4 path). It is **unknown**
  whether other `devtype` values would return the *mouse's* version through the
  receiver. The updater never tries.
- **The mouse's own firmware is unreachable over USB in this updater.** It is read
  only over BLE GATT (below). razerfw therefore has **no read path to the mouse's
  firmware at all** — `1532:009c` reports the receiver. Whether the 2.4 GHz link
  could proxy such a query is **unknown**; the updater does not do it.

## Flash architecture

Two devices, two transports, **sequentially, receiver first**. Read directly from
the `PageIndex` enum and `appContextDevice`'s form list:

```
FormWelcome → FormFWUStep1 (receiver, USB HID) → ConectAtherisMS / AddDfuMS
            → MouseUpdate (mouse, BLE Nordic DFU) → FormSummary
```

`Common.DonglePass` / `Common.MousePass` are the two independent success flags.
If the receiver is already current the button becomes "Next" and the run proceeds
straight to the mouse stage.

### Stage 1 — receiver (`1532:009C`), USB HID via `FWUpdaterDLL.dll`

Read directly from `FormFWUStep1`'s background workers, for the `DockBLVer == 2`
branch that applies to this product:

1. **Read version** — `OpenDevice(0x1532, 0x009C, 0, 0, 4, 91, 0, 0)` →
   `GetFWVersion(h, byte[9], 4)`; compare against `1.02.00`.
2. **Build the image** — parse the Intel-HEX resource lines into `FW.bin` (below).
3. **Enter bootloader** — `EnterDeviceMode(handle, mode: 1)` on the app-mode
   handle, then wait for re-enumeration.
4. **Re-open in bootloader** — `OpenDevice(0x1532, 0x110E, bcdpid: 0x009C,
   blver: 2, reporttype: 12, featurelen: 91, 0, 0)`. Note the **different report
   type (12 vs 4)** and the **`bcdDevice` disambiguator**; an `isGenericDongle`
   flag substitutes `bcdpid = 0x00FD` for generic Razer receivers.
5. **Erase** — `DFUErase(handle, StartAddr, EndAddr)`.
6. **Program** — the whole of `FW.bin` in **`Common.PACKLEN` = 64-byte** chunks:
   `DFUProgram(handle, (byte)len, StartAddr + offset, delaytime: 2, data)`.
   Each call must return `2`.
7. **Verify** — `DFUVerify(handle, len, StartAddr + offset, 2, readback)` per
   64-byte chunk, compared in managed code against the file.
8. **Exit** — re-open the bootloader handle and call `DFUExit(handle)`.

**The on-wire HID bytes are not visible from the managed layer** — `DFUErase` /
`DFUProgram` / `DFUVerify` / `DFUExit` are native. Recovering the actual report
payloads needs Ghidra on `FWUpdaterDLL.dll` or a USB capture.

#### The receiver image is Intel HEX stored as text resources

Read directly (`backgroundWorkerProcessFWData_DoWork`, `DockDevType == 4` /
`DockBLVer != 1` branch). `DeviceUpdater.resources` holds
`DockFWLineNum` = **2958** and `DockFWLine0` … `DockFWLine2957`, each one **line
of an Intel HEX file**:

```
DockFWLine0     :020000040001F9                              (extended linear address → 0x0001____)
DockFWLine1     :10000000405D0020D9040100E1040100F902010073   (16 data bytes at 0x00010000)
…
DockFWLine2956  :0400000500010201F3                          (start linear address 0x00010201)
DockFWLine2957  :00000001FF                                  (EOF)
```

The updater walks the lines, handling **only record types `0x00` (data) and
`0x04` (extended linear address)** — types `0x01`/`0x05` are ignored — and streams
the bytes into `FW.bin` through a 512-byte buffer pre-filled with `0xFF`, so any
address gap is padded with `0xFF`. It records `Common.StartAddr` (first data
address) and `Common.EndAddr` (last address + 1); those are exactly the arguments
later handed to `DFUErase` and used as the programming base.

For this firmware the records are **fully contiguous**, so no padding actually
occurs: `StartAddr = 0x00010000`, `EndAddr = 0x0001B8B0`, image = **47,280 bytes**.

### Stage 2 — mouse (`009D`), Bluetooth LE / Nordic Secure DFU

The mouse has **no USB port** (AA-powered) and is flashed over BLE from Windows'
own Bluetooth stack, not through the 2.4 GHz receiver. Read directly from
`Common` and `MouseUpdate`.

**Two GATT services are involved:**

| UUID | Role |
|---|---|
| `52401523-F97C-7F90-0E7F-6C6F4E36DB1C` | Razer proprietary control service |
| `52401524-…` | write characteristic |
| `52401525-…` | read/notify characteristic |
| `0000FE59-0000-1000-8000-00805F9B34FB` | **Nordic Semiconductor DFU service** |
| `8EC90001-F315-4F60-9FB8-838830DAEA50` | DFU **control point** |
| `8EC90002-F315-4F60-9FB8-838830DAEA50` | DFU **packet** |

The Nordic UUIDs identify the mouse as an **nRF5x running Nordic Secure DFU**
(nRF5 SDK 12+). The updater's field is named `dfumadisonserviceguid` — **"Madison"**
is the project codename, and the runtime files are `Madison_Mouse.dat` /
`Madison_Mouse.bin`.

**Razer control commands are 8-byte GATT writes.** Read directly:

| Purpose | Bytes written to `…1524` | Response on `…1525` |
|---|---|---|
| `GET_FWVER` | `00 00 00 00 00 81 00 00` | `[0..2]` = version → `$"{a[0]:D}.{a[1]:D2}.{a[2]:D2}"`, `[7] == 2` = success |
| `GET_MIDCODE` | `00 00 00 00 01 8D 00 00` | `[0..5]` = the mouse's **BD_ADDR** |
| `ENTER_BL` | `00 02 00 00 01 02 00 00`, then a second write of `01 00` | — (device reboots into DFU) |

Byte `[5]` looks like a command id and `[4]` like a command class — `0x00`/`0x81`
matching Razer's standard "get firmware version" — and `[1]` like a parameter
length. **That mapping is inferred**; only the literal byte arrays and the
response offsets are read directly.

**Finding the bootloader:** the Nordic bootloader advertises at **BD_ADDR + 1**.
The updater computes it two ways — from `GET_MIDCODE`'s response, and by slicing
the 12 hex digits before the `#` that follows `PID` in the WinRT device ID string
— and in both cases does `… + 1`. (Read directly.)

**The user is in the loop.** UI strings confirm the flow requires manual
Bluetooth work in Windows: *"Plug in the wireless USB transceiver directly to your
PC"* → *"While holding the left, right, and middle mouse buttons, switch the mouse
to Bluetooth mode"* → *"Add {0} in the Windows Bluetooth Settings"* → after the
flash, *"Remove {0} from Windows Bluetooth Settings"* — both formatted with
`MouseDfuNam`, i.e. **`DfuDAV2X`**. The bootloader must be **paired as a separate
Bluetooth device**, and the app watches for the `0000FE59-…` service to disappear
before letting the user continue.

**The DFU transfer is stock Nordic Secure DFU** (read directly from
`MouseUpdate`'s workers and `DfuctlCharacteristic_ValueChanged`):

- `06 01` / `06 02` — **Select** object (1 = command/init, 2 = data). The response
  gives `max_size`, `offset`, `crc32`; a matching offset+CRC lets the updater
  **resume** rather than restart.
- `01 <type> <size:u32le>` — **Create** object.
- Payload written to the packet characteristic in **20-byte** chunks,
  write-without-response (ATT MTU 23).
- `03` — **CRC Get**; compared against a locally accumulated CRC-32
  (IEEE 802.3 reflected, `0xEDB88320`).
- `04` — **Execute**.
- Notifications are `60 <opcode> 01 …` (`0x60` = response, `0x01` = success).
- Up to `MAX_RETRY` = 5 whole-transfer retries on CRC mismatch.

#### The mouse image is a signed Nordic DFU package stored verbatim

`UpdateInfo`'s constructor writes two resources straight to disk at startup
(`FileMode.Create`, no transformation):

| Resource | Written to | Meaning |
|---|---|---|
| `InitPKTData` (+ `InitPKTDataLen`, `InitPKTDataCRC`) | `Madison_Mouse.dat` | Nordic **init packet** (signed `dfu-cc` protobuf) |
| `FWPKTData` (+ `FWPKTDataLen`) | `Madison_Mouse.bin` | The **application image** |

Decoding the 143-byte init packet by hand gives (read directly from the protobuf
bytes): `type = APPLICATION`, `sd_size = 0`, `bl_size = 0`,
**`app_size = 95380`**, `hw_version = 52`, `sd_req = [202]`, `fw_version = 65535`,
`hash_type = 3` (SHA-256), signature type ECDSA-P256, 64-byte signature.
`sd_req = 202` is a **SoftDevice FWID**, consistent with an nRF52 SoftDevice —
which SoftDevice/silicon exactly is **not determined** here.

## Extracted image hashes (oracle-verified)

Reproduced by `tools/extract-resources` (new `deathadder` verb) reading
`DeviceUpdater.resources`. **Both images pass their oracles.**

| role | runtime output | size (bytes) | sha256 |
|---|---|---|---|
| `receiver` | `FW.bin` | 47,280 | `48fec022f4efcc22235270dc295cc7c5757a57e701187dc1b0f5f908891c7447` |
| `mouse_init` | `Madison_Mouse.dat` | 143 | `2aaa2fe6c8b0a948b78192ad320d9ef2d81a5fb52d8bad17b7140caacc062f7c` |
| `mouse_app` | `Madison_Mouse.bin` | 95,380 | `d1e0274fdc0bb574f713d6f5d22622798dd0e51deee5521f904deb6c4a1798b3` |

Reproduce with:

```sh
dotnet run --project tools/extract-resources -c Release -- \
    deathadder ~/.cache/razerfw/deathadder-extracted/DeviceUpdater.resources \
               ~/.cache/razerfw/deathadder-fw
```

### The correctness oracles

Stronger than the BlackShark's size-consistency check — the mouse image is
**cryptographically bound** to its metadata.

**Receiver (`FW.bin`):**

- `DockFWLineNum` (2958) equals the number of `DockFWLine*` resources actually
  present.
- **Every** Intel-HEX record's own checksum byte validates (independent parser).
- The data records are **contiguous** from `0x00010000` to `0x0001B8AF` with no
  gaps, so the `0xFF` padding path is never taken and the reproduction must
  satisfy `len(FW.bin) == EndAddr - StartAddr` exactly. It does: 47,280.

**Mouse (`Madison_Mouse.dat` / `.bin`):**

- Both blobs match their declared lengths (`InitPKTDataLen` 143,
  `FWPKTDataLen` 95,380) — they are stored verbatim, so this is near-trivial.
- The init packet's CRC-32 equals the declared `InitPKTDataCRC` (`0xA5676DF3`).
- **The decisive one:** the init packet's `app_size` field is **95,380**, and its
  SHA-256 field — stored byte-reversed, as `nrfutil` writes it — un-reversed is
  `d1e0274f…`, **byte-for-byte the SHA-256 of the extracted `Madison_Mouse.bin`**.
  Razer's own ECDSA-P256 signature covers that hash. The extraction is therefore
  provably the exact image Razer signed, and the mouse's bootloader would reject
  anything else.

## Does the managed layer call `FWUpdaterDLL.dll`? — yes, for the receiver only

Read directly. `DeviceInterface` P/Invokes **32 exports**, all `Cdecl`; the DLL
exports 34 (`DevExist` and `GetDevRegionList` go unused). The flash-relevant ones:

```csharp
[DllImport("FWUpdaterDLL.dll", CallingConvention = CallingConvention.Cdecl, CharSet = CharSet.Ansi)]
internal static extern int DFUErase  (IntPtr handle, uint startaddr, uint endaddr);
internal static extern int DFUProgram(IntPtr handle, byte datasize, uint startaddr, int delaytime, byte[] data);
internal static extern int DFUVerify (IntPtr handle, byte datasize, uint startaddr, int delaytime, byte[] data);
internal static extern int DFUExit   (IntPtr handle);
internal static extern int EnterDeviceMode(IntPtr handle, byte mode);
internal static extern int GetFWVersion(IntPtr handle, byte[] fwver, byte devtype);
internal static extern IntPtr OpenDevice(uint VID, uint PID, ushort bcdpid, float blver,
                                         int reporttype, int featurelen, int inputlen, int outputlen);
internal static extern IntPtr GetBootloaderHandle(uint VID, uint PID, ushort bcdpid, float blver);
internal static extern ushort GetDevPIDInBootloader(IntPtr handle, float blver);
internal static extern int GetBLFWVERInBootloader(IntPtr handle, float blver, byte[] fwver);
```

Plus raw escape hatches — `SendCmd(handle, reportid, cmdcls, cmdid, pktmsb,
pktlsb, paramlen, getrepretry, delay, param, retdata)`, `SetFeatureRpt` /
`GetFeatureRpt`, `ControlIn` / `ControlOut` (WinUSB), `OutData` / `ReadData` /
`CheckPipeID` (bulk pipes) — and housekeeping (`HaveBT`, `DoStopSvc`,
`InstallBLDriver`, `RebootSystem`).

**Compared to `kleborgn/ViperV2ProFWU`** (the public C# Razer *mouse* updater):
the export set is the same family and the signatures match, with one rename —
`DFUWrite(handle, datasize, startaddr, delaytime, data)` there is **`DFUProgram`**
with the identical signature here. `GetBootloaderHandle`, `GetDevPIDInBootloader`,
`GetFWVersion`, `GetBLFWVERInBootloader`, `EnterPS4Bootloader` and `DFUVerify` are
all present. So this device's receiver uses **the same proprietary Razer HID DFU
protocol family** the Viper V2 Pro does — public prior art exists for the *shape*
of the flash sequence, though not for the on-wire bytes.

Two divergences worth recording:

- **`EnterPS4Bootloader` is not used for this product** — it is gated on
  `GetDockDevType() == 7`, and `DockDevType` is `4`. The path taken is
  `EnterDeviceMode(handle, 1)`.
- **The mouse half touches the DLL not at all.** It is pure WinRT
  (`Windows.Devices.Bluetooth.GenericAttributeProfile`) plus stock Nordic DFU.
  That is the headline architectural finding: this updater is **two unrelated
  flashers in one binary**.

## Bootloader-mode PID — **answered for the receiver**

Read directly from the resources:

- **Receiver bootloader USB ID: `1532:110E`**, with `bcdDevice = 0x009C` used to
  tell products apart when several share the bootloader PID (the `isGenericDongle`
  path substitutes `0x00FD`). This is one below the `1532:110D` the master spec
  guessed for the BlackShark — consistent with Razer allocating a small block of
  shared bootloader PIDs, though `110D` remains **unverified** for the headset.
- **The mouse has no bootloader USB PID.** Its bootloader is a BLE peripheral
  advertising as **`DfuDAV2X`** at **BD_ADDR + 1**.
- **Not observed directly.** Nobody has put this device into bootloader mode; the
  PID is what the vendor's resource file declares. `bootloader_usb_id` should be
  recorded as `1532:110e` only with that caveat attached.

## What this means for razerfw

- **`check`:** `1532:009c` is the receiver and reads its own firmware over the
  standard 90-byte report. The **mouse's firmware is not observable** without a
  BLE GATT path — an entirely new transport razerfw does not have. Any future
  "is my mouse up to date" answer for `009D` needs BlueZ, not hidraw.
- **Indexing:** three blobs are hashable and reproducible today (table above).
  `009D` must **not** be indexed as a USB ID.
- **Flashing (a later cycle):** the receiver is a plausible target — proprietary
  Razer HID DFU, prior art in `ViperV2ProFWU`, erase/program/verify/exit with a
  read-back verify step. The mouse is a **different project entirely**: Nordic
  Secure DFU over BLE, with a manual pairing dance that has no obvious headless
  Linux equivalent.

## Open questions

- **The on-wire HID bytes** of `EnterDeviceMode`, `DFUErase`, `DFUProgram`,
  `DFUVerify`, `DFUExit` — all inside `FWUpdaterDLL.dll` (PE32 i386). Needs
  Ghidra, or a USB capture of the updater running. Highest-leverage unknown for a
  receiver flash.
- **`GetFWVersion`'s report layout** — does its 9-byte buffer start at the same
  place as OpenRazer's two bytes, and what is the third byte? Settles the
  `1.0` vs `1.02.00` question definitively. Ghidra on `GetFWVersion` should answer
  it cheaply.
- **`devtype` semantics** — `4` here, `7` = PS4. Could another value read the
  mouse's version through the receiver? Unknown.
- **Why `MouseVID` is `068E`** — not investigated; harmless for razerfw.
- **Which nRF52 / SoftDevice** the mouse runs (`sd_req = 202`, `hw_version = 52`).
  Not needed unless a BLE flash path is ever attempted.
- **`1532:110E` unverified on hardware** — the receiver has never been observed in
  bootloader mode.
