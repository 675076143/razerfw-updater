# RE: Razer mouse-receiver flash protocol (`FWUpdaterDLL.dll`)

Static reverse-engineering of the **native** half of Razer's DeathAdder V2 X
HyperSpeed updater — the on-wire USB/HID bytes that
`docs/re/deathadder-v2-x-updater.md` could only name as opaque P/Invokes. That
document is the map; this one is the territory. Read it first.

**No firmware blob or extracted `.exe` content is committed** (CLAUDE.md
constraint 1). Hashes, report layouts and findings only; vendor code is described,
not pasted.

## Confidence labels

Every section is tagged. The three levels mean exactly this:

- **confirmed** — read directly out of the disassembly/decompilation of this
  binary, or out of a source file on this machine. Reproducible by anyone with
  the same file.
- **inferred** — deduced from surrounding code, the PE import table, the managed
  caller, or platform semantics. Reasonable, but not proven by the bytes.
- **unknown** — not established. Listed in **Gaps**.

**Nothing here is validated against a USB capture.** See the closing section
before implementing anything from this document.

## Target

| | |
|---|---|
| Path | `~/.cache/razerfw/deathadder-extracted/FWUpdaterDLL.dll` |
| Size | 6,647,296 bytes |
| sha256 | `5389180cd95ac6aa8c73c72ec523a2631187219a5b0a2f22de4e1dfc2ff24a16` |
| Format | PE32, Intel **i386** (32-bit), 8 sections, ImageBase `0x10000000` |
| PE `TimeDateStamp` | `0x5E159A18` = **2020-01-08** |
| Exports | 34, all `__cdecl` |

**Not packed, not obfuscated** (confirmed): section entropies are 6.25 (`.text`)
and 5.35 (`.rdata`), the import table is a plain unencrypted **20**-DLL list with
**no delay-imports**, and the code disassembles linearly with normal MSVC
prologues and `/GS` stack cookies.

**The 6.6 MB is almost entirely statically-linked MFC** (confirmed). All 34
exports live in a single ~13 KB span, RVA `0x0000ac00`–`0x0000de30`. Everything
of interest is in that span; the other 99.8% is CRT/MFC/GDI+ boilerplate. This is
why the job was tractable.

## Transport verdict — application and bootloader are both plain HID

**confirmed.**

### The evidence

The DLL imports from three device-access libraries:

| Library | Imports |
|---|---|
| `HID.DLL` | `HidD_GetHidGuid`, `HidD_SetFeature`, `HidD_GetFeature`, `HidD_GetPreparsedData`, `HidD_FreePreparsedData`, `HidP_GetCaps` |
| `SETUPAPI.dll` | `SetupDiGetClassDevsW`, `SetupDiEnumDeviceInterfaces`, `SetupDiGetDeviceInterfaceDetailW`, `SetupDiEnumDeviceInfo`, `SetupDiGetDeviceRegistryPropertyW`, `SetupDiDestroyDeviceInfoList` |
| `WINUSB.DLL` | `WinUsb_Initialize`, `WinUsb_ControlTransfer`, `WinUsb_ReadPipe`, `WinUsb_WritePipe`, `WinUsb_QueryPipe`, `WinUsb_QueryInterfaceSettings`, `WinUsb_SetPipePolicy`, `WinUsb_GetDescriptor`, `WinUsb_Free` |

**`DeviceIoControl` is not imported at all** (confirmed) — there are no hand-rolled
HID IOCTLs; every HID transfer goes through `HidD_SetFeature`/`HidD_GetFeature`.

Cross-referencing the WinUSB and HID IAT slots against the export map places every
call site exactly:

| Export | HID | WinUSB |
|---|---|---|
| `GetFWVersion`, `EnterDeviceMode`, `DFUErase`, `DFUProgram`, `DFUVerify`, `DFUExit`, `BackToDefult`, `SendCmd`, `SetActiveProfile`, `GetEditionID` | ✅ (via the shared transact helper — all ten call sites) | — |
| `SetFeatureRpt`, `GetFeatureRpt`, `GetPS4FWVerion`, `EnterPS4Bootloader`, `DevExist` | ✅ | — |
| `ControlIn`, `ControlOut` | — | ✅ `WinUsb_ControlTransfer` |
| `OutData`, `ReadData`, `CheckPipeID` | — | ✅ pipes |
| `GetDevPIDInBootloader`, `GetBLFWVERInBootloader` | ✅ *or* | ✅ — **branches on `blver`** |

**The entire flash path is HID feature reports. No WinUSB call is reachable from
it.**

### `blver` is the transport discriminator

`GetDevPIDInBootloader(handle, float blver)` and `GetBLFWVERInBootloader` both
open with the same float comparison chain against `.rdata` constants (confirmed —
constants read out of the file):

```
blver == 1.0f || blver == 1.1f || blver == 3.0f   →  WinUsb_Initialize + WinUsb_GetDescriptor
blver == 2.0f                                     →  HID feature report (class 0x10)
```

