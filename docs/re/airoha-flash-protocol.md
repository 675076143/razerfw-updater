# RE: Airoha "RACE" flash protocol (Razer BlackShark V3 Pro)

Static reverse-engineering of the **native** flash path of Razer's BlackShark V3
Pro updater — the on-wire Airoha HID commands that `docs/re/blackshark-v3-updater.md`
could only name as opaque native calls. That document is the map of the .NET
orchestration and the firmware images (already reproduced + indexed); this one is
the wire protocol. **Read it first.**

**No firmware blob, `.exe`, or DLL content is committed** (CLAUDE.md constraint 1).
Hashes, report layouts, and findings only; vendor code is described, not pasted.

## 🚧 Status: in progress — this document is not finished

So far this is the **command taxonomy** (Task 3: *what operations exist, and what
they are called*) plus the **host-side call order** (Task 4: *in what sequence the
vendor's updater drives them*). Neither says what goes on the wire.

| section | state |
|---|---|
| Targets · Where the names come from · The two-layer object model · The operation set · **How the protocol is actually shaped** · Secure boot, and the library's entry point · Sizes · Failure taxonomy · Reproducing the extraction | **written** (Task 3) |
| **Flash orchestration (.NET)** · **A resumable write may exist** · **The embedded RACE command book** | **written** (Task 4) |
| Handoff to Tasks 4–5 | Task 4's half **closed**; the DLL search plan **revised against measurement** — five of Task 3's eight search targets are absent from the DLL |
| Gaps | **stub**, accumulating (14: 3 narrowed, 9 open, 2 blocked — none closed) |
| RACE frame · Bootloader entry · Erase · Write · Verify · Reset & re-enumeration · Version read · Reconstruction | **not written** — Task 5 (Ghidra on the DLL) |
| **Feasibility verdict** (go / not-yet / no) | **not written** — Task 7 |

⚠ **There is no numeric opcode, field offset, or byte layout anywhere in this
document, and no verdict on whether a Linux flash is feasible.** If you arrived
here looking for either, it does not exist yet. Nothing here is sufficient to
write a flasher against.

## ⚠ Nothing here is validated against a USB capture

A dynamic capture needs bare-metal Windows, which is unavailable
(`docs/re/blackshark-v3-usb-capture.md`, abandoned indefinitely). Everything below
is read from binaries, not from the wire. The protocol is **specified, never
proven.**

## Confidence labels

Every **findings** section below carries its own label (Handoff and Gaps carry
none — they contain no claims of their own, only pointers). They mean exactly
this:

- **confirmed** — read directly out of the disassembly/decompilation of a file on
  this machine; reproducible by anyone with the same file.
- **inferred** — deduced from surrounding code, the import table, the managed
  caller, or platform/protocol semantics. Reasonable, not proven by the bytes.
- **unknown** — not established; collected in **Gaps**.

⚠ is reserved for **hazards** — irreversible operations on hardware with no
recovery route, and readings that would be dangerous if inherited by an
implementation. Analytic caution is written as *caveat*, without the glyph.

## Targets

| file | size (bytes) | sha256 |
|---|---|---|
| `AirohaHidCoreDll.dll` | 2,430,464 | `ff295f77e9aed1d6b906813d53fc60cc9c3cd142212f3428873fd9c229595681` |
| `AirohaHidCoreLib.lib` | 105,194,446 | `c26ab450ccf39a816912e33a6a157cd19f7af5c27cc7c8c42c3bc8789567773f` |

Both from the v1.3.3_r1 updater (`.exe` sha256 `998f5f91…9080d4`), unpacked to
`~/.cache/razerfw/updater-extracted/`.

**Everything in the Task 3 sections was read from the `.lib`.** Task 4 has since
opened the DLL far enough to enumerate its exports, its embedded XML and its RTTI
strings — but not to disassemble it; that is still Task 5. The distinction
matters, because **the two files do not carry the same strings**: see *Handoff*
before searching the DLL for anything named here.

## Where the names come from (confidence: confirmed)

`AirohaHidCoreLib.lib` retains its MSVC-mangled C++ symbols. Demangling all
**23,822** of them (`llvm-undname`) yields **23,636** distinct signatures naming
**427** classes, of which the FOTA/storage subset below is the operation set.

Two independent name sources agree and are used together:

1. **C++ class names**, from the mangled symbols. These name the *host-side*
   objects: one `…Task` per logical step, one `Race…` per packet it emits.
2. **`RACE_*` / `*_TASK` identifier strings**, from `strings` on the same file.
   These are **confirmed** to be present as literals; they are **inferred** to be
   the names of the command/message enums, because the library builds an
   `std::unordered_map<std::string, MessageID>` — assigned from an
   `std::initializer_list<std::pair<std::string const, MessageID>>`, both visible
   in the mangled names, alongside an `std::list` of the same pair type — and
   carries exactly ten `EnumUtility::enum_to_string` overloads:
   `AgentClientEnum`, `AirohaApi`, `DeviceRole`, `ErrorDef`, `FotaStatus`,
   `SingleActionEnum`, `SkipType`, `StageEnum`, `StatusCode`, `TaskEnum`.
   (`LinkTypeEnum` is a real enum — `CreateBleHandler`, `getLinkType` — but has
   **no** `enum_to_string`, so its value names are not recoverable this way.)

**No numeric opcode is established here.** Names only. The bytes are Task 5's job.

Method, commands and tool versions: *Reproducing the extraction*, at the end.

## The two-layer object model (confidence: confirmed)

From the base-class signatures:

```
AirohaBaseTask                          one logical FOTA step
  ├ genTaskCmdList()                    → builds the packet list
  ├ getTaskCmdList()                    → vector<shared_ptr<BaseRacePacket>>
  ├ getCmdCount(), getTaskEnum()
  └ setResults(name, vector<shared_ptr<RaceBaseResult>>) / getResults()

BaseRacePacket                          one RACE frame
  ├ genRacePacket(uint16, uint8)        ← the frame builder (3 overloads)
  ├ genRawRacePacket()
  ├ respParser(vector<uint8>&)          ← virtual, overridden per command
  ├ isNeedResp(), isStatusPass(), getRaw(), getResult()
  └ handlePurePacket(vector<uint8>&)
```

Every concrete `Race*` class follows one uniform shape — `ctor(int)`,
`genRacePacket(void) → vector<uint8>`, `respParser(vector<uint8>&) → bool`. **That
uniformity is the Ghidra plan**: each command's literal opcode lives in exactly one
small function.

The frame carries at least a **type**, an **ID** and a **length**, named by the
library's own validators — `UNEXPECTED_RESPONSE_RACE_TYPE`,
`UNEXPECTED_RESPONSE_RACE_ID`, `UNEXPECTED_RESPONSE_RACE_LENGTH`, plus the log
variables `race_type`, `race_id` / `RespRaceId` and `RACE body_len`.

Field **order, width and offsets remain unknown** at this layer.

### Two numbers that are not a frame spec

Two reject messages carry numeric bounds — `RACE lenght < 6, wrong format` *(sic)*
and `ACL lenght > 2000`. Both strings are **confirmed**; any reading beyond
"a string exists" is **inferred**, weakly.

They belong to the `<<Noise?>>` family — exactly 8 messages, siblings including
`ACL body_len == 0`, `RACE body_len == 0`, `parsing_acl`, `parsing_hci_event`,
`Unknown race_type=` — emitted by `parseRace()` / `parseAcl()` / `parseHciEvent()`,
which are private methods on **both** `HidTransport` and `H4Transport`
(confirmed). That is a byte-stream **resynchroniser** asking "is this even a
packet, or line noise?", not a specification of a legal frame. A discard
threshold may sit well below the true minimum, and a noise ceiling need not be
any real limit.

⚠ **Neither number may be used as a design input.** In particular `2000` is
**not** a chunk size, an MTU, or a transfer ceiling: nothing establishes that a
2000-byte RACE frame is legal, reachable over HID, or ever emitted. The write
granule an implementer should reason from is the **256-byte page** (*Sizes*,
below). Both are recorded only so a later pass recognises them in the
disassembly.

## The operation set (confidence: confirmed — names only)

⚠ marks operations that **modify flash or activate a new image**. On this
hardware they are irreversible and there is no recovery route, no capture, and no
second device.

| operation | task class(es) | packet class(es) | command-name string(s) |
|---|---|---|---|
| **session start** | `DualFotaStartTask`, `StartTransactionTask`, `DualStartTransactionTask` | `RaceFotaStart`, `RaceStartTransaction`, `DualRaceStartTransaction` | `RACE_FOTA_START`, `RACE_FOTA_START_TRANSCATION` *(sic)*, `RACE_FOTA_DUAL_START_TRANSCATION`, `START_TRANSACTION_TASK` |
| **capability / info query** | `QueryFotaStartInfoTask`, `DualQueryFotaStartInfoTask`, `QuerySingleFotaInfoTask`, `DualQueryFotaInfoTask`, `GetDeviceInfoTask` | `RaceFotaInquiry`, `DualRaceFotaInquiry` | `QUERY_FOTA_START_INFO`, `QUERY_SINGLE_FOTA_INFO`, `QUERY_DUAL_FOTA_INFO`, `RACE_FOTA_PARTITION_INFO_QUERY`, `RACE_FOTA_DUAL_PARTITION_INFO_QUERY`, `FOTA_BASIC_INFO`, `QUERY_IS_SECURE` |
| **version read** | `QueryFwVersionTask`, `DualQueryFwVersionTask`, `GetNvdmVersionTask`, `GetFwInfoCmd` | `RaceGetAgentClientVersion` | `RACE_FOTA_GET_VERSION`, `RACE_FW_VERSION_AGENT`, `RACE_FW_VERSION_PARTNER`, `RACE_READ_NVDM_VERSION`, `FW_VERSION`, `NVDM_VERSION`, `NVDM_VERSION_NV`, `READ_FW_VERSION`, `FOTA_VERSION_INFO`, `TP_VERSION` |
| ⚠ **erase** | `DiffFlashPartitionEraseStorageTask`, `DualDiffFlashPartitionEraseStorageTask` | `RaceDiffFlashPartitionEraseStorage`, `DualRaceDiffFlashPartitionErase` | `RACE_STORAGE_PARTITION_ERASE`, `RACE_FOTA_DUAL_PARTITION_ERASE`, `ERASE_DIFF_STORAGE_TASK` |
| **erase status** | `GetPartitionErasedStatusTask`, `DualGetPartitionErasedStatusTask` → `EraseStatusResult` | `RaceStorageGetPartitionErasedStatus` | `RACE_STORAGE_GET_4K_ERASED_STATUS`, `GET_PARTITION_ERASE_STATUS`, `DUAL_GET_PARTITION_ERASE_STATUS` |
| **diff / skip decision** | `ComparePartitionStorageTask`, `DualComparePartitionStorageTask` (`getSkipType(AgentClientEnum) → SkipType`) | `RaceGetStoragePartitionSHA256` → `GetStoragePartitionSHA256Result` | `COMPARE_PARTITION_STORAGE`, `RACE_STORAGE_GET_PARTITION_SHA256` |
| ⚠ **write (page program)** | `ProgramDiffFotaStorageTask`, `AgentProgramDiffFotaStorageTask`, `PartnerProgramDiffFotaStorageTask`, `CustomProgramTask` | `RaceStoragePageProgram` | `RACE_STORAGE_PAGE_PROGRAM`, `PROGRAM_DIFF_STORAGE_TASK` |
| **write-progress state machine** | `WriteStateTask`, `DualWriteStateTask`, `QueryStateTask`, `DualQueryStateTask` | `RaceWriteState`, `DualRaceWriteState`, `RaceFotaQueryState`, `DualRaceQueryState` | `RACE_FOTA_WRITE_STATE`, `RACE_FOTA_DUAL_WRITE_STATE`, `RACE_FOTA_QUERY_STATE`, `RACE_FOTA_DUAL_QUERY_STATE`, `WRITE_STATE_TASK`, `QUERY_STATE_TASK` |
| **read-back** | `ReadDumpDataTask` | `RaceReadPage` | `RACE_STORAGE_PAGE_READ` |
| **verify / integrity** | `CheckIntegrityTask`, `CheckMcuIntegrityTask` | `RaceCheckIntegrity`, `RaceMcuUpdateState` (`CheckMcuUpdateState`) | `RACE_FOTA_INTEGRITY_CHECK`, `CHECK_INTEGRITY_TASK`, `MCU_CHECK_INTEGRITY`, `RACE_FOTA_MCU_UPDATE_STATE`, `MCU_STATE` |
| ⚠ **commit (activate new image)** | `CommitTask`, `DualCommitTask`, `McuFwCommitTask` | `RaceCommit`, `DualRaceCommit`, `RaceMcuFwCommit` | `RACE_FOTA_COMMIT`, `RACE_FOTA_DUAL_COMMIT`, `RACE_FOTA_MCU_FW_COMMIT`, `COMMIT_TASK`, `MCU_COMMIT` |
| **keep-alive** | `FotaPingTask` | `RaceFotaPing` | `RACE_FOTA_PING`, `FOTA_PING_TASK`, `DFU_PING` |
| **abort** | `CancelTask` | `RaceCancel`, `RaceStop`, `RaceStopInd` | `RACE_FOTA_STOP`, `FOTA_STOP`, `FOTA_STOP_IND`, `CANCEL_TASK` |
| ⚠ **NV / settings write** | `CustomWriteNVTask`, `CustomReadNVTask`, `CustomRaceTask` | `RaceWriteNv`, `RaceReadNV`, `RaceCustomRace` | `RACE_WRITE_NV`, `RACE_READ_NV`, `RACE_RELOAD_NV_TO_RAM`, `CUSTOM_WRITE_NV`, `CUSTOM_READ_NV_TASK`, `CUSTOM_RACE`, `CUSTOM_RACE_TASK` |
| **link / reconnect** | `DualQueryReconnectInfoTask`, `CheckPartnerExistenceTask`, `GetRemoteProductCategoryTask` | `RaceCheckConnState` | `CHECK_REMOTE_STATUS`, `GET_REMOTE_PRODUCT_CATEGORY`, `GET_AGENT_CHANNEL`, `RACE_GET_AGENT_CHANNEL` |

⚠ Also destructive, and outside the FOTA path: `RACE_FACTORY_RESET` /
`SetFactoryResetTask` **wipes device settings**. It is not a FOTA operation and
not a bootloader escape; it is listed here only so nobody meets it cold in the
disassembly and probes it.

### Framing and infrastructure (not commands)

These carry no opcode of their own; they are the machinery the table above runs on.

- **Frame / data types** — `AirohaBaseTask`, `BaseRacePacket`, `BaseFotaRacePacket`,
  `RaceBaseResult`, `FotaSettings`, `FotaData`, `FotaDataMap`, `FotaDualInfoObj`,
  `PartitionData`, `CrcUtility`, `MD5`, `ByteUtility`.
- **Transport / scheduling** — `HidTransport`, `H4Transport`, `AbstractTransport`,
  `AbstractPhysical`, `UartPhy`, `BlePhy`, `HidController`, `TxScheduler`,
  `ApiScheduler`.
- **Related strings** — `RACE_CHANNEL_TYPE_UART`, `RACE_CHANNEL_TYPE_AWSPEER`,
  `CMD_NEED_RESP`, `CMD_NO_RESP`, `CMD_RETRY_FAIL`.

## How the protocol is actually shaped (confidence: mixed — labelled per item)

Three structural findings, each of which contradicts the shape a reader would
assume from the mouse's `DFUErase`/`DFUProgram`/`DFUVerify` triple. (Every class
the cycle plan predicted does exist; the predicted list was about a fifth of the
real operation set, and two of its readings needed correcting.)

