# Razer Ornata V3 X firmware updater — static RE

**Scope.** Two passes, both static. The **managed layer** — where the firmware
image lives and how to reproduce it byte-for-byte — is complete. A **native
orientation pass** over `FWUpdaterDLL.dll` establishes how much of
`docs/re/razer-mouse-flash-protocol.md` transfers to this device, and pins the
bootloader-entry command; it does **not** reverse the DFU sequence itself. See
"What is not reversed".

**Nothing here has been observed on a wire.** Every claim is from static analysis
of the shipped binaries plus a read-only firmware-version query.

Date: 2026-08-07.

## The package

| | |
|---|---|
| URL | `https://dl.razerzone.com/drivers/OrnataV3X/win/B9B632EB644177AA473FE43F59107BA6/OrnataV3X_029402A2_FirmwareUpdater_v2.01.00_r1.exe` |
| sha256 | `34e7da0570ab765194b04b913bbde43652bf92e59e35e4b184601d15ed270617` |
| size | 18,030,387 bytes |
| type | PE32 .NET, a zip SFX at offset 129,601 (`7z x` unpacks it) |

Reached from Razer's support page for RZ03-0447x via the short link
`https://rzr.to/umiuti`, which 302s to the URL above. The support page calls the
release "v2.1.0_r1"; the filename and the resources both say **`2.01.00`**, which
is what the index records.

The `029402A2` in the filename is the PID list: this one updater serves both
`0x0294` and `0x02A2`.

## Layout

The SFX is the same **`CustomerFWU2Point5`** framework as the DeathAdder V2 X
updater (`docs/re/deathadder-v2-x-updater.md`), but a different build:

| file | Ornata | DeathAdder |
|---|---|---|
| managed host | `CustomerFWU2Point5.exe` | `BLECustomerFWU.exe` |
| flash library | `FWUpdaterDLL.dll`, 1,971,712 B, Oct 2025 | `FWUpdaterDLL.dll`, 6,647,296 B, Mar 2022 |
| image store | `DeviceUpdater.resources` | `DeviceUpdater.resources` |

The two `FWUpdaterDLL.dll` files are **different binaries**, three years apart —
but not different *protocols*. The orientation pass below establishes that the
2025 build is a recompile of the same source with additions, and that the flash
core is byte-identical, so `docs/re/razer-mouse-flash-protocol.md` largely does
transfer. Read that section before relying on it; the exceptions are named there.

## Device metadata

`DeviceUpdater.resources` holds 2,519 entries. Stripping the Intel-HEX line
families leaves the whole metadata set, indexed per device (`DeviceNum = 2`):

| key | Dev 1 | Dev 2 |
|---|---|---|
| `PID` | `0294` | **`02A2`** |
| `VID` | `1532` | `1532` |
| `ProductName` | Ornata V3 X | Ornata V3 X |
| `DevFWVer` | `2.01.00` | **`2.01.00`** |
| `DevFWUpdate` | `1` | `1` |
| `ExtraFWUpdate` / `FlashFWUpdate` | `0` / `0` | `0` / `0` |
| `DevType` / `FWType` | `2` / `2` | `2` / `2` |
| `BLVID:BLPID` | `1532:110E` | `1532:110E` |
| `BLVER` | `2.0` | **`2.0`** |
| `FeatureReportLen` | `91` | `91` |
| `InputReportLen` / `OutputReportLen` | `33` / `37` | `33` / `37` |
| `ReportType` | `4` | `4` |
| `VerifyChecksum` | `0` | `0` |
| `<line>Num` | 1229 | **1237** |

Reproduce with:

```
dotnet run --project tools/extract-resources -c Release -- \
    list ~/.cache/razerfw/ornata-extracted/DeviceUpdater.resources
```

Notes on the load-bearing fields:

