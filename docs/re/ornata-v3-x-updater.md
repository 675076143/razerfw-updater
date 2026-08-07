# Razer Ornata V3 X firmware updater — static RE

**Scope.** Three passes, all static.

1. The **managed layer** — where the firmware image lives and how to reproduce it
   byte-for-byte. Complete.
2. A **native orientation pass** over `FWUpdaterDLL.dll`, establishing how much
   of `docs/re/razer-mouse-flash-protocol.md` transfers to this device and
   pinning the bootloader-entry command.
3. A **deep protocol pass** (added 2026-08-07, second session) over the DFU
   sequence, the recovery primitives, the bootloader-mode protocol and the
   devtype dispatch. This is the section titled "The flash protocol", and it is
   written as **deltas against `docs/re/razer-mouse-flash-protocol.md`** — that
   document remains the reference for everything not contradicted here.

**Nothing here has been observed on a wire.** Every claim is from static analysis
of the shipped binaries plus a read-only firmware-version query.

**Confidence labels** are the same three used by the mouse protocol doc:
**confirmed** = read directly out of this binary's disassembly or a file on this
machine, reproducible by anyone with the same file; **inferred** = deduced from
surrounding code, the managed caller, or platform semantics — reasonable, not
proven by the bytes; **unknown** = not established, and listed as such.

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

Substantially narrowed by the deep pass (2026-08-07, second session). What
remains:

- **Nothing on a wire.** `1532:110E` is still a vendor claim; nothing has entered
  bootloader mode, and per constraint 7 nothing will until a reviewed flasher
  exists. The full list of what only a live flash can settle is the **Gaps**
  table at the end of this document.
- **`DFUAbort`'s wire semantics** (`class 0x10 / id 0x04`). Razer's own updater
  never calls it, so it is unanswerable statically.

Resolved by the deep pass, and no longer open:

- The DFU sequence — command classes, IDs, chunk size, delays, retry counts, and
  the managed call order. See "The flash protocol".
- Bootloader-mode behaviour, and the fact that Razer's updater **does** recover a
  device already stuck there.
- Which interface a flash must use — **interface 2**, inferred from the fact that
  it is the only one declaring a 91-byte feature report.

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

⚠ **Qualified by the deep pass.** This conclusion is right about the *exports*
but the comparison set was incomplete: the exports are thin wrappers, and the
protocol actually lives in a shared transact helper that is **not exported** and
so was never diffed. It differs in two ways, one of which (a reply matcher that
accepts `command_id 0x06` for `DFUProgram`) will hang a strict reimplementation.
See "The transact helper" under "The flash protocol" below.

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

### What the deep pass owed — now delivered below

The four items this section used to list as outstanding (the DFU sequence,
`DFUAbort`/`DeviceReset`, the bootloader-mode protocol, and `SetDevType`) are
answered in "The flash protocol" below.

## The flash protocol (deep pass, 2026-08-07)

`objdump` throughout; Ghidra was not used at all, so its `void`-return failure
mode could not apply. Function extents were established by disassembling to the
real terminating `ret`, never by "up to the next export's RVA".

### Headline: there *is* a recovery path — and it is not `DFUAbort`

The project's highest-value open question was whether `DFUAbort` and
`DeviceReset` — both new exports in the 2025 build — are **recovery**
primitives, because constraint 7 rests entirely on the assumption that a
bootloader-stranded device stays stranded.

**Two answers, and the second one matters far more than the first.**

1. **Neither `DFUAbort` nor `DeviceReset` is a recovery primitive.** Details
   immediately below. That was the wrong place to look.
2. **Razer's updater nevertheless recovers a bootloader-stranded device**, and
   the mechanism is not an export at all — it is the managed layer's *startup
   probe order*. It is described under "Recovery: the updater already does it"
   below, it is fully specified, and **nothing in it is Windows-specific.**

The reconciliation between these — and the reason two separate reads of this
binary reached opposite conclusions — is that recovery is not *in-process*. When
a flash fails, the updater really does nothing: no `DFUAbort`, no rollback, no
cleanup. Recovery happens on the **next launch** of the tool, which probes for a
bootloader-mode device before it probes for an application-mode one.

#### Why `DFUAbort` and `DeviceReset` are not it

- **`DeviceReset` is not new functionality.** The 2022 DLL's `BackToDefult`
  (VA `0x1000c620`) emits the identical wire command — `class 0x00 / id 0x0b /
  data_size 1 / args[0] = 0x01`. The 2025 `DeviceReset` is that same function
  with `args[0]` promoted to a parameter, a devtype→report-ID dispatch added,
  and the poll count raised 2→5. **confirmed**, by disassembling both.
