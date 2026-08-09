# RE: Airoha "RACE" flash protocol (Razer BlackShark V3 Pro)

Static reverse-engineering of the **native** flash path of Razer's BlackShark V3
Pro updater — the on-wire Airoha HID commands that `docs/re/blackshark-v3-updater.md`
could only name as opaque native calls. That document is the map of the .NET
orchestration and the firmware images (already reproduced + indexed); this one is
the wire protocol.

**No firmware blob, `.exe`, or DLL content is committed** (CLAUDE.md constraint 1).
Hashes, report layouts, and findings only; vendor code is described, not pasted.

## ⚠ Nothing here is validated against a USB capture

A dynamic capture needs bare-metal Windows, which is unavailable
(`docs/re/blackshark-v3-usb-capture.md`, abandoned indefinitely). Everything below
is read from binaries, not from the wire. The protocol is **specified, never
proven.** Read the Gaps and Feasibility verdict sections before any
implementation is even planned.

## Confidence labels

- **confirmed** — read directly out of the disassembly/decompilation of a file on
  this machine; reproducible by anyone with the same file.
- **inferred** — deduced from surrounding code, the import table, the managed
  caller, or platform/protocol semantics. Reasonable, not proven by the bytes.
- **unknown** — not established; listed in **Gaps**.

## Targets

| file | size (bytes) | sha256 |
|---|---|---|
| `AirohaHidCoreDll.dll` | 2,430,464 | `ff295f77e9aed1d6b906813d53fc60cc9c3cd142212f3428873fd9c229595681` |
| `AirohaHidCoreLib.lib` | 105,194,446 | `c26ab450ccf39a816912e33a6a157cd19f7af5c27cc7c8c42c3bc8789567773f` |

Both from the v1.3.3_r1 updater (`.exe` sha256 `998f5f91…9080d4`), unpacked to
`~/.cache/razerfw/updater-extracted/`.

## Command taxonomy (confidence: confirmed — symbol and string-literal names)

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

### Reproducing the extraction

The symbol set was taken **unfiltered** — every `?`-prefixed string in the file,
then demangled, then searched — rather than grepping the *mangled* names for
flash-related keywords first. **Demangle first, filter second.**

That is not a stylistic preference. The cycle plan's keyword pre-filter keeps
**6,463** of the 23,822 symbols, and measuring what it drops (counts are
`pre-filter / total` symbols per name):

| dropped entirely | partially captured | fully captured |
|---|---|---|
| `CommitTask` 0/115, `CancelTask` 0/36, `StartTransactionTask` 0/70, `QueryStateTask` 0/101, `AirohaSDK` 0/92, `TxScheduler` 0/88, `ApiScheduler` 0/87, `CheckPartnerExistenceTask` 0/38, `AirohaCmdRecipient` 0/3 | `HidTransport` 9/121, `H4Transport` 12/115, `UartPhy` 7/126, `SkipType` 59/74 | `AgentProgramDiffFotaStorageTask` 60/60, `PartnerProgramDiffFotaStorageTask` 59/59, `FotaPingTask` 36/36 |

So the filter loses **most of the session/lifecycle layer** and the whole
command-recipient routing model, and reduces the transports to the ~8% of their
surface whose names happen to contain a keyword — which is where `parseRace`
lives, so they look present while nearly all of them is gone. It does *not* lose
the `Agent`/`Partner` program tasks, whose names already contain filter terms.
The lesson is narrower than "the filter is useless": **a name-keyword filter
cannot find the layers whose vocabulary you don't yet know**, and those are
exactly the layers a taxonomy pass exists to discover.

Two `llvm-undname` gotchas for anyone redoing it:

- It echoes each input line and appends a blank line, so its raw output is **3×**
  the input line count. Strip with `grep -v '^?'` before counting or `sort -u`,
  or the totals are meaningless.