**This product is `DockBLVer = 2`** — so it takes the HID branch. The managed
layer agrees, and states it as a literal ternary (confirmed, from the cached
ilspy output):

```csharp
zero = ((Common.updateInfo.GetDockBLVer() != 2f)
        ? device.OpenBootloader(...)                       // GetBootloaderHandle → custom GUID
        : device.OpenDev(..., 12, 91, 0, 0));              // OpenDevice → HID
```

So: **bootloader generations 1, 1.1 and 3 are WinUSB/vendor-class; generation 2 —
ours — is HID.** That is why `InstallBLDriver` exists in the export table and why
this product never calls it.

### Verdict

| Mode | Transport | Confidence |
|---|---|---|
| Application (`1532:009C`) | **USB HID**, 91-byte feature reports, `HidD_SetFeature` / `HidD_GetFeature` | confirmed |
| Bootloader (`1532:110E`, `blver 2`) | **USB HID**, identical 91-byte feature reports | confirmed *in the code*; the device has never been observed in bootloader mode |
| — | **Razer's updater implements no USB-DFU-class path.** No DFU descriptor parsing, no `DFU_DNLOAD`, no standard DFU state machine anywhere in the binary; the `DFU*` export names are Razer's, not the USB-IF's. | confirmed |
| — | **The bootloader therefore does not present a standard DFU interface** (`0xFE`/`0x01`) — or if it does, nothing uses it. | **inferred**: an argument from absence in *host* code. On the `blver 2` path the DLL never enumerates the bootloader's descriptors at all, so it cannot witness what interfaces the device exposes. Errs safe. |

This largely answers the master spec's highest-leverage open question **for this
device family**: whatever else the bootloader may expose, **the channel Razer
actually flashes over is proprietary HID**, so a Linux flasher would need nothing
but `hidraw` — no libusb, no kernel driver detach beyond whatever OpenRazer holds.
The stronger claim "the bootloader has no DFU interface" is an inference from
absence, not an observation (see the verdict table); it does not change the
implementation route, only what may additionally be true.

## The report frame

**confirmed.** Every HID export builds the same 91-byte stack buffer, `memset` to
zero, and hands it to a shared transact helper at `0x1000ad30`.

```
off   field                    notes
  0   HID report ID            always 0x00 in every observed call
  1   status
  2   transaction_id           always 0x00 (only ever written with 0x00, at 0x1000b283)
  3   remaining_packets  (hi)  SendCmd calls this "pktmsb"
  4   remaining_packets  (lo)  SendCmd calls this "pktlsb"
  5   protocol_type            always 0x00 — never written by any export
  6   data_size
  7   command_class
  8   command_id
  9   arguments[0]
 ...  … 80 argument bytes …
 88   arguments[79]
 89   crc
 90   reserved
```

**Bytes 1–90 are exactly OpenRazer's `struct razer_report`**, prefixed by a
one-byte HID report ID. Three independent confirmations:

1. **The CRC routine matches byte-for-byte.** The helper at `0x1000acd0` is called
   with `buffer + 1` and does `for (i = 2; i < 0x58; i++) crc ^= p[i];
   p[0x58] = crc`. OpenRazer's `razer_calculate_crc`
   (`/usr/src/openrazer-driver-3.12.2/driver/razercommon.c:131`) is
   `for (i = 2; i < 88; i++) crc ^= _report[i];` stored at `report->crc`
   (offset 88). Identical, including the two skipped leading bytes.
2. **`SendCmd` names the fields.** The generic escape-hatch export
   `SendCmd(handle, reportid, cmdcls, cmdid, pktmsb, pktlsb, paramlen, getrepretry, delay, param, retdata)`
   writes `reportid`→off 0, `pktmsb`→off 3, `pktlsb`→off 4, `paramlen`→off 6,
   `cmdcls`→off 7, `cmdid`→off 8, and `memcpy`s `param` to off 9. The managed
   P/Invoke signature supplies the names; the native code supplies the offsets.
3. **The response validator reads them as such** (below).

`FeatureReportByteLength` is required to equal **91** at open time (confirmed —
see *Opening a device*), so the managed layer's `featurelen: 91` is not a
coincidence: it is checked against the HID descriptor. The managed RE doc marked
"91 = 90 + 1" as *inferred*; it is now **confirmed**.

**inferred:** when the report ID is `0x00` (no report IDs in the collection),
Windows strips byte 0 and the USB `SET_REPORT(Feature)` payload on the wire is the
90 remaining bytes. That is standard Windows HID behaviour, not something this DLL
demonstrates. On Linux the same 91-byte convention applies to `HIDIOCSFEATURE`.

### The transact helper (`0x1000ad30`)

**confirmed.** Signature: `transact(HANDLE h, uint8 *buf, int getrepretry, int delay)`.

