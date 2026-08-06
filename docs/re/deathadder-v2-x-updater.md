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
(`f344bcfa…`); this one is 6,647,296 B **PE32 i386** (`5389180c…`). One Ghidra
pass will not cover both families. (Read directly.)

It is also the **older** artifact by a wide margin. Its archive timestamp inside
the SFX is 2022-03-11, but its PE COFF `TimeDateStamp` is `0x5E159A18` =
**2020-01-08** (the export directory agrees at `0x5E159A17`) — so the archive
mtime is not a build date. For contrast, `BLECustomerFWU.exe`'s COFF stamp is
**2024-02-01**, which *does* match its archive date, and the BlackShark's
`FWUpdaterDLL.dll` stamps at **2023-07-20**. The native flash library shipped
with this mouse is roughly three and a half years older than the app that drives
it, and older still than the headset's.

## Firmware version (the key finding)

Target versions are **string resources** in `DeviceUpdater.resources`, read by the
`UpdateInfo` constructor. There are **two independent devices with two independent
versions**, both currently `1.02.00`:

| Resource key | Value | Meaning |
|---|---|---|
| `ProductName` | `DeathAdder V2 X HyperSpeed` | |
| `DockVID` / `DockPID` | `1532` / `009C` | The 2.4 GHz HyperSpeed **receiver**, over USB HID |
| `DockBLVID` / `DockBLPID` | `1532` / `110E` | The receiver's **bootloader-mode USB ID** |
| `DockBCDPID_BL` | `009C` | Disambiguates products that share the bootloader PID — **inferred** to be the USB `bcdDevice` field, from the parameter name `bcdpid` and the resource key's `_BL` suffix. What is read directly: it is passed to `OpenDevice`/`GetBootloaderHandle`, and the value is read *back* from the device (`GetDevPIDInBootloader`) and compared — `GetBCDPID(h, blver) == GetDockBLBCDDevPID()` gates `blconnect` |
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
razerfw read sources agree — see `docs/hardware-notes.md`), i.e. it reports
**lower than the updater's target**, and `check` calls it outdated. Read the
version-scheme caveat below before treating that as settled: the comparison is
across two renderings of a field only one of which we can see the code for.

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

**No USB code path in the updater ever touches `009D`.** Read directly:

- `GetMousePID()` / `GetMouseVID()` are **never numerically converted** — zero
  occurrences of `Convert.To*(…GetMouse…)`. They are only ever used as substrings
  of a WinRT GATT device-ID match.
- `OpenDev` is called from four sites, all with `GetDockVID`/`GetDockPID` or
  `GetDockBLVID`/`GetDockBLPID`. Never with the mouse pair.
- The USB device-change watcher registers **exactly two** pairs
  (`DeviceListener.AddDevice`, called twice): `1532:009C` and `1532:110E`.