- **Command-name literals mostly cannot be recovered from demangled output at
  all** — a separate plain `strings` pass over the `.lib` is required. Two
  distinct reasons, both verified here:
  1. **Most have no symbol.** `RACE_FOTA_COMMIT` has **no `??_C@` entry**
     anywhere in the 23,822 symbols; it exists only as raw `.rdata` string data.
     Demangling cannot reach it by any means.
  2. **Those that do have one are truncated by MSVC, not by the demangler.**
     The `??_C@` mangling encodes at most **32 bytes of the literal including its
     NUL terminator**, so at most 31 characters survive into the symbol name.
     Across every `??_C@` symbol in this file the decoded content never exceeds
     31 source bytes. The 38-character `check dongle relay HID recipient fail!`
     is stored as `??_C@_0CH@…` — its length field records the true 39 bytes
     while only `check dongle relay HID recipien` is encoded.

  ⚠ **The trailing `...` in demangled output is not a truncation marker.**
  `llvm-undname` appends it unconditionally: the 18-character
  `??_C@_0BD@IAEMGBKC@RACE_FACTORY_RESET@` — nowhere near any limit, and fully
  intact — still demangles to `"RACE_FACTORY_RESET"...`. Reading those dots as
  "something was cut" will make you distrust complete strings and trust
  incomplete ones.