```
if (h == NULL || h == INVALID_HANDLE_VALUE) return 0;

exp_tid   = buf[2];  exp_class = buf[7];  exp_id = buf[8];

for (outer = 0; outer < 3; outer++) {
    spin_delay(delay);
    for (inner = 0; inner < 3; inner++) {
        crc(buf + 1);                                  // recomputed every attempt
        if (HidD_SetFeature(h, buf, 91)) break;
        spin_delay(delay);
        if (inner == 3) return 4;                      // SetFeature never succeeded
    }
    memset(rbuf, 0, 91);  rbuf[0] = buf[0];            // once, outside the poll loop
    for (j = 0; j < getrepretry; j++) {
        spin_delay(delay);
        if (!HidD_GetFeature(h, rbuf, 91)) continue;
        if (rbuf[2] != exp_tid || rbuf[8] != exp_id || rbuf[7] != exp_class) continue;
        if (rbuf[1] == 0x00 || rbuf[1] == 0x01) continue;         // not ready / busy → poll again
        if (rbuf[1] == 0x02) { memcpy(buf, rbuf, 91); return 2; } // SUCCESS
        break;                                                    // any other status → outer retry
    }
}
return 6;
```

Load-bearing details a port must not smooth over:

- **Only `2` means success**, and only because the device's status byte
  (`rbuf[1]`) is `0x02`. Every export returns this value unchanged. The managed
  layer's `if (2 == GetFWVersion(...))` is checking the device's status, not a
  library-local code.
- **Return codes are `0` (bad handle), `2` (success), `4` (SetFeature failed
  3×), `6` (3 outer attempts exhausted).** The function computes intermediate
  status values 1/3/5 into a local that it **never returns** — dead stores. Do
  not build a richer error taxonomy on this; the DLL does not expose one.
- **The reply is matched on `transaction_id`, `command_class` and `command_id`,
  and a mismatch is silently ignored** rather than treated as an error. On a
  device with other traffic in flight this is how it resynchronises.
- **`delay` is a spin-wait, not `Sleep`.** `0x1000ac00` busy-loops on
  `QueryPerformanceCounter`/`QueryPerformanceFrequency` until `delay`
  milliseconds have elapsed. Units are milliseconds (confirmed by the constant
  arithmetic). It burns a core; a Linux port should use a real sleep.
- The delay is applied **before** the first `SetFeature` and **before** each
  `GetFeature`, not after.

## Command reference

**confirmed** — every row read directly out of the disassembly. `retry`/`delay` are
the `getrepretry`/`delay` arguments each export passes to the helper.

| Export | class | id | `data_size` | arguments sent | retry | delay |
|---|:--:|:--:|:--:|---|:--:|---|
| `GetFWVersion` (devtype == 4) | `0x00` | **`0x93`** | 8 | none | 5 | 20 ms |
| `GetFWVersion` (devtype != 4) | `0x00` | **`0x87`** | 8 | none | 5 | 20 ms |
| `EnterDeviceMode` | `0x00` | `0x04` | 2 | `[mode, 0x00]` | 5 | 2 ms |
| `BackToDefult` | `0x00` | `0x0B` | 1 | `[0x01]` | 2 | 200 ms |
| `GetDevPIDInBootloader` (blver 2) | `0x10` | `0x80` | 9 | none | 5 | 2 ms |
| `DFUErase` | `0x10` | `0x01` | 8 | `start` BE32, `end` BE32 | 5 | 2 ms |
| `DFUProgram` | `0x10` | `0x02` | **8** ⚠ | `[len, addr BE32, data…]` | 5 | caller's `delaytime` |
| `DFUVerify` | `0x10` | **`0x83`** | 5 | `[len, addr BE32]` | 5 | caller's `delaytime` |
| `DFUExit` | `0x10` | `0x05` | 0 | none | **1** | 2 ms |

Response parsing:

| Export | reads |
|---|---|
| `GetFWVersion` | zeroes the caller's 9 bytes, then copies `arguments[0..7]` into `fwver[0..7]`; `fwver[8]` stays `0` |
| `DFUVerify` | zeroes 5 bytes of the caller's buffer, then copies `arguments[5 .. 5+n-1]` where **`n` is the device-echoed `arguments[0]`** |
| `GetDevPIDInBootloader` (blver 2) | returns `(arguments[7] << 8) \| arguments[8]` |
| `DFUErase`, `DFUProgram`, `DFUExit`, `EnterDeviceMode` | status only |

### Things a reimplementation will get wrong

All **confirmed**:

- ⚠ **`DFUProgram` hardcodes `data_size = 0x08`** even though it populates
  `5 + n` argument bytes (69 for a 64-byte chunk). Every other command sets
  `data_size` to its true argument count. This looks like a copy-paste from
  `DFUErase`, but the device evidently accepts it. **Reproduce the literal `8`;
  do not compute it.** Whether the device ignores `data_size` for class `0x10`,
  or whether `8` carries some other meaning here, is **unknown**.