So `009D` **must not be indexed as a USB ID** — it is a BLE identifier that
happens to share the vendor's PID namespace. OpenRazer not knowing it is correct,
not a gap. (This is evidence about what *this updater* does; it is not a proof
about the silicon, but it is what the indexing decision rests on.)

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
  featurelen: 91, 0, 0)`. The literal `91` is read directly; **that 91 = 90 + 1,
  i.e. Razer's standard control report plus a report-ID byte, is inferred** from
  the arithmetic and from the fact that razerfw's `StandardDriver` talks to this
  same device with a 90-byte report. It is *consistent with* the updater and
  razerfw using the same channel, not proof of it — the DLL is opaque here, and
  the managed layer never builds a report.
- **Three bytes vs two.** The updater renders `array[0..2]` as `M.NN.PP`;
  OpenRazer's `razermouse` renders two bytes as `v%d.%d`. A device at `1.02.00`
  would read `1.2` under OpenRazer, not `1.0` — so the observed `1.0` is
  consistent with the receiver genuinely being on `1.00.xx`. **Still inferred**:
  that OpenRazer's two bytes are `array[0]`/`array[1]` of the same field is not
  proven, and the meaning of the third byte is unknown.
- **The `1.0` is a real device read, not a driver constant** (read directly from
  `/usr/src/openrazer-driver-3.12.2/driver/razermouse_driver.c`). That file's
  `razer_attr_read_firmware_version` *does* have a hardcoded branch —
  `DEATHADDER_3_5G` / `..._BLACK` `return sprintf(buf, "v%d.%d\n", 0x01, 0x00);`,
  which would fabricate exactly the value we observe. **`0x009C` is not in that
  branch.** `USB_DEVICE_ID_RAZER_DEATHADDER_V2_X_HYPERSPEED` (defined `0x009C`)
  sits in the large `transaction_id.id = 0x1f` group, which falls through to a
  real `razer_send_payload` and then
  `sprintf(buf, "v%d.%d\n", response.arguments[0], response.arguments[1])`. So the
  device is genuinely answering `arguments[0] = 1, arguments[1] = 0`.

Taken together: the `1.0` is measured, it is rendered in decimal, and `1.02.00`
would not render as `1.0`. That makes "the receiver is genuinely on `1.00.xx`"
the strongly favoured reading — materially better evidence than the BlackShark
had, where the two versions came from unrelated protocols. The residual doubt is
narrow and named: the byte offsets inside `GetFWVersion`, and the third byte.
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

The full `PageIndex` enum, in declaration order, is

```
WelcomePage, DongleUpdate, RemoveDevice, ConectAtherisMS, AddDfuMS,
MouseUpdate, FormSummary, ConectDFUMS, RemoveDFUMS, NodeviceDetect, Close
```

— `appContextDevice` instantiates one form per entry and navigates by setting
`Common.NextPage`, so the order above is *not* the traversal order. The path this
product actually takes:

```
FormWelcome
  → FormFWUStep1      (receiver: read version, HID flash)
  → ConectAtherisMS   (if the mouse is not yet reachable over BLE: pair it)
    / AddDfuMS        (if it is: send ENTER_BL, then pair "DfuDAV2X")
  → MouseUpdate       (mouse: Nordic Secure DFU over GATT)
  → RemoveDfuMS       (unpair the DFU device; watches for FE59 to disappear)
  → FormSummary       (or ConectDFUMS, on a retry)
  → Close