Cache artifacts (never committed — constraint 1) live in `~/.cache/razerfw/`:
`airoha-symbols-mangled.txt` (all 23,822, = `airoha-symbols-all-mangled.txt`),
`airoha-symbols-demangled.txt` (the full corpus, not a flash-only subset, which
is a deliberate widening of the plan's step), `airoha-classnames.txt`,
`airoha-taskcmd-classes.txt` and `airoha-allcaps.txt`.

### The two-layer object model

**confirmed**, from the base-class signatures:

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

#### ⚠ Two numbers that are *not* a frame spec

The parsers emit two reject messages carrying numeric bounds. Both are **confirmed
as literal strings** and both are `inferred`, weakly, as anything more:

```
, warning = <<Noise?>> RACE lenght < 6, wrong format      (sic)
, warning = <<Noise?>> ACL lenght > 2000
```

The `<<Noise?>>` prefix is the point. This is a family of exactly 8 messages —
siblings include `ACL body_len == 0`, `RACE body_len == 0`, `parsing_acl`,
`parsing_hci_event`, `Unknown race_type=` — belonging to
`parseRace()` / `parseAcl()` / `parseHciEvent()`, which exist as private methods
on **both** `HidTransport` and `H4Transport` (confirmed). That is a byte-stream
**resynchroniser** asking "is this even a packet, or line noise?", not a
specification of a legal frame.

So:

- **`< 6`** is a sanity floor a resync heuristic uses to discard garbage.
  "Therefore the RACE header is 6 bytes" is a **guess**, not a reading — a
  discard threshold may sit below the true minimum.
- **`> 2000`** is a noise ceiling. ⚠ **It must not be treated as a chunk size,
  an MTU, or a transfer ceiling by Task 5 or by any implementation.** Nothing
  establishes that a 2000-byte RACE frame is legal, reachable over HID, or ever
  emitted. The real write granule is the 256-byte page below, which is the
  number an implementer should reason from.

Both numbers are recorded here only so that a later pass recognises them if the
disassembly shows them again — they are **not** inputs to a design.

### The operation set

| operation | task class(es) | packet class(es) | command-name string(s) |
|---|---|---|---|
| **session start** | `DualFotaStartTask`, `StartTransactionTask`, `DualStartTransactionTask` | `RaceFotaStart`, `RaceStartTransaction`, `DualRaceStartTransaction` | `RACE_FOTA_START`, `RACE_FOTA_START_TRANSCATION` *(sic)*, `RACE_FOTA_DUAL_START_TRANSCATION`, `START_TRANSACTION_TASK` |
| **capability / info query** | `QueryFotaStartInfoTask`, `DualQueryFotaStartInfoTask`, `QuerySingleFotaInfoTask`, `DualQueryFotaInfoTask`, `GetDeviceInfoTask` | `RaceFotaInquiry`, `DualRaceFotaInquiry` | `QUERY_FOTA_START_INFO`, `QUERY_SINGLE_FOTA_INFO`, `QUERY_DUAL_FOTA_INFO`, `RACE_FOTA_PARTITION_INFO_QUERY`, `RACE_FOTA_DUAL_PARTITION_INFO_QUERY`, `FOTA_BASIC_INFO`, `QUERY_IS_SECURE` |
| **version read** | `QueryFwVersionTask`, `DualQueryFwVersionTask`, `GetNvdmVersionTask`, `GetFwInfoCmd` | `RaceGetAgentClientVersion` | `RACE_FOTA_GET_VERSION`, `RACE_FW_VERSION_AGENT`, `RACE_FW_VERSION_PARTNER`, `RACE_READ_NVDM_VERSION`, `FW_VERSION`, `NVDM_VERSION`, `NVDM_VERSION_NV`, `READ_FW_VERSION`, `FOTA_VERSION_INFO`, `TP_VERSION` |
| **erase** | `DiffFlashPartitionEraseStorageTask`, `DualDiffFlashPartitionEraseStorageTask` | `RaceDiffFlashPartitionEraseStorage`, `DualRaceDiffFlashPartitionErase` | `RACE_STORAGE_PARTITION_ERASE`, `RACE_FOTA_DUAL_PARTITION_ERASE`, `ERASE_DIFF_STORAGE_TASK` |
| **erase status** | `GetPartitionErasedStatusTask`, `DualGetPartitionErasedStatusTask` → `EraseStatusResult` | `RaceStorageGetPartitionErasedStatus` | `RACE_STORAGE_GET_4K_ERASED_STATUS`, `GET_PARTITION_ERASE_STATUS`, `DUAL_GET_PARTITION_ERASE_STATUS` |
| **diff / skip decision** | `ComparePartitionStorageTask`, `DualComparePartitionStorageTask` (`getSkipType(AgentClientEnum) → SkipType`) | `RaceGetStoragePartitionSHA256` → `GetStoragePartitionSHA256Result` | `COMPARE_PARTITION_STORAGE`, `RACE_STORAGE_GET_PARTITION_SHA256` |
| **write (page program)** | `ProgramDiffFotaStorageTask`, `AgentProgramDiffFotaStorageTask`, `PartnerProgramDiffFotaStorageTask`, `CustomProgramTask` | `RaceStoragePageProgram` | `RACE_STORAGE_PAGE_PROGRAM`, `PROGRAM_DIFF_STORAGE_TASK` |
| **write-progress state machine** | `WriteStateTask`, `DualWriteStateTask`, `QueryStateTask`, `DualQueryStateTask` | `RaceWriteState`, `DualRaceWriteState`, `RaceFotaQueryState`, `DualRaceQueryState` | `RACE_FOTA_WRITE_STATE`, `RACE_FOTA_DUAL_WRITE_STATE`, `RACE_FOTA_QUERY_STATE`, `RACE_FOTA_DUAL_QUERY_STATE`, `WRITE_STATE_TASK`, `QUERY_STATE_TASK` |
| **read-back** | `ReadDumpDataTask` | `RaceReadPage` | `RACE_STORAGE_PAGE_READ` |
| **verify / integrity** | `CheckIntegrityTask`, `CheckMcuIntegrityTask` | `RaceCheckIntegrity`, `RaceMcuUpdateState` (`CheckMcuUpdateState`) | `RACE_FOTA_INTEGRITY_CHECK`, `CHECK_INTEGRITY_TASK`, `MCU_CHECK_INTEGRITY`, `RACE_FOTA_MCU_UPDATE_STATE`, `MCU_STATE` |
| **commit (activate new image)** | `CommitTask`, `DualCommitTask`, `McuFwCommitTask` | `RaceCommit`, `DualRaceCommit`, `RaceMcuFwCommit` | `RACE_FOTA_COMMIT`, `RACE_FOTA_DUAL_COMMIT`, `RACE_FOTA_MCU_FW_COMMIT`, `COMMIT_TASK`, `MCU_COMMIT` |
| **keep-alive** | `FotaPingTask` | `RaceFotaPing` | `RACE_FOTA_PING`, `FOTA_PING_TASK`, `DFU_PING` |
| **abort** | `CancelTask` | `RaceCancel`, `RaceStop`, `RaceStopInd` | `RACE_FOTA_STOP`, `FOTA_STOP`, `FOTA_STOP_IND`, `CANCEL_TASK` |
| **NV / settings** | `CustomWriteNVTask`, `CustomReadNVTask`, `CustomRaceTask` | `RaceWriteNv`, `RaceReadNV`, `RaceCustomRace` | `RACE_WRITE_NV`, `RACE_READ_NV`, `RACE_RELOAD_NV_TO_RAM`, `CUSTOM_WRITE_NV`, `CUSTOM_READ_NV_TASK`, `CUSTOM_RACE`, `CUSTOM_RACE_TASK` |
| **link / reconnect** | `DualQueryReconnectInfoTask`, `CheckPartnerExistenceTask`, `GetRemoteProductCategoryTask` | `RaceCheckConnState` | `CHECK_REMOTE_STATUS`, `GET_REMOTE_PRODUCT_CATEGORY`, `GET_AGENT_CHANNEL`, `RACE_GET_AGENT_CHANNEL` |
| **framing / infra** | `AirohaBaseTask`, `BaseRacePacket`, `BaseFotaRacePacket`, `RaceBaseResult`, `FotaSettings`, `FotaData`, `FotaDataMap`, `FotaDualInfoObj`, `PartitionData`, `CrcUtility`, `MD5`, `ByteUtility` | `HidTransport`, `H4Transport`, `AbstractTransport`, `AbstractPhysical`, `UartPhy`, `BlePhy`, `HidController`, `TxScheduler`, `ApiScheduler` | `RACE_CHANNEL_TYPE_UART`, `RACE_CHANNEL_TYPE_AWSPEER`, `CMD_NEED_RESP`, `CMD_NO_RESP`, `CMD_RETRY_FAIL` |

### Where the plan's expectations were wrong

Every class the cycle plan predicted **does exist** — but the predicted list was
about a fifth of the real operation set, and two of its readings need correcting.

- **`CommandFactory` is not the RACE command factory.** It is
  `CommandFactory::GetCommand(string) → CommandRunner*`, reached from
  `RaceXmlCommand::GetCommandFactory(string)`, backed by a `BinaryDocument` loaded
  by an XML parser (log steps `LoadXml`, `GetSlicePack`, `GetIndex`,
  `ParseRawBytes`). **This is a second, XML-driven command engine
  (`RaceXmlCommand` / `CommandRunner` / `SlicePack` / `Slice`), parallel to the
  `AirohaBaseTask` / `BaseRacePacket` engine that the FOTA tasks use.** It builds
  frames from *named* fields (`CommandRunner::Set(string, uint8/16/32)`,
  `HandleRequestFormat()`, `GetRespRaceSlice(string)`). Whether the flash path ever
  goes through it is **unknown**.
- **`Dual` does not mean "dongle + headset".** The library has *three* distinct
  pairings, and the relay is not one of them:
  - **`Dual`** = one RACE command addressing both sides at once. It is a parallel
    opcode family (`RACE_FOTA_DUAL_*` beside `RACE_FOTA_*`,
    `QUERY_DUAL_FOTA_INFO` beside `QUERY_SINGLE_FOTA_INFO`) and the third value of
    `AgentClientEnum`, whose literals are `AGENT`, `CLIENT`, `DUAL`. Airoha's own
    part-number strings in the same file use it for two-MCU parts
    (`AB1565_DUAL_CHIP`, `AB1585_DUAL_CHIP_ULL2_USB`, `AB1571_DUAL_CHIP_SLAVE`).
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
  and **which one Razer's updater actually drives is unknown** — Tasks 4 and 5.
- **There is no reset or reboot command.** No `Race*Reset` / `Race*Reboot` class
  and no `RACE_*REBOOT*` name exists. Reboot appears only as *status*:
  `STATUS_REBOOT`, `STATUS_AUTO_REBOOT`, `REBOOT_FAIL`, `CIP_NEED_REBOOT`.
  `RACE_FACTORY_RESET` / `SetFactoryResetTask` is a settings wipe, unrelated to
  FOTA. **Inferred:** the device reboots itself after commit and the host only
  waits and re-enumerates. The "Reset & re-enumeration" section must be written
  around that, not around a command.
- **The plan had no session/lifecycle layer at all.** Start-transaction, ping,
  query-state, commit, cancel and the `AirohaFotaControl` surface
  (`startDataTransfer(FotaSettings)`, `startCommitProcess(uint)`,
  `startSingleCommit(uint)`, `requestDFUInfo()`, `cancelFota()`,
  `isDeviceRhoDone()`, `isDeviceCancelRequest()`, ping and reconnect timers) are
  the majority of the protocol by class count. **A flash is a supervised session,
  not a fire-and-forget erase/write/verify triple** — unlike the mouse's
  `DFUErase`/`DFUProgram`/`DFUVerify`.

  The commit methods split by class, and the split is itself evidence
  (**confirmed** — these are the only four owners in the file):

  | method | `AirohaFotaControl` | `AirohaRelayFotaControl` |
  |---|:--:|:--:|
  | `startCommitProcess(uint)` | ✅ | ✅ |
  | `startSingleCommit(uint)` | ✅ | — |
  | `startDualCommit(uint)` | — | ✅ |

  So the only `Dual` commit **entry point** is on the *relay* control class,
  while the direct control class exposes only *single* commit. Indeed
  `AirohaFotaControl` has no `Dual*` method at all — the only two on any
  `*FotaControl` class are `startDualCommit` and `startDualFotaExt`, both on
  `AirohaRelayFotaControl`.

  ⚠ **That is a statement about entry points, not about reachability.**
  `DualCommitTask` (39 symbols) and `DualRaceCommit` (29) are free-standing
  classes;
  a `Dual` commit *packet* is constructible without going near the relay class,
  and nothing in the symbols shows that only the relay path drives them. Read
  this as the sharpest hint yet that the two axes are coupled in practice despite
  being distinct in naming — and as a concrete thing for Task 4 to confirm or
  refute from the managed call order, not as a proven constraint.

### Two loose ends worth naming now

- **`QUERY_IS_SECURE`** is the only secure-boot-shaped identifier in the entire
  file — there is no `Auth*`, `Sign*`, `Encrypt*` or `Challenge*` class, and no
  other `SECURE` string. Whether the device gates FOTA on a signed image, and
  whether the host has to answer anything, is **unknown**. If it does, no host-side
  crypto lives in this library, which would mean the signature travels inside the
  image rather than the protocol (**inferred**, weakly).
- **The library's entry point is `AirohaSDK`, a singleton**:
  `getInstance()`, then `initializeHIDSDK(InitParam)` or
  `initializeSDK(unsigned short, unsigned short)`, then `CreateHandler` /
  `GetHandler(unsigned short, unsigned short)` yielding an `AirohaLocalDevice`,
  and `setConnectedDeviceType(AirohaDeviceType)`. There is no FOTA method on
  `AirohaSDK` itself; flashing is driven through the `Airoha*FotaControl` objects.
  **All of that is confirmed.** Reading the two `unsigned short`s as a **VID/PID
  pair** is `inferred` and rests only on the analogy with the mouse library's
  `OpenDevice(VID, PID, …)` — there is no `vid`/`pid` string, parameter name or
  other evidence in this file, and `InitParam`'s members are not recoverable from
  the symbols. Task 5 should treat the argument roles as open.

### Sizes, from the type signatures

**confirmed** — these are template arguments in mangled names, not guesses:

| unit | evidence |
|---|---|
| **4096-byte** erase/partition granule | `PartitionData::PartitionData(unsigned int, std::array<unsigned char, 4096>, int)`; `RACE_STORAGE_GET_4K_ERASED_STATUS` |
| **256-byte** program page | `ProgramDiffFotaStorageTask::isAllDummyHexFF(std::array<unsigned char, 256>&)`; `genCmd(std::vector<StoragePageData>&)` |
| **SHA-256** partition digest | `RaceGetStoragePartitionSHA256`, `GetStoragePartitionSHA256Result`, `ERROR_SHA256` |

The write path is a **differential** FOTA: `isAllDummyHexFF` skips all-`0xFF`
pages, `ComparePartitionStorageTask` compares per-partition SHA-256 to produce a
`SkipType`, and the erase task is literally named *Diff*FlashPartitionErase.
A naive full-image write is **not** what the vendor does.

### Failure taxonomy the device can report

**confirmed** as strings; each is a distinct abort reason the host handles:
`DEVICE_CANCELLED_FOTA_FAIL`, `…_TIMEOUT`, `…_NOT_ALLOWED`, `…_BT_OFF`,
`…_AGENT_LOST`, `…_SP_LOST`, `…_PARTNER_LOSS`, `…_UNEXPECTED_RHO_DONE`,
`…_UNEXPECTED_RHO_ONGOING`, `…_UNKNOWN_REASON`, plus `COMMIT_FAIL`, `PING_FAIL`,
`RHO_FAIL`, `REBOOT_FAIL`, `FOTA_START_FAIL`, `WRONG_PARTITION_ADDR`,
`FW_STATE_PACKAGE_NG`, `READ_WRITE_ERROR`, `UNEXPECTED_RHO`.

**RHO** is never expanded anywhere in the file; the only prose using it is
`Get notify for RHO done.` and `unexpected RHO, stop FOTA!`. Reading it as
**role handover** between the paired devices is `inferred` — from Airoha/TWS
convention, not from this binary. What *is* confirmed is the behaviour: an
unexpected RHO, whatever it is, aborts the FOTA, and both "ongoing" and "done"
are distinct abort reasons.

<!-- Sections appended by later tasks: RACE frame · Bootloader entry ·
     Erase · Write · Verify · Reset & re-enumeration · Version read ·
     Reconstruction · Gaps · Feasibility verdict -->