- ⚠ **`DFUVerify`'s read-back length comes from the device**, not the request, and
  it overruns **both** buffers. The DLL `memcpy`s `arguments[0]` bytes — a
  device-supplied byte, so up to 255 — **from** frame offset 14 (`args + 5`),
  which is only 77 bytes from the end of its own 91-byte stack frame, so a
  maximal length reads ~178 bytes past it; and **into** a caller buffer it zeroed
  only 5 bytes of. The managed caller allocates
  `new byte[(byte)array7.Length]` — **64 bytes** (`BLECustomerFWU`, line 7284) —
  so any echoed length above 64 is a concrete heap overflow in Razer's own tool,
  not a hypothetical one. A port must clamp to the requested length on both
  sides.
- ⚠ **`transaction_id` is `0x00` on every command**, including the DFU ones —
  left at its `memset` value everywhere except `GetFWVersion`'s `devtype != 4`
  branch, which redundantly writes `0x00` over it. This differs from OpenRazer
  (below).
- ⚠ **`DFUExit` polls only once** (`getrepretry = 1`) because the device reboots
  and will not answer. Treat a timeout there as expected, not as failure.
- ⚠ **Addresses are big-endian** in the report, while the managed layer holds
  them as native little-endian `uint`s.
- ⚠ `GetFWVersion` selects its command from `devtype` with a **binary branch**,
  not a table: `devtype == 4 → 0x93`, anything else `→ 0x87`.

## Priority 1 — what `GetFWVersion` actually puts on the wire

**confirmed**, and the answer is: **not what OpenRazer sends.**

`GetFWVersion(handle, byte[9] fwver, byte devtype)` with `devtype = DockDevType = 4`
emits:

```
command_class 0x00   command_id 0x93   data_size 0x08   transaction_id 0x00
```

and copies the 8 returned `arguments` bytes into the caller's buffer. The managed
layer then renders `arguments[0..2]` as `M.NN.PP` (the "nxp" image) or
`arguments[4..6]` (the "flash" image) — so the single 8-byte reply carries **two
independent 3-byte version triples**, at `args[0..2]` and `args[4..6]`. The roles
of `args[3]` and `args[7]` are **unknown**.

OpenRazer, for the same PID `0x009C`, sends (confirmed, from
`/usr/src/openrazer-driver-3.12.2/driver/`):

```
command_class 0x00   command_id 0x81   data_size 0x02   transaction_id 0x1f
```

(`razerchromacommon.c:69` for the command; `razermouse_driver.c:783` puts
`DEATHADDER_V2_X_HYPERSPEED` in the `transaction_id.id = 0x1f` group of
`razer_attr_read_firmware_version`) and renders `arguments[0..1]` as `v%d.%d`,
giving the observed `1.0`.

### The comparison, stated exactly

| | Updater | OpenRazer |
|---|---|---|
| `command_class` | `0x00` | `0x00` |
| `command_id` | **`0x93`** | **`0x81`** |
| `data_size` | **`8`** | **`2`** |
| `transaction_id` | **`0x00`** | **`0x1f`** |
| bytes rendered | `args[0..2]` → `M.NN.PP` | `args[0..1]` → `v%d.%d` |

**These are two different commands.** The buffers are therefore *not*
demonstrably the same field, and the sibling document's hope that Ghidra would
"answer it cheaply" resolves the opposite way from the convenient outcome:

- **Confirmed:** the updater does **not** use command `0x81`. The managed RE doc
  read `featurelen: 91` as *"consistent with the updater and razerfw using the
  same channel, not proof of it — the DLL is opaque here"*, and labelled it
  inferred. That caution was well placed and the reading was right as far as it
  went: the *channel* is the same (91-byte Razer feature reports). What the DLL
  now adds is that the **command differs**, which is the part no one could see.
- **Unknown:** whether `0x93`'s `args[0..2]` and `0x81`'s `args[0..1]` are views
  of the same stored version. A device on `1.02.00` would plausibly answer `0x81`
  with `01 02`, which OpenRazer would render `v1.2` — and we observe `v1.0`. So
  the "receiver is genuinely on `1.00.xx`" reading still stands, and `check`
  still errs in the safe direction. But it now rests on the two commands agreeing,
  which is **not established**.
- **Confirmed and worth noting:** the updater gets an answer using
  `transaction_id 0x00` while OpenRazer needs `0x1f` for this PID. Either the
  device accepts `0x00` as a wildcard on this command, or the two are talking to
  different HID interfaces/collections. **Unknown which.** The transact helper
  *validates* that the reply echoes `0x00`, so the device does echo it.

**This narrows the standing open question rather than closing it.** The cheap
decisive test is not Ghidra: it is sending `0x00/0x93/data_size 8` to the device
from Linux and comparing `args[0..2]` against the `1.0` that `0x00/0x81` returns.
That is a **read-only** operation on the application-mode handle and needs no
bootloader entry — see **Gaps**.