### 1. There are three pairings, not one — and `Dual` is not the relay

**confirmed** except where noted. `Dual` does **not** mean "dongle + headset".

- **`Dual`** = one RACE command addressing both sides at once. It is a parallel
  opcode family (`RACE_FOTA_DUAL_*` beside `RACE_FOTA_*`, `QUERY_DUAL_FOTA_INFO`
  beside `QUERY_SINGLE_FOTA_INFO`) and the third value of `AgentClientEnum`,
  whose literals are `AGENT`, `CLIENT`, `DUAL`. Airoha's own part-number strings
  in the same file use it for two-MCU parts (`AB1565_DUAL_CHIP`,
  `AB1585_DUAL_CHIP_ULL2_USB`, `AB1571_DUAL_CHIP_SLAVE`).
- **`Agent` / `Partner`** = the TWS pair, a *different* axis:
  `RACE_FW_VERSION_AGENT` / `RACE_FW_VERSION_PARTNER`,
  `AgentProgramDiffFotaStorageTask` / `PartnerProgramDiffFotaStorageTask`,
  `CheckPartnerExistenceTask`, `DEVICE_CANCELLED_PARTNER_LOSS`.
- **Relay** = the actual dongle-relays-to-remote mechanism, and it is a
  *transport* variant, not a command prefix: `AirohaRelayFotaControl`,
  `AirohaBLERelayFotaControl`, `AirohaLEARelayFotaControl`, `AirohaRemoteDevice`,
  plus `enum AirohaCmdRecipient` with
  `AirohaBaseDevice::getAgentCmdRecipient()` / `getPartnerCmdRecipient()` and
  `AirohaCommonControl::setTargetDeviceRole(AirohaCmdRecipient)`. Its own error
  strings — `check dongle relay HID recipient fail!`, `check relay resp race ID
  fail!`, `check relay resp type fail!`, `check relay resp length fail!`,
  `relay packet length = ` — say a relayed frame is a **wrapped** RACE frame
  carrying its own type/ID/length, checked separately from the inner one. There
  is an LEA sibling (`check dongle relay LEA recipient fail!`), so the relay
  wrapper is transport-specific.