- **`class 0x00` is the application-mode command class**, and both managed call
  sites open the *application* PID with `blver = 0`, not `OpenBootloader`. So
  `DeviceReset` cannot touch a device that is in bootloader mode. **confirmed**
  from the call sites; the semantics of `0x0b` itself remain **unknown**.
- **`DFUAbort`'s wire bytes are genuinely new** (`class 0x10 / id 0x04`), but it
  is a command *for* a device already in bootloader mode — it presupposes
  exactly the capability that would be needed before it could help. It is not a
  bootloader-*entry* command, and nothing suggests it repairs a half-erased
  flash. **inferred**: class `0x10` is the DFU class throughout this DLL and
  every other class-`0x10` site is driven against a `GetBootloaderHandle`
  handle.
- **`DFUAbort` is dead code.** `AbortBL` appears exactly once in the entire
  decompiled updater — its own definition, with no caller. **confirmed** by
  grep over the whole tree. Razer's own updater never exercises it, on any
  device, so it is untested even on Windows.
- **The managed flash has no in-process failure handling.** On failure at any
  stage, `processupdatefail()` shows a modal "retry?" dialog. That is all — no
  `DFUAbort`, no re-erase, no rollback, no state cleanup; the handle is closed
  and the device is left in whatever state it is in. **confirmed** from
  `FormFWUStep1.cs`. (Recovery is a *restart* of the tool, not a rollback — see
  below.)

⚠ One method caveat, because it nearly produced a false conclusion: a scan for
native `call` instructions targeting `DFUAbort` finds none — **but that proves
nothing**, because `DFUExit` and `DFUErase` also have zero native callers. Every
export in this DLL is called from managed code. The real evidence is the managed
grep above.

Both are write-class commands under constraint 7 and may not be sent as probes.

### Recovery: the updater already does it, and the path is portable

**confirmed**, and every step below was read in the decompiled source and
re-checked line by line rather than taken on trust. This is the most consequential
finding in the document.

Razer's updater detects a device that is *already* in bootloader mode — one it
did not itself put there — and offers to re-flash it:

1. **`Program.cs`, `CheckFirstInstance`, before any UI.** For each supported
   device index it probes the **bootloader** first:
   ```csharp
   zero = (GetBLVer(i) != 2f)
       ? OpenBootloader(BLVID, BLPID, BLBCDDevPID, BLVer)            // WinUSB
       : OpenDev(BLVID, BLPID, BLBCDDevPID, BLVer, 12, 91, 0, 0);    // HID  <- ours
   if (zero != IntPtr.Zero) { CurDevIndex = i; ...; break; }
   ```
   Only if that fails does it try the application PID, on the next statement.
2. **`FormFWUStep1.cs:656`** repeats the identical probe on form load, again
   bootloader-first, and sets `blconnect = true` on success (line 677).
3. **`FormFWUStep1.cs:1176`** — `if (blconnect) { Common.DevFWNeedUpdate = true;
   … }`, falling through to the `else` at 1218 which sets
   `buttonUpdate.Enabled = true` and the message "an update is required".
   **No version is read** — it cannot be, see the `GetBLFWVERInBootloader`
   negative result below. A bootloader-mode device is *unconditionally* treated
   as needing a flash.
4. **`FormFWUStep1.cs:2560`** — `buttonUpdate_Click`:
   ```csharp
   else if (Common.DevFWNeedUpdate) {
       if (blconnect) { backgroundWorkerProcessFWData.RunWorkerAsync(); return; }
       curstate = eState.STATE_ENTER_BL;
       EnterBLMode();                    // <- skipped entirely when already in BL
       ...
   ```
5. From there it is the normal `DFUErase` → `DFUProgram` → `DFUVerify` →
   `DFUExit` sequence documented above.

So the recovery procedure, stated as a Linux implementation would need it:

> Enumerate HID for `1532:110E`; pick the collection whose feature-report length
> is 91; send `class 0x10 / id 0x80 / data_size 9` and require the reply's
> `(args[7] << 8) | args[8]` to equal `0x02A2`; then erase, program, verify,
> exit — all 91-byte `HIDIOCSFEATURE`/`HIDIOCGFEATURE` traffic, exactly the
> transport razerfw already has.

**This is not a 2025 addition.** The 2022 `BLECustomerFWU` (DeathAdder receiver)
has the identical structure — `if (GetDockBLVer() == 2f) OpenDev(…, 12, 91, 0, 0)`
first, an extra `GetBCDPID` identity check, and only then the application PID.
**confirmed** by decompiling it. So the recovery flow is the `CustomerFWU`
framework's design and covers the receiver too, not just this keyboard. (Not the
DeathAdder *mouse* — that is BLE Nordic DFU, a different transport.)

