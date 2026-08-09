# RE: Airoha "RACE" flash protocol (Razer BlackShark V3 Pro)

Static reverse-engineering of the **native** flash path of Razer's BlackShark V3
Pro updater — the on-wire Airoha HID commands that `docs/re/blackshark-v3-updater.md`
could only name as opaque native calls. That document is the map of the .NET
orchestration and the firmware images (already reproduced + indexed); this one is
the wire protocol. **Read it first.**

**No firmware blob, `.exe`, or DLL content is committed** (CLAUDE.md constraint 1).
Hashes, report layouts, and findings only; vendor code is described, not pasted.

## 🚧 Status: in progress — this document is not finished

This is the **command taxonomy** only: *what operations exist, and what they are
called*. It was produced by Task 3 of the Airoha RE cycle.

| section | state |
|---|---|
| Targets · Where the names come from · The two-layer object model · The operation set · **How the protocol is actually shaped** · Secure boot, and the library's entry point · Sizes · Failure taxonomy · Reproducing the extraction | **written** (this pass) |
| Handoff to Tasks 4–5 · Gaps | **stubs**, accumulating |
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

**Everything in this document was read from the `.lib`.** The DLL has not been
opened yet — that is Task 5. See *Handoff* for why that distinction matters when
searching it.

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

## Handoff to Tasks 4–5

### 🚧 Read this before searching the DLL

Every string and symbol in this document is confirmed in **`AirohaHidCoreLib.lib`**.
`AirohaHidCoreDll.dll` is a **separate binary, 43× smaller, and has not been
opened**. Whether any of these names survive into it is **unverified**. Spend the
first five minutes establishing that before building a plan on it:

```
strings -n 6 AirohaHidCoreDll.dll | grep -cE '^RACE_(FOTA|STORAGE)_'
strings -n 6 AirohaHidCoreDll.dll | grep -c 'genRacePacket'
```

A high count means the string-search route below works. A zero means the DLL is
stripped and you fall back to the structural route.

### Route A — string search (Ghidra: Search → For Strings)

Search these, then cross-reference each hit to its enclosing function. The
function that references a command's name string is the one that builds its
frame. Ordered by value:

| priority | search for | resolves |
|---|---|---|
| 1 | `RACE_STORAGE_PAGE_PROGRAM`, `RACE_STORAGE_PARTITION_ERASE`, `RACE_STORAGE_GET_4K_ERASED_STATUS`, `RACE_STORAGE_GET_PARTITION_SHA256`, `RACE_STORAGE_PAGE_READ` | the whole storage layer — erase, write, erase-poll, verify, read-back |
| 2 | `RACE_FOTA_START`, `RACE_FOTA_START_TRANSCATION`, `RACE_FOTA_COMMIT`, `RACE_FOTA_MCU_FW_COMMIT`, `RACE_FOTA_STOP` | session lifecycle |
| 3 | `RACE_FOTA_WRITE_STATE`, `RACE_FOTA_QUERY_STATE`, `RACE_FOTA_INTEGRITY_CHECK`, `RACE_FOTA_MCU_UPDATE_STATE` | progress + verify state machine |
| 4 | `RACE_FOTA_GET_VERSION`, `RACE_FW_VERSION_AGENT`, `RACE_FW_VERSION_PARTNER`, `RACE_READ_NVDM_VERSION` | version read — the **read-only** probe, safest to resolve first |
| 5 | every `RACE_FOTA_DUAL_*` | the `Dual` opcode family, to compare against its single sibling |
| 6 | `QUERY_IS_SECURE` | Gap 4, the possible feasibility-decider |
| 7 | `UNEXPECTED_RESPONSE_RACE_ID`, `UNEXPECTED_RESPONSE_RACE_TYPE`, `UNEXPECTED_RESPONSE_RACE_LENGTH`, `RespRaceId`, `race_type` | the response **validator**, which reads the frame's fields at their offsets — likely the cheapest route to the frame layout |
| 8 | `<<Noise?>>`, `parsing_acl`, `RACE lenght < 6` | the transport parser, for frame *boundaries* — but see the ⚠ on those two numbers |

### Route B — structural search (if the DLL is stripped)

1. **Run Ghidra's RTTI analyzer first.** These classes are RTTI-rich —
   `RTTI Complete Object Locator`, `RTTI Class Hierarchy Descriptor` and
   `vftable` symbols are present for `AirohaBaseTask` and `BaseRacePacket` — so
   the analyzer should recover the hierarchy and name a large fraction of the
   functions automatically.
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

1. **Version read** — read-only, and the only operation that could ever be
   probed against hardware without risk.
2. **The frame layout** (via the validator, Route A #7).
3. **`QUERY_IS_SECURE`** — Gap 4 may moot everything else.
4. **Erase / write / commit** — ⚠ irreversible; document, do not design against
   them until 1–3 are settled.

### For Task 4 (`ilspycmd` on the .NET updater)

Three questions this document cannot answer and the managed layer can:

1. **Which control class does the updater instantiate** — `AirohaFotaControl`,
   `AirohaRelayFotaControl`, or `AirohaBtHidFotaControl`? This decides whether the
   three images go out as `Dual` commands, as relayed frames, or both (Gap 2).
2. **Is `Dual` commit only ever reached through the relay path?** (Gap 7.)
3. **Call order and timing** — particularly the wait after commit, since there is
   no reboot command to key off (finding 2 above).

## Gaps (in progress)

🚧 **This is a stub.** Task 7 owns the final Gaps section and the feasibility
verdict. What follows is only the `unknown`s raised so far, collected so they are
not lost between tasks.

**Gaps 1–9 are referenced by number from ten places in the prose above. Keep
those numbers stable — append new gaps as 10+, and mark a resolved gap resolved
in place rather than renumbering around it.**

| # | Gap | What would settle it |
|---|---|---|
| 1 | Whether the flash path ever goes through the XML-driven engine (`RaceXmlCommand` / `CommandRunner` / `SlicePack`) rather than `AirohaBaseTask` / `BaseRacePacket` | Task 5; also, whether an XML resource is embedded in the DLL or `BSUpdater.resources` — if it is, it may name the wire fields directly |
| 2 | Whether the three images are driven as `Dual` commands, relayed frames, or both | Task 4 (which control class is instantiated) |
| 3 | RACE frame field order, width and offsets; all numeric opcodes | Task 5 |
| 4 | Whether `QUERY_IS_SECURE` implies a signed-image gate, and whether the host must satisfy it | Task 5. ⚠ Potentially decides the feasibility verdict |
| 5 | The roles of `initializeSDK`'s two `unsigned short` arguments, and `InitParam`'s members | Task 5 |
| 6 | What RHO expands to and what triggers it | Not resolvable from this binary; Airoha documentation or a capture |
| 7 | Whether `Dual` commit is reachable outside `AirohaRelayFotaControl` | Task 4 |
| 8 | Value names for `LinkTypeEnum` (no `enum_to_string`) | Task 5 |
| 9 | Erase duration, re-enumeration timing after commit, and recovery semantics after a failed write | **Unanswerable without hardware.** Inherited from the mouse doc's equivalent gaps; on this device there is no recovery path at all |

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