So the three-image finding maps onto **`Relay` and/or `Dual`**, not `Dual` alone,
and **which one Razer's updater actually drives is unknown** (Gap 2).

### 2. There is no reset or reboot command

**confirmed.** No `Race*Reset` / `Race*Reboot` class and no `RACE_*REBOOT*` name
exists. Reboot appears only as *status*: `STATUS_REBOOT`, `STATUS_AUTO_REBOOT`,
`REBOOT_FAIL`, `CIP_NEED_REBOOT`. (`RACE_FACTORY_RESET` is a settings wipe,
unrelated to FOTA.)

**inferred:** the device reboots itself after commit and the host only waits and
re-enumerates. Task 5's "Reset & re-enumeration" section must therefore be
written around a *wait*, not around a command.

### 3. A flash is a supervised session, not a fire-and-forget triple

**confirmed.** Start-transaction, ping, query-state, commit, cancel and the
`AirohaFotaControl` surface (`startDataTransfer(FotaSettings)`,
`startCommitProcess(uint)`, `startSingleCommit(uint)`, `requestDFUInfo()`,
`cancelFota()`, `isDeviceRhoDone()`, `isDeviceCancelRequest()`, ping and
reconnect timers) are the majority of the protocol by class count.

The commit methods split by class — these are the only four owners in the file:

| method | `AirohaFotaControl` | `AirohaRelayFotaControl` |
|---|:--:|:--:|
| `startCommitProcess(uint)` | ✅ | ✅ |
| `startSingleCommit(uint)` | ✅ | — |
| `startDualCommit(uint)` | — | ✅ |

`AirohaFotaControl` has no `Dual*` method at all; the only two on any
`*FotaControl` class are `startDualCommit` and `startDualFotaExt`, both on
`AirohaRelayFotaControl`.

*Caveat: that is about entry points, not reachability.* `DualCommitTask` (39
symbols) and `DualRaceCommit` (29) are free-standing classes, so a `Dual` commit
*packet* is constructible without the relay class. Treat this as the sharpest hint
yet that the two axes are coupled in practice — and as something for Task 4 to
confirm or refute from the managed call order (Gap 7), not as a proven constraint.

### `CommandFactory` is not the RACE command factory

**confirmed.** It is `CommandFactory::GetCommand(string) → CommandRunner*`,
reached from `RaceXmlCommand::GetCommandFactory(string)`, backed by a
`BinaryDocument` loaded by an XML parser (log steps `LoadXml`, `GetSlicePack`,
`GetIndex`, `ParseRawBytes`). **This is a second, XML-driven command engine
(`RaceXmlCommand` / `CommandRunner` / `SlicePack` / `Slice`), parallel to the
`AirohaBaseTask` / `BaseRacePacket` engine that the FOTA tasks use.** It builds
frames from *named* fields (`CommandRunner::Set(string, uint8/16/32)`,
`HandleRequestFormat()`, `GetRespRaceSlice(string)`). Whether the flash path ever
goes through it is **unknown** (Gap 1).

## Secure boot, and the library's entry point (confidence: mixed)

- **`QUERY_IS_SECURE`** is the only secure-boot-shaped identifier in the entire
  file — there is no `Auth*`, `Sign*`, `Encrypt*` or `Challenge*` class, and no
  other `SECURE` string (**confirmed** as an absence over all 427 classes).
  Whether the device gates FOTA on a signed image, and whether the host has to
  answer anything, is **unknown** (Gap 4). If it does, no host-side crypto lives
  in this library, which would mean the signature travels inside the image rather
  than the protocol (**inferred**, weakly). ⚠ **This single unknown may decide the
  feasibility verdict** — a signed-image gate that razerfw cannot satisfy would
  make a capture-less flash impossible regardless of how well the frames are
  understood. Task 5 should resolve it early rather than last.
- **The library's entry point is `AirohaSDK`, a singleton** (**confirmed**):
  `getInstance()`, then `initializeHIDSDK(InitParam)` or
  `initializeSDK(unsigned short, unsigned short)`, then `CreateHandler` /
  `GetHandler(unsigned short, unsigned short)` yielding an `AirohaLocalDevice`,
  and `setConnectedDeviceType(AirohaDeviceType)`. There is no FOTA method on
  `AirohaSDK` itself; flashing is driven through the `Airoha*FotaControl` objects.
  Reading the two `unsigned short`s as a **VID/PID pair** is **inferred** and
  rests only on the analogy with the mouse library's `OpenDevice(VID, PID, …)` —
  there is no `vid`/`pid` string, parameter name or other evidence in this file,
  and `InitParam`'s members are not recoverable from the symbols (Gap 5).

## Sizes, from the type signatures (confidence: confirmed)

These are template arguments in mangled names, not guesses:

| unit | evidence |
|---|---|
| **4096-byte** erase/partition granule | `PartitionData::PartitionData(unsigned int, std::array<unsigned char, 4096>, int)`; `RACE_STORAGE_GET_4K_ERASED_STATUS` |
| **256-byte** program page | `ProgramDiffFotaStorageTask::isAllDummyHexFF(std::array<unsigned char, 256>&)`; `genCmd(std::vector<StoragePageData>&)` |
| **SHA-256** partition digest | `RaceGetStoragePartitionSHA256`, `GetStoragePartitionSHA256Result`, `ERROR_SHA256` |

The write path is a **differential** FOTA: `isAllDummyHexFF` skips all-`0xFF`
pages, `ComparePartitionStorageTask` compares per-partition SHA-256 to produce a
`SkipType`, and the erase task is literally named *Diff*FlashPartitionErase.
A naive full-image write is **not** what the vendor does.

## Failure taxonomy the device can report (confidence: confirmed as strings)

Each is a distinct abort reason the host handles:
`DEVICE_CANCELLED_FOTA_FAIL`, `…_TIMEOUT`, `…_NOT_ALLOWED`, `…_BT_OFF`,
`…_AGENT_LOST`, `…_SP_LOST`, `…_PARTNER_LOSS`, `…_UNEXPECTED_RHO_DONE`,
`…_UNEXPECTED_RHO_ONGOING`, `…_UNKNOWN_REASON`, plus `COMMIT_FAIL`, `PING_FAIL`,
`RHO_FAIL`, `REBOOT_FAIL`, `FOTA_START_FAIL`, `WRONG_PARTITION_ADDR`,
`FW_STATE_PACKAGE_NG`, `READ_WRITE_ERROR`, `UNEXPECTED_RHO`.