**Be sharp about what this does and does not establish.** What is **confirmed**
is that the *host-side* recovery protocol is fully specified and carries no
Windows-specific dependency: no WinUSB, no signed driver, no vendor service —
`blver 2.0` takes the stock-HID branch throughout. What is **unknown**, and
cannot be settled by static RE:

- whether the device actually enumerates as `1532:110E` (never observed on any
  bus — it remains a vendor claim, and `bootloader_usb_id` stays `null`);
- whether the bootloader answers `0x10`/`0x80` at transaction id `0x00`;
- whether a device that failed *mid-program* is in a state that answers anything
  at all, as opposed to one that merely never left the bootloader cleanly;
- re-enumeration timing.

**This is a change of risk profile, not an absence of risk.** Constraint 7's
premise moves from "there is no recovery tool and none can exist on Linux" to
"there is a specified recovery path that has never been executed or observed."
That is a decision for the maintainer and for phase 3b's spec, not something this
document may act on: constraint 7 stands as written until the maintainer says
otherwise.

### The bootloader-mode protocol

**confirmed** unless flagged.

**Finding it.** `blver` selects the transport by a literal float compare against
`.rdata`: `1.0`/`1.1`/`3.0` → vendor-class **WinUSB** (interface GUID
`{C9348766-D27C-41EE-B2BE-EA9412F72B52}`); **`2.0`** — this keyboard — → stock
**HID** via `HidD_GetHidGuid`. The `blver 2` path never touches WinUSB at all:
no `WinUsb_Initialize`, no pipes. This corroborates the mouse doc's transport
verdict from a second angle.

Enumeration is `SetupDiGetClassDevsW(HidGuid, …)` → `SetupDiEnumDeviceInterfaces`
→ `SetupDiGetDeviceInterfaceDetailW`, and selection is a **substring match on the
bare four hex digits** of VID and PID rendered `L"%04X"` (2025 tightens this by
locating the literals `L"VID"`/`L"PID"` and comparing the four characters that
follow each).

⚠ **Negative result that matters for a Linux port: there is no HID usage-page or
usage filter anywhere.** The only interface discriminators are the `HIDP_CAPS`
report-length bitmask and, for PS4 PIDs only, a `"COL01"` path requirement. So
the only vendor-sanctioned way to pick the bootloader's control node is "the
collection whose feature-report length is 91" — which is exactly what
`report_descriptor.py` already keys on.

`reporttype` is a bitmask over `HIDP_CAPS`, byte-identical to the 2020 build for
bits 0–2:

| bit | check |
|---|---|
| 1 | `InputReportByteLength == inputlen` |
| 2 | `OutputReportByteLength == outputlen` |
| 4 | `FeatureReportByteLength == featurelen` |
| 8 | bootloader identity (below) |
| 16 | **new in 2025** — `DEVPKEY_Device_ContainerId` compared against a constant that is an **empty string** in this build. Never set here (`ReportType = 4`). Purpose **unknown**. |

So `reporttype = 12` = "feature length 91 **and** prove you are the bootloader";
`reporttype = 4` = application mode.

**`GetDevPIDInBootloader` (`blver 2`) is the only bootloader identification
command that exists:**

```
report id 0x00   status 0x00   transaction_id 0x00 (memset)
data_size 0x09   command_class 0x10   command_id 0x80   no arguments
getrepretry 5    delay 2 ms
reply parsed as  (arguments[7] << 8) | arguments[8]
```

Byte-for-byte the 2020 build's, **including the bug**: the transact return code
is stored at `-0x8c(%ebp)` and never read, so a failed transaction returns
`0x0000` out of the memset buffer. That fails *safe* against the identity check,
by accident.

⚠ **`GetBLFWVERInBootloader` is a dead end — a clean negative result.** For
`blver 2` it **sends nothing**: it zeroes five bytes of the caller's buffer and
returns `0`. The WinUSB branches read USB string-descriptor bytes 4–7 and return
`1`. The managed wrapper `GetBLFWVer()` requires `== 2`, and **no path in the DLL
ever returns 2**, so it yields `""` for every `blver` — and its single call site
discards the result anyway. **There is no way to read a firmware version out of a
`blver`-2 bootloader.** That is why step 3 of the recovery flow above cannot
compare versions and simply assumes an update is needed.