```

with `NoDeviceDetect` as the dead-end when nothing is plugged in and
`RemoveDevice` used only by other products in this shared shell (`MousePID ==
"0F2D"`), not by ours. **`RemoveDfuMS` is the stage that owns the FE59-removal
gate** described under "The user is in the loop" below — a reader reconstructing
the sequence needs it.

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

⚠ **Three things a port would plausibly get wrong**, all read directly:

- **`DFUVerify`'s return code is discarded.** The call site is a bare
  `device.VerifyFW(zero, (byte)len, StartAddr + offset, 2, readback);` with no
  assignment; the *only* verification is the managed byte-by-byte loop over
  `readback` vs the file. A port must not treat the status as meaningful, and
  must not skip the comparison on the strength of a "success" return.
- **`delaytime` is PID-conditional.** It is `2` for this product but `10` for
  `DockPID` `007E` / `0C04`, in both `DFUProgram` and `DFUVerify`. Do not carry
  the `2` to the next device without re-deriving it.
- **The bootloader handle is opened with a different `reporttype`** (`12`) than
  the app-mode handle (`4`), while `featurelen` stays `91`. Reusing the app-mode
  parameters against the bootloader PID is a silent mismatch.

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

The mouse is flashed over BLE from Windows' own Bluetooth stack, not through the
2.4 GHz receiver. Everything below is read directly from `Common` and
`MouseUpdate` — **except** the fact that the mouse is AA-powered and has no USB
port, which is product knowledge recorded in `docs/hardware-notes.md`, not
something the decompile shows.

**Two GATT services are involved:**

| UUID | Role |
|---|---|
| `52401523-F97C-7F90-0E7F-6C6F4E36DB1C` | Razer proprietary control service |
| `52401524-…` | write characteristic |
| `52401525-…` | read/notify characteristic |
| `0000FE59-0000-1000-8000-00805F9B34FB` | **Nordic Semiconductor DFU service** |
| `8EC90001-F315-4F60-9FB8-838830DAEA50` | DFU **control point** |
| `8EC90002-F315-4F60-9FB8-838830DAEA50` | DFU **packet** |

These are the stock **Nordic Secure DFU** UUIDs (nRF5 SDK 12+). Strictly they show
only that the *host side* speaks Nordic Secure DFU; they do not by themselves
prove what silicon is on the other end. The stronger evidence for Nordic silicon
is the **signed init packet's `sd_req` field — a SoftDevice FWID** (below), which
only a Nordic SoftDevice consumes. Which Nordic part it is remains open (see Open
questions). The updater's field is named `dfumadisonserviceguid` and the runtime
files are `Madison_Mouse.dat` / `Madison_Mouse.bin`, so **"Madison" is presumed to
be Razer's project codename** for the device.

**Razer control commands are 8-byte GATT writes.** Read directly:

| Purpose | Bytes written to `…1524` | Response on `…1525` |
|---|---|---|
| `GET_FWVER` | `00 00 00 00 00 81 00 00` | `[0..2]` = version → `$"{a[0]:D}.{a[1]:D2}.{a[2]:D2}"` |
| `GET_MIDCODE` | `00 00 00 00 01 8D 00 00` | `[0..5]` = the mouse's **BD_ADDR** |
| `ENTER_BL` | `00 02 00 00 01 02 00 00`, then a second write of `01 00` | — (device reboots into DFU) |

Byte `[5]` looks like a command id and `[4]` like a command class — `0x00`/`0x81`
matching Razer's standard "get firmware version" — and `[1]` like a parameter
length. **That mapping is inferred**; only the literal byte arrays and the
response offsets are read directly.

⚠ **The success guard is two-part**, and a port that checks only the status byte
will accept garbage. Both handlers gate on `array[0] >= 1 && array[7] == 2`
(written as `if (array[0] < 1 || array[7] != 2) return;` in the `GET_FWVER` path):
`[7] == 2` is `CMD_SUCCESS` from the `FWCMDStatus` enum, **and** `[0] >= 1` — the
major-version / first BD_ADDR byte — must be non-zero.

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
bytes, `dfu-cc` field numbering):

| field | # | value |
|---|---|---|
| `fw_version` | 1 | 65535 (`0xFFFF`) |
| `hw_version` | 2 | 52 |
| `sd_req` | 3 | `[202]` |
| `type` | 4 | 0 = `APPLICATION` |
| `sd_size` | 5 | 0 |
| `bl_size` | 6 | 0 |
| `app_size` | 7 | **95380** |
| `hash` | 8 | `hash_type = 3` (SHA-256) + 32 bytes |
| `is_debug` | 9 | false |
| `boot_validation` | 10 | one entry, `{ type = 1, bytes = <empty> }` |

wrapped in a `SignedCommand` with `signature_type = ECDSA_P256_SHA256` and a
64-byte signature. `sd_req = 202` is a **SoftDevice FWID** — the field only a
Nordic SoftDevice consumes, and the load-bearing evidence that this is Nordic
silicon. Which SoftDevice/part exactly is **not determined** here.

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
  path substitutes `0x00FD`; see the inference note in the resource table). This
  is **one above** the `1532:110D` the master spec guessed for the BlackShark
  (`0x110E = 0x110D + 1`) — consistent with Razer allocating a small contiguous
  block of shared bootloader PIDs, though `110D` remains **unverified** for the
  headset.
- **The mouse has no bootloader USB PID.** Its bootloader is a BLE peripheral
  advertising as **`DfuDAV2X`** at **BD_ADDR + 1**.
- **Not observed directly.** Nobody has put this device into bootloader mode; the
  PID is what the vendor's resource file declares. `bootloader_usb_id` should be
  recorded as `1532:110e` only with that caveat attached.

## What this means for razerfw

- **`check`:** `1532:009c` is the receiver, and razerfw reads its firmware over
  the standard 90-byte report. **This updater never reads the mouse's own
  firmware over USB** — only over BLE GATT, a transport razerfw does not have.
  Any future "is my mouse up to date" answer for `009D` needs BlueZ, not hidraw.
- **Indexing:** three blobs are hashable and reproducible today (table above).
  `009D` must **not** be indexed as a USB ID. **`bootloader_usb_id` stays `null`**
  — `1532:110E` is vendor-declared and unobserved, and should gate any future
  flash rather than be trusted into one.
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
- **Which Nordic part / SoftDevice** the mouse runs (`sd_req = 202`,
  `hw_version = 52`). The SoftDevice FWID says "Nordic"; it does not say which
  silicon. Not needed unless a BLE flash path is ever attempted.
- **`1532:110E` unverified on hardware** — the receiver has never been observed in
  bootloader mode.