**RHO** is never expanded anywhere in the file; the only prose using it is
`Get notify for RHO done.` and `unexpected RHO, stop FOTA!`. Reading it as
**role handover** between the paired devices is **inferred** — from Airoha/TWS
convention, not from this binary (Gap 6). What *is* confirmed is the behaviour: an
unexpected RHO, whatever it is, aborts the FOTA, and both "ongoing" and "done"
are distinct abort reasons.

## Flash orchestration (.NET) (confidence: mixed — labelled per item)

Produced by Task 4. Source: `ilspycmd` 10.1.1 on
`RazerHeadsetFirmwareUpdater.exe`, output cached at
`~/.cache/razerfw/ilspy-bs/RazerHeadsetFirmwareUpdater.decompiled.cs` (never
committed — constraint 1). `docs/re/blackshark-v3-updater.md` already covers the
image extraction (`UpdateInfo` / `ParseFWFile`) and the version resources; this
section covers only what happens **after** the three `.bin` files exist, and
corrects that document where it is wrong (below).

### What is actually managed (confidence: confirmed)

Of the six candidate assemblies, **only two are .NET**:
`RazerHeadsetFirmwareUpdater.exe` (PE32+ x86-64 Mono/.Net, ~5,700 decompiled
lines) and `CustomProgressBar.dll` (a UI widget). `ilspycmd` rejects
`BillieProjectProtocolInterface.dll`, `AirohaCommandLib.dll`, `FWUpdaterDLL.dll`
and `AirohaPeqLibrary.dll` with *"PE file does not contain any managed
metadata"* — all four are native PE32+ x86-64. The cycle plan pointed `ilspycmd`
at `BillieProjectProtocolInterface.dll` and `AirohaCommandLib.dll`; neither is a
managed assembly, and their surface is recoverable only from their export tables.

**The entire flash orchestration lives in one class, `Form_Update`.** There is no
service, no worker assembly and no second entry point.

### The native call bridge (confidence: confirmed)

Two P/Invoke surfaces, both in namespace `Razer_Common`:

| managed class | native target | role |
|---|---|---|
| `AirohaDFUInterface` | `AirohaHidCoreDll.dll` (+ 2 into `AirohaCommandLib.dll`) | **the Airoha FOTA path — this is the flash** |
| `ProtocolInterface` | `BillieProjectProtocolInterface.dll` | a **separate, simpler MCU-OTA protocol**, used only by the Kraken V4 Pro (`0567`) haptic/base-station steps. **Not on the BlackShark path.** |
| `ServiceInterface` | `FWUpdaterDLL.dll` | **only** `DoStopSvc(string)` and `HaveBT(…)` are imported — stops Razer services, probes Bluetooth. The DLL itself exports a full Razer-generic DFU implementation (41 functions), none of it imported here; see *Corrections*. |

The `AirohaHidCoreDll.dll` entry points the updater **actually calls**, in the
order it calls them — this is Task 5's entry list, and every one is present in
the DLL's 195-name export table (checked with `winedump -j export`):

| # | export | called with |
|---|---|---|
| 1 | `InitializeAirohaSDKEx` | `INIT_PARAM` by value |
| 2 | `GetDeviceHandleEx` | same `INIT_PARAM` → `int` handle used by every later call |
| 3 | `RequestDFUInfoEx` | handle — triggers the version/info reply |
| 4 | `SetBatteryLevelEx` | handle, `20` |
| 5 | `SetTargetDeviceEx` | handle, `AirohaCmdRecipient` byte |
| 6 | `SetDfuAgentFilepathEx` | handle, path to the **agent** image |
| 7 | `SetDfuPartnerFilepathEx` | handle, path to the **partner** image (headset stage only) |
| 8 | ⚠ `StartDataTransferEx` | handle — **the whole erase+write session, one call** |
| 9 | ⚠ `ApplyNewFirmwareEx` | handle, `20` — **the commit** |
| 10 | `StopDataTransferEx` | handle — abort, on the retry path |
| 11 | `CloseAirohaSDKEx` | — teardown; 17 call sites, at every state change |
| 12 | `ResetDevice` (`AirohaCommandLib.dll`) | headset VID, PID — see the ⚠ below |

Results come back **asynchronously** through `INIT_PARAM.result_cb`, an
`SDK_ApiResultCallback(Result)` stdcall delegate. `Result` is
`{int msgID; int statusCode; double extra1; double extra2; byte[512] extra3}`.
The host enqueues every callback and drains the queue on its own thread
(`startMsgThread` → `FWUpdateResult`). `msgID` and `statusCode` are the managed
enums `AirohaMessageID` and `AirohaStatusCode`, declared in the same assembly —
`STATUS_SUCCESS`=0, `STATUS_DFU_SUCCESS`=1, `STATUS_TIMEOUT`=2,
`STATUS_CANCEL`=3, `STATUS_FAIL`=4, `STATUS_REBOOT`=5, `STATUS_RECONNECT`=6,
`STATUS_CONNECT`=7, `STATUS_DISCONNECT`=8, `STATUS_NOTIFY`=9; and
`CHIP_SETTING`=9001, `PROGRESS`=10000, `NORMAL`=10001,
`QUERY_SINGLE_FOTA_INFO`=10003, `QUERY_DUAL_FOTA_INFO`=10004, `DFU_PING`=10006,
`RECONNECT`=10007, `COMMIT`=10009, `INTEGRITY_CHECK_SUCCESS`=10011.

**Declared but never called** (dead P/Invokes, useful negative evidence), by
owning DLL:

- `AirohaHidCoreDll.dll` — `SetDfuModeEx` / `setDfuMode`, `getDfuBinPackageInfo`,
  `programCustomPartition`, and the whole non-`Ex` handle-less API. The
  handle-less `Close()` even names a non-existent export (`close`; the DLL
  exports `closeAirohaSDK`), which is only possible because it is never invoked.
- `AirohaCommandLib.dll` — `PowerOffDevice`. Also `OpenDevice`, declared against
  entry point `Open`, which that DLL does not export at all (it exports exactly
  two names).
- `BillieProjectProtocolInterface.dll` — `GetBootloaderVersion`, and the rest of
  the MCU-OTA surface outside the Kraken V4 Pro path.

**The `*Ex` handle-based `AirohaHidCoreDll.dll` API is the live one** — Task 5
should reverse those.

### The flash sequence (confidence: confirmed)

`updating_stage` is the state variable: **0 = dongle, 1 = dongle done, 2 =
headset, 3 = headset done, 4 = finished**. The flash runs **twice** — once per
physical device, each a complete open→query→transfer→commit→reboot→reopen cycle.
Two USB devices, two sessions, never concurrent.

1. **Pre-flight (once).** `UpdateInfo` writes the three images out of
   `BSUpdater.resources` into `FW/*.bin` (see `blackshark-v3-updater.md`).
   `Form_Guide`'s Next button stops five Razer services via
   `FWUpdaterDLL.dll!DoStopSvc` — `RzActionSvc`, `Razer Chroma SDK Server`,
   `Razer Chroma SDK Service`, `Razer Game Manager Service`,
   `Razer Synapse Service` — then closes Synapse's UI.
2. **Open.** `InitializeAirohaSDKEx(INIT_PARAM)` then `GetDeviceHandleEx`. Up to
   **4 attempts**. `INIT_PARAM` carries `{vid, pid, conn_dev_type,
   target_dev_type, log_cb, result_cb}`; `conn_dev_type` is an `AirohaDeviceType`
   (**dongle = 2 = `DONGLE`**, **headset = 0 = `HEADSET`**) and `target_dev_type`
   is an `AirohaCmdRecipient` (see *Per-PID selection*).
3. **Chip-setting notify.** The device pushes `STATUS_SUCCESS` + `CHIP_SETTING`
   (9001) unprompted. Only then does the host call `RequestDFUInfoEx(handle)`.
   The host does **not** poll — it is driven entirely by these notifications.