**Is `1532:110E` hardcoded? No.** Grepping the 2025 `.text` finds no `110E` and
no `1532`. VID/PID/bcdpid arrive as arguments and are rendered `L"%04X"`; the
managed layer reads `BLVID<n>`/`BLPID<n>`/`BCDPID_BL<n>`/`BLVER<n>` from
`DeviceUpdater.resources`. It is **read**, not hardcoded and not scanned, and
there is no PID+offset rule.

**New and load-bearing: `BCDPID_BL2 = 02A2`** — the *application* PID. So the
full identity test is the one quoted in the recovery block above. The DeathAdder
used the same rule (`BCDPID_BL = 009C`). **inferred:** the bootloader is a shared
image identified by a declared PID which reports the *application* PID back, so
the host knows which firmware to push.

⚠ **Confirmed 2025 fallback:** if the HID query does not return `bcdpid`, the
worker does not immediately reject — it reads the hardware ID via
`SetupDiGetDeviceRegistryPropertyW`, finds `L"REV_"`, and compares the four
following characters to `bcdpid`. So `bcdpid` is checked twice under two
incompatible meanings (a HID reply field, and USB `bcdDevice`). For
`bcdpid = 0x02A2` the second test would need `bcdDevice == 0x02A2`, which is
implausible — **inferred** dead in practice for this product, and a leftover from
the `blver` 1/1.1/3 families where `GetDevPIDInBootloader` genuinely *is*
`bcdDevice`.

**Framing is unchanged in bootloader mode.** `GetDevPIDInBootloader`, all four
DFU commands and `DFUAbort` `memset` the same 91-byte buffer at the same offsets
and use the same transact helper, which passes `0x5b` to
`HidD_SetFeature`/`HidD_GetFeature`. Report ID `0x00` and transaction id `0x00`
throughout. **Bootloader and application mode differ only in `command_class`
(`0x10` vs `0x00`) and in the PID.**

`CheckPipeID` is pure WinUSB (`QueryInterfaceSettings`/`QueryPipe`, PipeId
`0x01`→out, `0x81`→in) and is reachable only from `ExitBL` when `blver == 3`.
Not on this device's path.

### `SetDevType` and the devtype enum

**`SetDevType` is not what the name suggests.** The entire function is a global
store:

```
100028d3:  mov 0x8(%ebp),%eax
100028d6:  mov %eax,0x101c65b0      # g_devtype = arg
```

and the **only** other reference to that global in the whole `.text` is the
`cmpl $0xc` / `movb $0xe0` override in the transact helper (Delta A above). So
**`SetDevType(12)`'s entire effect is to force the transaction id of every
subsequent 91-byte command to `0xE0`.** `0xE0` is not in OpenRazer's set
(`0x00, 0x08, 0x1f, 0x3f, 0x80, 0x9f, 0xff`) — a genuinely new value. **confirmed**,
including the negative: `CustomerFWU2Point5` has no P/Invoke for it, so it is
never called here.

The parameter that *does* matter is the per-call `devtype` byte passed to
`EnterDeviceMode`, `GetFWVersion`, `GetSN` and `DeviceReset`. Dispatch is
consistent across all four — **confirmed**:

| devtype | report-ID byte | send path | notes |
|:--:|:--:|---|---|
| 0–3, 5, 6, 8 | `0x00` | 91-byte | default; `GetFWVersion` → `0x87` |
| **2** | `0x00` | 91-byte | **the Ornata V3 X** — and every device razerfw handles today |
| **4** | `0x00` | 91-byte | **DeathAdder receiver**; `GetFWVersion` → `0x93` |
| **7** | — | — | **PS4** — bypassed in managed code; 48-byte reports, report ID `0x03`. A different protocol, not just a different byte. |
| **9** | **`0x07`** | **64-byte** | |
| **10** | **`0x07`** | 91-byte | |
| **11** | **`0x08`** | **64-byte** | |
| **12** | `0x00` | 91-byte | `GetFWVersion` → `0x93` (same as 4); the value `SetDevType` keys on for tid `0xE0` |
| **33 (`0x21`)** | `0x00` | 91-byte | 21-byte alternate version parse; managed substitutes it for `IsTaliaRefreshKB` PIDs |

**inferred**, from devtype 12 sharing `0x93` with devtype 4 and being the sole
`0xE0` trigger: devtype 12 is a newer generation of the devtype-4 family
(2.4 GHz receiver/dongle) whose firmware wants transaction id `0xE0`. Not proven
— no resources for such a product are on this machine.

⚠ **This corrects the framing of the question, not just the answer.** None of the
devtype dispatch is new in 2025: the **2023 x86-64 BlackShark build** already has
the identical `SetDevType` one-liner, the identical `cmpl $0xc`/`movb $0xe0`, the
identical 9/10→`0x07` and 11→`0x08` branches, and the identical
`(devtype - 4) & 0xF7 == 0` test selecting `0x93`. It is new only relative to the
2020/2022 mouse DLL.