- **`DevFWUpdate=1`, `ExtraFWUpdate=0`, `FlashFWUpdate=0`** — one image per
  device. Unlike the BlackShark (three images) or the DeathAdder (receiver +
  mouse pair), there is nothing else to flash.
- **`FeatureReportLen = 91`** = the 90-byte standard Razer report plus a leading
  report-ID byte. Independent corroboration that this family speaks the standard
  protocol `StandardDriver` implements.
- **`BLVER = 2.0`.** In the DeathAdder RE a `blver` float selects the transport
  inside `FWUpdaterDLL.dll`, and `2.0` selected the HID branch rather than DFU.
  The same value appears here, and `blver` is still a `float` parameter of
  `OpenDevice`/`GetBootloaderHandle` in this build — so a Linux flasher needs
  only `hidraw`, as for the mouse.
- **`BLPID = 110E`** is byte-identical to the DeathAdder receiver's declared
  bootloader PID. Vendor-declared, never observed; `bootloader_usb_id` stays
  `null` in the index.

## The firmware images

Both images are stored as Intel-HEX **text lines**, one HEX record per resource,
under `Dev<N>FWLine0..Dev<N>FWLine<count-1>` with the count in `Dev<N>FWLineNum`.

`CustomerFWU2Point5`'s `backgroundWorkerProcessFWData_DoWork` assembles them into
a flat, 0xFF-padded binary. Decompiled (`ilspycmd`), the branch taken here —
`BLVer != 1` and `DevFWType == 2`, both satisfied — is **byte-for-byte the same
algorithm** as the DeathAdder updater's, down to the 512-byte block buffer
pre-filled with `0xFF` and the `Common.StartAddr` / `Common.EndAddr` bookkeeping.
Only the resource key names differ (`DockFWLine…` → `Dev2FWLine…`).

`tools/extract-resources` therefore has **one** implementation of that writer,
shared by the `deathadder` and `intelhex` verbs. Regression evidence for the
refactor: re-extracting the DeathAdder receiver still yields
`48fec022f4efcc22235270dc295cc7c5757a57e701187dc1b0f5f908891c7447`, the hash
pinned in the index since phase 3a′.

```
dotnet run --project tools/extract-resources -c Release -- \
    intelhex ~/.cache/razerfw/ornata-extracted/DeviceUpdater.resources \
             ~/.cache/razerfw/ornata-fw Dev2FWLine Dev2FWLineNum Dev2FW.bin
```

| | Dev 1 (`0294`) | Dev 2 (**`02A2`**, indexed) |
|---|---|---|
| HEX lines | 1229 | 1237 |
| span | `0x00002000`–`0x00006CA0` | `0x00002000`–`0x00006D18` |
| size | 19,616 B | **19,736 B** |
| sha256 | `ace202a58ce49b35a4240008de2c47d2df38048d30ac8a8d814830982dc223cf` | **`abb2f88b97d1bc964c37e50b5af36e16084a0b85d5fe723372286ba4dfffc00a`** |

**The two images are not the same.** `0x0294` and `0x02A2` are genuinely
different firmware, so an index entry for `0x0294` would need its own blob and
its own hash — for hardware this project has never seen. That is a second reason
not to index it, on top of never having observed the PID.

### Correctness oracle

Same as the DeathAdder receiver's, and it is independent of the reproduction
rather than a restatement of it:

1. Every Intel-HEX record's own trailing checksum byte sums the record to zero —
   all 1,237 validate.
2. The type-0 data records are **contiguous** across the whole span, no gaps.
3. `Dev2FWLineNum` (1237) equals the number of `Dev2FWLine<N>` resources actually
   present.

Given (1)–(3), the 0xFF gap-padding in the writer never fires, so the assembled
image must be exactly `EndAddr - StartAddr` bytes: `0x6D18 - 0x2000` = 19,736.
It is. A transcription error in the extraction would break that identity.