## Priority 3 — opening a device

**confirmed.**

`OpenDevice(VID, PID, bcdpid, blver, reporttype, featurelen, inputlen, outputlen)`
formats VID and PID as `%04X` wide strings and delegates to a worker at
`0x1000b940`, which:

1. `HidD_GetHidGuid()` → `SetupDiGetClassDevsW(hidGuid, NULL, NULL, 0x12)`
   (`DIGCF_PRESENT | DIGCF_DEVICEINTERFACE`) — **the stock HID interface class**,
   not a vendor GUID.
2. Enumerates interfaces, fetches each `DevicePath`, and matches the `%04X` VID
   and PID strings as substrings.
3. `CreateFileW` on the matching path.
4. Filters on HID capabilities via `HidD_GetPreparsedData` + `HidP_GetCaps`
   (success compared against `HIDP_STATUS_SUCCESS` = `0x00110000`).

### `reporttype` is a bitmask over `HIDP_CAPS`

This was undocumented in the managed RE. The caps matcher at `0x1000af40` takes
`(handle, reporttype, featurelen, inputlen, outputlen)` and applies:

| bit | value | check |
|---|---|---|
| 0 | `1` | `caps.InputReportByteLength == inputlen` |
| 1 | `2` | `caps.OutputReportByteLength == outputlen` |
| 2 | `4` | `caps.FeatureReportByteLength == featurelen` |
| 3 | `8` | *(handled by the caller, below)* |

and the caller then does:

```
if (reporttype & 8) {
    if (bcdpid != GetDevPIDInBootloader(handle, blver)) → reject, keep enumerating
}
```

So the two documented values decompose cleanly:

- **`reporttype = 4`** (app mode) — require `FeatureReportByteLength == 91`. No
  bootloader check. Called with `bcdpid = 0`, `blver = 0f`.
- **`reporttype = 12`** (bootloader) — require `FeatureReportByteLength == 91`
  **and** require the device to report `bcdpid` back.

### ⚠ Correction to the managed RE doc

`docs/re/deathadder-v2-x-updater.md` records `DockBCDPID_BL` = `009C` as
"**inferred** to be the USB `bcdDevice` field". That is **true only for
`blver` 1, 1.1 and 3**, where `GetDevPIDInBootloader` really does call
`WinUsb_GetDescriptor(DEVICE)` and read offset 12 — `bcdDevice` — and even logs it
as `"GetDevPIDInBootloader bcdDevice: %04X"`.

**For `blver 2` — this product — it is not the USB `bcdDevice` at all.** It is a
HID query, `class 0x10 / id 0x80 / data_size 9`, whose reply supplies the value as
`arguments[7] << 8 | arguments[8]`. The `bcdDevice` name is inherited from the
other branch. Anyone porting the bootloader-identification step must send a HID
report, not read a device descriptor.

⚠ That branch also **stores the transact return code at `[ebp-0x90]` and never
reads it** (confirmed). So a failed transaction is indistinguishable from a
successful one, and the function returns `0x0000` — read out of the response
buffer that `memset` zeroed. Against the `bcdpid` check in step 6 that happens to
**fail safe** (`0x0000 != 0x009C`, so the device is rejected), but by accident
rather than design. A port should check the status explicitly instead of relying
on the zeroed buffer.