4. **Version read.** The reply arrives as `STATUS_SUCCESS` +
   `QUERY_SINGLE_FOTA_INFO` (10003) **or** `QUERY_DUAL_FOTA_INFO` (10004), with
   the version as an ASCII string in `extra3`. `OnCompareDeviceVersion` parses it
   and compares against the resource-declared target. **If the device is already
   at or above target, the SDK is closed and nothing is written.** A
   `STATUS_TIMEOUT` whose `extra3` contains `READ_AGENT_FW_VERSION` is special-cased
   into a full SDK close-and-reopen rather than a user-visible failure.
5. **Transfer setup**, on the user pressing Update
   (`backgroundWorker_update_DoWork`): sleep 200 ms, then
   `SetBatteryLevelEx(handle, 20)` → `SetTargetDeviceEx(handle, recipient)` →
   `SetDfuAgentFilepathEx(handle, agent.bin)` → (headset only)
   `SetDfuPartnerFilepathEx(handle, partner.bin)`.
6. ⚠ **Transfer.** `StartDataTransferEx(handle)` — **one call**, and the managed
   layer makes no further outbound call until commit. That the supervised session
   Task 3 catalogued (start-transaction, capability query, SHA-256 compare, 4 KB
   erase, 256-byte page program, write-state, ping, integrity check) runs inside
   this one call is **inferred** — confirmed is only that nothing else is called.
7. **Progress.** `STATUS_NOTIFY` + `PROGRESS` (10000), `extra3` = an ASCII integer
   0–100. That is the *entire* managed view of the write.
8. ⚠ **Commit.** `ApplyNewFirmwareEx(handle, 20)`. Reached from **three** distinct
   triggers, whichever fires first:
   - `PROGRESS` reaching exactly 100;
   - `STATUS_REBOOT` (5) while `isBeingTransfer`;
   - `NORMAL` (10001) whose `extra3` contains `start task FotaPingTask`, **but
     only if no progress has been reported yet** — the guard is `FWupdated`, set
     the instant *any* `PROGRESS` arrives and before its value is read.
     **Confirmed** so far. Reading this as the **empty-differential case**
     (nothing needed writing, the session goes straight to keep-alive, so the
     host commits immediately) is **inferred** — it is corroboration of Task 3's
     differential-write finding only if that reading is right, and the competing
     reading, that it is a fallback for a progress stream the host missed, is not
     excluded by anything here.

   On the progress==100 path only, the reconnect watchdog is armed
   `if (!is_headset_only && !backgroundWorker_reconnect_timeout.IsBusy)`; the
   other two triggers omit the `is_headset_only` test.
9. **Reboot wait.** **The host issues no reboot command and does not poll for
   one** — direct managed-layer confirmation of Task 3's finding 2. It arms a
   watchdog and waits for Windows to tell it the USB device
   disappeared and came back — `DeviceListener` over `RegisterDeviceNotification` /
   `WM_DEVICECHANGE`, filtered to the dongle and headset VID/PIDs. The device
   also announces it in-band: `STATUS_REBOOT`, and `RECONNECT` (10007) messages
   whose text contains `Start to reconnect` or `REBOOT_FAIL`.
10. **Re-open.** On re-enumeration the host does a **full teardown and cold
    re-init** — `stopMsgThread()` → `CloseAirohaSDKEx()` → free the callback
    `GCHandle` → sleep → `InitializeAirohaSDKEx` again. It never resumes a
    session across the reboot.
11. **Done.** `STATUS_CONNECT` (7) or `STATUS_DFU_SUCCESS` (1) with the commit
    flag set → `OnUpdatingComplete`. Dongle → stage 1, user advances to the
    headset. Headset → stage 3, and `DeviceReset()` fires.

### Per-PID image selection, and the answer on `Dual` (confidence: confirmed)

The `Contains("577") && Contains("576")` branch from
`blackshark-v3-updater.md` **is confirmed**, with one extension: in v1.3.3 it is
one of **six** OR'd PID pairs that pull in the slave image — `577/576`,
`A55/A4E`, `101B/101C`, `57A/579`, `A58/A51`, `101E/101F` (BlackShark V3 Pro and
V3, in PC / Xbox / PlayStation editions). The BlackShark V3 Pro is not a special
case; it is the first member of a family.

**Which slot each image is handed to.** The managed layer names no `*Task` class —
it hands each image to a *file-path slot* (`agent` or `partner`) and sets one
recipient byte; the mapping from slot to `AirohaBaseTask` happens in the DLL:

| stage | recipient (`SetTargetDeviceEx`) | agent file | partner file |
|---|---|---|---|
| dongle (`updating_stage` 0) | `AirohaCmdRecipient.LOCAL` (0) | `FW/donglefw.bin` | — |
| headset (`updating_stage` 2), PIDs `0567 0576 0A4E 101C 0579 0A51 101F` | **`AirohaCmdRecipient.DUAL` (4)** | `FW/headsetfw.bin` | **`FW/headsetslavefw.bin`** |
| headset, every other PID | `AirohaCmdRecipient.LOCAL` (0) | `FW/headsetfw.bin` | — |

The enum-name reading is not inference: the updater's own log line writes
`SetTargetDeviceEx(headset_conn_handle, (byte)AirohaCmdRecipient.DUAL)` as
literal text. `AirohaCmdRecipient` is `{LOCAL, REMOTE, LOCAL_RELAY_TO_PARTNER,
REMOTE_RELAY_TO_PARTNER, DUAL, TWS}`; a wider sibling `AirohaDeviceControlEnum`
adds `REMOTE_DUAL`, `BTHID`, `BTHID_TWS` and is not used on this path.

So, on **Gap 2**: the dongle is flashed as a **separate `LOCAL` session** — it is
certainly not part of any `Dual` pairing. The two headset images are flashed as
**one `DUAL`-recipient session** carrying an *agent* path and a *partner* path.

This **refines Task 3's finding 1**. That finding read `Dual` and
`Agent`/`Partner` as two different axes, which is right — but the managed layer
engages **both at once**: recipient `DUAL`, master image as *agent*, slave image
as *partner*. They are not alternatives, they compose. Master ↔ agent and
slave ↔ partner is **inferred** from the parameter names and the file names, not
from the wire.

Whether `DUAL` recipient becomes `RACE_FOTA_DUAL_*` opcodes, relay-wrapped
frames, or both is decided **inside the DLL** — see Gap 2's residue.

### On which control class is instantiated (Gap 2 / Gap 7) — **unanswerable here**

**The managed layer never names a `*FotaControl` class.** It selects behaviour
entirely with two integers — `INIT_PARAM.conn_dev_type` and the
`AirohaCmdRecipient` byte passed to `SetTargetDeviceEx` — and the class choice
happens behind the flat C export. Task 3's question 1 cannot be answered from
this layer, and question 2 (is `Dual` commit only reachable through the relay
path) cannot either.

Nor does the DLL's RTTI settle it cheaply: `_Ref_count_obj2<T>` names
(`std::make_shared`) exist for `AirohaFotaControl`, `AirohaRelayFotaControl`,
`AirohaBtHidFotaControl` and the BLE/LEA variants alike, so *all* of them are
constructed somewhere in the binary. Task 5 must follow `SetTargetDeviceEx` →
`AirohaCommonControl::setTargetDeviceRole` to the factory. Gaps 2 and 7 stay
open, sharpened.

### Delays, retries and success checks the managed layer imposes (confidence: confirmed)

| where | value |
|---|---|
| USB device event → any action | **300 ms** settle, unconditionally |
| device-arrival → connect attempt | **500 ms** (dongle), **2000 ms** (headset) |
| SDK teardown → re-init | **1000 ms** (after reboot), **2000 ms** (dongle reconnect-timeout path), **200 ms** (headset), **800 + 200 ms** (dongle→headset stage switch) |
| open retries | **4 attempts**, 200 ms apart (dongle) / 500 ms (headset); a further ≤6-attempt loop, 500 ms apart, exists only for PID `0567` |
| pre-transfer settle | **200 ms** before `SetBatteryLevelEx` |
| **reconnect watchdog after commit** | **40 s**, then a modal prompt; up to **3** reconnect retries before giving up to `OnRetry()` |
| form close | 50 ms if a commit was in flight, then 500 ms after teardown |