#### What it means for `report_descriptor.py`

Report ID `0x00` is **not** universal in Razer's own code — `0x07`, `0x08` and
`0x03` all appear. **But the assumption is safe for everything razerfw can
currently meet:** the Ornata is `DevType 2` and the DeathAdder receiver is
`DockDevType 4`, both `0x00`, and the BlackShark's flash path is Airoha and does
not use this DLL. Which product families map to devtype 9/10/11 is **unknown**.

The actionable form is narrower than "the assumption is contradicted":
**report ID is a per-device-family constant that this vendor drives from a
metadata field, not a protocol invariant.** If razerfw ever adds a family it
cannot check against a `DeviceUpdater.resources` entry, report ID `0x00` is an
assumption rather than a derivation. Today it holds. **inferred, weakly:** the
64-byte-report devtypes (9, 11) are a different physical class, since a 64-byte
feature report cannot carry the 90-byte Razer frame at all.

### Vendor bugs — flag, do not reimplement

All **confirmed**. Items 1, 5 and 6 are already recorded above or in the mouse
doc; 2–4 are new.

1. `EnterDeviceMode` ABI mismatch — 2 params declared, 3 read; the report-ID byte
   *and* the 91-vs-64-byte send path are both indeterminate.
2. **`OpenDevice` ABI mismatch, new finding.** The native `OpenDevice` pushes
   nine dwords (`add $0x24,%esp`) and reads a 9th argument at `0x28(%ebp)`; the
   P/Invoke declares eight. Harmless in practice — the 9th is forwarded to the
   worker and never read there.
3. `GetBLFWVERInBootloader` can never satisfy its own caller (returns 0 or 1,
   caller tests `== 2`).
4. `GetDevPIDInBootloader` discards its transact status — inherited from 2020.
5. `DFUProgram` hardcodes `data_size = 8`. Reproduce the literal.
6. `DFUVerify`'s device-controlled `memcpy` length — still a heap overflow
   against the managed ≤64-byte buffer.

### Gaps

| # | Gap | What would settle it |
|---|---|---|
| A | Does the bootloader accept transaction id `0x00`, or does `1532:110E` want something else? | Only observable in bootloader mode. |
| B | What `command_id 0x06` means as a reply to `0x02`, and whether this bootloader uses it | A capture, or a live flash. |
| C | Which product family is devtype 9/10/11/12; whether any is a `razerkbd`/`razermouse` device | A `DeviceUpdater.resources` from such an updater — cheap if one is ever downloaded. |
| D | What `DFUAbort` (`0x10`/`0x04`) does on the wire | Unexercised by the vendor; unanswerable statically. |
| E | Whether `1532:110E` enumerates at all, and re-enumeration timing | Entering the bootloader. |
| F | Whether the `REV_`/`bcdpid` fallback ever fires for a `blver`-2 product | A product whose `BCDPID_BL` equals its `bcdDevice`. |
| G | What `reporttype` bit `0x10` (ContainerId) is for | Another product's resources with `ReportType & 0x10`. |
| H | Whether a device that failed *mid-program* still answers `0x10`/`0x80` | Only a real failed flash. This is the gap that decides whether the recovery path above is a genuine safety net or only covers clean bootloader-entry. |

### The transact helper — where the export-level diff was misleading

The orientation pass compared *exports* and found the flash core byte-identical.
That comparison was re-verified and holds:

| function | 2025 | 2022 | verdict |
|---|---|---|---|
| `DFUErase` | 349 | 349 | identical |
| `DFUVerify` | 285 | 285 | identical |
| `DFUExit` | 92 | 92 | identical |
| `SendCmd` | 186 | 186 | identical |
| `SetFeatureRpt` / `GetFeatureRpt` | 279 / 318 | 279 / 318 | identical |
| `OutData` / `ReadData` | 66 / 66 | 66 / 66 | identical |
| CRC helper | 82 | 82 | identical |
| `DFUProgram` | 261 | 260 | one instruction, semantically null |
| `ControlOut` | 136 | 211 | differs (a dropped logging block, WinUSB path) |

**But the exports are thin wrappers, and the protocol lives in a shared transact
helper that is not exported** — `0x1000ad30` (2022) / `0x10002940` (2025) — so it
was never in the comparison set. **It is not identical.** Two deltas, both
**confirmed** by disassembling both builds:

**Delta A — a devtype-conditional transaction-id override.** The 2025 helper
opens with:

```
1000295b:  cmpl   $0xc,0x101c65b0        # g_devtype
10002962:  jne    0x1000296b
10002964:  mov    -0x70(%ebp),%ecx
10002967:  movb   $0xe0,0x2(%ecx)        # buf[2] = 0xE0 -- transaction id
1000296e:  mov    0x2(%edx),%al          # ...only now is exp_tid captured
```

The 2022 helper goes straight to capturing `buf[2]`. Because the override runs
*before* the expected transaction id is latched, the helper then also requires
the reply to echo `0xE0`. So on a `devtype == 0x0C` product, **every** command in
this library — including all four DFU commands — goes out at transaction id
`0xE0` rather than `0x00`.

`0x101c65b0` has **exactly two references in the whole binary**: a write inside
the new `SetDevType` export (`0x100028d6`) and this read. `SetDevType` is never
P/Invoked by `CustomerFWU2Point5`, and the global lives in BSS (zero at load), so
**this branch is dead in the Ornata updater** — and the Ornata is `DevType 2`
anyway. **confirmed.**

Why record a dead branch: it is the first direct evidence *inside a Razer binary*
that the transaction id is device-dependent, which is what OpenRazer's per-PID
tables always implied. The mouse doc's flat "`transaction_id` is `0x00` on every
command" is true of the 2022 build and of the Ornata's code path, but is no
longer a property of the library. **Keep `transaction_id` index-supplied, as
`StandardDriver` already does.**

**Delta B — the reply matcher accepts `command_id 0x06` in answer to `0x02`.**
2022 rejects any reply whose `command_id` differs from the request's. 2025 adds
a `DFUProgram`-specific escape hatch (`0x10002adb`–`0x10002b07`):

```c
if (reply[8] != exp_id) {
    if (exp_id   != 0x02) continue;   /* DFUProgram only */
    if (reply[8] != 0x06) continue;
    if (reply[4] != 0)    continue;   /* remaining_packets lo */
    if (reply[3] != 0)    continue;   /* remaining_packets hi */
}
```

**inferred** (resting only on this code existing): some device answers a
class-`0x10`/id-`0x02` program packet with `command_id 0x06` when
`remaining_packets == 0`, plausibly a "last packet programmed" acknowledgement,
and Razer added the workaround after 2022. **unknown:** whether the Ornata is
such a device. A port should accept both `0x02` and `0x06` on a program reply —
accepting more is safe here, because the status byte must still be `0x02`.

Everything else in the helper — the 3 outer × 3 SetFeature × `getrepretry`
GetFeature retry structure, the return codes, the per-attempt CRC recompute, the
dead intermediate status store, the delay-before-not-after ordering — is
byte-for-byte the 2022 logic. **confirmed.**

### Command reference — deltas only

The mouse doc's command table is otherwise unchanged. Read it there; these are
the rows that are new or that differ:

| Export | class | id | `data_size` | arguments | retry | delay |
|---|:--:|:--:|:--:|---|:--:|---|
| `DFUAbort` **(new)** | `0x10` | **`0x04`** | 0 | none | **1** | 2 ms |
| `DeviceReset` **(was `BackToDefult`)** | `0x00` | `0x0B` | 1 | `[param]` | **5** | 200 ms |
| `GetFWVersion` (devtype **2**) | `0x00` | **`0x87`** | 8 | none | 5 | 20 ms |

`DFUAbort` is byte-for-byte `DFUExit` with `0x05` changed to `0x04` — same stack
layout, same helper, same `(retry=1, delay=2)`. **confirmed.** That `retry = 1`
is the only semantic signal available: `DFUExit` uses 1 because the device
reboots and cannot answer, so `DFUAbort` matching it is **inferred, weakly**,
evidence that it too ends the session rather than cancelling a transfer. Its
actual wire semantics are **unknown**; do not write them into a spec as fact.

Three different readers now read this keyboard's version three different ways —
worth stating because it is a trap:

| reader | class/id | `data_size` | transaction id |
|---|:--:|:--:|:--:|
| Razer's updater (`GetFWVersion`, devtype 2) | `0x00`/**`0x87`** | 8 | `0x00` |
| Razer's mouse updater (devtype 4) | `0x00`/`0x93` | 8 | `0x00` |
| OpenRazer / razerfw `StandardDriver` | `0x00`/`0x81` | 2 | `0xff` |

**confirmed.** The keyboard updater uses neither of the other two.

### Keyboard-specific parameters

The native code is shared; what differs is what the managed layer passes. All
**confirmed** from `DeviceUpdater.resources` and `FormFWUStep1.cs`.