This is weaker than the DeathAdder mouse pair's oracle, which was cryptographic
(Razer's own ECDSA signature covered a SHA-256 of the image). There is no vendor
signature over this image to check against — `VerifyChecksum = 0`.

## What is not reversed

- **The DFU sequence.** The bootloader-*entry* command is now pinned (below), but
  `DFUErase` / `DFUProgram` / `DFUVerify` / `DFUExit` bodies — their on-wire
  command classes and IDs, chunk sizes, delays and retry counts — are not
  reversed. That is the deep pass, and it is what phase 3b needs.
- **Bootloader behaviour.** `1532:110E` is a vendor claim. Nothing has entered
  bootloader mode, and per constraint 7 nothing will until a reviewed flasher
  exists — for this keyboard as for everything else, there is no recovery path.
- **Whether the device accepts the write path on interface 2.** razerfw reads
  successfully there, but OpenRazer addresses interface 1 for control transfers
  (see `docs/hardware-notes.md`). Which interface a *flash* must use is unknown.

## `FWUpdaterDLL.dll` — orientation pass (2026-08-07)

Static only, `objdump` throughout (Ghidra is untrustworthy on these exports —
see CLAUDE.md). This section answers one question: **does the 2025 DLL speak the
same protocol as the 2022 one that `docs/re/razer-mouse-flash-protocol.md` was
built from?** It does not attempt the full protocol.

**Answer: yes for the flash core, with one named exception.** The earlier
statement that the mouse doc "does not describe the keyboard" was too strong —
correct about the binaries being different, wrong about the protocol.

### Export surface

43 exports (2025) vs 34 (2022). It is a **superset**: 33 of the 34 are retained,
only `BackToDefult` is gone. New: `DFUAbort`, `DeviceReset`, `SetDevType`,
`ReadInputRptData`, `GetSN`, `GetDevManufacturer`, `ExistMonitor`,
`InstallBLDriverByCmd`, `UnstallBLDriver`, `UnstallDriverByCmd`.

Diffing each shared export's instruction stream with absolute operands masked
(`tools`-free, see the scratch script in the phase notes): **16 of 33 identical**.
The split is not random — it falls exactly along protocol vs platform:

| identical (protocol core) | differs (Windows plumbing) |
|---|---|
| `SendCmd`, `SetFeatureRpt`, `GetFeatureRpt`, `OutData`, `ReadData` | `OpenDevice`, `CloseDevice`, `DevExist`, `GetBootloaderHandle` |
| `DFUErase`, `DFUVerify`, `DFUExit` | `InstallBLDriver`, `DoStopSvc`, `delay` |
| `CheckPipeID`, `GetBLFWVERInBootloader`, `EnterPS4Bootloader` | `GetOSVersion`, `GetEditionID`, `GetPS4FWVerion` |

`DFUProgram` differs by exactly one line — `movzbl 0xc(%ebp),%eax` vs
`mov 0xc(%ebp),%al`, the same byte load under a different encoding. Treat as
identical.

So the **transport and the DFU state machine are unchanged**. A flasher written
against the mouse doc's framing should be correct here.

⚠ Method caveat: function extents were taken as "this export's RVA to the next
export's RVA", which inflates any function followed by non-exported helpers.
`EnterDeviceMode` first appeared to be 565 vs 40 lines; disassembling to its
actual `ret` showed **69 vs 40**. Do not trust the line counts above as function
sizes — only as a same/differs signal.

### `EnterDeviceMode` — the constraint-7 function

The 2022 body, confirmed instruction by instruction, is exactly what CLAUDE.md's
constraint 7 describes. Buffer is `0x5b` = **91** bytes (matching the resources'
`FeatureReportLen`), memset to zero, then:

| offset | value | field |
|---|---|---|
| `-0x60` | `0x00` | HID report ID |
| `-0x5f` | `0x00` | status |
| `-0x5e` | *(left 0 by memset)* | **transaction id — 0x00** |
| `-0x5a` | `0x02` | data_size |
| `-0x59` | `0x00` | **command_class** |
| `-0x58` | `0x04` | **command_id** |
| `-0x57` | `0xc(%ebp)` | **mode — straight from the caller's argument** |
| `-0x56` | `0x00` | argument 1 |

The 2025 body writes the **same** payload. What it adds is a device-type branch
ahead of it, reading a third parameter at `0x10(%ebp)`: devtype 9 or 10 sets the
report-ID byte to `0x07`, devtype 11 sets it to `0x08`, anything else leaves
`0x00`; devtype 9 or 11 also routes to a different send function. Everything
else is byte-identical.

**And the mode byte for bootloader entry is confirmed as `1`**:
`FormFWUStep1.EnterBLMode()` calls `EnterDevMode(handle, 1)`, while
`ForceEnterUSBMode()` passes `7`. `DeviceInterface.EnterDevMode` routes anything
that is not devtype 7 (PS4) or PID `0A5A` straight to `EnterDeviceMode` — the
Ornata is `DevType 2`, so it takes that path.

Constraint 7 therefore applies to this keyboard **verbatim**, with the same two
bytes of margin, and for the same reason.

### A vendor ABI bug worth knowing about

`DeviceInterface.cs` declares:

```csharp
internal static extern int EnterDeviceMode(IntPtr handle, byte mode);   // 2 params
```

but the 2025 native function reads a **third** argument at `0x10(%ebp)`. The call
is `__cdecl`, so nothing corrupts — but the devtype the branch above switches on
is **uninitialised stack data**. Consequently the report-ID byte Razer's own
updater puts in its bootloader-entry report is *not statically determined*.

Two consequences:

1. The P/Invoke declarations are otherwise the single best artifact in this
   updater — they name every native parameter (`SendCmd(handle, reportid,
   cmdcls, cmdid, pktmsb, pktlsb, paramlen, getrepretry, delay, param,
   retdata)`, `DFUProgram(handle, datasize, startaddr, delaytime, data)`,
   `DFUErase(handle, startaddr, endaddr)`, `DeviceReset(handle, devtype,
   param)`). `OpenDevice(VID, PID, bcdpid, blver, reporttype, featurelen,
   inputlen, outputlen)` maps one-to-one onto the resource metadata.
2. **Do not treat "what Razer's updater does" as the specification.** Here it
   demonstrably does something its authors did not intend. razerfw should target
   what the *device* accepts — report ID `0x00`, which our read path already uses
   successfully — not a bug-for-bug reimplementation.

The `0A5A` special case is the clearest single statement of the entry command
anywhere in the updater, written out in managed code:

```csharp
byte[] array = new byte[2] { 1, 0 };
return SendCmd(handle, 4, 0, 4, 0, 0, 2, 5, 200, array, array);
//                    ^  ^  ^        ^
//              reportid  |  cmdid   paramlen      param = {mode 1, 0}
//                     cmdcls
```

### What the deep pass still owes

- The DFU sequence itself: `DFUErase` / `DFUProgram` / `DFUVerify` / `DFUExit`
  bodies, their on-wire command classes and IDs, chunk size, and the retry and
  delay parameters the managed layer passes.
- `DFUAbort` and `DeviceReset` — both new, and both plausibly **recovery**
  primitives. These are the highest-value unknowns: if razerfw can drive the
  bootloader, a failed flash stops being a brick.
- The bootloader-mode protocol (`GetBootloaderHandle`,
  `GetBLFWVERInBootloader`, `GetDevPIDInBootloader`) and whether `1532:110E`
  behaves as declared.
- `SetDevType` / the devtype enum — what values 9/10/11 correspond to, and
  whether any Razer device razerfw might meet uses report ID `0x07`/`0x08`.
  razerfw's `report_descriptor.py` currently assumes report ID `0x00` for all
  Razer control interfaces; this DLL is the first evidence that assumption is
  vendor-contradicted in general, even if not for this keyboard.