⚠ **The 40 s watchdog is a UI prompt, not a protocol timeout.** It is *not* an
upper bound on how long a commit-and-reboot takes — it is when the vendor decides
to ask the user for help. It must not be inherited as "the device re-enumerates
within 40 s" (Gap 9).[^35s]

[^35s]: The vendor's own two numbers disagree: the log message on that path reads
    `over 35s` while the code compares against `40.0`. The code is the truth, and
    the discrepancy is worth knowing only so nobody reconciles a log excerpt
    against the source and concludes they have the wrong build.

**Failure handling** is uniform and blunt: `STATUS_FAIL`, `STATUS_DISCONNECT`
and most `STATUS_TIMEOUT`s all funnel into `OnRetry()`, which calls
`StopDataTransferEx`, tears the SDK down, and offers the user *retry from the
beginning of this stage* or *quit*. **There is no resume, no partial-progress
bookkeeping and no rollback** anywhere in the managed layer.

### What the managed layer does *not* do (confidence: confirmed as an absence)

Grepped over the whole decompilation: **zero** occurrences of `erase`, `sha256`,
`partition` and `4096`. `sector` occurs 18 times, all of them the
`"… FW Sector"` resource-key labels. `page` occurs 56 times, all of them UI
(`PageIndex`, `NextPage`, `resetpage`, `XBOX_HomePage`) — **not** a flash page.
The only hits for `integrity` are two enum *names*. There is
also **no bootloader-entry step of any kind** — no mode switch, no
re-enumeration into a second PID, no `setDfuMode` call. The device is flashed
over its normal VID/PID, in its normal mode.

**Everything Task 3 catalogued is native.** The managed layer contributes exactly
five decisions: which images, which recipient, when to start, when to commit, and
how long to wait. That is the whole of it.

### Corrections to `docs/re/blackshark-v3-updater.md` (confidence: confirmed)

1. **`FWUpdaterDLL.dll` is on the BlackShark's *disc*, not its flash path.** This
   updater imports exactly **two** of its 41 exports — `DoStopSvc(string)` and
   `HaveBT(ref,ref,ref)` — and calls neither from the Airoha FOTA sequence.
   `blackshark-v3-updater.md` is right that it is a native flashing library and
   imprecise only about which device's path it serves; the other 39 exports are a
   full Razer-generic DFU implementation, already reversed in
   `docs/re/razer-mouse-flash-protocol.md` (see its *Bonus* section, which
   establishes this build as a strict superset of the mouse's and reaches the
   same conclusion about the BlackShark).
2. **`GetMCUImageVersion` and `GetBootloaderVersion` are not on the BlackShark
   path.** Both are `BillieProjectProtocolInterface.dll` exports belonging to the
   Kraken V4 Pro (`0567`) MCU-OTA path; `GetBootloaderVersion` is never called at
   all. That document lists them among the component-version accessors without
   noting they are a different device's protocol.
3. **The `577/576` slave branch is one of six PID pairs**, not a BlackShark
   special case (above).

### ⚠ The one reset the host does issue

Task 3's finding 2 — *there is no reset or reboot command* — holds for the RACE
protocol, but "the host never resets the device" would be wrong.
`AirohaCommandLib.dll` is a 15,872-byte native DLL exporting **exactly two**
functions, `PowerOffDevice` and `ResetDevice`, and the updater calls
`ResetDevice(headset_VID, headset_PID)` from `DeviceReset()`.

⚠ It is called **only from `OnUpdatingComplete`, after a successful headset
commit** — never during a transfer, never as an abort, and never on the dongle.
It is **not** a bootloader escape and **not** a recovery path: it cannot be used
to rescue a device stranded mid-flash, and calling it during a write would be
exactly the kind of thing this cycle exists to avoid. `PowerOffDevice` is never
called at all. What either does on the wire is unknown; neither is a FOTA
command.

### The version-read path (confidence: confirmed)

The read-only probe Task 3 wanted resolved first is fully visible from here:
`InitializeAirohaSDKEx` → wait for `CHIP_SETTING` → `RequestDFUInfoEx(handle)` →
`QUERY_SINGLE_FOTA_INFO` / `QUERY_DUAL_FOTA_INFO` with an ASCII version in
`extra3`. Two parsing quirks in `OnCompareDeviceVersion`, both **confirmed**:
for the `DUAL` PIDs (including `0576`) the headset string is split on its **first
space** and only the tail kept — so the reply carries **at least two
space-separated fields** (Gap 13) — and any version longer than 6 characters has
its last dot-component dropped. The `"0.2.0"` → `"1.1.1.0"` quirk already
recorded in `blackshark-v3-updater.md` is confirmed present.

## ⚠ A resumable write may exist — the second possible verdict-decider (confidence: mixed)

**confirmed:** both binaries contain the log-trace marker pair
`startResumableEraseProgramFotaV2StorageExt-begin` / `-end`, as raw string data.
There is **no method symbol** of that name in either file, so nothing about its
signature, its caller or its reachability is established.

**inferred, and only from the name:** the library has an erase-and-program path
that can be **resumed** rather than restarted.

If that reading holds it matters as much as Gap 4. Everything else this cycle has
established says an interrupted flash is terminal: the managed layer has no
resume, no partial-progress bookkeeping and no rollback (*What the managed layer
does* not *do*), this device has no recovery route and no second unit, and Gap 9 is
unanswerable without hardware. A resumable write is the difference between an
interrupted flash being recoverable and being a brick. **Task 5 should resolve
this alongside `QUERY_IS_SECURE`, not after it** (Gap 14).

⚠ Until it is resolved, plan as though **no** resume exists. A name in a log
string is not a recovery mechanism, and treating it as one is precisely the kind
of optimism that strands hardware.

*Why Task 3 missed it, and what that implies:* its `??_C@` symbols encode only
`startResumableEraseProgramFotaV` — the first 31 characters — which is the MSVC
cap documented in *Reproducing the extraction*. The full 42-character name never
appears in the demangled corpus. **The symbol pass systematically loses the tails
of names longer than 31 characters**, so any future search of that corpus for a
long identifier must also grep the raw strings.

## The embedded RACE command book (confidence: confirmed)

Found by Task 4 while checking whether Task 3's strings survive into the DLL.
**`AirohaHidCoreDll.dll` carries a vendor-written specification of the RACE frame
inside itself**, as plain XML in its data section — this is the backing store for
the `RaceXmlCommand` / `CommandRunner` / `SlicePack` engine Task 3 found and could
not place (Gap 1).

Its shape, all measured directly:

- **exactly one `<CommandBook>`**, holding **60 distinct command elements**, each
  appearing once;
- each command is a `<RequestFormat>` / `<ResponseFormat>` pair (60 of each);
- each format is a field list over `packet_type`, `race_type`, `packet_len` and
  `race_id` — the same four fields Task 3 inferred from the validator names
  `UNEXPECTED_RESPONSE_RACE_TYPE` / `_ID` / `_LENGTH` — plus per-command payload
  fields (`nv_id`, `data_len`, `status`, `module_id`, `payload`, `role`, …);
- **every field carries an explicit `type` and, where fixed, a literal `value`.**

**This is a frame specification with numbers in it, written by the people who
built the device.** It is the cheapest available resolution of **Gap 3** (frame
field order, width, offsets) and it needs no disassembly at all.

⚠ **It does not describe the flash.** Zero of the 60 commands match
`fota|storage|erase|program|commit|dfu|partition|sha256` — tested directly, not
assumed. The set is dongle / ANC / sidetone / gamechat / TWS / NV / MMI. It
*does* include `RACE_WRITE_NV`, so the engine is not read-only, but the FOTA and
storage layers are built by the `AirohaBaseTask` / `BaseRacePacket` engine
instead. **Nothing here may be treated as a FOTA opcode**, and the framing it
specifies is only presumed shared with the FOTA commands until Task 5 confirms it
against one of them.