- `StartAddr = 0x00002000`, `EndAddr = 0x00006D18`, image **19,736 bytes**. So
  the erase report's arguments are literally `00 00 20 00  00 00 6D 18`
  (big-endian, as in the mouse doc).
- `PACKLEN = 64`, and 19,736 = 308 × 64 + 24, so **309 `DFUProgram` calls**:
  `0x2000, 0x2040, … 0x6CC0` at 64 bytes each, then `0x6D00` carrying **24**.
  Same split for `DFUVerify`.
- `delaytime = 2` (ms) for both program and verify — `02A2` is not in the 10 ms
  PID list. That list *grew* between builds (2022 `{007E, 0C04}`, 2025
  `{007E, 0C04, 0F1D, 0F20, 0F21}`); the Ornata is unaffected either way.
- Bootloader open is `OpenDev(0x1532, 0x110E, bcdpid=0x02A2, blver=2.0,
  reporttype=12, featurelen=91, inputlen=0, outputlen=0)`. `reporttype 12`
  means the feature length must be 91 **and** `GetDevPIDInBootloader` must
  return `0x02A2`. The resources' `InputReportLen 33` / `OutputReportLen 37` are
  passed as **0/0** here and are effectively decorative.
- HID report ID (`idx0`) is `0x00` unconditionally in all four DFU exports and
  in `DFUAbort` — there is no devtype branch on those. The report-ID branch
  exists only in `EnterDeviceMode`, `GetFWVersion` and `DeviceReset`.
  **confirmed.**

### The managed call order

**confirmed** from `CustomerFWU2Point5/FormFWUStep1.cs`:

1. `buttonUpdate_Click` → `EnterBLMode()` → `EnterDevMode(handle, 1)` →
   `EnterDeviceMode(h, mode=1)`. Two timers arm: `timerbllistener` 50 s,
   `timerblentersuccess` 20 s.
2. The device-arrival listener opens `1532:110E` with `reporttype 12`, sets
   `blconnect`, and starts `backgroundWorkerProcessFWData` (Intel-HEX →
   `FW.bin`, setting `StartAddr`/`EndAddr`).
3. `backgroundWorkerEraseFlash` — re-open the BL handle,
   `EraseFW(h, StartAddr, EndAddr)`; success iff the return is `== 2`.
4. `backgroundWorkerProgramFW` — re-open, walk `FW.bin` in 64-byte chunks, **up
   to `MAX_RETRY = 10` attempts per chunk** with a 1 ms spin between.
5. `backgroundWorkerVerify` — same walk with `VerifyFW`, return checked `== 2`,
   retried up to 10, **then** a managed byte-for-byte compare of the 64-byte
   read-back against the file.
6. Re-open → `ExitBL()` → `DFUExit(h)`; `timerexitbldetect` 50 s waits for the
   application PID to reappear.

Two deltas against the mouse updater, both **confirmed** by reading both:

- **The 2022 mouse updater had no per-chunk retry** — one `ProgramFW`, and
  `!= 2` aborted immediately. The keyboard updater retries 10×.
- **The mouse doc's step-9 warning is fixed here.** That doc records
  `DFUVerify`'s return code being discarded by the managed caller;
  `CustomerFWU2Point5` checks it (`if (num10 == 2)`) and retries. The **native**
  overrun is unchanged, though, and the output buffer is still
  `new byte[(byte)array7.Length]` (≤ 64 bytes) against a device-supplied
  `memcpy` length, so the heap-overflow exposure is identical. A port must still
  clamp to the requested length on both sides.

Also unchanged and still load-bearing: `DFUProgram` **hardcodes
`data_size = 0x08`** while populating `5 + n` argument bytes. Reproduce the
literal `8`; do not compute it.

### The ABI bug is worse than previously recorded

The orientation pass above notes that 2025 `EnterDeviceMode` reads an undeclared
third argument at `0x10(%ebp)` and picks the report-ID byte from it, so that byte
is uninitialised stack data. There is a second consequence
(`0x100030b7`–`0x100030ee`) that note does not mention. **confirmed:**

```
if (arg3 == 9 || arg3 == 0x0B)  ->  transact64(handle, buf, 5, 2)   # 64-byte reports
else                            ->  transact91(handle, buf, 5, 2)   # 91-byte reports
```

The garbage third argument selects not just the report-ID byte but **the report
length** — `HidD_SetFeature(h, buf, 0x40)` instead of `0x5b`, against a device
whose `FeatureReportByteLength` was checked to be 91 at open time. The 64-byte
helper also **computes no CRC** before sending.