(`GetBLFWVERInBootloader` is the mirror image: for `blver` 1/1.1/3 it reads a USB
**string** descriptor over WinUSB. For `blver 2` it returns no version — but it
does **not** leave the caller's buffer untouched: it **zeroes 5 bytes** of it and
returns `0`. The `blver == 2` test is easy to miss because it is done in
**double** precision — `cvtss2sd` then `ucomisd` against a QWORD `2.0` at
`0x105ab520` — so it is invisible to a scan for 4-byte float constants, whose low
dword reads as `0.0`. **confirmed**; this corrects an earlier reading in this
document's own drafting.)

### `GetBootloaderHandle`

**confirmed, and not used by this product.** It enumerates on a custom
device-interface GUID `{C9348766-D27C-41EE-B2BE-EA9412F72B52}` — a WinUSB-style
vendor interface, not `HidD_GetHidGuid`. The managed layer calls it only on the
`GetDockBLVer() != 2f` branch. Its existence, together with `InstallBLDriver`,
`UnstallBLDriver` and the WinUSB pipe exports, is the evidence that **other**
Razer products expose a vendor-class bootloader. Ours does not.

## Reconstruction — the flash sequence

How a phase-3b implementer would follow it. Steps and byte layouts are
**confirmed** unless marked. Managed-layer ordering is from
`docs/re/deathadder-v2-x-updater.md` (independently audited); the report bytes are
from this work.

Notation: `REPORT(class, id, data_size, args…)` = the 91-byte frame above, report
ID `0x00`, status `0x00`, transaction_id `0x00`, remaining_packets `0x0000`,
protocol_type `0x00`, CRC = XOR of frame bytes 3…88 written to byte 89.
Every step means "`HidD_SetFeature`-equivalent write, then poll with
`HidD_GetFeature`-equivalent reads until `status == 0x02`", per the transact
helper.

1. **Open the application device.** `1532:009C`, HID, the interface whose
   `FeatureReportByteLength == 91`.
   *Linux: the matching `/dev/hidraw*`; feature-report length is discoverable
   from the report descriptor (inferred — the DLL uses `HidP_GetCaps`, which has
   no direct Linux analogue; you would parse the descriptor or just try).*
2. **Read the current version.** `REPORT(0x00, 0x93, 8)` → `args[0..2]` is
   `M.NN.PP`. Retry 5, delay 20 ms. Compare against `1.02.00` with a **string**
   comparison (that is what the managed layer does).
3. **Build the image.** Intel-HEX lines from `DeviceUpdater.resources` → 47,280
   bytes, `StartAddr = 0x00010000`, `EndAddr = 0x0001B8B0`. See the managed RE
   doc; unchanged by this work.
4. **Enter the bootloader.** `REPORT(0x00, 0x04, 2, mode=0x01, 0x00)`.
   Retry 5, delay 2 ms. **⚠ See the safety note below — this is the same command
   OpenRazer uses for its `device_mode` attribute.**
5. **Wait for re-enumeration.** The device drops off and returns as `1532:110E`.
   The settling time is **unknown** — the DLL does not own this wait; the managed
   layer's UI does, and the exact value was not re-derived here.
6. **Re-open in bootloader mode.** `1532:110E`, again HID, again
   `FeatureReportByteLength == 91`, **plus** the identity check:
   send `REPORT(0x10, 0x80, 9)` and require
   `(args[7] << 8) | args[8] == 0x009C`. Reject and keep enumerating otherwise.
   (`0x00FD` substitutes for generic Razer receivers.)
7. **Erase.** `REPORT(0x10, 0x01, 8, start BE32, end BE32)` — i.e.
   `args = 00 01 00 00 00 01 B8 B0`. Retry 5, delay 2 ms. Must return status
   `0x02`.
8. **Program**, in **64-byte** chunks (`Common.PACKLEN`) across the whole image:
   `REPORT(0x10, 0x02, 8, args[0]=chunk_len, args[1..4]=addr BE32, args[5..]=chunk)`.
   `delaytime = 2` for this product (**PID-conditional — `007E`/`0C04` use `10`**).
   Note `data_size` is the literal `8`, not `5 + chunk_len`. Each call must return
   `2`.
9. **Verify**, per 64-byte chunk:
   `REPORT(0x10, 0x83, 5, args[0]=len, args[1..4]=addr BE32)`; the reply carries
   the read-back at `args[5..]` with length echoed in `args[0]`.
   **⚠ `DFUVerify`'s return code is discarded — by the *managed caller*, not the
   DLL.** The DLL returns it normally (`mov eax,[ebp-0x64]; ret`); the C# call
   sites are bare statements (`BLECustomerFWU`, lines 7287 and 7291), so in
   Razer's tool the only real check is the managed byte-by-byte comparison
   against the image. A port should do **both**: check the status *and* compare
   the bytes.
10. **Exit.** Re-open the bootloader handle, then `REPORT(0x10, 0x05, 0)`, retry
    **1**, delay 2 ms. Expect no reply; the device reboots into the application.

Unknowns inline: step 5's timing; whether step 7's erase is synchronous or needs
extra polling beyond the helper's 3×5 attempts (**unknown** — the helper's budget
is all the DLL provides, and a flash erase can easily exceed 30 ms); whether a
partial or failed program leaves the device recoverable by re-entering step 7
(**unknown**).

### ⚠ Safety note: bootloader entry is a command OpenRazer already sends

**confirmed, and the single most important finding for a Linux implementer.**

`EnterDeviceMode` is `command_class 0x00 / command_id 0x04 / data_size 2` — which
is **exactly** OpenRazer's `razer_chroma_standard_set_device_mode(mode, param)`
(`razerchromacommon.c:25`). OpenRazer clamps the argument:

```c
if(mode != 0x00 && mode != 0x03) { // Explicitly blocking the 0x02 mode
    mode = 0x00;
}
param = 0x00;
```

The updater sends **`mode = 0x01`**.

**There are two differences, not one** (confirmed). Besides the argument, the
`transaction_id` differs: OpenRazer's `device_mode` write for this PID goes out
with `transaction_id = 0x1f` (`razermouse_driver.c:3768`), while the updater
sends `0x00`. **Whether the device requires a particular transaction id to honour
`mode = 0x01` is unknown** — it may be a second accidental barrier, or it may be
irrelevant. Do not assume either (Gap 12).

So the distance between "set the mouse to driver mode" and "reboot the mouse into
a bootloader from which there is no Linux recovery path" is one argument byte —
plus possibly one transaction-id byte — in a command OpenRazer deliberately
refuses to pass through unclamped.