**No values are reproduced in this document** — reading them out is Task 5's job
and belongs in its frame-layout section, alongside the confirmation that FOTA
frames use the same envelope.

## Handoff to Tasks 4–5

### 🚧 The DLL has now been opened — read this before searching it

Every string and symbol in the Task 3 sections above is confirmed in
**`AirohaHidCoreLib.lib`**. `AirohaHidCoreDll.dll` is a **separate binary, 43×
smaller**. Task 3 could not say whether those names survive into it and left two
greps here to settle it. **Task 4 ran them, and the answer is mixed** — enough of
Route A dies that following the priority order below unedited would waste a day.

Measured on `AirohaHidCoreDll.dll` (`strings`, 8-bit **and** UTF-16LE/BE — the
zeros are not an encoding artefact):

| probe | count |
|---|---|
| `RACE_(FOTA\|STORAGE)_` | **0** |
| `genRacePacket` | **0** |
| `QUERY_IS_SECURE` | **0** |
| any case-insensitive `race` | 656 |
| `RACE_*` occurrences / distinct tokens | 181 / **63** |
| `race_type` | 120 |
| `UNEXPECTED_RESPONSE_RACE_{ID,TYPE,LENGTH}` | 3 |
| `RespRaceId` | 2 |
| `<<Noise?>>` / `parsing_acl` / `RACE lenght < 6` | 8 / 1 / 1 |

**The command-name literals for the FOTA and storage layers are gone; the
transport, validator and RTTI vocabulary survive.** So Route A is *partly* dead
and **Route B is now the primary path**, not the fallback.

The FOTA vocabulary that *does* survive — as **RTTI / class-name strings**, not
as command literals — is what makes Route B work. All confirmed present:
`RaceFotaStart`, `RaceFotaQueryState`, `RaceFotaPing`, `RaceFotaInquiry`,
`DualRaceFotaInquiry`, `AirohaFotaControl`, `AirohaRelayFotaControl`,
`ProgramDiffFotaStorageTask`, `AgentProgramDiffFotaStorageTask`,
`PartnerProgramDiffFotaStorageTask`, `QueryFotaStartInfoTask`, `FotaPingTask`,
`cancelFota`, and `startResumableEraseProgramFotaV2StorageExt`.

That last one deserves a note, because it is a good example of how a name can
hide from a symbol pass. It is **not new** — it is in the `.lib` too — but the
Task 3 sections above never surfaced it, for exactly the reason those sections
document: its `??_C@` symbols encode only `startResumableEraseProgramFotaV`, the
first 31 characters, so the demangled corpus never shows the `V2StorageExt`
tail. The full 42-character name survives only as raw string data, in **both**
files, and only as a **`-begin` / `-end` log-trace pair** — there is no method
symbol of that name. So it names an *operation the library logs around*, not a
recoverable API entry point. Its "Resumable" is worth chasing given that the
managed layer has no resume whatsoever (Gap 14).

A handful of message-ID literals also survive:
`QUERY_SINGLE_FOTA_INFO`, `QUERY_DUAL_FOTA_INFO`, `QUERY_FOTA_STATE`,
`START_FOTA`, `INQUIRY_FOTA`.

### Route A — string search (Ghidra: Search → For Strings)

Task 3 listed eight priorities here. **Five are now known dead** — every
`RACE_FOTA_*` and `RACE_STORAGE_*` command literal, every `RACE_FOTA_DUAL_*`, and
`QUERY_IS_SECURE`, all measured absent from the DLL (counts in the probe table
above). **Do not search for them; use Route B for what they would have
resolved.** The three that survive, re-ranked:

| priority | search for | present | resolves |
|---|---|---|---|
| 1 | `UNEXPECTED_RESPONSE_RACE_ID`, `UNEXPECTED_RESPONSE_RACE_TYPE`, `UNEXPECTED_RESPONSE_RACE_LENGTH`, `RespRaceId`, `race_type` | 3 / 2 / 120 | the response **validator**, which reads the frame's fields at their offsets — the cheapest disassembly route to the frame layout, second only to the command book |
| 2 | `RACE_FW_VERSION_AGENT`, `RACE_FW_VERSION_PARTNER`, `RACE_READ_NVDM_VERSION`, `READ_FW_VERSION` | 3 / 3 / 3 / 2 | version read — the **read-only** probe, safest to resolve first. Its sibling `RACE_FOTA_GET_VERSION` is **dead**, being a `RACE_FOTA_*` name |
| 3 | `<<Noise?>>`, `parsing_acl`, `parsing_hci_event`, `RACE lenght < 6` | 8 / 1 / 1 / 1 | the transport parser, for frame *boundaries* — but see the ⚠ on those two numbers |

⚠ The most expensive casualty is **`QUERY_IS_SECURE`**: Gap 4 is the unknown most
likely to decide the feasibility verdict, and it **cannot be reached by string
search at all**. It must be resolved structurally.

Before disassembling anything, read *The embedded RACE command book* above — a
vendor-written frame spec with literal values, inside this same binary.

### Route B — structural search (now the primary path)

1. **Run Ghidra's RTTI analyzer first.** These classes are RTTI-rich —
   `RTTI Complete Object Locator`, `RTTI Class Hierarchy Descriptor` and
   `vftable` symbols are present for `AirohaBaseTask` and `BaseRacePacket` — so
   the analyzer should recover the hierarchy and name a large fraction of the
   functions automatically. Task 4 confirmed the RTTI **survives into the DLL**
   (the class-name list above), which is what makes this route the primary one.
   `_Ref_count_obj2<T>` names additionally mark which classes are
   `std::make_shared`'d — useful, but note that *every* `*FotaControl` variant is,
   so it does not by itself settle Gaps 2 or 7.
2. **Find `BaseRacePacket::genRacePacket(unsigned short, unsigned char)`.** The
   single highest-value target in the binary. Its `uint16` is plausibly the race
   ID and its `uint8` the type (**inferred** — from parameter types and the
   validator names, not proven). Everything that calls it is a command builder.
3. **Walk the vtables.** Every concrete `Race*` class has the identical shape —
   `ctor(int)`, `genRacePacket(void)`, `respParser(vector<uint8>&)`. Each
   command's opcode literal is an immediate inside one small `genRacePacket`.
4. **`respParser` overrides give the reply layouts**, paired with the `*Result`
   classes (`EraseStatusResult`, `GetStoragePartitionSHA256Result`,
   `RaceBaseResult`).
5. **`AirohaBaseTask::genTaskCmdList()` overrides give call order for free** —
   each returns its task's exact packet sequence, which cross-checks Task 4.

### Resolve in this order