**inferred:** on a stack layout where the garbage lands as 9 or 11, Razer's own
updater sends a 64-byte, CRC-less bootloader-entry report that the device would
almost certainly reject — and `EnterBLMode()` ignores the return value entirely.
That is a plausible mechanism for "the update sometimes just doesn't start", but
it has not been observed, and a benign value in practice cannot be ruled out.

Reinforces the existing guidance: **do not reimplement this.** Send report ID
`0x00`, 91 bytes, CRC computed.

### Which interface a flash must use — probably settled, in razerfw's favour

This was listed under "What is not reversed" as unknown, and CLAUDE.md carries it
as a ⚠. The static evidence now points one way, though it stops short of proof.

The DLL does not address interfaces at all. It matches candidate devices on
VID/PID plus `HIDP_CAPS.FeatureReportByteLength == 91` (the `featurelen`
argument to `OpenDevice`, with `reporttype` selecting which capability fields are
checked) and takes the first hit. **confirmed** from `DeviceInterface.cs` and the
mouse doc's `reporttype` bitmask analysis.

So the question becomes: which of this keyboard's interfaces presents a 91-byte
feature report to Windows? Reading all three report descriptors from sysfs on the
attached device (read-only, no device I/O):

| node | interface | descriptor | declares a Feature item? |
|---|---|---|---|
| `hidraw6` | if0 | 61 B | **no** — boot keyboard, Input/Output only |
| `hidraw8` | if1 | 159 B | **no** — 5 top-level collections, report IDs 1–5, Input only |
| `hidraw9` | **if2** | 94 B | **yes** — `06 00 ff  09 02  15 00 25 01  75 08  95 5a  b1 01` |

That last item is vendor usage page `0xff00`, report size 8 bits, **report count
`0x5a` = 90**, Feature — exactly the standard Razer control report, with no
report ID, so Windows reports `FeatureReportByteLength = 91`. **confirmed**;
`declares_standard_control_report()` agrees on all three.

**inferred, and the inference is short:** interface 2 is the *only* interface
that can satisfy the updater's match, so Razer's own updater necessarily flashes
over interface 2 — the same interface razerfw's descriptor-based detection picks
unaided. The residual uncertainty is in Windows' HID capability reporting rather
than in anything device-side.

Two consequences:

1. The "which interface does a flash need" caveat should be read as **interface
   2**, not as open. razerfw is already there.
2. ⚠ It looked like it also sharpened the OpenRazer `v0.0` bug, since OpenRazer
   addresses **interface 1**, which declares no feature reports at all — so a
   report sent to an interface that never declared it seemed a plausible
   mechanism. **That inference was wrong and the probe falsified it**
   (`docs/known-issues.md`): interface 1 and interface 2 answer *identically* at
   both waits, 40/40 clean at 31 ms and ~34% busy at 600 µs. A control transfer's
   `wIndex` only names the interface; this device evidently does not care which
   one. The cause is the wait alone.

   Kept as a worked example of a tempting inference: "this interface does not
   declare the report" is a statement about the *descriptor*, and descriptors
   constrain what a compliant host will do, not what the firmware will answer.

### `GetFWVersion`'s two renderings, and which one this keyboard uses

**confirmed** by reading `CustomerFWU2Point5`, and **observed on the wire**
2026-08-07 (`docs/hardware-notes.md`, "Version-command probe").

`DeviceInterface.GetDevFWVer(handle, nxp)` formats the 8 bytes `GetFWVersion`
returns as one of two triples:

```csharp
if (nxp) return $"{array3[0]:D}.{array3[1]:D2}.{array3[2]:D2}";
return      $"{array3[4]:D}.{array3[5]:D2}.{array3[6]:D2}";
```

So the single 8-byte reply carries **two independent version triples**, at
`arguments[0..2]` and `arguments[4..6]` — the same structure the mouse doc
records for `0x93`. `arguments[3]` and `arguments[7]` remain **unknown**.

The selection is not a per-device constant. `FormFWUStep1` requests
`nxp: false` first and **falls back to `nxp: true` when the result is exactly
`""`, `"0"` or `"0.00.00"`**.

On the Ornata V3 X that fallback fires: the observed reply is
`02 00 02 00 00 00 00 00`, so `arguments[4..6]` is `00 00 00` → `"0.00.00"` →
fall back → `arguments[0..2]` → **`2.00.02`**. Razer's updater therefore reads
this keyboard as `2.00.02`, and compares it to the resource version with a
`string.Compare` (`appContextDevice.cs:95`), which puts `"2.00.02"` below
`"2.01.00"`.

⚠ Consequence for any port: **a two-byte `0x81` read cannot see the patch
byte.** razerfw reads `2.0` for a device Razer reads as `2.00.02`. That is the
same field with the tail dropped, not a different one.