**This is not theoretical.** On any machine running OpenRazer, the clamp is the
only thing standing between an ordinary sysfs write and bootloader entry
(all confirmed, `razermouse_driver.c`):

- `dev_attr_device_mode` is created **unconditionally** for every mouse-protocol
  interface (line 6088) — before, and independent of, the per-PID switch.
- It is declared **`0660`** (line 5533), so any user in the device's group may
  write it.
- `razer_attr_write_device_mode` passes **two raw userspace bytes** straight into
  `razer_chroma_standard_set_device_mode(buf[0], buf[1])` (line 3707), with only
  a `count != 2` length check in front of it.
- `0x009C` is in that function's supported list (line 3730), so the write reaches
  the device rather than being rejected.

That is, `printf '\x01\x00' > device_mode` is a four-line clamp away from
bootloader entry, today, on hardware nobody can rescue. Any razerfw code that
sends class `0x00` / id `0x04` must treat the mode byte as a live weapon, and must
never derive it from configuration, an index field, or user input.

`BackToDefult` (`0x00`/`0x0B`, `args[0]=0x01`, delay 200 ms) is **not** a
bootloader escape — it is unrelated to the DFU path and its semantics are
**unknown**.

## Bonus: the BlackShark's `FWUpdaterDLL.dll` is the same library, newer

**confirmed**, and it changes how the two RE efforts relate.

| | Mouse | BlackShark |
|---|---|---|
| Size | 6,647,296 | 38,912 |
| Arch | PE32 i386 | PE32+ x86-64 |
| sha256 | `5389180c…` | `f344bcfa…` |
| Build stamp | 2020-01-08 | 2023-07-20 |
| Exports | 34 | **41** |
| MFC | statically linked | dynamic (`mfc140u.dll`) |

The BlackShark's 41 exports are a **strict superset** of the mouse's 34, adding
`DFUAbort`, `ExistMonitor`, `GetDevManufacturer`, `ReadInputRptData`,
`SetDevType`, `UnstallBLDriver`, `UnstallDriverByCmd`. The import profile is
identical in kind: the same six `HID.DLL` functions, the same nine `WINUSB.DLL`
functions, the same six `SETUPAPI` functions, the same `bthprops.cpl` pair.

**These are two builds of one Razer source tree**, three and a half years apart.
The size gap is entirely static-vs-dynamic MFC linkage, not functionality. (A
shared internal debug log name, `RaijuDeviceUpdater_Test.log` — Raiju being a
Razer PS4 controller — reinforces that this is a house library reused across
product lines.)

**Do not over-read this.** `docs/re/blackshark-v3-updater.md` establishes that the
BlackShark's *flash* goes through native **Airoha** libraries, not this DLL's DFU
path. The headset ships this library; it does not follow it to flash. What the
superset does mean is that **the protocol documented here is very likely the same
protocol `DFUErase`/`DFUProgram`/`DFUVerify`/`DFUExit` implement in the headset's
copy too** — so a future reader of the x86-64 build can start from this document
rather than from zero. Verifying that is **not** done here.

## Gaps

What could not be determined, and what would settle each.

| # | Gap | What would settle it |
|---|---|---|
| 1 | **Whether `0x00/0x93` and `0x00/0x81` report the same stored version.** The core of the standing `1.0` vs `1.02.00` question. Static RE cannot answer it — it lives in device firmware. | Send `class 0x00 / id 0x93 / data_size 8 / transaction_id 0x00` to `1532:009C` from Linux and compare `args[0..2]` with `0x81`'s `args[0..1]`. **Read-only, no bootloader entry, no write.** Cheap and safe. Also worth trying `transaction_id 0x1f` to see whether `0x00` is genuinely accepted. |
| 2 | **Meaning of `args[3]` and `args[7]`** in the `0x93` reply. | Same read as #1; inspect all 8 bytes. |
| 3 | **Why `DFUProgram` sends `data_size = 8`** with 69 argument bytes. Vendor bug, or a field the DFU class reinterprets? | A capture, or a device that rejects a corrected value. Not resolvable statically. |
| 4 | **Whether the device accepts `transaction_id 0x00` generally**, or whether the updater and OpenRazer address different HID interfaces. | #1, plus enumerating all HID collections on `1532:009C` and their feature-report lengths. |
| 5 | **Re-enumeration timing** after `EnterDeviceMode(1)` (step 5). | Only observable by doing it — which is unrecoverable on this hardware. |
| 6 | **Erase duration and whether the 3×5-attempt polling budget suffices.** A flash erase over 47 KB may exceed it. | Capture, or a live flash. |
| 7 | **Recovery semantics.** Whether a device in `1532:110E` can be re-erased and re-programmed after a failed program, and whether anything short of a successful `DFUExit` returns it to application mode. Nothing in the DLL suggests a watchdog or auto-revert. | Unanswerable without a sacrificial device. **This is the gap that matters most.** |
| 8 | **`BackToDefult` semantics** (`0x00`/`0x0B`). Name suggests a factory reset; unverified. | Not investigated. |
| 9 | **`1532:110E` unverified on hardware.** Vendor-declared only; the device has never been seen in bootloader mode. Inherited from the managed RE, unchanged. | Entering the bootloader. |
| 10 | **`devtype` semantics beyond 4 and 7.** Whether some value reads the *mouse's* version through the receiver. `GetFWVersion` only branches two ways, so any other `devtype` sends `0x87` — what that returns is unknown. | Read-only probe with `id 0x87`. |
| 11 | **Whether the BlackShark's x86-64 build implements the same DFU bytes.** Argued as likely from the export superset; not verified. | A second Ghidra pass on the 38 KB DLL — cheap, since it is 170× smaller. |
| 12 | **Whether `EnterDeviceMode` requires `transaction_id 0x00` to honour `mode = 0x01`.** The updater sends `0x00`; OpenRazer sends `0x1f` for this PID. If the device only accepts the bootloader mode on a specific transaction id, that is a second accidental safety barrier — and knowing which way it goes changes how alarming OpenRazer's `0660` `device_mode` node is. **Not resolvable safely:** the only direct test is sending `mode = 0x01`, which is the irreversible operation itself. Indirect evidence could come from whether `mode = 0x00`/`0x03` are honoured at `transaction_id 0x00` (harmless to try), which would show the device is not transaction-id-strict on this command. | See left — partial, indirect, and the only safe angle. |