1. **The frame layout** — start from *The embedded RACE command book*, then
   cross-check against the validator (Route A #1). Task 4 moved this ahead of the
   version read: the command book makes it nearly free, and everything else is
   easier once the envelope is known.
2. **Version read** — read-only, and the only operation that could ever be
   probed against hardware without risk.
3. **`QUERY_IS_SECURE` (Gap 4) and resumability (Gap 14)** — the two unknowns
   that may moot everything else. Both are structural; neither is reachable by
   string search.
4. **Erase / write / commit** — ⚠ irreversible; document, do not design against
   them until 1–3 are settled.

### 🚧 For Task 4 — closed

Task 3 posed three questions here. All are now answered where they belong:

1. **Which control class the updater instantiates** (Gap 2) and **whether `Dual`
   commit is relay-only** (Gap 7) — *On which control class is instantiated*.
   Neither is answerable from the managed layer; both stay with Task 5.
2. **Call order and timing**, including the wait after commit — *The flash
   sequence*.
3. The **version-read path** the answers rest on — *The version-read path*.

## Gaps (in progress)

🚧 **This is a stub.** Task 7 owns the final Gaps section and the feasibility
verdict. What follows is only the `unknown`s raised so far, collected so they are
not lost between tasks.

**Gaps 1–9 are referenced by number from ten places in the prose above. Keep
those numbers stable — append new gaps as 10+, and mark a resolved gap resolved
in place rather than renumbering around it.**

**Status** is `open` (untouched), `narrowed` (part settled, residue named) or
`blocked` (not resolvable by static RE at all). Nothing here is closed. Where a
gap has a findings section, the section is authoritative and the row is a pointer.

| # | status | Gap | What would settle it |
|---|---|---|---|
| 1 | narrowed | Whether the flash path goes through the XML engine (`RaceXmlCommand` / `CommandRunner` / `SlicePack`) rather than `AirohaBaseTask` / `BaseRacePacket` | Task 4 characterised the XML — *The embedded RACE command book*. None of its 60 commands is FOTA or storage, so probably *no*. **Residue:** confirm, and check whether FOTA frames share its envelope |
| 2 | narrowed | Whether the three images are driven as `Dual` commands, relayed frames, or both | Settled: dongle = own `LOCAL` session, headset master + slave = one `DUAL` session (*Per-PID image selection*). **Residue:** whether `DUAL` becomes `RACE_FOTA_DUAL_*` opcodes or relay-wrapped frames — Task 5, via `SetTargetDeviceEx` → `setTargetDeviceRole` |
| 3 | open | RACE frame field order, width and offsets; all numeric opcodes | Task 5 — start from the command book, cross-check against the validator |
| 4 | open | Whether `QUERY_IS_SECURE` implies a signed-image gate, and whether the host must satisfy it | Task 5, **structurally** — it is absent from the DLL's strings. ⚠ May decide the verdict. Task 4 adds one weak data point: the managed layer supplies no key, certificate or challenge response, only file paths |
| 5 | narrowed | The roles of `initializeSDK`'s two `unsigned short` arguments, and `InitParam`'s members | Both recovered from the managed bridge (*The native call bridge*). **Residue:** that the C++ `AirohaSDK::initializeSDK` is the same function is **inferred** |
| 6 | blocked | What RHO expands to and what triggers it | Airoha documentation or a capture. The managed layer never mentions it |
| 7 | open | Whether `Dual` commit is reachable outside `AirohaRelayFotaControl` | Task 5, structurally. Task 4 ruled out two cheap routes — see *On which control class is instantiated* |
| 8 | open | Value names for `LinkTypeEnum` (no `enum_to_string`) | Task 5. Not `AirohaCmdRecipient` or `AirohaDeviceControlEnum`; Task 4 recovered both and neither is a link type |
| 9 | blocked | Erase duration, re-enumeration timing after commit, and recovery semantics after a failed write | ⚠ Unanswerable without hardware; no recovery path exists on this device. The vendor's 40 s watchdog is a UI prompt, **not** a measured bound |
| 10 | open | What `setDfuMode` / `SetDfuModeEx` does, and why the updater never calls it | Task 5. The only bootloader-mode-shaped entry point in the whole bridge, and the vendor flashes without it |
| 11 | open | Whether the agent and partner images go out interleaved or sequentially — the managed layer sees one 0–100 % stream for both | Task 5, via `AirohaBaseTask::genTaskCmdList()` ordering |
| 12 | open | Whether `ApplyNewFirmwareEx`'s `battery_level` (hardcoded `20`) is a gate the device enforces or host-side advice | Task 5. `BATTERY_LEVEL_LOW` is a real device response the managed layer handles |
| 13 | open | The field layout of `Result.extra3` for `QUERY_DUAL_FOTA_INFO` — the host splits the headset version on its first space, so there are ≥2 fields | Task 6 |
| 14 | open | Whether the protocol supports **resuming** an interrupted write | Task 5 — *A resumable write may exist*. ⚠ May decide the verdict; resolve alongside Gap 4, not after it |

## Reproducing the extraction (confidence: confirmed — method)

**Tooling:** `llvm-undname` from **LLVM 22.1.8**, `strings` from **GNU binutils
2.47**. Both claims below about `llvm-undname`'s output format are
version-sensitive; check them before trusting a diff against a future updater.

Reproduce with:

```bash
cd ~/.cache/razerfw/updater-extracted

# 1. Every mangled symbol — unfiltered. ~2 min over 105 MB.
strings -n 6 AirohaHidCoreLib.lib \
  | grep -E '^\?' | sort -u > ~/.cache/razerfw/airoha-symbols-mangled.txt

# 2. Demangle. llvm-undname echoes its input and appends a blank line,
#    so strip both or every count is 3x too high.
llvm-undname < ~/.cache/razerfw/airoha-symbols-mangled.txt 2>/dev/null \
  | grep -v '^?' | grep -v '^$' | sort -u \
  > ~/.cache/razerfw/airoha-symbols-demangled.txt

# 3. Rank the class names.
grep -oE '\b[A-Z][A-Za-z0-9_]{2,}::' ~/.cache/razerfw/airoha-symbols-demangled.txt \
  | sed 's/:://' | sort | uniq -c | sort -rn \
  > ~/.cache/razerfw/airoha-classnames.txt

# 4. Command-name literals — a SEPARATE pass; see below for why.
strings -n 4 AirohaHidCoreLib.lib \
  | grep -E '^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$' | sort -u \
  > ~/.cache/razerfw/airoha-allcaps.txt
```

Expected: 23,822 mangled → 23,636 demangled → 427 classes → 892 ALL_CAPS
literals.

**Take the symbol set unfiltered.** Filtering the *mangled* names by
flash-related keywords first — as the cycle plan specified — keeps 6,463 of the
23,822 and drops `CommitTask`, `CancelTask`, `StartTransactionTask`,
`QueryStateTask`, `AirohaSDK`, `TxScheduler`, `ApiScheduler`,
`CheckPartnerExistenceTask` and `AirohaCmdRecipient` **entirely**, while reducing
the transports to ~8% of their surface. **A name-keyword filter cannot find the
layers whose vocabulary you don't yet know**, and those are exactly the layers a
taxonomy pass exists to discover. Demangle first, filter second.

**Command-name literals mostly cannot be recovered by demangling at all** — hence
step 4. Two distinct reasons, both verified:

1. **Most have no symbol.** `RACE_FOTA_COMMIT` has **no `??_C@` entry** anywhere
   in the 23,822 symbols; it exists only as raw `.rdata` string data.
2. **Those that do are truncated by MSVC, not by the demangler.** The `??_C@`
   mangling encodes at most **32 bytes of the literal including its NUL
   terminator**, so at most 31 characters survive. Across every `??_C@` symbol in
   this file the decoded content never exceeds 31 source bytes. The 38-character
   `check dongle relay HID recipient fail!` is stored as `??_C@_0CH@…` — its
   length field records the true 39 bytes while only
   `check dongle relay HID recipien` is encoded.

**The trailing `...` in demangled output is not a truncation marker.**
`llvm-undname` appends it unconditionally. Two controls make this unambiguous:
the 18-character `??_C@_0BD@IAEMGBKC@RACE_FACTORY_RESET@` and the 30-character
`check local HID recipient fail!` are both **complete**, both well under the cap,
and both demangle with the same trailing dots as the genuinely truncated string
above. Reading those dots as "something was cut" will make you distrust complete
strings and trust incomplete ones.

**Cache artifacts** (never committed — constraint 1) live in `~/.cache/razerfw/`:
`airoha-symbols-mangled.txt`, `airoha-symbols-demangled.txt` (the full corpus,
not a flash-only subset), `airoha-classnames.txt`, `airoha-taskcmd-classes.txt`
and `airoha-allcaps.txt`.

<!-- Later tasks: insert findings sections (RACE frame · Bootloader entry ·
     Erase · Write · Verify · Reset & re-enumeration · Version read ·
     Reconstruction) BEFORE "Handoff to Tasks 4-5", fold their unknowns into
     Gaps, and update the status table at the top. Handoff / Gaps /
     Reproducing stay the tail, in that order.

     Gap numbering: 1-9 are cited by number from ten places in the prose.
     Keep them stable. Append new gaps as 10+; mark a resolved gap resolved
     in place rather than renumbering. Task 7 replaces the Gaps stub and
     appends the Feasibility verdict.

     Once Task 5 lands, "Handoff to Tasks 4-5" is historical: retitle it
     "Handoff to Tasks 4-5 (completed)", leave it in place as the record of
     what was searched and why, and do NOT extend it with new work items --
     those belong in Gaps or in the verdict. -->