### Tooling caveat

**Ghidra's decompiler silently dropped code on this binary — pervasively, and in
exactly the places that matter.** Five confirmed failures, the first two found
during this work and the rest by an independent audit that reproduced them:

1. **`GetDevPIDInBootloader`** — the entire response-parsing tail of the
   `blver 2` branch is omitted.
2. **The caps matcher (`0x1000af40`)** — every comparison is omitted, reducing
   the function to a no-op and erasing the `reporttype` bitmask entirely.
3. **The transact helper's return codes are completely erased.** `FUN_1000ad30`
   decompiles as `void`, collapsing all four exits (`0`, `2`, `4`, `6`) into
   nothing. **A reader using only the decompiler would never learn that `2` means
   success** — the single most load-bearing fact in this protocol. Every export
   is typed `void` for the same reason.
4. **`DFUVerify`'s memory-safety trap is actively concealed.** Ghidra renders the
   `memcpy` length as the caller's *requested* size, because it does not model
   the transact helper overwriting the frame through `param_2`. That is the exact
   opposite of the truth, and it is precisely the overflow described in the
   command reference.
5. **`GetFWVersion`** — store reordering makes its two `devtype` branches look
   less symmetric than they are.

**Root cause:** Ghidra typed these `__cdecl` functions as returning `void`, so
every computation feeding `eax` became dead code and was eliminated. **A reader
redoing this work should force the function signatures before trusting anything
the decompiler prints.**

**Every byte-level claim in this document was read from the raw disassembly**, with
Ghidra used only for corroboration and for the field names in `SendCmd`. A reader
re-doing this work should not trust the decompiled C alone. The one place this
document itself slipped was in the opposite direction — reading a QWORD `2.0`
constant as a 4-byte float — which is why the `blver 2` branch of
`GetBLFWVERInBootloader` was initially described as absent.

## Not validated against a capture — read this before implementing

**Everything above is static analysis.** No byte in this document has been
observed on a wire. There is no capture, and on this hardware there cannot be
one: the maintainer has no Windows machine, VM and Wine USB passthrough both
failed for the sibling device (`docs/re/blackshark-v3-usb-capture.md`), and the
only way to produce a capture is to run Razer's updater against a real device —
which performs the very flash the capture is meant to de-risk.

Concretely, for anyone implementing from this:

- **The report bytes are high-confidence.** They are literal immediates in
  straight-line code with no data-dependent branches, cross-checked three ways
  against OpenRazer's independently written driver (CRC algorithm, frame layout,
  and the `0x00/0x04` device-mode command all match exactly). If the frame were
  wrong, those three would not agree.
- **The sequencing and timing are lower-confidence.** Re-enumeration delay, erase
  duration, and the behaviour of a device that fails mid-program are all
  unobserved (Gaps 5–7).
- **The failure mode is unrecoverable.** Razer's updater is the only known tool
  that can drive `1532:110E`, it is Windows-only, and there is no Windows machine
  here. A device left in bootloader mode by a buggy Linux flasher stays there.
  This is not a "we would fix it in the next release" bug class.

Therefore: **this document is sufficient to design a flasher and insufficient to
justify running one.** The read-only probes in Gaps 1, 2, 4 and 10 cost nothing
and should be done first — they would confirm the frame layout against real
silicon without any write. Anything past step 4 of the Reconstruction should not
be executed against the only device in the building.
