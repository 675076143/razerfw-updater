# RE: Airoha "RACE" flash protocol (Razer BlackShark V3 Pro)

Static reverse-engineering of the **native** flash path of Razer's BlackShark V3
Pro updater — the on-wire Airoha HID commands that `docs/re/blackshark-v3-updater.md`
could only name as opaque native calls. That document is the map of the .NET
orchestration and the firmware images (already reproduced + indexed); this one is
the wire protocol. **Read it first.**

**No firmware blob, `.exe`, or DLL content is committed** (CLAUDE.md constraint 1).
Hashes, report layouts, and findings only; vendor code is described, not pasted.

## 🚧 Status: complete for this cycle

This is the **command taxonomy** (Task 3: *what operations exist, and what they
are called*), the **host-side call order** (Task 4: *in what sequence the vendor's
updater drives them*), the **wire protocol** (Task 5: *what actually goes on the
wire, byte for byte*), the **version field** (Task 6), and the **reconstruction,
gap ledger and verdict** (Task 7).

**It is finished as a static-RE deliverable and it is not a specification anyone
should implement unreviewed** — the verdict immediately below says which parts
are still missing and why that matters.

| section | state |
|---|---|
| Targets · Where the names come from · The two-layer object model · The operation set · How the protocol is actually shaped · Secure boot, and the library's entry point · Sizes · Failure taxonomy | **written** (Task 3) — four of these **corrected** by Task 5 |
| Flash orchestration (.NET) · A resumable write may exist · The embedded RACE command book | **written** (Task 4) |
| Two Task 3 findings were Windows SDK debris · **The RACE frame, byte for byte** · **The opcode book** · Version read · Bootloader entry · Reset & re-enumeration · ⚠ **Erase** · Secure boot, revisited · The session · ⚠ **Write** · Verify · ⚠ **Commit** · The remaining session commands · Resumability, answered | **written** (Task 5) |
| The version field, and whether it is OpenRazer's | **written** (Task 6) — Gap 13 closed; the EEPROM question is **undetermined**, and now one experiment wide (Gap 25) |
| **Reconstruction** · **Why the verdict is "not yet", in full** | **written** (Task 7) |
| Gaps | 37 (18 resolved, 5 narrowed, 12 open, 2 blocked) — updated 2026-08-11 |
| How Task 5 was actually done · Reproducing the extraction · Handoff to Tasks 4–5 (completed) | **written**, and deliberately **last** — method and history, not findings |
| **Feasibility verdict** (go / not-yet / no) | **written** (Task 7) — **not yet**; it sits **immediately below** |

## Feasibility verdict — **not yet** (confidence: mixed — labelled per item; the verdict itself is a recommendation, not a finding)

**Do not attempt a capture-less flash of the BlackShark V3 Pro today.**

**Not "no" — "not yet".** Nothing found in this cycle says a Linux flash of this
device is impossible, or even far away. The protocol is specified end to end:
envelope, transport, all 23 opcodes, erase, write with its per-page CRC8, verify,
commit, and both session orders task-for-task — every one read out of the
vendor's own binaries and, for the CRC, out of the vendor's own executed machine
code. **That is not the problem, and no amount more of it will be the answer.**

### The gating question is not "have we read enough"

It is: **are you willing to accept a device-side-only pass/fail and an
unrecoverable failure mode on your daily driver?** Two facts decide that, and
neither one moves no matter how much further reading is done.

1. ⚠ **Verification is device-side only.** `RACE_FOTA_INTEGRITY_CHECK`
   (`0x1C01`) is a **self-check whose entire verdict is one status byte**. No
   hash and no CRC crosses the wire after the write. The only independent check
   a host could make is a read-back with `RACE_STORAGE_PAGE_READ` (`0x0403`),
   which **the vendor never performs**. Its layout is now specified (Gap 28
   resolved 2026-08-09), so razerfw *could* build that check — but the vendor
   issuing it is not what makes a flash safe, and the device-side-only verdict is
   unchanged. So a device that reports pass on a bad flash is, from the host,
   indistinguishable from one that reports pass on a good one, unless the host
   adds a read-back the vendor's own sequence never runs.
2. ⚠ **Failure is terminal, and there is one unit.** Gap 14 is *resolved* and it
   resolved against hope: "resumable" means stage- and 4 KB-block skipping
   re-derived by hashing at session start, not a stored offset — and even that
   only helps a device that still answers RACE commands, which is exactly Gap 9,
   and Gap 9 is **blocked**. No timing data, no recovery route, no second device,
   and there will never be a capture (bare-metal Windows is unavailable, and the
   only way to make a trace is to perform the flash the trace exists to de-risk).

**Whichever way the maintainer answers that, they will be answering it on the
evidence.** A "yes" is not reckless — the write path is the best-established part
of this document. A "no" is not timid — the thing being risked is the only unit,
and the tool cannot tell a good flash from a bad one. **This document's job was
to make that a real choice rather than a guess, and it is now one.**

### There is also unfinished reading, and it is hours, not weeks

Of the five gaps that once blocked a faithful reproduction — 17, 19, 29, 30, 34 —
**two are now closed** (2026-08-09): **Gap 19** is resolved (the wire states are
`StageEnum` `0x200→0x201→0x210→0x211`, success at `0x211`; the `STATUS_*` names
were a wrong premise), and **Gap 34** is narrowed to a single privileged
descriptor read (interface and endpoints settled read-only). **Gap 29** is
narrowed — the inquiry header is confirmed, the block-list construction is not.
The remaining pure-static blockers are **17** and **30**, with the method already
proven in *How Task 5 was actually done*.

⚠ **Do not read that list as the reason for the verdict.** An earlier revision of
this section led with the unfinished reading and put the two facts above fourth,
under a heading that called the first three items "small". That inverted the
weight, and it did so while one of its own "blockers" — the headset's `DUAL`
session order — turned out to be a ten-minute command nobody had run. **Unrun
work is not unknown work.** The reading will finish. The two facts will not
change when it does.

### Why Gap 4 does not decide it

Task 3 flagged secure boot as the unknown that "may decide the feasibility
verdict". It does not. The host performs no cryptographic work of any kind
(*Secure boot, revisited*), and the images a razerfw flash would write are **the
vendor's own, byte for byte**, already reproduced and hashed
(`docs/re/blackshark-v3-updater.md`) — so a signature carried inside an image and
checked by the device's bootloader is satisfied by construction.

⚠ **Two preconditions, both load-bearing, neither previously stated:**

- **It holds only if the addressing is right.** What lands in flash is
  page-granular and differential at **host-computed** addresses, not a
  whole-image copy the device validates as a unit. Get the block list (Gap 29) or
  the partner image's discriminator (Gap 30) wrong and the device is handed the
  vendor's bytes at the wrong offsets — which no signature check would rescue and
  no in-image signature was ever asked about.
- **It says nothing about downgrade.** What version this device actually runs is
  unknown (Gaps 24, 25), the vendor's `1.3.3` image could be *older* than what is
  installed, and an anti-rollback counter would not be visible from the host.
  The mitigation is already in the sequence and should not be dropped: **step 5
  reproduces the vendor's at-or-above-target abort**, which refuses to write at
  all unless the device is behind.

Gap 4's residue gates *modified* firmware. It does not gate *this* flash — given
those two preconditions.

### What would move this to a qualified go

In this order. The first item is the decision; the rest is preparation for it.

1. **The maintainer accepts** a device-side-only post-write verification and an
   unrecoverable failure mode on a daily driver. No further RE removes that; it
   can only be accepted or declined, and declining it is a complete answer.
2. ✅ Gap 19 closed (2026-08-09): the FOTA states are `StageEnum`
   `0x200→0x201→0x210→0x211`, success at `0x211`.
3. Gaps 29, 30, 17: **29 narrowed** (inquiry header confirmed; the block-list
   construction in `AirohaFotaControl` is still untraced), **30 and 17 open** —
   the partner image's discriminator and what `DUAL` puts in the link selector.
4. Gap 28 ✅ (read-back layout now specified) and Gap 34 narrowed, both needing to
   be **exercised**: a working read-back, and the read-only ladder in *The safe
   ladder* run against real silicon so the frame, transport and geometry are
   confirmed on hardware rather than on paper. The rung-1 transport now exists.

**What would move it to `no`:** if the `DUAL` session turns out to need the relay
wrapper's two unidentified address bytes (Gap 17 / *The relay wrapper*), the
headset path is not reproducible from static analysis at all.

**A risk-ordering note, not an invitation.** If the constraint-7 decision ever
goes the other way, the evidence orders the two devices: the **dongle
(`1532:0577`) is the cheaper target** — it takes one image, its `LOCAL` session
is the simpler of the two, and losing it costs the wireless link rather than the
headset (**inferred**, from the vendor treating `0577` as its own device with its
own `donglefw.bin`; *What the device reported today* notes that razerfw's index
is at least imprecise on this point). The reverse ordering is not supported by
anything here.

**This is a recommendation to the maintainer, not the constraint-7 decision**,
which this cycle does not make and which stands as written in `CLAUDE.md`. The
full reasoning, the gap ledger it counts, and the safe read-only ladder are in
*Why the verdict is "not yet", in full*, immediately before **Gaps**.

⚠ **Everything here is specified and validated against nothing** — no capture, no
hardware, no device I/O of any kind. Specified and proven are different things,
and the next section says why there is no proving them.

## Nothing here is validated against a USB capture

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

Four further labels are also used, and mean exactly this:

- **mixed** — a section whose items carry different labels; each item is labelled
  individually and the section header is only a warning not to read one label
  across the whole thing.
- **confirmed — names only** / **confirmed — method** — the *names* or the
  *procedure* are read out of a file; no claim is made about values or behaviour.
- **observed on hardware** — a measurement taken from a real device, not read
  from a file. Used exactly once (*What the device reported today*), because
  this cycle permits exactly one read-only round trip. It is not `confirmed`:
  reproducing it needs the same hardware in the same state, not the same file.
- ⚠ **confirmed as an absence** — a search was run and found nothing. This is
  **weaker than `confirmed`** and must be read as such: it is only ever as strong
  as the search behind it, and it fails silently when the search was aimed at the
  wrong vocabulary. Any section using it should state **what was searched for**,
  not just what was not found. Task 5 shipped one such claim that was wrong for
  exactly this reason — see the correction in *Secure boot, revisited*.

⚠ is reserved for **hazards** — irreversible operations on hardware with no
recovery route, and readings that would be dangerous if inherited by an
implementation. Analytic caution is written as *caveat*, without the glyph;
process and status notes use 🚧.

**In an H2 heading, ⚠ means one thing only: this section describes an operation
that modifies flash or activates an image.** Exactly three sections qualify —
*Erase*, *Write* and *Commit* — so the heading list alone tells a reader which
parts of this document can destroy a device. Nothing else may take the glyph at
heading level, however alarming.

## Contents

Deliberately a plain list, not anchor links — several headings carry glyphs and
punctuation that make generated anchors fragile, and a broken link is worse than
none.

**Orientation** — Status · **Feasibility verdict (not yet)** · Nothing here is
validated against a USB capture · Confidence labels · Targets

**What the protocol is, from the `.lib` symbols (Task 3)** — Where the names come
from · The two-layer object model · The operation set · How the protocol is
actually shaped · Secure boot, and the library's entry point · Sizes · Failure
taxonomy · **Two Task 3 findings were Windows SDK debris** *(Task 5's correction
to the four sections above)*

**How the vendor drives it (Task 4)** — Flash orchestration (.NET) · A resumable
write may exist · The embedded RACE command book

**The wire protocol (Task 5)** — The RACE frame, byte for byte · The opcode book ·
Version read · Bootloader / update-mode entry · Reset & re-enumeration ·
⚠ **Erase** · Secure boot, revisited · The session, in the order the library
builds it · ⚠ **Write — page program** · Verify — integrity check · ⚠ **Commit** ·
The remaining session commands · Resumability, answered

**What the version actually is (Task 6)** — The version field, and whether it is
OpenRazer's. It sits directly after *Version read* rather than at the end of the
document, so that the frame and its meaning stay together.

**Putting it together (Task 7)** — Reconstruction — the end-to-end flash
sequence · Why the verdict is "not yet", in full

**What is still unknown** — Gaps

**Method and history** — How Task 5 was actually done · Reproducing the
extraction · Handoff to Tasks 4–5 (completed)

⚠ **The three sections marked above are the only ones that describe operations
which modify flash or activate an image.** On this hardware they are
irreversible. That is what a ⚠ in a heading means, and it means nothing else.
*Caveat:* the **Reconstruction** *sequences* those same three operations into a
followable recipe and carries exactly the same hazard — it takes no glyph at
heading level only because the glyph counts destructive **operations**, of which
it introduces none, not narratives that arrange them.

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

🚧 **Task 5 note (Gap 2 resolved, Gap 7 narrowed):** `Dual` operation turns out
to be carried by **distinct race IDs**, not by relay wrapping, so the two axes are
not coupled on the wire the way this section's closing sentence anticipates. Which
control class serves a `LOCAL`/`DUAL` HID session is still open (Gap 7).

*Caveat: that is about entry points, not reachability.* `DualCommitTask` (39
symbols) and `DualRaceCommit` (29) are free-standing classes, so a `Dual` commit
*packet* is constructible without the relay class. Treat this as the sharpest hint
yet that the two axes are coupled in practice — and as something for Task 4 to
confirm or refute from the managed call order (Gap 7), not as a proven constraint.
Gaps 2 and 7 no longer "stay open, sharpened" — see the note above.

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

🚧 **Superseded by Task 5 (Gap 1 resolved).** It does **not** — the flash path
uses the `BaseRacePacket` engine. But the two engines share one envelope *and one
opcode space*. See *The command book and the FOTA engine share one opcode space*.

## Secure boot, and the library's entry point (confidence: mixed)

⚠ **Task 5 falsified the first bullet below.** `QUERY_IS_SECURE` is a Windows SDK
enumerator, not an Airoha identifier — see *Two Task 3 findings were Windows SDK
debris* and *Secure boot, revisited*. The bullet is left in place because Gaps 4
and the prose above cite it; **read it as superseded, not as a finding.**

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
  🚧 **Superseded by Task 5 (Gap 5 resolved):** `AirohaSDK::CreateHandler` reads
  `InitParam`'s first two `uint16`s as **vid, pid** and passes them to
  `LinkParam(linkType = 3, mtu = 59, vid, pid, "")`. The VID/PID reading is now
  **confirmed**, not inferred. See *The HID report*.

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

⚠ `CIP_NEED_REBOOT`, listed here until Task 5, **is not one of these** — it is
Windows `urlmon.h`. It has been struck; see *Two Task 3 findings were Windows SDK
debris*.

🚧 **The rest of the list has since been audited, and it is clean.** All ten
remaining names above were checked individually and every one is present as a
string in `AirohaHidCoreDll.dll`, so they are Airoha's own vocabulary and not
debug debris. Task 5's original caveat that the list "was not re-checked one by
one" was more pessimistic than the evidence warrants.

**RHO** is never expanded anywhere in the file; the only prose using it is
`Get notify for RHO done.` and `unexpected RHO, stop FOTA!`. Reading it as
**role handover** between the paired devices is **inferred** — from Airoha/TWS
convention, not from this binary (Gap 6). What *is* confirmed is the behaviour: an
unexpected RHO, whatever it is, aborts the FOTA, and both "ongoing" and "done"
are distinct abort reasons.

## Two Task 3 findings were Windows SDK debris (confidence: confirmed)

Task 3 built its taxonomy from `strings` over the `.lib`. That corpus contains
**more than Airoha's vocabulary**: MSVC writes the enumerator names of *every
enum visible to a translation unit* into that object's `.debug$S` CodeView
records, including enums from Windows SDK headers the file merely `#include`d.
Two Task 3 readings are casualties, and one of them was a verdict-decider.

- **`QUERY_IS_SECURE` is not an Airoha identifier.** It is a member of the
  Windows `urlmon.h` `QUERYOPTION` enum, and it appears in the `.debug$S`
  section of *five unrelated objects* — `time_utility`, `HidController`,
  `BlePhysical`, `UartPhysical`, `crash_dump_collection` — always immediately
  surrounded by its true siblings `QUERY_IS_CACHED`, `QUERY_USES_NETWORK`,
  `QUERY_IS_SAFE`, `QUERY_USES_HISTORYFOLDER`, `PARSE_SECURITY_DOMAIN`,
  `PSU_DEFAULT`. It occurs in **no** `.rdata` section, in **no** FOTA object, and
  in **neither linked binary** (0 occurrences in `AirohaHidCoreDll.dll` and
  `AirohaHidCoreLib.dll` — which is why Task 4 measured it absent).
  **`QUERY_IS_SECURE` therefore says nothing whatsoever about secure boot on
  this device, and Gap 4's premise is void.** See *Secure boot, revisited*.
- **`CIP_NEED_REBOOT` is likewise Windows.** It is `CIP_STATUS` from `urlmon.h`,
  value 8, sitting in `time_utility.obj`'s debug records between
  `CIP_UNSAFE_TO_ABORT` and `Uri_PROPERTY_ABSOLUTE_URI`, alongside
  `CIP_DISK_FULL`, `CIP_ACCESS_DENIED` and `CIP_NEWER_VERSION_EXISTS`. It should
  be struck from *Failure taxonomy the device can report*. The other names in
  that list were not re-checked one by one and may contain further imports.

🚧 **The general lesson, for anyone extending this document:** a name found by
`strings` on a `.lib` is *not* evidence that the vendor's code uses it. Check
which COFF section holds it — `.rdata` means a real runtime literal, `.debug$S`
means only "an identifier the compiler saw". The Airoha `RACE_*` names below are
in `.debug$S` too, but they are demonstrably Airoha's because their **values
match the immediates compiled into the code**, which is the check that matters.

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
`AirohaCommonControl::setTargetDeviceRole` to the factory. 🚧 **Task 5 outcome:
Gap 2 is resolved and Gap 7 only narrowed** — the factory is seven lazy getters on
`AirohaBaseDevice`, and the dispatch to them is polymorphic.

🚧 **Task 7 outcome: Gap 7 is now resolved.** `AirohaBaseDevice::startDataTransfer`
switches on the byte at `this+0x1ec` — the one `setTargetDevice` writes from the
`AirohaCmdRecipient` the managed layer passes to `SetTargetDeviceEx` — and the
whole table is readable (**confirmed**):

| `+0x1ec` | getter reached | entry point |
|---|---|---|
| **0, 1** (`LOCAL`, `REMOTE`) | `getAirohaFotaControl` | `AirohaFotaControl::startDataTransfer` → `startSingleFotaExt` |
| **4, 5, 6** (`DUAL`, `TWS`, …) | `getAirohaRelayFotaControl` | vtable `+0xc0` → `AirohaRelayFotaControl::startDataTransfer` → `startDualFotaExt` |
| 7 | `getAirohaBtHidFotaControl` | `AirohaFotaControl::startDataTransfer` |
| 9 | `getAirohaBLEFotaControl` | `AirohaFotaControl::startDataTransfer` |
| 10 | `getAirohaBLERelayFotaControl` | vtable `+0xc0` |
| **2, 3** | — | ⚠ **no branch matches**; the function falls through to its exit |

⚠ **The two values matching no branch are `2` and `3` — `LOCAL_RELAY_TO_PARTNER`
and `REMOTE_RELAY_TO_PARTNER`, the relay-wrapper recipients.** So the one place
`startDataTransfer` refuses to dispatch is precisely the pair that would have
wrapped frames in `0x0D01`, which is a third independent line converging on Gap
2's answer.

So the dongle's `LOCAL` (0) session is `AirohaFotaControl` and the headset's
`DUAL` (4) session is `AirohaRelayFotaControl` — **the class named "relay" drives
a session that emits no relay wrapper**, which is the reading Gap 2 already
forced and this confirms from the other end.

*Caveat, and it is why this is `confirmed` for the mapping but `inferred` for
this device:* rows 0/1 and 4/5/6 each have an **LEA twin**
(`getAirohaLEAFotaControl`, `getAirohaLEARelayFotaControl`), selected by
comparing a device field at `+0x290` against `1` and `4` across two
`GetHandlerByHandle` lookups. That field is written by
`AirohaBaseDevice::SetConnectionMode`, which the managed updater **never calls**
(zero occurrences in the decompilation), so the BlackShark's HID session is
**inferred** to take the non-LEA branch — LE Audio not being a 2.4 GHz USB
dongle's transport. The exact connection-mode value is not established.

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
space** and only the tail kept — so the reply carries at least two
space-separated fields; 🚧 **Task 6 has since closed Gap 13 and made that
*exactly* two, `"<agent> <partner>"`, with the compared value being the
partner's — see *The version field, and whether it is OpenRazer's*** — and any
version longer than 6 characters has
its last dot-component dropped. The `"0.2.0"` → `"1.1.1.0"` quirk already
recorded in `blackshark-v3-updater.md` is confirmed present.

## A resumable write may exist — the second possible verdict-decider (confidence: mixed)

🚧 **Answered by Task 5 — see *Resumability, answered*.** There is no byte-offset
resume; the marker brackets the ordinary session builder, and "resumable" means
the session re-derives what still differs by hashing. This section is kept as the
record of how the question was posed.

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
  appearing once — of which **59 are RACE commands** carrying the four-field
  envelope; the sixtieth, `RAW_COMMAND`, has no `race_id` and passes an opaque
  byte array, so counts of "59" and "60" in later prose both refer to this
  document and differ only in whether `RAW_COMMAND` is included (Task 5);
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

## The RACE frame, byte for byte (confidence: confirmed)

Read out of `BaseRacePacket::genRawRacePacket()` and
`HidTransport::parseTxDataToPacket()`, and cross-checked field-for-field against
the vendor's own XML frame spec (*The embedded RACE command book*). **This closes
Gap 3.**

### The RACE frame

For the ordinary, non-relayed case — which is what the BlackShark dongle session
and the headset session both use:

| off | width | field | value |
|---|---|---|---|
| 0 | uint8 | **channel** | `0x00` at the default link selector — see *The link-selector field* |
| 1 | uint8 | **packet_type** | `0x05` ordinarily — ⚠ **`0x15` on the whole flash path**, see below |
| 2 | uint8 | **race_type** | `0x5A` on every request |
| 3 | uint16 **LE** | **packet_len** | `2 + payload_len` |
| 5 | uint16 **LE** | **race_id** | the opcode — see *The opcode book* |
| 7 | … | **payload** | command-specific |

**Convention used by every worked example in this document:** offsets are
counted from the **channel byte** as offset 0, so `packet_type` is at 1 and the
payload starts at 7. An example that includes the channel byte is labelled
`frame (w/ channel):`; one showing only the part from `packet_type` onward is
labelled `race frame:`. **Payload offsets in the per-operation sections are
always relative to the start of the payload**, i.e. to offset 7 here.

- **`packet_len` counts from `race_id` to the end** — the XML calls this
  `__LEN_TO_END__`; the code computes `payload_size + 2`. A frame's total length
  after the channel byte is therefore `4 + packet_len`, which is exactly the sum
  the receive parser reconstructs.
- **Little-endian, both fields.** The serialiser writes byte 0 of each 2-byte
  buffer before byte 1, and the buffers are filled by a plain `movw`.
- **There is no checksum, CRC or trailer of any kind.** The frame ends with the
  last payload byte. `CrcUtility` (CRC8 / CRC16-CCITT / CRC32) exists in the
  library but is referenced only by the *program* tasks and by the XML engine's
  `slice_pack` — never by the frame builder. `Crc32.NET.dll`, which ships in the
  updater directory, is **never referenced by the managed updater at all** (0
  occurrences across the decompilation); it is a transitive dependency. The
  plan's question *"does CRC32 cover the frame, the image, or both"* is answered
  **"not the frame"**.

⚠ **`packet_type` is not the constant `0x05` the XML command book implies.** The
serialiser emits `packet_type = field | 0x05`, where `field` is a per-packet
modifier at object offset **`+0x91`** that the constructor leaves at `0`
(`movzbl 0x91(%rsi),%eax ; orb $0x5,%al` in `genRawRacePacket`; the tasks set it
with `movb $0x10, 0x91(...)`). **Exactly 22 task classes — all of
them on the FOTA/storage path — set that modifier to `0x10`**, so their frames
carry `0x15` in that byte. Counted over all 330 objects, the full set is:

`AgentProgramDiffFotaStorageTask`, `CancelTask`, `CheckIntegrityTask`,
`CommitTask`, `ComparePartitionStorageTask`, `DiffFlashPartitionEraseStorageTask`,
`FotaPingTask`, `GetPartitionErasedStatusTask`,
`PartnerProgramDiffFotaStorageTask`, `ProgramDiffFotaStorageTask`,
`QueryFotaStartInfoTask`, `QueryStateTask`, `WriteStateTask`, and the `Dual`
twins `DualCommitTask`, `DualComparePartitionStorageTask`,
`DualDiffFlashPartitionEraseStorageTask`, `DualFotaStartTask`,
`DualGetPartitionErasedStatusTask`, `DualQueryFotaStartInfoTask`,
`DualQueryStateTask`, `DualStartTransactionTask`, `DualWriteStateTask`.

⚠ **The list is not "everything FOTA", and the exceptions are not decorative.**
Verified as an absence over all 330 objects, these FOTA-path tasks **do not** set
it and therefore emit `packet_type = 0x05`: the single-image
**`StartTransactionTask`** (while its `Dual` twin *does* set it),
`QuerySingleFotaInfoTask`, `DualQueryFotaInfoTask`, `CustomProgramTask`,
`ReadDumpDataTask`, `McuFwCommitTask`, `CheckMcuIntegrityTask`,
`GetDeviceInfoTask`, and the version-read tasks.

So the byte is **per command, not per session**, and `RACE_FOTA_START_TRANSCATION`
(`0x1C0A`) goes out as `0x05` while `RACE_FOTA_DUAL_START_TRANSCATION` (`0x1C10`)
goes out as `0x15`. **An implementation must set it per command from the table
above, not blanket-apply `0x15` to the flash session and not blanket-apply `0x05`
because the command book says so.** Each operation's section below states its own
value.

What the `0x10` bit *means* is **unknown** — no name for it appears anywhere
(Gap 21).

- The 6-byte header `packet_type … race_id` is what the transport's
  `RACE lenght < 6, wrong format` reject counts. That number is now explained,
  and the caution recorded in *Two numbers that are not a frame spec* can be
  relaxed **for the 6** — it is the real header size. The **2000 stays a
  caution**, see below.

`race_type` is not free-form. The library names two of its values as constants:
**`CMD_NEED_RESP = 0x5A`** and **`CMD_NO_RESP = 0x5C`**. Every packet class also
stores the *response* type it will accept, in the byte immediately after:

| race_type | meaning |
|---|---|
| `0x5A` | request expecting a response (`CMD_NEED_RESP`) |
| `0x5B` | ordinary response |
| `0x5C` | request expecting no response (`CMD_NO_RESP`) |
| `0x5D` | event / notification-style response |

The FOTA and storage commands are split between the two response types: the ones
that complete immediately answer `0x5B`, the ones that run long — start, erase,
integrity check, SHA-256, ping, version — answer `0x5D`. Which one a given
command expects is in *The opcode book*.

### The HID report

`HidTransport::parseTxDataToPacket(frame, mtu)` splits the frame *after* the
channel byte into `mtu`-sized chunks and wraps each in a 3-byte header:

| off | width | field |
|---|---|---|
| 0 | uint8 | **HID report ID = `0x06`** |
| 1 | uint8 | number of frame bytes in this report |
| 2 | uint8 | channel (the frame's byte 0, repeated in every report) |
| 3 | … | up to `mtu` frame bytes, from offset 1 onward |

**Every report is the same physical size, `mtu + 3`, zero-padded.** The final
report of a frame carries the remainder in byte 1 and is padded out.

**`mtu` is 59.** `AirohaSDK::CreateHandler` builds the link parameters with
`LinkParam(LinkTypeEnum = 3, mtu = 0x3B, vid, pid, "")` — the `0x3B` is emitted
as `lea 0x38(%rdx)` off the link-type `3`, which is why a plain constant search
does not find it. So **the HID output report is 62 bytes including the report
ID**, carrying at most 59 bytes of RACE frame.

This is **HID, on the device's normal interface, and not WinUSB** — `HidController`
finds the device through SetupAPI and opens it with `CreateFileA`. The transfer
primitive is settled by the DLL's **import table**, which is the authoritative
place to look: `AirohaHidCoreDll.dll` imports exactly seven names from `HID.DLL` —
`HidD_GetPreparsedData`, `HidD_FreePreparsedData`, `HidP_GetCaps`,
`HidD_SetNumInputBuffers`, `HidD_GetManufacturerString`, and, for the actual
traffic, **`HidD_SetOutputReport`** and **`HidD_GetInputReport`**.

⚠ **Both of those are control transfers** — `SET_REPORT` and `GET_REPORT` on
endpoint 0 — **not** interrupt endpoint traffic. `WriteFile`/`ReadFile` are
imported by `UartPhysical` only, i.e. by the UART transport, and by nothing on
the HID path (verified across every object in the `.lib` and against the import
table). So the vendor **polls input reports with `GET_REPORT`** rather than
reading an interrupt IN endpoint, and pushes output with `SET_REPORT`.

⚠ **This matters for a Linux implementation and is easy to get wrong.** A
`write()` to `/dev/hidrawN` uses the **interrupt OUT** endpoint when the device
has one, falling back to `SET_REPORT` only when it does not — so on a device with
an interrupt OUT endpoint, `write()` is *not* the transfer the vendor issues.
Reproducing the vendor's behaviour means `SET_REPORT`/`GET_REPORT` explicitly
(`HIDIOCSFEATURE`-style ioctls address *feature* reports, not output reports; a
`libusb` control transfer, or `HIDIOCGINPUT` where available, is the closer
match). Whether the device tolerates the interrupt path as well is **unknown**
(Gap 23).

*Caveat:* the object implementing the HID physical layer is **not** among the 330
members of this `.lib` — its log strings name a `UsbHidPhy` class that has no
object here — so the call sites were not read directly. The import table and the
absence of any other candidate import are the evidence.

⚠ The receive side rejects a RACE frame whose reconstructed total length
(`packet_len + 4`) exceeds **2000**. This is a real bound *on receive*, in
`HidTransport::parseRace()`. It is still **not** a transmit chunk size, an MTU or
a licence to build large frames — the transmit granule is the 59-byte HID
payload above, and the flash write granule is the 256-byte page. The caution in
*Two numbers that are not a frame spec* stands for this number.

### Which Linux interface carries report ID `0x06` — Gap 34 (confidence: mixed — labelled per item)

Added 2026-08-09 while building the RACE transport
(`docs/superpowers/specs/2026-08-09-airoha-race-transport-design.md`). Two of the
three facts Gap 34 needs are now settled read-only, from the **live headset**
(`1532:0576`, USB-cable mode) via sysfs — no session, no risk:

- **Interface, confirmed (observed).** The device is a composite: interfaces 0–4
  are USB Audio Class; **interface `:1.5` is the sole HID interface** (class `03`),
  bound by `usbhid`, exposed as **`/dev/hidraw2`** (the number moves on
  re-enumeration). There is exactly one HID node, so there is nothing to choose
  between — the vendor's SetupAPI + `HidP_GetCaps` search has a trivial answer
  here. `detect_devices()` returns this node.
- **Endpoints, confirmed (observed) — and load-bearing.** Interface `:1.5`
  declares **one** endpoint: `0x84`, **interrupt IN**. There is **no interrupt OUT
  endpoint**. This is why the vendor's `SET_REPORT(Output)` is reproducible over
  hidraw at all: on Linux the `HIDIOCSOUTPUT` ioctl (and a plain `write()`) tries
  the interrupt OUT endpoint first and falls back to a **control `SET_REPORT`**
  only when there is none — so on this interface the kernel issues the vendor's
  transfer. On an interface that *did* carry an interrupt OUT endpoint, hidraw
  could not reproduce it and usbfs would be required. The transport enforces this
  as a pre-send gate rather than assuming it.
- **The report-ID `0x06` declaration itself, still open (blocked on privilege).**
  Confirming that the descriptor declares report ID `0x06` as a 62-byte Output
  report needs the report descriptor, which is **root-only** on this host
  (`/sys/.../report_descriptor` unreadable as user; `HIDIOCGRDESC` needs the
  open fd). `RaceTransport` reads it via `HIDIOCGRDESC` and refuses to send unless
  ID `0x06` is declared Output — so the check *runs* at rung-1 time, but no
  agent has had the privilege to execute it yet. The dongle (`1532:0577`) was not
  connected, so its interface/endpoint shape is unread.

### The relay wrapper

When the packet's recipient field selects one of the two relay values, the
serialiser prepends a **complete second RACE frame** whose `race_id` is
**`0x0D01`** and whose length is the inner frame's plus 8:

```
<pt> 5A <len+8 LE> 01 0D <b1> <b2>  <inner RACE frame>
```

`<pt>` is the same `packet_type` byte as the inner frame's — the wrapper is built
by the same code path and gets the same `| 0x05` modifier, so it is `0x15` on the
flash path.

`<b1>` and `<b2>` are two bytes read from the SDK singleton, addressing the
remote side; their meaning is **unknown**. The receive path validates this
wrapper separately — its failure string is `check relay resp race ID fail!`, and
`0x0D01` is the value it compares against. This confirms Task 3's reading that a
relayed frame is a *wrapped* frame carrying its own type/ID/length.

### The link-selector field, exactly as the code branches on it

Both the channel byte and the relay wrapper are chosen by one integer field on
the packet object (`+0xb8`), which the constructor sets to **0** and which the
FOTA tasks overwrite from the session's `FotaData`. The serialiser branches on it
with a literal bitmask (`0x685`) and a second test; enumerated exhaustively, and
**all confirmed**:

| field value | channel byte | relay wrapper |
|---|---|---|
| **0** (constructor default) | `0x00` | — |
| 1 | device-derived byte | — |
| 2 | `0x00` | **yes** |
| 3 | device-derived byte | **yes** |
| 4, 5, 6, 8, ≥11 | **none emitted** | — |
| 7, 9, 10 | `0x00` | — |

⚠ **Do not map this field onto `AirohaCmdRecipient` without more evidence.** The
temptation is strong — `AirohaCmdRecipient = {LOCAL, REMOTE,
LOCAL_RELAY_TO_PARTNER, REMOTE_RELAY_TO_PARTNER, DUAL, TWS}` (Task 4) would make
rows 0–3 read perfectly as "the two RELAY values wrap, the two REMOTE values
re-address". But row **4** would then be `DUAL`, the value the updater passes for
the headset stage, and row 4 emits **no channel byte at all** — which the HID
chunker, whose first act is to take the frame's byte 0 as the channel to repeat
in every report, cannot be right about. Either the field is a different enum
(`AirohaDeviceControlEnum` runs to 10 values and would fit the mask's range
better), or something upstream supplies the byte. **The identity of this field is
`unknown` and the `DUAL` case is unresolved (Gap 17).** What is certain is the
branch table above and that the constructor default, `0`, yields `0x00`.

**On Gap 2's residue, this much is settled:** `Dual` operation is carried by
**distinct race IDs** (`0x1C10`–`0x1C14`, `0x0432`) with their own packet
classes, not by relay wrapping — the wrapper is reachable only from field values
2 and 3, and the `Dual` classes are ordinary packets. Whether the headset session
*additionally* sets a non-zero link selector is the part left open.

## The opcode book (confidence: confirmed)

Every value below was obtained **twice, independently**: as an immediate compiled
into the corresponding `Race*` constructor, and as an `S_CONSTANT` debug record
carrying the vendor's own enumerator name. The two agree everywhere. Each was
then located as a byte pattern in `AirohaHidCoreDll.dll`.

The `resp` column is the `race_type` the class will accept back.

| race_id | vendor enum name | packet class | resp |
|---|---|---|:--:|
| `0x0402` | `RACE_STORAGE_PAGE_PROGRAM` | ⚠ `RaceStoragePageProgram` | `0x5B` |
| `0x0403` | `RACE_STORAGE_PAGE_READ` | `RaceReadPage` | `0x5B` |
| `0x0404` | `RACE_STORAGE_PARTITION_ERASE` | ⚠ `RaceDiffFlashPartitionEraseStorage` | `0x5D` |
| `0x0431` | `RACE_STORAGE_GET_PARTITION_SHA256` | `RaceGetStoragePartitionSHA256` | `0x5D` |
| `0x0432` | `RACE_FOTA_DUAL_PARTITION_ERASE` | ⚠ `DualRaceDiffFlashPartitionErase` | `0x5D` |
| `0x0433` | `RACE_STORAGE_GET_4K_ERASED_STATUS` | `RaceStorageGetPartitionErasedStatus` | `0x5D` |
| `0x1102` | `RACE_FOTA_MCU_FW_COMMIT` | ⚠ `RaceMcuFwCommit` | `0x5B` |
| `0x1103` | `RACE_FOTA_MCU_UPDATE_STATE` | `RaceMcuUpdateState` | `0x5B` |
| `0x1C00` | `RACE_FOTA_PARTITION_INFO_QUERY` | `RaceFotaInquiry` | `0x5B` |
| `0x1C01` | `RACE_FOTA_INTEGRITY_CHECK` | `RaceCheckIntegrity` | `0x5D` |
| `0x1C02` | `RACE_FOTA_COMMIT` | ⚠ `RaceCommit` | `0x5B` |
| `0x1C03` | `RACE_FOTA_STOP` | `RaceCancel` / `RaceStop` / `RaceStopInd` | see below |
| `0x1C04` | `RACE_FOTA_QUERY_STATE` | `RaceFotaQueryState` | `0x5B` |
| `0x1C06` | `RACE_FOTA_WRITE_STATE` | `RaceWriteState` | `0x5B` |
| `0x1C07` | `RACE_FOTA_GET_VERSION` | `RaceGetAgentClientVersion` | `0x5D` |
| `0x1C08` | `RACE_FOTA_START` | `RaceFotaStart` | `0x5D` |
| `0x1C0A` | `RACE_FOTA_START_TRANSCATION` *(sic)* | `RaceStartTransaction` | `0x5B` |
| `0x1C10` | `RACE_FOTA_DUAL_START_TRANSCATION` *(sic)* | `DualRaceStartTransaction` | `0x5D` |
| `0x1C11` | `RACE_FOTA_DUAL_COMMIT` | ⚠ `DualRaceCommit` | `0x5B` |
| `0x1C12` | `RACE_FOTA_DUAL_QUERY_STATE` | `DualRaceQueryState` | `0x5D` |
| `0x1C13` | `RACE_FOTA_DUAL_WRITE_STATE` | `DualRaceWriteState` | `0x5D` |
| `0x1C14` | `RACE_FOTA_DUAL_PARTITION_INFO_QUERY` | `DualRaceFotaInquiry` | `0x5D` |
| `0x1C1B` | `RACE_FOTA_PING` | `RaceFotaPing` | `0x5D` |

⚠ marks the four operations that **modify flash or activate an image**. They are
irreversible on this hardware and there is no recovery route.

`0x1C03` has three classes because it travels in three directions: `RaceCancel`
sends `0x5A` and expects `0x5B`; `RaceStop` is built with request type `0x5B`;
`RaceStopInd` with `0x5D`. The latter two are **inferred** to be device-initiated
stops the host parses rather than commands it sends — nothing in these classes
proves that, and it is the natural reading of a packet whose "request" type is a
response type.

Non-FOTA IDs recovered in the same pass, recorded because an implementer will
meet them and must not confuse them with flash commands:
`RACE_NVKEY_READFULLKEY_RETURN_NVID` `0x0A0C`,
`RACE_NVKEY_WRITEFULLKEY_RETURN_NVID` `0x0A0D`, `RACE_NVKEY_RECLAIM` `0x0A03`,
`RACE_BLUETOOTH_TWS_GET_BATTERY` `0x0CD6`, `RACE_GET_MMI_STATE` `0x2C80`,
`RACE_GET_MMI_COMMON_CONFIG` `0x2C83`, `RACE_SET_MMI_COMMON_CONFIG` `0x2C82`,
`RACE_GET_DIS_INFORMATION` `0x0063`, `RACE_ASSERT` `0x1E07`. Also
`RACE_CHANNEL_TYPE_UART = 0x00` and `RACE_CHANNEL_TYPE_AWSPEER = 0x05`, which are
values for the frame's **channel** byte, not race IDs.

⚠ `RACE_FACTORY_RESET` — the settings wipe Task 3 flagged — is **`0x1101`**, from
the XML command book. It is one increment below `RACE_FOTA_MCU_FW_COMMIT`
(`0x1102`). Do not fat-finger it.

### The command book and the FOTA engine share one opcode space

**This closes Gap 1.** Task 4 found the DLL's embedded `<CommandBook>` XML and
could only presume its envelope was shared. It is, and so is the numbering: the
XML's `RACE_FW_VERSION_AGENT` declares `race_id = 0x1C07` with response type
`0x5D`, and the compiled `RaceGetAgentClientVersion` class independently sets
`0x1C07` and expects `0x5D`. `RACE_READ_NV` / `RACE_WRITE_NV` declare `0x0A0C` /
`0x0A0D`; `RaceReadNV` / `RaceWriteNv` compile the same. `RACE_TWS_GET_BATTERY_*`
declares `0x0CD6`, `RaceGetBattery` compiles `0x0CD6`.

So the two engines are two *builders* over one protocol, and the XML's field
names — `packet_type`, `race_type`, `packet_len`, `race_id` — are the vendor's
own names for the frame this document specifies. The flash path does **not** run
through the XML engine (none of its 60 commands is a FOTA or storage command),
but everything the XML says about the envelope applies to the FOTA commands.

## Version read (confidence: confirmed)

The read-only probe, and the only operation here that could be exercised against
hardware without risk. **Feeds Task 6.**

`RaceGetAgentClientVersion::genRacePacket()` builds a **one-byte payload**: a
**role** byte, taken from the packet object's `+0xe8` field, which its
constructor initialises to `0x00`. The XML command book names the same two
values on the same race ID: `RACE_FW_VERSION_AGENT` sends `role = 0x00`,
`RACE_FW_VERSION_PARTNER` sends `role = 0x01`.

Request, for the dongle or a `LOCAL` headset session — this is the complete
byte sequence, HID report included:

```
report:            06 07 00 | 05 5A 03 00 07 1C 00   (padded to 62 with 0x00)
                   ^  ^  ^-- channel byte, repeated from the frame
                   |  frame bytes carried in this report = 7
                   HID report ID
frame (w/ channel): 00 | 05 5A 03 00 07 1C 00
race frame:              05 5A 03 00 07 1C 00
                         ^  ^  ^^^^^ ^^^^^ ^-- role 0x00 = agent, 0x01 = partner
                         |  |  |     race_id 0x1C07 LE
                         |  |  packet_len = 3 (race_id + 1 payload byte)
                         |  race_type 0x5A
                         packet_type 0x05
```

**`packet_type` is `0x05` here, not `0x15`.** `QueryFwVersionTask`,
`DualQueryFwVersionTask`, `GetNvdmVersionTask` and `GetDeviceInfoTask` are the
version-path tasks and **none of them touches the `packet_type` modifier** —
confirmed as an absence, and the reason the example above reads `05`. The version
read is on the ordinary command plane, not the flash plane. `DualQueryFwVersionTask`
sends the command **twice**, once with `role = 0x00` and once with `role = 0x01`.

The response arrives with `race_type = 0x5D` and, per the XML's
`RACE_FW_VERSION_AGENT` `ResponseFormat`, the layout
`packet_type, race_type, packet_len, race_id, status:uint8, role:uint8,
data_len:uint8, payload:uint8[]`. The `data_len` here is **one byte**, unlike the
`uint16` `data_len` the NV commands use — **confirmed** from the XML, and
consistent with the code's response validator, which checks `packet_type`,
`race_type` against the class's expected value, and `race_id`, in that order.

**What the payload bytes *mean* is not established in this section.** It is
established in the next one, which is where Task 6 discharged the question: the
device emits **ASCII**, the DLL formats nothing, and `extra3` for the `DUAL` PIDs
is two space-separated versions (Gap 13, closed).

## The version field, and whether it is OpenRazer's (confidence: mixed — labelled per item)

Task 6. *Version read* above has the request and the frame; this section has the
payload's meaning, and the question the master spec asked: **is the version the
Airoha updater reads the same field OpenRazer reads from EEPROM `0x0030`?**

**Short answer: undetermined** — and the rest of this section exists to make that
a one-experiment gap rather than a shrug. Two things around it *are* settled:
what the Airoha payload is, and that the two readings would not be
interchangeable even if they shared a source.

### The payload is text, and the device is what emits it (confidence: mixed — labelled per item)

**confirmed:** `RaceGetAgentClientVersion::respParser` calls its base validator,
then reads the byte at **+2** past the start of the response body — `status`,
`role`, `data_len`, exactly the XML's layout — and if it is zero logs
`version length = 0` and returns false. Otherwise it copies **`data_len` bytes,
verbatim**, from **+3** into a `vector<uint8>` wrapped in a plain
`RaceBaseResult`. It formats nothing.

**confirmed:** neither does the task above it:

- `QueryFwVersionTask::getResults` (`msgID` **10003** = `QUERY_SINGLE_FOTA_INFO`)
  walks the payload byte range and appends **each byte as a `char`**.
- `DualQueryFwVersionTask::getResults` (`msgID` **10004** = `QUERY_DUAL_FOTA_INFO`)
  constructs a `std::string` **directly from the payload's iterator pair**.

Both then `snprintf(<message> + 0x18, 1024, "%s", …)` into the message's
1,024-byte character buffer — the field the managed layer reads as
`Result.extra3`.

**So the dots and digits in `extra3` came off the wire** — ⚠ **confirmed as an
absence**, which is weaker than `confirmed` and should be read as such. The
claim is that there is no numeric decode, no BCD conversion, no dot-joining and
no hex rendering anywhere on this path. **What was searched:** all three
functions above, plus `RaceGetAgentClientVersion::respParser`, disassembled end
to end with every call relocation enumerated and demangled — not a keyword
filter over the object. The only string-producing calls in any of them are
`ByteUtility::BytesToHexString` and `IntegerToHexString<uint16>`, and both render
the **device handle** into the results-map key (`READ_FW_VERSION(<handle>)` in
the `DUAL` task; `READ_AGENT_FW_VERSION(` and `QUERY_FOTA_STATE(` in the single
one). Neither ever touches the version. *Caveat:* this covers the FOTA
version path only — it says nothing about what other tasks do with other
payloads, and *Where it is stored* below has a counter-example.

### `extra3` for `QUERY_DUAL_FOTA_INFO`, exactly — Gap 13 closed (confidence: confirmed)

`DualQueryFwVersionTask::getResults` pulls two results out of the map, keyed
`READ_FW_VERSION(<handle>)` and `READ_FW_VERSION_CLIENT(<handle>)` — the role
`0x00` and role `0x01` replies to the two `0x1C07` requests *Version read*
describes — turns each into a string, and joins them with a **single space
literal**, agent first:

```
extra3 = "<agent version> <partner version>"
```

Two fields, one separator, no labels, nothing after them but the buffer's zero
fill. That is the whole layout, and **Gap 13 is closed**.

**Which field is which is a direct reading, not an inference from call order.**
The object retains CodeView `S_LOCAL` records, and they name the three locals
outright: **`versionA`**, **`versionP`** and **`ret_version`**. Their frame
offsets differ by exactly the deltas between the three stack slots the
disassembly uses — `0x70` between the first two, `0x20` between the second and
third — which ties `versionA` to the slot filled from the `READ_FW_VERSION(`
lookup, `versionP` to the one filled from `READ_FW_VERSION_CLIENT(`, and
`ret_version` to the joined result. The vendor's own names say agent, partner,
return. The two literals decode as expected too: `??_C@_01CLKCMJKC@?5@` is a
single space and `??_C@_02DKCKIIND@?$CFs@` is `"%s"`. Call order agrees — both
`READ_FW_VERSION(` keys and lookups precede both `READ_FW_VERSION_CLIENT(` ones —
but it is now corroboration rather than the argument.

⚠ **The order is not cosmetic.** `OnCompareDeviceVersion` splits on the **first**
space and keeps the **tail** (Task 4) — so for the seven headset PIDs listed in
that branch (`0567 0576 0A4E 101C 0579 0A51 101F`) the vendor gates the headset
flash on the **partner** version, the one belonging to `headsetslavefw.bin`. The
agent's value is never **version**-compared: it reaches `Console.WriteLine` with
the raw string, and it is inside the raw string that the caller substring-matches
for `BATTERY_LEVEL_LOW` before any of this runs — but no `System.Version` is ever
built from it. An implementation that reads one version and calls it "the
headset's" is not reproducing the vendor's decision.

### How many components, and how the host normalises them (confidence: mixed)

**confirmed**, from `OnCompareDeviceVersion` in the decompiled updater, in the
order it applies them:

1. Gated on **both** the PID being one of the seven **and** the reply being the
   headset's (`isHeadset`) — the dongle's own reply never takes this branch:
   split on the first space, keep the tail, trim.
2. If the string starts with `v`, **drop the `v`**. The device is therefore
   expected to be *able* to prefix its version; this was not recorded before.
3. The literal remap `"0.2.0"` → `"1.1.1.0"`.
4. If the string is **longer than 6 characters**, cut at the **last** `.` —
   `"1.1.1.0"` → `"1.1.1"`, and `"1.10.10"` → `"1.10"`.
5. `new System.Version(string)`, compared `>=` against the resource target
   (`1.3.3` for both BlackShark V3 Pro images).

`System.Version` accepts **two to four** dot-separated non-negative integers and
throws on anything else, so step 5 pins the vocabulary from the host side:
**2–4 numeric components, optionally `v`-prefixed**, normalised to at most three
before the comparison.

**inferred:** the device emits **four** on at least some firmware. Steps 3 and 4
exist to turn a 7-character 4-component string into a 3-component one, and step
3's own target `"1.1.1.0"` is 4 components — code written for a shape that never
arrives is unusual. *Caveat:* step 4 also fires on a 3-component string of seven
or more characters, so this is a reading of intent, not proof. **What this device
actually reports is unknown (Gap 24).**

### Where it is stored, and how many version fields there are (confidence: mixed)

**confirmed:** what `0x1C07` returns is **per role**, not per device. Agent and
partner answer separately, and the dongle — flashed as its own `LOCAL` session —
answers as an agent of its own. A BlackShark V3 Pro therefore exposes **three**
FOTA versions across its two USB devices: dongle, headset master (agent), headset
slave (partner), matching its three images exactly.

**confirmed:** `0x1C07` is a **FOTA-plane** command, belonging to the same
opcode book and the same FOTA command set as erase, page program and commit.
*Caveat:* that is set membership, not numeric adjacency — commit is a `0x1Cxx`
neighbour but erase and page program are `0x0402`/`0x0404`/`0x0432`, in the
storage range (*The opcode book*). Nothing in the request names an address, a
partition or a key — one role byte, and the device resolves the rest internally.
**Where the bytes physically live on the device is not established by anything in
these binaries**, and no request field would reveal it.

**confirmed:** it is not the only version the device will hand out.
`RACE_READ_NVDM_VERSION` is a different command on a different plane. The XML
command book gives it `race_id` **`0x0A0C`** with `nv_id` **`0x1001`** and a
`uint16` `data_len` of 1000; `0x0A0C` is the **generic NV-key read**, serving
five of the book's 46 commands — `RACE_READ_NV`, `RACE_READ_PRODUCT_CATEGORY`,
`RACE_READ_NVDM_VERSION`, `RACE_READ_DEFAULT_DEVICE_NAME` and
`RACE_GET_MULTI_AI_STATUS` — discriminated only by `nv_id`. The enum name
`RACE_NVKEY_READFULLKEY_RETURN_NVID` this document gives it elsewhere comes from
the **`.lib`**, not the XML: zero hits in `AirohaHidCoreDll.dll` and zero in the
command book, nine in `AirohaHidCoreLib.lib`.

`GetNvdmVersionTask::getResults` publishes the result as `msgID` **9001**, which
is `CHIP_SETTING`: the very notification the managed layer waits for before
calling `RequestDFUInfoEx` (Task 4, step 3). **The managed layer uses 9001 purely
as a readiness signal and never reads its payload.**

⚠ **The native layer is a different matter, and this is the counter-example to
the absence claim above.** `GetNvdmVersionTask::getResults` *does* read the
payload — `movzbl (%rax), %ebx` takes byte **[0]** — and then does two things
with it: it branches on it (`cmpb $0x1, %bl`), and it **adds it to the address of
the `"NvdmVersion="` string literal** and scans from there. That is pointer
arithmetic on a string constant driven by a device-supplied byte, where
formatting was plainly intended; it reads out-of-bounds for any value the
literal is shorter than. It is a vendor defect, it is on the very first
notification of every session, and an implementer must not copy it. So the
Airoha side alone carries at least two version-shaped fields in two different
storage domains — an NVDM key and whatever `0x1C07` reads (Gap 26).

### The verdict on EEPROM `0x0030` (confidence: mixed — the verdict itself is unknown)

**Undetermined.** Not "probably different", not "probably the same": what would
decide it is in neither binary.

What razerfw reads today, from `src/razerfw/transport/kraken_report.py` and
`KrakenDriver.read_version`: a 37-byte output report — report id `0x04`,
destination `0x20`, length `0x02`, address `0x0030` — then a 25 ms wait, then an
input report whose bytes `[1]` and `[2]` are rendered `%x.%x`. That is **Razer's**
vendor protocol, reproduced from OpenRazer's `razer_kraken_request_report`. It is
not RACE, not the Airoha report ID, and not the Airoha interface.

Five differences are **confirmed**, and not one of them decides the question:

| | OpenRazer / razerfw | Airoha updater |
|---|---|---|
| protocol | Razer EEPROM read, report id `0x04` | RACE `0x1C07`, HID report id `0x06` |
| addressing | an explicit address, `0x0030` | a role byte; no address on the wire |
| encoding | 2 bytes, printed `%x.%x` | ASCII text, `data_len` bytes |
| components | exactly 2 | 2–4, host-normalised to ≤3 |
| scope | one value, no role concept | one value **per role** — agent, partner |

Different encodings do not imply different sources. The mouse case settled the
other way: OpenRazer's 2-byte `0x81` read turned out to be the updater's 3-byte
`0x93` version with the patch byte dropped — the same field read two ways
(`docs/known-issues.md`). EEPROM `0x0030` holding the major and minor of the same
version that `0x1C07` renders as text is entirely consistent with everything
above — and so is its opposite.

**What is missing is any mapping between the two, and it is missing because
neither file contains one.** *Since an absence is only as good as its search*
(the rule set under *Confidence labels*), here is the search:

1. Case-insensitive `eeprom` over `AirohaHidCoreDll.dll`, `AirohaHidCoreLib.lib`
   and `AirohaCommandLib.dll`: **zero hits in each**. These are Airoha's files;
   nothing in them knows Razer's vendor protocol exists.
2. Case-insensitive `eeprom` and the literal `0030` over the full decompiled
   `RazerHeadsetFirmwareUpdater.exe`: **zero hits**. For the BlackShark PIDs the
   managed layer's only device-version source is `extra3`.
3. `FWUpdaterDLL.dll` — the one Razer-generic DFU library present, with its own
   `GetFWVersion` — is not on this path: the BlackShark updater imports **two**
   of its 41 exports, `DoStopSvc` and `HaveBT` (*Corrections to
   `blackshark-v3-updater.md`*).

That is a substantive absence rather than a shrug: **the vendor's own updater
never reads EEPROM `0x0030` at all.** No static artefact can relate the two
because no static artefact touches both. The question is not answerable from
binaries; it is answerable from the device.

**Even "same field" would not make the two readings interchangeable**, and that
part is **confirmed**: the updater compares the **partner** version for `0576`,
while `read_version` returns a single role-less value. Whatever `1.0` is, it is
not the quantity `OnCompareDeviceVersion` gates on.

### What would settle it, exactly — Gap 25 (confidence: mixed — labelled per item)

One read-only round trip, on the Airoha HID interface of `1532:0576`, in
USB-cable mode:

1. Send the `0x1C07` frame worked out in *Version read* with `role = 0x00`, then
   again with `role = 0x01`.
2. Take `data_len` from the reply and print the payload as ASCII.
3. Compare against what `razerfw check` prints for the same device.

If the agent string begins `1.0`, the two agree on major and minor and the mouse
answer repeats here. If it reads anything else — `1.2.5`, a `v` prefix, four
components — they are different fields, and `check`'s `1.0` is not a firmware
version in the sense the updater means. Either way the step is a **read**: no
session is opened, no erase, no write, nothing is modified.

🚧 **Superseded 2026-08-09 — razerfw can now build and send this, but has not yet
run it.** The claim below was true at the RE's commit; it is not now. The RACE
transport spec shipped `transport/race_frame.py` (the `0x1C07` frame, allowlisted),
`transport/race.py` (`RaceTransport` over `HIDIOCSOUTPUT`/`HIDIOCGINPUT`) and
`drivers/race_probe.py` (the exact two-role read above). **What has not happened is
the round trip itself:** the headset's hidraw node is root-only on this host and no
non-interactive `sudo` was available, so **Gaps 24 and 25 have not moved** — the
version scheme is still unread and `0x0030`-vs-`0x1C07` is still undetermined. The
one command that settles it: `sudo .venv/bin/python -m razerfw.drivers.race_probe`.

*Original note, for the record:* `KrakenDriver` overrides `read_version` and
nothing else, and razerfw had no RACE framing anywhere — no frame builder, no
opcode table, no `0x06` report path.

⚠ **The control-transfer plumbing, however, already exists — do not reuse it
naively.** `src/razerfw/transport/usbfs.py` implements exactly the
`SET_REPORT`/`GET_REPORT` path Gap 23 is about: `USBDEVFS_CONTROL`,
`bmRequestType` `0x21`/`0xa1`, `bRequest` `0x09`/`0x01`, `wValue` `0x0300`,
hardware-validated 5/5 on 2026-08-07 against the Ornata. But every one of those
values is **fixed**: `wValue 0x0300` is report **type 3 (Feature), report id
`0x00`**, and both directions assert `len == REPORT_SIZE`, which is **90**. A
RACE frame is report id **`0x06`** at **62** bytes. The transport therefore
cannot carry one without being parameterised on report type, id and size — and
a port that points `usbfs.py` at the Airoha interface unchanged will send a
90-byte Feature report with the wrong id, not a RACE frame.

So what is missing is **framing plus parameterisation**, not a transport from
scratch. That is still a driver, and the driver belongs to the next spec — this
cycle writes nothing to hardware and adds no transport. The gap is one
experiment wide, and the experiment is safe; it is simply not this cycle's.

### What the device reported today (confidence: observed on hardware)

**Observed, not read from a binary** — the only claim in this document sourced
that way, and the one read-only device round trip this cycle permits. It is
neither `confirmed` (nothing was read out of a file) nor `inferred`: it is a
single measurement, reproducible only by someone holding the same hardware.
`.venv/bin/razerfw check`, run once, 2026-08-09:

| device | USB ID | current | latest | status |
|---|---|---|---|---|
| Razer Inc BlackShark V3 Pro | `1532:0577` | `1.0` | — | no firmware known |

**That is the dongle, not the headset.** `1532:0576` — the USB-cable PID the
version-scheme question is about — was **not connected**, so the paper comparison
above stands unchanged and nothing here decides it.

The reading is recorded for one reason. `0577` is the PID the vendor's
`UpdateInfo` calls **Dongle**: it gets its own `donglefw.bin`, its own `LOCAL`
session, and its own version check against its own resource target (also
`1.3.3`). It is a **separate physical device**, not a second name for the
headset. Yet `check` reads `1.0` from it through the same EEPROM `0x0030` path —
the same value `docs/known-issues.md` records for `0576`. Taking the two readings
together (that one is prior, this one is today's), `src/razerfw/index/devices.yaml`'s
note that `0577` is "the same headset as 1532:0576, enumerated on the 2.4 GHz
wireless dongle" is at least imprecise about whose firmware is being reported.
*Caveat:* one reading, one device, and no claim here about which component's
firmware `0x0030` describes on either PID.

## First RACE traffic, observed on hardware (confidence: observed on hardware)

**2026-08-09, `1532:0576` over `/dev/hidraw2`.** The first RACE frames this
project has ever put on a wire, and the first protocol facts here that come from
the device rather than from the binaries. Read-only: the only frame sent was
`0x1C07`, twice (role `0x00`, then role `0x01`).

### The device's answer, verbatim

```
TX  06 07 00 | 05 5a 03 00 07 1c 00                       (+ zero padding to 62)
RX  07 17 00 | 05 5b 03 00 07 1c 00
              | 05 5d 0c 00 07 1c 00 00 07 31 2e 33 2e 33 2e 30
```

Decoded: report ID `0x07`, 23 frame bytes, channel `0x00`; then **two RACE
frames back to back** — an `0x5B` acknowledgement (`packet_len` 3, status `0x00`)
followed by the `0x5D` event (`packet_len` 12, status `0x00`, role, `data_len` 7,
ASCII `1.3.3.0`). The partner probe is byte-identical except `role = 0x01`.

### Three corrections to what this document assumed

1. ⚠ **Replies come back under report ID `0x07`, not `0x06`.** This document
   established the transmit ID from `parseTxDataToPacket`'s `movb $0x6` and
   never covered the receive side. The device's own report descriptor settles
   it: on vendor usage page `0xFF13` the collection declares **`0x06` as Output**
   (61 data bytes) and **`0x07` as Input** (61 data bytes) — 61 + 1 ID = the 62
   bytes this document already predicted. Asking for `0x06` on the input side
   matches nothing the device declares.
2. ⚠ **One reply report can carry more than one RACE frame.** The ack and the
   event arrive packed together. Reading only the first frame sees `race_type`
   `0x5B` where `0x5D` was expected and rejects a valid answer. Frames must be
   walked by their own `packet_len`.
3. **`GET_REPORT(Input)` is the right mechanism, and interrupt IN is not.**
   Nothing arrived on the interrupt IN endpoint (`0x84`) in 2 s, on either
   probe; `GET_REPORT` returned the reply immediately. That matches the
   vendor's `HidD_GetInputReport` and settles the receive half of Gap 23.

**Why none of this was findable statically:** all three concern how the device
*answers*, and the library only ever showed how the host *asks*. Each failed
identically — a silent 2 s timeout, indistinguishable from a dead device. That
is the failure mode a first hardware step exists to convert into information.

### The version, and what it means for `check`

| source | reads | field |
|---|---|---|
| OpenRazer / EEPROM `0x0030` (what `razerfw check` uses) | `1.0` | 2 BCD bytes |
| Airoha `0x1C07`, role `0x00` (agent) | `1.3.3.0` | 7 ASCII bytes |
| Airoha `0x1C07`, role `0x01` (partner) | `1.3.3.0` | 7 ASCII bytes |

**They are different fields** (Gap 25) — not two encodings of one. The Airoha
string has **four components** and no `v` prefix, confirming on hardware what
Gap 24 could only infer from the host-side normaliser.

⚠ **Consequence for a flasher: this device is already current, and `check` says
otherwise.** The index's latest is `1.3.3`; the device reports `1.3.3.0`. `check`
compares the EEPROM's `1.0` against `1.3.3` and prints **outdated**. Any flasher
trusting `check`'s comparison would write a device that needs no write — the
exact case the vendor's own at-or-above-target abort exists to prevent. See
`docs/known-issues.md`.

*Caveat:* one device, one session, one firmware version. Nothing here says which
component `0x0030` describes, only that it is not the field `0x1C07` returns.

## The read-only ladder on the dongle (confidence: observed on hardware)

**2026-08-11, `1532:0577` over `/dev/hidraw2`**, run by the operator with
`sudo .venv/bin/python -m razerfw.drivers.race_ladder_probe`. The first RACE
traffic ever exchanged with the **dongle** — phase 1 reached only the headset.
Read-only throughout: the frames sent were `0x1C07` (rung 1) and `0x1C00`
(rung 2). Rung 4 never ran, correctly gated behind rung 2.

```
1532:0577 @ /dev/hidraw2
  agent: OK  version='1.3.3.0'
  rung 2 (inquiry): FAILED  [no valid RACE reply within 2.0s
    (last polled report: 07 00 00 00 ... 00)]
    raw=07 00 00 00 00 ... 00
    frames=[]
```

### Three things this establishes

1. ⭐ **The dongle runs `1.3.3.0` — it is already current.** Read over
   `0x1C07`, role `0x00`. Taken with phase 1's headset reading (`1.3.3.0` on
   both roles), **every Airoha component in this system is at or above the
   vendor's `1.3.3` target**, and the vendor's own at-or-above-target abort
   would refuse to write any of them. `razerfw check` nonetheless prints
   *outdated* for both PIDs. This closes the dongle half of the question
   `docs/known-issues.md` left open under *`1532:0577` is the dongle*.
   ⚠ **And the `1.0` it prints is not a reading at all — it is a hardcoded
   string in the kernel driver**, established 2026-08-11 by reading the module
   actually bound here. `openrazer-driver-blackshark` 3.12.1's
   `razer_attr_read_firmware_version` returns `sprintf(buf, "v1.0\n")` for every
   BlackShark V3 PID **before any device I/O**; the `0x0030` request struct on
   the line above is never used on that path. Upstream OpenRazer 3.12.2 does
   *not* support these PIDs at all (zero hits for `0576`/`0577`/`BLACKSHARK_V3`),
   so its real EEPROM read never runs for this device. **This supersedes every
   description of `1.0` in this document as "OpenRazer's EEPROM `0x0030` read"**
   — the two numbers are unrelated, as previously concluded, but the mechanism
   was wrong: there is no second field here, because there is no second read.
   What EEPROM `0x0030` actually holds on this hardware remains **unread by
   anything**. Full account: `docs/known-issues.md`, *CORRECTION 2026-08-11*.
2. **The dongle's transport path works, confirmed by traffic rather than by
   sysfs.** Both `RaceTransport` gates passed and a `SET_REPORT`/`GET_REPORT`
   round trip completed, so the dongle's HID interface carries the vendor's
   control-transfer path exactly as the headset's does. **Gap 36 is resolved**
   — the passive descriptor read is now backed by a working exchange.
3. ⚠ **The device does not answer a flash-plane command with no session open.**
   The inquiry was well-formed (`06 07 00 15 5A 03 00 00 1C 00`, byte-exact
   against *Reconstruction* Stage A step 8) and the device returned an **empty
   input report** — report ID `0x07` followed by 61 zero bytes, `nbytes = 0`,
   no RACE frame at all. This is the **cold rejection** *The safe ladder*
   predicted, and it is a terminal, expected, acceptable result. ⚠ **It was not
   answered by sending `0x1C08`, and must not be.**

### What it does *not* establish, stated plainly

- ⚠ **Gap 35 is still open.** Its question is whether replies to commands
  *other than* `0x1C07` also pack an `0x5B` ack ahead of the `0x5D` event, and
  whether an ack can arrive alone. The device sent **no non-`0x1C07` reply at
  all**, so there was nothing to observe. The probe's frame-list recording
  worked — it captured the empty report verbatim rather than discarding it —
  but an empty report carries no frames. This gap needs a command the device
  will actually answer.
- **Why the inquiry went unanswered is not settled**, and there are at least
  two candidates this single observation cannot separate. (a) The FOTA session
  is required: `QueryFotaStartInfoTask` builds `0x1C08` **before** the inquiry
  (**confirmed**, *Stage A* step 7), so the vendor never inquires cold. (b) A
  readiness precondition: the managed layer does nothing until a `CHIP_SETTING`
  reply arrives, which is the answer to one of three host commands including
  `RACE_READ_NVDM_VERSION` (`0x0A0C`) — never sent here (*Stage A* step 3,
  Gap 26). ⚠ **Neither candidate licenses sending `0x1C08`**, which writes
  device state (Gap 31) two steps before the erase. Candidate (b) is a
  read-shaped experiment, but `0x0A0C` is **not** in `READ_ONLY_OPCODES` and
  adding an opcode is a spec decision, not a debugging step.
- **Nothing about the headset**, which was not connected for this run, and
  nothing about rung 4 on any device.

*Caveat:* one device, one run, one attempt per rung. The empty reply is the
absence of an answer, not an observed refusal *message* — the device never said
"no", it said nothing.

## Bootloader / update-mode entry (confidence: confirmed as an absence)

**There is none.** The plan's step 3 item 3 asks for "the command that puts the
device into flash mode, plus the bootloader-mode PID". Neither exists on this
path:

- Task 4 established from the managed layer that there is **no mode switch, no
  second PID and no `setDfuMode` call** — the device is flashed over its normal
  VID/PID in its normal mode.
- Nothing in the opcode book is a mode switch. The nearest thing, `RACE_FOTA_START`
  (`0x1C08`), is a session opener inside the running firmware, not a jump to a
  separate bootloader: the same HID interface, report ID and framing carry it.

**What was searched, since an absence is only as good as its search** (the rule
set under *Confidence labels*):

1. **The opcode space, exhaustively.** The table in *The opcode book* is the
   complete set of `RACE_*` names and values extracted from the `S_CONSTANT`
   debug records — not a keyword-filtered subset — cross-checked against the
   constructor immediates. None of the 23 is a mode switch.
2. **Case-insensitive string search for `bootloader`, `boot_mode`, `dfu_mode`
   and `recovery`**, over `AirohaHidCoreDll.dll` and over all 330 `.lib`
   objects: **zero hits in every case**. The only DFU-mode-shaped identifiers
   anywhere are the two export names `setDfuMode` and `SetDfuModeEx`, which the
   updater never calls (Gap 10).
3. **The managed layer**, already searched by Task 4 — no mode switch, no second
   PID, no re-enumeration step (*What the managed layer does* not *do*).

*Caveat:* this establishes that **the host never asks for a bootloader**. It does
not establish that the device has no bootloader — only that nothing on this path
addresses one.
- `SetDfuModeEx` / `setDfuMode` **do exist as exports** and remain uncalled
  (Gap 10). What they do is still unread.

**The master spec's guess of a bootloader PID `1532:110D` is not confirmed by
anything in this binary, and no evidence for any bootloader PID was found.**
`bootloader_usb_id` stays `null`, as the spec already requires.

## Reset & re-enumeration (confidence: mixed — labelled per item)

Task 3's finding 2 is confirmed from a third direction: **the opcode book
contains no reset or reboot command.** All 23 FOTA/storage/MCU race IDs are
accounted for above and none of them is a reboot. The device reboots itself after
commit; the host waits and re-enumerates (Task 4, *The flash sequence* step 9).

⚠ **How long that takes is still unknown and unknowable without hardware
(Gap 9).** The vendor's 40 s figure is a UI prompt, not a protocol bound.
`AirohaCommandLib.dll!ResetDevice`, called once after a successful headset
commit, remains unread and is **not** a recovery path.

## ⚠ Erase (confidence: confirmed)

**`RACE_STORAGE_PARTITION_ERASE`, race_id `0x0404`, packet_type `0x15`,
race_type `0x5A`, response type `0x5D`, timeout 9,000 ms.**

⚠ This command destroys flash contents. It is documented here, not designed
against. Nothing in this cycle may be sent to a device.

Request payload — 9 bytes, in this order (**confirmed**, read out of
`RaceDiffFlashPartitionEraseStorage::genRacePacket`, which push-backs the type
byte and then appends two 4-byte little-endian buffers in this sequence):

| off | width | field | value |
|---|---|---|---|
| 0 | uint8 | storage type | packet field `+0xf0`; device-dependent value, **unknown** |
| 1 | uint32 **LE** | **length** | packet field `+0xec`, set to the literal `0x00001000` — one 4 KB granule per command |
| 5 | uint32 **LE** | **address** | packet field `+0xe8`; absolute byte address |

The three **packet** fields and the wire order above are **confirmed**. Their
**upstream sources** — that the storage type originates in `FotaData+0x48` and
the address in `PartitionData+0x00` — are **inferred** from the task's assignment
sites and were not traced through those structures.

Response payload: the parser requires at least 11 bytes, then builds **two
consecutive 4-byte little-endian fields** from it. The first is parsed and
discarded (**inferred** to be a length echo); **the second is an address echo**,
which the parser compares against the address it sent — a mismatch logs
`erase address check fail. sendAddr=…, respAddr=…` and fails the packet.
**The erase reply carries no completion indication**; it only proves the device
agreed on the address.

*Caveat:* **the exact byte offsets of those two fields were not pinned down.** The
parser's own length guard and pointer arithmetic are consistent with them
occupying the last eight bytes of an 11-byte payload, but that was not confirmed
to the byte, and the status byte's position relative to them was not isolated.
Treat the *presence, order and width* of the two fields as confirmed and their
**offsets as unknown** (Gap 22) — do not hard-code them from this section.

**Addresses are absolute byte addresses with no scaling or shifting**
(confirmed). The granule is 4096 bytes and is a literal in the task, matching the
`std::array<unsigned char, 4096>` in `PartitionData`'s constructor that Task 3
recovered from the type signature.

The task emits an erase **only** for a partition whose `PartitionData+0x1028`
("needs update") is `1` **and** whose `+0x1029` ("already erased") is `0`.

### How erase completion is established

Not from the erase reply — by a separate query, `RACE_STORAGE_GET_4K_ERASED_STATUS`
(`0x0433`), whose reply is a **bitmap, one bit per 4 KB block**.

Request payload — 10 bytes (**confirmed**, and **re-verified end to end** after a
review raised the possibility that the first two bytes were the other way round;
they are not, and the audit trail is below because this is the request most
likely to be the first one ever sent to real hardware):

| off | width | field | packet field | filled from |
|---|---|---|---|---|
| 0 | uint8 | **storage type** | `+0xe9` | `FotaData+0x48` |
| 1 | uint8 | **role** | `+0xe8` | the literal `0` |
| 2 | uint32 LE | address | `+0xec` | the walk's current address |
| 6 | uint32 LE | length | `+0xf0` | `FotaData+0x24`, the **whole image length** |

Three independent readings agree:

1. **The builder.** `RaceStorageGetPartitionErasedStatus::genRacePacket` appends
   `+0xe9` **first** — via `_Emplace_reallocate(pos = null, &this->0xe9)` into
   the freshly-emptied output vector, which *is* an append and is easy to read
   past — then `+0xe8`, then two `new`-backed 4-byte buffers holding `+0xec` and
   `+0xf0`, each spliced in with `_Insert_range`. **Four appends, 1 + 1 + 4 + 4 =
   10 bytes.**
2. **The task.** `GetPartitionErasedStatusTask::genTaskCmdList` writes
   `movb $0x0, 0xe8(...)` and `movb %cl, 0xe9(...)` where `%cl` came from
   `FotaData+0x48` — the same field the erase takes its storage type from. So
   `+0xe8` is the constant `0` and `+0xe9` is the storage type.
3. **The response validator.** The role check compares response byte 2 against
   **`+0xe8`** (`cmpb %r13b, 0xe8(%rsi)`, `%r13b` = the reply's byte 2), which
   is what makes `+0xe8` the role rather than the type.

`RaceGetStoragePartitionSHA256::genRacePacket` (`0x0431`) was checked against the
same three points and is **byte-for-byte the same builder shape**, which is what
"identical in shape" means below.

Response payload (**confirmed**): byte 2 is a **role echo**, checked, mismatch
fails (`role check fail. send role=…, resp role=…`); bytes 3–6 address echo;
bytes 7–10 length echo; **bytes 11–12 a uint16 LE bitmap byte-length**; bytes 13
onward the bitmap itself.

Bit *N* of the bitmap corresponds to the *N*-th partition in the host's list, and
`totalBitNum = partitionLength / FotaData+0x00` — one bit per erase block. **Bits
are read MSB-first within each byte** (`byteIndex = N >> 3`,
`mask = 0x80 >> (N & 7)`) — confirmed from the shift, and easy to get backwards.

So the erase loop is **erase → read the bitmap → erase whatever is still unset**,
not a per-command poll for "done".

### The differential decision (SHA-256) is made on the host

**`RACE_STORAGE_GET_PARTITION_SHA256`, race_id `0x0431`**, request payload
identical in shape to `0x0433` — `[type:u8][role:u8][address:u32 LE][length:u32 LE]`
— where address and length describe a *group* of pages rather than one.

Response payload (**confirmed**): bytes 0–2 unread here, bytes 3–6 an address
echo which **is** checked, bytes 7–10 a length echo, and **bytes 11–42 the
32-byte SHA-256 digest**.

**The comparison is host-side, not device-side** (**confirmed**):
`ComparePartitionStorageTask` links exactly `Sha256_Init` / `Sha256_Update` /
`Sha256_Final` / `memcmp` and nothing else non-STL. It hashes the *local* image
bytes for the group, then `memcmp`s that against the digest the device returned,
and the result drives `getSkipType`. The grouping is
`pagesPerGroup = FotaData+0x08 >> 12` — that is, the group size divided by 4096.

*Caveat:* **`SkipType`'s value names are not recovered.** Only the literal `SkipNone`
appears in `.rdata`; one branch returns a bare `2`. `EnumUtility::enum_to_string<SkipType>`
is declared but not defined in this object, so the mapping is **unknown**
(Gap 15).

### The `Dual` erase, and a defect in it

**`RACE_FOTA_DUAL_PARTITION_ERASE`, race_id `0x0432`**, 18-byte payload: the
single-erase 9-byte record, twice — `[typeA][lenA][addrA][typeB][lenB][addrB]`,
same widths and endianness. Both lengths are the hardcoded `0x1000`.

⚠ **The second storage-type byte is read from the wrong field.** At payload
offset 9 the builder emits `this+0xfc` — which is *length B* — where the field
the task fills with the second storage type (`this+0xf4`, from `FotaData+0x49`)
is never read at all. The raw encoding is unambiguous
(`0f b6 86 fc 00 00 00` = `movzbl 0xfc(%rsi),%eax`). Because length B is always
`0x1000`, **the byte emitted is always `0x00`**. Whether that is a vendor bug or
an intentional constant is **unknown** — but it means the observable wire
behaviour of the vendor's own `Dual` erase is "second storage type = 0", and an
implementation that "corrected" it to `FotaData+0x49` would not be reproducing
what the device is actually sent.

`DualRaceDiffFlashPartitionErase::respParser` was not traced; its response layout
is **unknown** (Gap 16).

## Secure boot, revisited (confidence: mixed — labelled per item)

Task 3 rested this entirely on `QUERY_IS_SECURE`. **That identifier is Windows
SDK debris and carries no information about this device** (*Two Task 3 findings
were Windows SDK debris*, above). Gap 4 as originally posed is **void**: it asked
whether a string that is not Airoha's implies a gate.

What can be said positively, from this pass:

- **confirmed as an absence:** the frame carries no signature, nonce, MAC or
  session key, and no challenge/response step exists anywhere in the opcode book.
  All 23 FOTA/storage/MCU race IDs are enumerated above and none is an
  authentication exchange.
- **confirmed as an absence, and this is the load-bearing one — so here is the
  search, not just the conclusion.** `AirohaHidCoreDll.dll` imports **no
  cryptographic API at all**: no `bcrypt`, `ncrypt`, `crypt32`, `advapi32` or
  `secur32` appears anywhere in its import table. Searched for by primitive
  rather than by keyword, there is **no RSA, ECDSA, Ed25519 or bignum code, no
  AES (no S-box, no T-tables), and no SHA-1**, and no key, certificate, nonce or
  challenge vocabulary anywhere in the 330 objects.
- 🚧 **Correction, and a caution about how this absence was originally stated.**
  An earlier draft of this section claimed SHA-256 and `CrcUtility` were the only
  primitives in the library. **That was wrong: `md5.obj` is a full MD5
  implementation** (`init` / `transform` / `getDigest` / `toStr`), it links into
  the shipped DLL, and its literals `, variable = addr md5 : ` and
  `class = BlePhy, step = addr md5 not found` show what it is for — **hashing a
  Bluetooth address**, i.e. device identity, not signing. The substantive
  conclusion is unaffected. The lesson is not: a missed primitive that
  `strings | grep -i md5` finds in a second was sitting inside a claim labelled
  *confirmed as an absence*. **An absence is only ever as strong as the search
  behind it**, which is why the search is now written out above instead of the
  conclusion alone.
- **confirmed (Task 4):** the managed layer supplies only file paths, a recipient
  byte and a battery level. It has no key, certificate or challenge response.

⚠ **This is not proof that the device accepts an arbitrary image.** It shows only
that *the host performs no cryptographic work*. A signature carried **inside** the
firmware image and checked by the bootloader would be entirely invisible from
here, and would still make a modified image unbootable. That reading was already
this document's weakly-inferred position and it survives — what has changed is
that the *host-side* half of the question is now closed, and the residue is
narrower and no longer rests on a false positive. **Gap 4 is restated, not
closed.**

🚧 **Task 7's reading of what that residue costs.** Task 3 called this "the
single unknown that may decide the feasibility verdict". **It does not decide
it.** The images a razerfw flash would write are the **vendor's own, byte for
byte** — already reproduced, size-oracle-verified and hashed
(`docs/re/blackshark-v3-updater.md`) — so a signature carried inside an image and
checked by the device's bootloader is satisfied by construction. Gap 4's residue
gates **modified** firmware, which is not what this cycle is about.

⚠ **Two preconditions, both load-bearing:** "satisfied by construction" holds
only if the **addressing** is right — the write is page-granular and differential
at host-computed addresses, so Gaps 29 and 30 can put the vendor's own bytes at
the wrong offsets, which no signature check would rescue — and it says nothing
about **downgrade**, since this device's actual version is unknown (Gaps 24, 25)
and an anti-rollback counter would not be host-visible. Both are stated in full
under *Why Gap 4 does not decide it*, in the verdict at the top.

## The session, in the order the library builds it (confidence: confirmed)

`AirohaFotaControl::startSingleFotaExt()` enqueues the whole single-image
session, and the order is readable straight from its relocations:

```
LEAGetLinkTypeTask → QueryFotaStartInfoTask → GetPartitionErasedStatusTask
  → ComparePartitionStorageTask → WriteStateTask → StartTransactionTask
  → ⚠ DiffFlashPartitionEraseStorageTask → WriteStateTask → WriteStateTask
  → ⚠ ProgramDiffFotaStorageTask → CheckIntegrityTask → WriteStateTask
  → QueryStateTask (with a handleQueriedStates callback)
```

**This confirms Task 4's step 6, which was `inferred`**: the whole supervised
session does run inside the single `StartDataTransferEx` call, and this is its
shape. Note that the **compare comes before the erase** — the differential
decision is made first, and only what differs is erased and written.

That function is also the one bracketed by the
`startResumableEraseProgramFotaV2StorageExt-begin` / `-end` log pair — see
*Resumability, answered*.

### Response status is uniform across the FOTA layer

`BaseFotaRacePacket::respParser` gives every FOTA command the same reply
contract, **confirmed**:

- the frame is rejected unless it is at least 7 bytes, its `race_type` equals the
  value the sending class stored, and its `race_id` echoes the request;
- **payload byte 0 is a status byte**: `0x00` means pass, anything else fails the
  packet (`check pure resp status fail!`);
- **bit 7 of that byte means the device is busy** — the library masks with `0x7F`
  and logs `FOTA status = busy` / `device is busy, switch to background mode`
  and, on clearing, `device is not busy, switch to active mode`.

Per-command parsing starts at payload byte 1.

### Flow control: a sliding window of 4, not stop-and-wait

`AirohaCommonControl::slindingToSendCmd()` *(sic)* keeps up to
`window − outstanding` commands in flight, issuing that many `execNextCmd()`
calls. The window is **1** after `AirohaCommonControl::init`, and
**`AirohaFotaControl::startDataTransfer` raises it to 4** for the transfer.
**So up to four program frames are outstanding at once.** Each carries its own
response deadline and retry count.

The only per-packet pacing is in `GeneralHost::thread_for_tx`, which sleeps
**1 ms** per loop iteration. (The same function has a 500 ms sleep on its
"bus is not opened" path; that is a backoff, not pacing.) No delay is issued
anywhere in `genTaskCmdList`, `genCmd` or `execNextCmd`.

## ⚠ Write — page program (confidence: confirmed)

**`RACE_STORAGE_PAGE_PROGRAM`, race_id `0x0402`, packet_type `0x15`, race_type
`0x5A`, response type `0x5B`, timeout 9,000 ms, 3 retries.**

⚠ Irreversible. Documented, not designed against.

Request payload — a 2-byte header followed by **N fixed 261-byte page records**:

| off | width | field |
|---|---|---|
| 0 | uint8 | storage type — echoed from the inquiry reply, see below |
| 1 | uint8 | **N**, the number of page records in this frame |
| 2 + 261·i + 0 | uint8 | **CRC8** of that page's 256 data bytes — see the ⚠ below; `refout` is **true** |
| 2 + 261·i + 1 | uint32 **LE** | absolute flash **byte** address of the page |
| 2 + 261·i + 5 | 256 bytes | page data |

Payload length is `2 + 261·N`. The builder's loop stride over its source array is
`0x108` and its data copy is exactly `0x100` bytes — both confirmed.

### ⚠ The per-page CRC8 — what to implement

```
crc = reverse8( standard_MSB_first_CRC8(poly = 0x31, init = 0x00, data) )
```

That one line is the whole thing, and it is verified equivalent to the vendor
routine in both directions. Implement the CRC the ordinary way and reverse the
byte at the end.

| parameter | value |
|---|---|
| width | 8 |
| polynomial | **`0x31`** (normal form; `0x131` full; `0x98` Koopman, as passed) |
| init | **`0x00`** |
| refin | **false** |
| **refout** | ⚠ **true** |
| xorout | `0x00` |

**Check value: `CRC8("123456789") = 0x45`.** Use it as a self-test. It is
`reverse(0xA2)`, and `0xA2` is what this polynomial gives *without* the output
reflection — so an implementation that misses the reflection produces a
plausible-looking wrong value on **every page of every image**.

The rest, all **confirmed**:

- **Length is a byte count** (`unsigned int`), and it is **256** at every flash
  call site. Bytes are consumed in ascending memory order; within each byte,
  MSB first.
- **Length 0 returns `0x00`.**
- The result is masked to 8 bits.
- **All four call sites agree**: `ProgramDiffFotaStorageTask`,
  `AgentProgramDiffFotaStorageTask`, `PartnerProgramDiffFotaStorageTask` and
  `CustomProgramTask` each pass polynomial `0x98` with length `0x100`.

### Why the routine does not look like that, if you read it

Nothing here needs implementing — it is recorded so that anyone who opens
`CrcUtility::CRC8` and reaches a different conclusion can see where the
divergence is. The call site reads `CrcUtility::CRC8(page, 256, 0x98)`
(`movb $-0x68, %r8b`, `movl $0x100, %edx`), and it has three traps.

- ⚠ **`0x98` is the polynomial, not an initial value.** The function's first act
  is `addw %di,%di ; orw $0x1,%di`, reconstructing the implicit `x^0` term:
  `0x98 → 0x131`, i.e. normal polynomial **`0x31`**. The **init is the hardcoded
  `0`** (`xorl %ebx,%ebx`) and is the one thing in the routine that is *not*
  configurable.
- **Input is fed MSB-first, so `refin = false`** — *despite* the routine
  bit-reversing every input byte first (block at `0x129–0x189`). The reversal is
  there so the inner loop can consume bits with `andb $0x1,%dl` / `shrb %r9b`,
  and bit 0 of the reversed byte **is** bit 7 of the original. Net effect: the
  original MSB goes in first. Anyone who spots the input reversal and concludes
  `refin = true` will get a wrong CRC on every page.
- ⚠ **The returned byte is bit-reversed, so `refout = true`.** After the message
  the routine feeds `degree` zero bits (`0x1d3–0x1f7`), applies one final
  conditional reduction (`0x1f9–0x209`), and then runs a second reversal block at
  **`0x20c–0x258`**. That block is **inline straight-line code on the
  fall-through path** — no call, no branch into or around it; it sits between the
  final reduction and the vector deallocation at `0x25a`. It reads the finished
  CRC from `%dl` and writes `%bl`, and `%bl` is what the epilogue returns via
  `movzbl %bl,%eax` at `0x29a`. (`%bl`/`%dl` are register names — the low bytes
  of RBX and RDX. This is x86-64.)

Two further details that look meaningful and are not: the polynomial is
reconstructed to 9 bits and the register runs 9 bits wide with top-bit mask
`1 << degree` = `0x100`, with the message **augmented** by `degree` zero bits —
that is *what makes it* a standard init-`0` CRC-8, not an extra step to copy. And
the routine heap-copies its input (`operator new` + `memmove`, freed before
return), which has no effect on the output. The `degree > 8 → return 0` early-out
at `0x3a–0x41` is **dead code**: for any 8-bit argument `(k << 1) | 1 ≤ 0x1FF`,
so the degree can never exceed 8 (checked over all 256 values).

### How this was established

The two bit-shuffle blocks were simulated instruction-for-instruction over all
256 inputs (both are exact reversals) and the whole routine was modelled against
a reference CRC engine. That was then settled independently by **executing the
vendor's own machine code**: the 728 function bytes were extracted from the
archive member, mapped executable, its 9 relocations patched, and called directly
— agreeing across 10,240 vectors (all 256 polynomial values × 40 messages,
lengths 0–64) with zero mismatches. Those same 728 bytes appear in
`AirohaHidCoreDll.dll` at file offset **`0x177f10`** and are **byte-identical to
the archive member once the 9 relocation fields are masked** (verified here: 0
differing bytes), so the executed code is provably the shipping code.
**Gap 18 is closed.**

🚧 **A methodological warning, because this defect nearly shipped twice.**
Reproducing a *published* check value is not confirmation. An earlier analysis
concluded `refout = false` on the strength of the control case reproducing
CRC-8/SMBUS's documented `0xF4` — but this routine **cannot produce `0xF4`**; its
real output for that polynomial is `0x2F`, and `0xF4` is exactly what you get by
dropping the final reversal and landing on the textbook answer. Likewise `0xA2`
and `0x45` are bit-reversals of one another, so a model missing the same step
looks internally consistent. **Landing on a well-known constant is evidence that
a step was skipped, not that the model is right.** Two careful passes erred in
the same direction here; only running the code settled it.

**So the plan's CRC question is fully answered: no CRC on the frame, a CRC8 per
256-byte page inside the write payload, and CRC32 nowhere on this path.**

**N is 2 in the shipping configuration** — `FotaData`'s constructor defaults the
batch to 2 and `AirohaFotaControl::startDataTransfer` writes 2 into it again
immediately before the transfer starts. So one program frame carries **512 bytes
of firmware in a 524-byte payload**, and its complete framing is:

```
frame (w/ channel):
00 15 5A  0E 02  02 04  <524 payload bytes>       = 531 bytes on the wire
^  ^  ^   ^^^^^  ^^^^^
|  |  |   |      race_id 0x0402 LE
|  |  |   packet_len = 2 + 524 = 0x020E LE
|  |  race_type 0x5A
|  packet_type 0x15
channel byte 0x00
```

⚠ **531 bytes is far more than one 62-byte HID report.** It is split by the
transport into ⌈530/59⌉ = **9 reports**, each `06 <len> 00 …`, the last
zero-padded. Any implementation that assumes one command fits one report will
fail here.

Response payload (**confirmed**): byte 0 status; byte 1 **unread by the library,
meaning unknown**; byte 2 = number of acknowledged addresses; then that many
uint32 **LE** addresses. The parser compares **only the first** acknowledged
address against the first address it sent, and fails with
`program address check fail` on mismatch. The other acknowledgements are parsed
and ignored.

### How the image is walked

`ProgramDiffFotaStorageTask::genTaskCmdList()`, all **confirmed**:

- partitions come from a list on `FotaData`; **a partition is programmed only if
  its `mIsDiff` flag is set**;
- within a partition, pages are 256 bytes, walked from the partition's start
  address to start+length; **the tail page is padded with `0xFF`**;
- **an all-`0xFF` page is skipped entirely** — no frame is emitted, and the
  address simply advances. This is Task 3's `isAllDummyHexFF`, confirmed as
  inlined code rather than a call;
- pages are then batched `FotaData[+0x0c]` at a time (= 2) into program frames.

**Addresses are absolute byte addresses throughout**, never block indices.

### Agent and partner are strictly sequential — Gap 11 closed

**confirmed.** The agent (master) and partner (slave) images live in **two
separate partition lists** on `FotaData`. `AgentProgramDiffFotaStorageTask` walks
one and `PartnerProgramDiffFotaStorageTask` the other, each generating its own
complete command list, and `AirohaRelayFotaControl::startDualFotaExt()` adds the
agent task and then the partner task as two consecutive `addTask` calls. Tasks
run one at a time. **Every agent frame is sent before the first partner frame;
there is no interleaving.** That is why the managed layer sees a single 0–100 %
stream for both.

## Verify — integrity check (confidence: confirmed)

**`RACE_FOTA_INTEGRITY_CHECK`, race_id `0x1C01`, response type `0x5D`.**

Request payload — **3 bytes** (**confirmed**): a hardcoded **`0x01`**
(`movb $0x1,-0x50(%rbp)`, the same idiom `RaceFotaPing` uses), then the **image
index** from the packet's `+0xe8`, then a **storage-type byte** chosen by
branching on that same index (`FotaData+0x48` or `+0x49`). Response: the ordinary
status byte, then a recipient count and a `{recipient, storageType}` pair per
recipient.

⚠ **The host neither sends nor receives a hash or CRC here.** The verify step is
a **device-side self-check** whose entire verdict is the status byte. There is no
post-write digest exchange of the kind the plan's step 3 item 6 anticipated. The
only hash in the protocol is `RACE_STORAGE_GET_PARTITION_SHA256` (`0x0431`),
which runs **before** the write as the differential decision, not after it as
verification.

An implementation therefore has **no independent way to confirm a correct write
from the protocol alone**, beyond the per-page CRC8 acknowledgement and the
device's own pass/fail byte. Reading back with `RACE_STORAGE_PAGE_READ`
(`0x0403`, 256 bytes per reply) would be the only host-side check available, and
the vendor does not do it.

### The read-back command, byte for byte — Gap 28 closed (confidence: confirmed)

Added 2026-08-09. `RaceReadPage` (`0x0403`) and `ReadDumpDataTask` were the two
objects the RE had never disassembled; they are the host-side verification
primitive spec 2 depends on, so here they are, read out of the `.lib` objects
(`RaceReadPage.obj`, `ReadDumpDataTask.obj`).

**Request payload — 6 bytes.** `RaceReadPage::genRacePacket` appends the byte at
packet `+0xE8`, then the byte at `+0xE9`, then the uint32 at `+0xEC` (two
`_Emplace_reallocate` byte pushes, then an `operator new(4)` + `_Insert_range`):

| off | width | field | source |
|---|---|---|---|
| 0 | u16 LE | **read length** = `0x0100` (256) | `ReadDumpDataTask::genTaskCmdList` does `movw $0x100, 0xe8(pkt)`; wire bytes `00 01` |
| 2 | u32 LE | **flash byte address** | `movl 0x78(task), eax ; movl eax, 0xec(pkt)` — the caller-supplied address at `ReadDumpDataTask +0x78` |

The ctor sets race_id `0x0403`, `race_type/resp = 0x5A/0x5B`, and zeroes
`+0xE8`/`+0xEC`; its `int` argument is log-only, not a payload field.
`packet_type` is **`0x05`** — `ReadDumpDataTask` does not set the `0x10` modifier.
The task emits **exactly one** `RaceReadPage` — no loop, no multi-page walk — so a
read-back of a region is the caller's loop, 256 bytes per command.

**Response payload (confirmed; base calibrated against
`RaceStorageGetPartitionErasedStatus::respParser`).** `RaceReadPage::respParser`:

| off | width | field |
|---|---|---|
| 0 | u8 | status (`0x00` pass, bit7 busy — via `BaseFotaRacePacket::respParser`) |
| 1–3 | 3 bytes | ⚠ **unread by the library — unknown** (plausibly echoes of the request header, not confirmed) |
| 4–7 | u32 LE | **address echo** — reconstructed and `cmpl 0xec(this), r9d`; on mismatch `movl $0x26, 0xc0(this)` (internal error `0x26`), `movb $0x0, 0x90(this)`, fail |
| 8–263 | 256 bytes | **page data** — `memmove(dst, base+8, 0x100)` |

So the host *does* get the read-back bytes and a validated address echo — the
independent post-write check the verdict says the vendor never performs is
**available**, just unused. ⚠ **Residue:** the semantics of response bytes 1–3
(read but not consumed) are unknown, and whether request bytes 0–1 are a length or
a `[type][subtype]` pair is inferred from the byte values `00 01`, not named.

## ⚠ Commit (confidence: confirmed)

**`RACE_FOTA_COMMIT`, race_id `0x1C02`, packet_type `0x15`, response type
`0x5B`.** Request payload is **a single `0x00` byte**. `DualRaceCommit`
(`0x1C11`) sends an **empty payload**. Response is the status byte.

⚠ This activates the newly written image. It is the point of no return.

```
frame (w/ channel):
00 15 5A  03 00  02 1C  00
^  ^  ^   ^^^^^  ^^^^^  ^-- payload: a single 0x00 byte
|  |  |   |      race_id 0x1C02 LE
|  |  |   packet_len = 2 + 1 = 3
|  |  race_type 0x5A
|  packet_type 0x15
channel byte 0x00
```

On the wire that is 8 bytes, carried in **one** HID report:
`06 07 00 | 15 5A 03 00 02 1C 00`, zero-padded to 62.

**The battery level is not on the wire.** The hardcoded `20` the managed layer
passes to `ApplyNewFirmwareEx` is a **host-side precondition** —
`AirohaFotaControl::startCommitProcess` compares it against a threshold and
raises the host-side `BATTERY_LEVEL_LOW` / `PARTNER_BATTERY_LEVEL_LOW` status
itself. Nothing in the library shows the **device** rejecting a commit on low
battery. **Gap 12 resolved: it is host-side advice, not a device-enforced gate**
— which also means an implementation that omits it loses a safety check the
vendor thought worth having, on a device with no recovery path.

## The remaining session commands (confidence: confirmed)

⚠ **`packet_type` is a property of the *task* that builds the packet, not of the
race_id.** The task writes the modifier onto the packet object, and two different
tasks can emit the same race_id with different `packet_type` bytes. The mapping
below is task→packet, read from each task's constructor relocations, and is the
form an implementer needs.

| built by task | packet (race_id) | pt | request payload |
|---|---|:--:|---|
| `QueryFotaStartInfoTask` | `RaceFotaInquiry` (`0x1C00`) | `0x15` | `[0x00]` |
| `QueryFotaStartInfoTask` / `DualFotaStartTask` | `RaceFotaStart` (`0x1C08`) | `0x15` | `[3 if image-index else 1, FotaData byte]` |
| `DualQueryFotaStartInfoTask` | `DualRaceFotaInquiry` (`0x1C14`) | `0x15` | `[0x00]` |
| `StartTransactionTask` | `RaceStartTransaction` (`0x1C0A`) | **`0x05`** | *empty* |
| `DualStartTransactionTask` | `DualRaceStartTransaction` (`0x1C10`) | `0x15` | *empty* |
| `WriteStateTask` | `RaceWriteState` (`0x1C06`) | `0x15` | `[image index, state value]` |
| `DualWriteStateTask` | `DualRaceWriteState` (`0x1C13`) | `0x15` | `[image index, state value]` |
| `QueryStateTask` | `RaceFotaQueryState` (`0x1C04`) | `0x15` | *empty* |
| `QuerySingleFotaInfoTask` | `RaceFotaQueryState` (`0x1C04`) | **`0x05`** | *empty* |
| `DualQueryStateTask` | `DualRaceQueryState` (`0x1C12`) | `0x15` | *empty* |
| `FotaPingTask` | `RaceFotaPing` (`0x1C1B`) | `0x15` | `[0x01, image index]` |
| `CommitTask` | `RaceCommit` (`0x1C02`) | `0x15` | `[0x00]` |
| `DualCommitTask` | `DualRaceCommit` (`0x1C11`) | `0x15` | *empty* |
| `CheckIntegrityTask` | `RaceCheckIntegrity` (`0x1C01`) | `0x15` | `[0x01, image index, storage type]` |
| `CancelTask` | `RaceCancel` (`0x1C03`) | `0x15` | not read |
| `QuerySingleFotaInfoTask` / `QueryFwVersionTask` | `RaceGetAgentClientVersion` (`0x1C07`) | **`0x05`** | `[role]` |

*Caveat:* **`0x1C04` appears twice with different `packet_type` bytes.** That is read out
of the code, not a transcription error: `QueryStateTask` sets the modifier and
`QuerySingleFotaInfoTask` does not, and both construct `RaceFotaQueryState`.
Anyone building a client must decide per call site which one they are imitating.
`RaceStartTransaction` is `0x05` for the same reason, while its `Dual` twin is
`0x15`.

**`RaceFotaInquiry`'s reply is the session's geometry source** and the only
command whose response fields are all identified (**confirmed**): status, then
**partition ID** (byte 1), **storage type** (byte 2), **partition address**
(bytes 3–6, uint32 LE) and **partition length** (bytes 7–10, uint32 LE). The
host compares its local image size against `partitionLength` and aborts with
`Right/Left Bin File Size is too large` if the image will not fit. **The storage
type byte from this reply is what every later storage command echoes back** in
its payload byte 0.

⚠ **Gap 29 stays `narrowed`, not resolved — the header above is confirmed but the
block-list *construction* is not.** `RaceFotaInquiry::respParser` reads exactly
this fixed header (`movzbl 0x1`, `movzbl 0x2`, then two shift-loop uint32s at
`0x38`/`0x34(rsp)`) and has **no loop over a partition count** — so whether
`0x1C00` describes one partition per reply or a whole region, and how image byte
offsets map onto `PartitionData` / the 4 KB block list, is decided by the
*consumer* (`AirohaFotaControl` / `FotaData`), which was **not traced**. The byte
at reply offset 1 is read and reused as a length by the string builder, which is
consistent with either a partition ID (as labelled above) *or* a record count —
distinguishing them is exactly the untraced part. Settle it by reading the
`AirohaFotaControl` handler that consumes `QueryFotaStartInfoTask::getResults()`
and builds `PartitionData` (look for `>> 12` / `& 0xFFF` block math).

The **state values** written and queried by `0x1C06` / `0x1C04` — **Gap 19,
resolved 2026-08-09, and it corrects a wrong premise in this doc.** The earlier
text guessed the wire values were the `STATUS_*` names. They are **not**. Two
distinct enums exist and the wire carries the second:

- **On the wire: `StageEnum` uint16s.** `RaceWriteState::genRacePacket` emits the
  low two bytes of packet `+0xE8`; `WriteStateTask::genTaskCmdList` writes
  `task+0x7c → +0xE8` and its ctor defaults `+0x7c = 0xFFFF`. The real value is
  set by **`AirohaFotaControl::startSingleFotaExt`** as four literal
  `movl $imm, 0x7c(task)` stores, in session order: **`0x200` (`APP_ERASE_START`)
  → `0x201` → `0x210` → `0x211`**. `handleQueriedStates` reads the state back via
  `QueryStateTask` and **succeeds on `cmpl $0x211`** — so `0x211` is the terminal
  success state. All **confirmed** (`AirohaFotaControl.obj`, `WriteStateTask.obj`,
  `RaceWriteState.obj`). ⚠ **Residue:** the `StageEnum` *names* for `0x201`,
  `0x210`, `0x211` sit behind a two-level `.rdata` jump table and were not
  resolved; only `0x200 = APP_ERASE_START` is named.
- **Never on the wire: the host `FotaStatus` enum.** `STATUS_STARTED`,
  `STATUS_READY_TO_UPDATE_FILESYSTEM`, `STATUS_SUCCEED`, `STATUS_REBOOT`,
  `STATUS_AUTO_REBOOT`, … are a **host-side progress enum** for UI callbacks,
  decoded by `enum_to_string<FotaStatus>` and passed to no packet builder. From
  its jump table (**inferred**): `STATUS_SUCCEED = 0x00`, `STATUS_STARTED = 0x21`,
  `STATUS_READY_TO_UPDATE_FILESYSTEM = 0x24`. Reading a `STATUS_*` name as a wire
  value — as an earlier revision did — mistakes the host's own progress ladder for
  the device protocol.

**Ping cadence is not in `FotaPingTask`** — the task builds exactly one ping and
carries no timer. The repeat interval is driven by the control loop and was not
established (Gap 20).

## Resumability, answered — Gap 14 (confidence: confirmed)

**There is no byte-offset resume, and no persisted progress counter anywhere in
the library.** The name in the log marker is real but it does not mean what it
looks like.

`startResumableEraseProgramFotaV2StorageExt-begin` / `-end` bracket
**`AirohaFotaControl::startSingleFotaExt()`** — the ordinary session builder
listed above. Its "resumable" is implemented at two granularities, **both
recomputed from scratch at session start**:

1. **Stage skipping.** The builder registers 11 `addSkipTask(SkipType, task)`
   entries, and `AirohaCommonControl::checkSkipTask` drops tasks according to the
   FOTA state the *device* reports through `QueryStateTask`. So a session that
   restarts can jump past stages the device says are already done.
2. **4 KB partition skipping.** `ComparePartitionStorageTask::getSkipType` is the
   **only** writer of the per-partition `mIsDiff` flag in the whole library, and
   it only ever *clears* it — for partitions whose device-side SHA-256 already
   matches the local image. `ProgramDiffFotaStorageTask` then skips those
   partitions entirely.

**So a restarted flash re-derives what still differs, by hashing; it does not
resume from a stored offset.** The granule of that re-derivation is a whole 4 KB
partition — there is no partial-partition resume.

Corroboration from the debug records: both `AirohaFotaControl.obj` and
`AirohaRelayFotaControl.obj` carry a symbol named **`resumingStart`** — and it is
an `S_LOCAL` of type `T_UINT4`, scoped alongside `totalTaskCount`. **A stack
local, not a member and not persisted anywhere**: exactly the per-session stage
index this section describes, and precisely *not* the stored byte offset the name
might otherwise suggest.

⚠ **This does not make an interrupted flash safe, and the caution recorded when
this gap was opened stands.** Recovery by re-derivation only works if the device
still answers RACE commands at all. Whether it does after an interrupted write is
exactly what Gap 9 says cannot be established without hardware. Plan as though an
interrupted flash is terminal.

Whether any *device-side* progress marker exists is **unknown** — the host never
reads one.

## Reconstruction — the end-to-end flash sequence (confidence: mixed — labelled per step)

One numbered run, cold device to confirmed new version, in the order a future
implementer would follow it. Every step points back at the section that
established it, and where two of those sections disagree the disagreement is
stated rather than smoothed. 🚧 **Mostly a synthesis, but not purely one:**
assembling it exposed four unknowns that turned out to be *unrun* rather than
unanswerable, and closing them (Gaps 7, 27, 32 and the correction to Gap 1)
rewrote Stage B. Where that happened the step says so.

⚠ **Steps 13, 15, 19, 29, 30 and 32 modify flash or activate an image.** They are
irreversible on this hardware. This sequence is *documented, not designed
against*; nothing in this cycle may be sent to a device, and the verdict above
says why it should not be sent after this cycle either. Other steps carry ⚠ where
a *reading* of them would be dangerous if inherited — an unknown that an
implementer would otherwise have to guess at.

**Notation.** `RACE(id, pt, payload)` is the frame specified in *The RACE frame*:

```
frame (w/ channel):  00 <pt> 5A <packet_len = 2 + len(payload), LE> <id LE> <payload>
```

split into 62-byte HID output reports `06 <bytes in this report> 00 <≤59 frame
bytes>`, written with **`SET_REPORT` on endpoint 0** and answered by polling
**`GET_REPORT`** (*The HID report* — ⚠ not a hidraw `write()`, Gap 23).
Every FOTA reply begins with a status byte, `0x00` = pass, bit 7 = busy
(*Response status is uniform across the FOTA layer*).

### Three steps the plan asked for that do not exist

Stated first so nobody hunts for them in the sequence below.

1. ⚠ **There is no "enter update mode" command, and no bootloader PID**
   (confirmed as an absence; *Bootloader / update-mode entry*). The device is
   flashed over its **normal VID/PID in its normal mode**. `RACE_FOTA_START`
   (`0x1C08`) opens a session *inside the running firmware*; it is not a jump to
   a bootloader. `bootloader_usb_id` stays `null`.
2. ⚠ **There is no reset or reboot command** (confirmed as an absence, from three
   independent directions; *Reset & re-enumeration*). The device reboots itself
   after commit and the host does nothing but wait and re-enumerate.
3. ⚠ **The dongle does not relay the headset images over 2.4 GHz.** The premise is
   refuted, not merely unresolved. The three images do **not** flow over one USB
   PID: the dongle (`1532:0577`) is flashed as its own USB device with
   `donglefw.bin`, and the headset (`1532:0576`) is flashed over **its own USB
   connection** with the master image as *agent* and the slave image as *partner*
   (*Per-PID image selection*). The library's relay machinery
   (`AirohaRelayFotaControl`, the `0x0D01` wrapper) exists, but `Dual` operation
   is carried by **distinct race IDs, not relay wrapping** (Gap 2). The vendor's
   own wizard says the same thing behaviourally: `updating_stage` 0 renders the
   `connectdongle` instruction and stage 2 renders `connectheadset`, so the user
   is told to connect each device in turn. Whatever moves the partner image from
   the headset's master MCU to its slave is **internal to the headset and
   invisible from the host** — nothing in these binaries describes it, and
   nothing needs to.

### One word that means two different things

**"Partition".** The document inherited both senses from different tasks and
never reconciled them; an implementer who conflates them will compute the wrong
addresses.

- **The device's partition** — what `RaceFotaInquiry` (`0x1C00`) reports: one
  `{id, storage type, address, length}` record describing the flash region an
  image lives in, and the length the host checks the image against
  (`Bin File Size is too large`).
- **The host's "partition"** — an entry in the `PartitionData` list, which
  carries a `std::array<unsigned char, 4096>`, is the unit the erase task emits
  one `0x0404` per, and is what the erased-status bitmap gives **one bit** each.
  **This is a 4 KB erase block**, not a flash partition.

The bitmap's own `totalBitNum` spans the two senses and is the clearest proof
they are different: it is the **region** length (the first sense) divided by the
**block** size (the second). Read with one sense throughout it computes
`4096 / 4096 = 1`, which is how this collision hides.

Both readings are `confirmed` in their own sections; the collision is
terminological, not factual. Below, *block* always means the 4 KB unit.

### Stage A — the dongle (`1532:0577`), one `LOCAL` session, one image

1. **Quiesce the host.** *(inferred, by analogy)* The vendor stops five Razer
   services before it begins. The Linux analogue is stopping the OpenRazer
   daemon, which `CLAUDE.md` constraint 6 already requires for writes.
2. **Open the Airoha HID interface.** *(mixed)* **confirmed:** report ID `0x06`,
   62-byte reports, `mtu` 59, `SET_REPORT`/`GET_REPORT`. **unknown:** which HID
   interface or collection on this device carries that report ID (Gap 34).
   razerfw's `usbfs.py` cannot carry it unmodified — it is hardcoded to Feature
   type, report id `0x00`, 90 bytes (*What would settle it, exactly*).
3. **The readiness read.** *(mixed)* The managed layer does nothing until a
   `CHIP_SETTING` (9001) notification arrives, which Task 4 describes as an
   unprompted device push. **It is not one, and the vendor's own XML settles it:**
   `CHIP_SETTING` is a `message_id` **attached to the replies of three
   host-issued commands** — `RAW_COMMAND`, `RACE_READ_PRODUCT_CATEGORY` and
   `RACE_READ_NVDM_VERSION` — which is why `GetNvdmVersionTask::getResults`
   publishes it (Task 6). **Both descriptions are right at their own layer:** on
   the wire the "unprompted push" is a **reply to the host's own first command**,
   and the managed layer never reads its payload. Whether the device requires it
   before answering FOTA commands is **unknown**. ⚠ Do not copy the vendor's
   handling of that reply — it indexes a string literal with a device-supplied
   byte (*Where it is stored*).
4. **Read the version.** *(confirmed)* `RACE(0x1C07, 0x05, [0x00])` → status,
   role, `data_len`, then `data_len` **ASCII** bytes. Note `packet_type` `0x05`:
   the version read is on the ordinary command plane, not the flash plane.
5. **Decide.** *(confirmed)* Compare against `1.3.3`, with the host-side
   normalisation in *How many components*. If the device is at or above target,
   stop here — the vendor writes nothing.
6. **Get the dongle link type.** *(confirmed)* `RACE(0x2CB3, 0x05, [])` —
   header-only. This is the **first task of the session builder**, it is added
   only when `getConnectedDeviceType() == 2` (`DONGLE`), and it is an
   **XML-engine** command, not a `BaseRacePacket` one: `LEAGetLinkTypeTask`
   constructs a `RaceXmlCommand` and looks up `RACE_DONGLE_GET_LINK_TYPE`
   (`message_id = LEA_GET_LINK_TYPE`). Reply: `status uint8, payload uint8`. ⚠ It
   is **not** in *The opcode book* — that table covers the FOTA/storage set, and
   this command is outside it (Gap 1, corrected).
7. **Open the FOTA session.** *(mixed)* `RACE(0x1C08, 0x15, [1 or 3, FotaData
   byte])`. ⚠ **This comes *before* the inquiry, not after it** — an earlier
   revision had these two the wrong way round. Both packets are built by the one
   `QueryFotaStartInfoTask`, and its `genTaskCmdList` constructs `RaceFotaStart`
   at function offset `0x81` and pushes it into the packet vector at `0x476`,
   then constructs the inquiry at `0x4f5` and pushes it at `0x918`
   (**confirmed**; results keys `START_FOTA(` and `INQUIRY_FOTA(`). The payload
   *shape* is confirmed; what either byte means, and what the command changes on
   the device, remain **unknown** (Gap 31).
8. **Inquire the geometry.** *(mixed)* `RACE(0x1C00, 0x15, [0x00])` → status,
   partition ID, **storage type**, address (u32 LE), length (u32 LE) —
   **confirmed**, and the only command whose reply is fully identified. Abort if
   the image exceeds the reported length. **Keep the storage-type byte: every
   later storage command echoes it back in payload byte 0.** **unknown:** whether
   one reply describes the whole region or one of several, and how the host's 4 KB
   block list is built from it (Gap 29).
9. **Read the erase bitmap.** *(confirmed)*
   `RACE(0x0433, 0x15, [type, role=0, addr u32 LE, len u32 LE])`, length = the
   whole image length. Reply: role echo (checked), address echo, length echo, a
   uint16 LE bitmap byte-length, then the bitmap. **Bit *N* is the *N*-th 4 KB
   block and bits run MSB-first within each byte** — easy to get backwards.
10. **Decide what differs.** *(confirmed)* Per group — the vendor's own
   `pagesPerGroup` is the group size shifted right by 12, i.e. divided by 4096 —
   `RACE(0x0431, 0x15, [type, role, addr, len])` →
   the device's SHA-256 at reply bytes 11–42; hash the local bytes and compare
   **on the host**. That comparison is the only thing that clears a block's
   "needs programming" flag. `SkipType`'s value names are **unknown** (Gap 15).
11. ⚠ **Announce the write state.** *(unknown — this step cannot be executed)*
    `RACE(0x1C06, 0x15, [image index, state value])`. The payload *shape* is
    confirmed; **no numeric state value is known** (Gap 19). This is the first of
    four appearances of `0x1C06` in the confirmed session order and it is the
    single largest reason the verdict is *not yet*.
12. **Start the transaction.** *(confirmed)* `RACE(0x1C0A, 0x05, [])`, empty
    payload. ⚠ **`packet_type` is `0x05` here** while its `Dual` twin is `0x15` —
    the byte is per command, not per session.
13. ⚠ **Erase**, one command per 4 KB block that needs updating and is not already
    erased. *(confirmed)*
    `RACE(0x0404, 0x15, [type, 00 10 00 00, addr u32 LE])` — the length is the
    literal `0x00001000`, the address is **absolute, unscaled**. The reply
    **carries no completion indication**: it echoes a length and the address, and
    a mismatch fails the packet. **Completion is established by re-reading the
    step-8 bitmap and erasing whatever is still unset.** The reply's exact byte
    offsets are **unknown** (Gap 22).
14. ⚠ **Announce state, twice more.** *(unknown)* Two further `0x1C06` — Gap 19.
15. ⚠ **Program.** *(confirmed, in full)* `RACE(0x0402, 0x15, …)`. Per differing
    block: 256-byte pages from the block's start address; an **all-`0xFF` page is
    skipped entirely** and the
    address simply advances; the tail page is padded with `0xFF`; pages are
    batched **2 per frame**. Payload =
    `[type][N][{crc8, addr u32 LE, 256 data bytes} × N]`, i.e. `2 + 261·N` bytes.
    **CRC8 over each page's 256 bytes: poly `0x31`, init `0x00`, refin false,
    ⚠ refout true, xorout `0x00`; check("123456789") = `0x45`.** The 531-byte
    frame splits into **9 HID reports**. Up to **4 frames outstanding** (the
    window is raised from 1 to 4 for the transfer). Each reply is
    `[status][unread][count][addr u32 LE × count]` and the library checks **only
    the first** acknowledged address. Timeout 9,000 ms, 3 retries.
16. **Verify.** *(confirmed, and this is the weak point)*
    `RACE(0x1C01, 0x15, [0x01, image index, storage type])` → status byte, then a
    recipient count and `{recipient, storageType}` pairs. ⚠ **No hash or CRC
    crosses the wire.** The verdict is the device's own status byte. The only
    independent host-side check would be reading back with `0x0403`, whose
    payload layout has never been read (Gap 28) and which the vendor never uses.
17. ⚠ **State, then query state.** *(unknown)* `0x1C06`, then
    `RACE(0x1C04, 0x15, [])` with a `handleQueriedStates` callback. Gap 19 again.
18. **Keep alive — out of band, not a step.** *(mixed)*
    `RACE(0x1C1B, 0x15, [0x01, image index])`. The frame is **confirmed**, but
    `FotaPingTask` is **not in the session builder's list at all**: the ping is
    driven by the control loop, its **cadence is unknown** (Gap 20), where it
    interleaves with the steps above is unknown, and whether the session expires
    without it is unknown.
19. ⚠ **Commit.** *(confirmed)* `RACE(0x1C02, 0x15, [0x00])` — 8 bytes on the wire,
    one HID report. **The point of no return.** The battery level the vendor
    passes here never reaches the wire; it is a host-side precondition, and
    dropping it discards a safety check the vendor thought worth having (Gap 12).
20. **Wait.** *(mixed)* **confirmed:** no reboot command is sent and none exists;
    the device reboots itself and re-enumerates on the **same VID/PID**.
    ⚠ **unknown:** how long that takes (Gap 9). The vendor's 40 s is when its UI
    asks the user for help, **not** a protocol bound.
21. **Re-open cold and confirm.** *(confirmed)* Full teardown and re-init — the
    vendor never resumes a session across the reboot — then step 4 again and
    compare.

### Stage B — the headset (`1532:0576`), one `DUAL` session, two images

⚠ **This is the daily driver.** An earlier revision of this section reconstructed
the order **by analogy** with Stage A and got four things wrong. The order below
is now **confirmed**, read out of `AirohaRelayFotaControl::startDualFotaExt` the
same way Stage A's was: **seventeen** task constructions, each stored to a
distinct stack slot, and **seventeen** `addTask` calls whose argument slots map
one-to-one onto those slots **in construction order** — and the slot sequence is
non-monotonic (`0x498, 0x4e8, 0x4f8, 0x508, 0x478, 0x408, 0x418, 0x438, 0x428,
0x4c8, 0x448, 0x4b8, 0x518, 0x528, 0x488, 0x4a8, 0x458`), so the match is not
coincidence. **Gap 27 is closed.** What the analogy got wrong is recorded under
*Where the analogy failed*, because the failure mode is more instructive than the
correction.

```
[dongle only] LEAGetLinkTypeTask → CheckPartnerExistenceTask
  → DualQueryFotaStartInfoTask → DualGetPartitionErasedStatusTask
  → DualComparePartitionStorageTask → DualStartTransactionTask
  → DualWriteStateTask → ⚠ DualDiffFlashPartitionEraseStorageTask
  → DualWriteStateTask → DualWriteStateTask
  → ⚠ AgentProgramDiffFotaStorageTask → ⚠ PartnerProgramDiffFotaStorageTask
  → CheckIntegrityTask → WriteStateTask → CheckIntegrityTask
  → DualWriteStateTask → DualQueryStateTask (+ handleQueriedStates)
```

22. **Open `1532:0576`.** *(confirmed)* The USB-cable PID. The managed layer sets
    recipient `DUAL` (4) and hands it **two** file paths, agent = master and
    partner = slave (master↔agent is **inferred** from the names). ⚠ What `DUAL`
    becomes on the packet's link-selector field is **unresolved and internally
    contradictory** — the value that would be `DUAL` emits no channel byte, which
    the HID chunker cannot be right about (Gap 17).
23. **Read both versions.** *(confirmed)* Before the session, on the
    `RequestDFUInfoEx` path: `0x1C07` **twice**, `role = 0x00` then `role = 0x01`.
    ⚠ **The vendor gates the headset flash on the *partner* version**, the second
    field — an implementation that reads one value and calls it "the headset's"
    is not reproducing the vendor's decision.
24. ⚠ **Do not send `0x2CB3` here.** *(confirmed)* `LEAGetLinkTypeTask` is the
    first task of **both** session builders but it is added **only when
    `getConnectedDeviceType() == 2`**, i.e. `DONGLE`. The headset session's
    `conn_dev_type` is `0` (`HEADSET`), so this task is skipped and the headset
    session has **sixteen** tasks, not seventeen.
25. **Check the partner exists.** *(confirmed)* `CheckPartnerExistenceTask` — the
    **first command of the headset session** — is an **XML-engine** task:
    `RaceXmlCommand("RACE_GET_AVA_DST")` → `RACE(0x0D00, 0x05, [])`,
    header-only, and the book marks it `skip_check_status="true"`, so its reply
    carries **no status byte** (`packet_type, race_type, packet_len, race_id,
    payload[]`). *Caveat:* `0x0D00` is one below the relay wrapper's `0x0D01`. **No relation between them is established** — adjacency in an opcode space is not evidence, and it is recorded only so nobody meets the pair cold.
26. **Open the FOTA session, then inquire.** *(confirmed)*
    `RACE(0x1C08, 0x15, [1 or 3, FotaData byte])`, then
    `RACE(0x1C14, 0x15, [0x00])`. ⚠ **Both come from the one
    `DualQueryFotaStartInfoTask`** — its `genTaskCmdList` is the single variant's
    routine with the inquiry class swapped, **instruction for instruction at the
    same offsets**: `RaceFotaStart` constructed at `0x81` and pushed at `0x476`,
    `DualRaceFotaInquiry` at `0x4f5` and `0x918`. So `0x1C08` **is** sent on the
    headset, and it is sent first. The `0x1C14` **reply layout is unread**
    (Gap 16's sibling; see the residue note in Gap 27).
27. **Read the bitmaps and the digests.** `0x0433` then `0x0431`, exactly as in
    steps 9–10. Both have `Dual` **tasks** and neither has a `Dual` **opcode**:
    the twins build the same packet classes.

    *Aside, because it is a real finding and it is easy to over-read:*
    **`DualFotaStartTask` is never constructed by `startDualFotaExt`.** That is
    true and worth knowing — but it is **not** evidence that `0x1C08` is absent,
    because `0x1C08` does not come from that class here. An earlier revision drew
    exactly that inference and dropped the session-open command from this stage.
28. **Start the transaction, *then* announce state.** *(confirmed)*
    `RACE(0x1C10, 0x15, [])`, then `RACE(0x1C13, 0x15, [image index, state])`.
    ⚠ **This is the reverse of Stage A**, where `WriteStateTask` precedes
    `StartTransactionTask`. State values **unknown** (Gap 19).
29. ⚠ **Erase.** `RACE(0x0432, 0x15, …)` — 18 bytes, the single-erase 9-byte
    record twice: `[typeA][lenA][addrA][typeB][lenB][addrB]`, both lengths the
    literal `0x1000`. ⚠ **The second storage-type byte is always `0x00`** because
    the vendor's builder reads the wrong field. **Reproduce that; do not "fix"
    it** — the device is only ever sent `0x00` there. The reply layout is
    **unread** (Gap 16). Then **two more** `0x1C13`.
30. ⚠ **Program.** *(confirmed)* `0x0402` exactly as step 15, **agent image first
    and in full, then the partner image — never interleaved**, two tasks run one
    at a time. That is why the vendor's progress bar is a single 0–100 % stream
    for both. **How the device tells the two apart is `inferred`:** the
    storage-type byte. `CheckIntegrityTask` demonstrably picks between two
    storage types by image index, and the `Dual` erase carries two — but that
    `PartnerProgramDiffFotaStorageTask` puts the second one in payload byte 0 was
    **never traced** (Gap 30).
31. ⚠ **Verify twice, with a *single-family* state write between them.**
    *(confirmed)* `CheckIntegrityTask` (`0x1C01`) → **`WriteStateTask`
    (`0x1C06`)** → `CheckIntegrityTask` (`0x1C01`) → `DualWriteStateTask`
    (`0x1C13`) → `DualQueryStateTask` (`0x1C12`, with the `handleQueriedStates`
    callback). ⚠ **The `DUAL` session mixes the two state opcodes**: five state
    writes in total, four `0x1C13` and one `0x1C06`. There is no `Dual` integrity
    check at all, and the two `0x1C01`s are the per-image-index pair.
32. ⚠ **Commit.** `RACE(0x1C11, 0x15, [])` — the `Dual` commit's payload is
    **empty**, not the single `0x00` byte the single commit sends. Reached from
    `ApplyNewFirmwareEx`, outside the session builder, exactly as in Stage A.
33. **Wait, re-open, confirm both roles.** As steps 20–21, then step 23.
34. **The vendor's trailing reset.** *(mixed)* After a successful headset commit
    only, the updater calls `AirohaCommandLib.dll!ResetDevice(VID, PID)` once.
    **confirmed** that it is called there and nowhere else; **unknown** what it
    does on the wire. ⚠ It is **not** a bootloader escape and **not** a recovery
    path — it cannot rescue a device stranded mid-flash, and it must not be
    ported as though it could.

### Where the analogy failed

Kept because the *pattern* generalises: the `DUAL` session is not the `LOCAL`
session with `Dual` opcodes substituted, and every divergence was in a direction
no reader would have guessed.

| the analogy said | the code says |
|---|---|
| state write, then start-transaction (Stage A's order) | **start-transaction, then state write** — reversed, in the two steps immediately before an erase |
| the session opens with an inquiry | it opens with **`CheckPartnerExistenceTask`** (`0x0D00`), a task the analogy omitted entirely |
| four state writes, all `0x1C13` | **five**, and one of them is the single-family `0x1C06` |
| — | `LEAGetLinkTypeTask` is **dongle-conditional**, so the headset session is 16 tasks, not 17 |

⚠ **Three of those four would have put the wrong bytes on the wire**, and one of
them sits between the transaction and the erase. That is the argument against
shipping an analogy where the confirmation was one `llvm-objdump` away.

🚧 **And a fifth row belongs here about the correction itself, not the analogy.**
The revision that fixed the four above *also* claimed `0x1C08` is never sent in
this session, on the strength of `DualFotaStartTask` never being constructed.
That was a true observation generalised one step too far: `0x1C08` comes from
`DualQueryFotaStartInfoTask`, which is in the builder and which the corrected
step 26 already named. **The over-correction was worse than the original error**
— it dropped the session-open command from the two steps before an erase, where
the analogy had it right. ⚠ **Check the sibling call site before concluding a
command is absent**; that is the same lesson as the guard 150 bytes past where a
reader stops.

### What an implementer would have to invent

Collected from the labels above — the places where this sequence stops being a
transcription and starts being a guess:

| step(s) | what is missing | gap |
|---|---|---|
| 11, 14, 17, 28, 29, 31 | every numeric FOTA **state value** — five of them in Stage B | 19 |
| 8 | how the 4 KB **block list** is built from the inquiry reply | 29 |
| 7 | what `0x1C08` **does**, and whether a probe can stop after it | 31 |
| 16 | any **host-side** confirmation that the write landed (`0x0403`) | 28 |
| 22, 26 | what `DUAL` becomes on the link-selector field; the `Dual` **reply** layouts | 17, 16 |
| 30 | how the **partner image is addressed** on the wire | 30 |
| 2 | which HID **interface/collection** carries report ID `0x06` | 34 |
| 13 | the erase reply's exact byte offsets, single (`0x0404`) and `Dual` (`0x0432`) | 22, 16 |
| 13, 20 | erase duration, reboot duration, ⚠ **recovery semantics** | 9 |
| — | whether an **abort** (`0x1C03`) leaves the device usable, at any point above | 33 |

**What is no longer missing:** the `DUAL` session's task order (Gap 27), the
control-class dispatch (Gap 7), and what the session's first task emits
(Gap 32) — all three closed by the pass that corrected Stage B.

## Why the verdict is "not yet", in full (confidence: mixed — labelled per item; the verdict is a recommendation)

The short form is at the top of this document. This is the ledger it counts.

### What a flasher must know, and whether it is known

| what | state |
|---|---|
| transport (report ID, mtu, `SET_REPORT`/`GET_REPORT`, chunking) | **confirmed**; interface + endpoints settled read-only, descriptor read pending (Gap 34, narrowed) |
| frame envelope, endianness, `packet_type` per command | **confirmed** |
| all 23 FOTA/storage/MCU opcodes | **confirmed**, each verified twice and located in the DLL |
| the two **XML-engine** commands the sessions also send (`0x2CB3`, `0x0D00`) | **confirmed**, from the vendor's embedded command book (Gap 1, corrected) |
| session order, `LOCAL` | **confirmed**, task-for-task |
| which control class serves which session | **confirmed** — dispatch on the recipient byte (Gap 7) |
| session order, `DUAL` — *the headset* | **confirmed**, task-for-task (Gap 27); ⚠ its `Dual` reply layouts are still unread |
| flash geometry (addresses, lengths, block list) | **partial** — the inquiry reply is confirmed, the list construction is not (Gap 29) |
| erase request | **confirmed**; reply offsets open (Gap 22), `Dual` reply unread (Gap 16) |
| differential decision (SHA-256, host-side) | **confirmed** |
| write payload, batching, CRC8, flow control | **confirmed** — the most solid part of the document |
| FOTA state machine values | **confirmed** — `StageEnum` `0x200→0x201→0x210→0x211`, success `0x211` (Gap 19; `StageEnum` names for the last three still open) |
| verify | **confirmed** — and it is a **device-side self-check**, which is the problem |
| independent host-side verification (`0x0403`) | **layout specified** (Gap 28) — buildable, but the vendor never issues it, so it does not change the device-side-only verdict |
| commit | **confirmed** |
| reboot / re-enumeration | **confirmed as an absence** of any command; timing **blocked** (Gap 9) |
| behaviour after an interrupted write | ⚠ **blocked** (Gap 9); no resume exists (Gap 14) |
| abort semantics | **unread** (Gap 33) |

### Counting the gaps

**36 gaps: 17 resolved, 5 narrowed, 12 open, 2 blocked** (updated 2026-08-10:
the first hardware probe resolved Gaps 24, 25 and 34, narrowed 23, and added 35
and 36 — see *First RACE traffic, observed on hardware*). The count alone is
misleading in both directions, so here is the breakdown that matters.

- **Execution blockers, now two open plus two narrowed** — **17** and **30**
  remain open (17 for the headset link selector, 30 for the partner-image
  discriminator); **29** is narrowed (the inquiry header is confirmed, the
  block-list *construction* in `AirohaFotaControl` is still untraced and still
  blocks correct addressing); **34** is now **resolved** — the descriptor was read on
  hardware, and it also revealed that replies arrive under report ID `0x07`,
  which no static reading had covered. **Gap 19 is resolved** — it was the largest of these and it also
  corrected a wrong premise (the `STATUS_*` names are not the wire states).
- ⚠ **Blockers on *safe* execution** — **33** (no known clean abort), **16** and
  **22** (erase replies that cannot be validated to the byte), plus narrowed
  **31** (how far a read-only probe may go before it changes device state).
  **Gap 28 is now resolved**: the `0x0403` read-back *layout* is specified (*The
  read-back command, byte for byte*), so an independent host-side check is
  buildable — but the vendor still never issues it, so the device-side-only
  verification fact the verdict rests on is unchanged. These stop anyone from
  *knowing* a flash worked, not from making it *work* — see below.
- ⚠ **Two are irreducible** — **9** (timing and recovery: `blocked`, needs
  hardware and a device one can afford to lose, and there is no such device) and
  the residue of **4** (a signature inside the image, invisible from the host —
  and **conditionally mooted for this flash**; see *Why Gap 4 does not decide it*).
- **The remaining eight open gaps block nothing** — 10, 15, 20, 21, 23, 24, 25
  and 26 are naming, cadence, semantics or read-only questions, and several are
  already narrowed to a single cheap experiment. **Saying so is part of the
  honesty**: an inflated blocker count would understate work that is genuinely
  close to usable, and this cycle's second failure mode is writing off findings
  that are nearly there.

🚧 **A calibration note this section earned the hard way.** An earlier revision
counted **eight** execution blockers and called the headset's `DUAL` session
"never enumerated". Two of those eight — Gaps 27 and 32 — were not open
questions at all; they were **commands nobody had run**, and running them took
minutes. One of them corrected four errors in the reconstruction of the session
that flashes the daily driver. ⚠ **Unrun work is not the same as unknown work,
and counting it as unknown misstates the distance in the direction that looks
prudent.** Every remaining "static" gap above should be read with that in mind.

### The three risks no further reading removes

**These are what the verdict actually rests on** — the expansion of the two facts
the top-of-document verdict leads with. Everything else in this section is
context for them, not competition with them.

1. ⚠ **Verification is device-side.** The protocol offers the host no way to
   confirm a good write. A device that reports pass on a bad flash is
   indistinguishable, from the host, from one that reports pass on a good one.
   Reading back with `0x0403` is the only counter, and it is unread and unused by
   the vendor.
2. ⚠ **An interrupted flash is terminal.** Gap 14's resolution is not a recovery
   mechanism: re-derivation by hashing only helps a device that still answers
   RACE commands, and whether one does after a failed write is Gap 9.
3. ⚠ **There is exactly one device, it is a daily driver, and there will never be
   a capture.** Bare-metal Windows is unavailable and the only way to produce a
   golden trace is to run the vendor's updater against the device — performing
   the very flash the trace exists to de-risk (*Nothing here is validated against
   a USB capture*).

**That is why "the protocol is fully specified" is not the same claim as "the
flash is safe to attempt", and why this section exists.**

### The safe ladder — what could be confirmed on hardware without writing

Every command below is a **read**. None erases, writes or activates anything, and
every one is something the vendor issues **before** its first state write and its
first transaction. *Caveat:* this is **not** literally the vendor's prefix —
`QueryFotaStartInfoTask` also builds `0x1C08`, and the order *within* that task
was never read (Gap 31), so the ladder is a deliberately reduced subset rather
than a replay.

| # | command | confirms |
|---|---|---|
| 1 | `0x1C07`, role `0x00` then `0x01` | the frame, the report ID, the mtu chunking, and Gaps 24 + 25 in one round trip |
| 2 | `0x1C00` inquiry | the flash geometry — address and length of the region each image occupies |
| 3 | `0x0433` erased-status | the bitmap layout and the MSB-first bit order |
| 4 | `0x0431` SHA-256 over a group | that the **local image bytes match the device's**, which is the closest thing to end-to-end validation available without writing |

⚠ **Stop before `0x1C06` and `0x1C0A`.** Those write device state. `0x1C08` is
deliberately **not** in the ladder either, and the reason is now concrete rather
than cautious: **the vendor never sends the inquiry without opening a session
first.** `QueryFotaStartInfoTask` builds `0x1C08` and pushes it into its packet
vector *before* it builds the inquiry (**confirmed**; *Stage A* step 7). So
rungs 2–4 are, in the vendor's flow, always preceded by `0x1C08` — and whether
the device answers them without it is **unknown**, as is what `0x1C08` itself
changes (Gap 31). ⚠ **The ladder is therefore not guaranteed to work as a
prefix**; rung 1 is the only rung known-good on its own, being the plane the
version read already lives on. Anyone running rungs 2–4 should expect either an
answer or a rejection, and must not respond to a rejection by adding `0x1C08`
without deciding, first, that changing device state is acceptable.

Step 4 is the interesting one. If the device's SHA-256 over a region matches the
hash of the corresponding bytes of the reproduced image, that single reply
cross-validates the frame, the addressing, the geometry **and** the image
reproduction at once — without a single destructive command. It is the strongest
evidence obtainable short of flashing.

🚧 **This cycle does not run any of it.** The spec permits read-only round trips
only for the version-read finding, razerfw has no RACE transport
(*What would settle it, exactly*), and the driver belongs to the next spec.
Constraint 7 is untouched by this: it forbids bootloader-entry, erase, write and
reset, and none of these four is any of those. ⚠ **That is a statement about the
letter of the constraint, not an argument for running them today** — they belong
to a reviewed driver spec, not to an ad-hoc probe, and Gap 31 is exactly the
reason the ladder stops where it does.

### What razerfw would have to build, in order

**confirmed** from the tree at this commit:

1. **Parameterise the EP0 transport.** `src/razerfw/transport/usbfs.py` already
   does `SET_REPORT`/`GET_REPORT` and is hardware-validated — but on fixed values
   (Feature type, report id `0x00`, 90 bytes). RACE needs Output type, report id
   `0x06`, 62 bytes.
2. **RACE framing**: the frame builder, the 59-byte chunker, the `GET_REPORT`
   poll loop, the status-byte contract, and a sliding window of 4.
3. **Multi-image payload support.** `core/payload.py`'s `select_usb_blob` refuses
   the `1532:0576` release outright today, and a test pins that (Task 1).
4. **An Airoha driver** — `KrakenDriver` overrides `read_version` and nothing
   else; `enter_bootloader` / `flash` / `verify` / `reset` all raise
   `NotImplementedError`, and a test pins that too.

Items 1–2 alone would make the safe ladder runnable. Items 3–4 are the flasher,
and the flasher is what the constraint-7 decision is about.

### Against the spec's questions, one line each

The deliverable's own checklist (`2026-08-09-airoha-flash-protocol-re-design.md`),
answered or explicitly gapped:

| spec question | answer |
|---|---|
| **Bootloader entry**, and the bootloader-mode PID | **Answered as an absence.** No such command, no second PID; the guessed `1532:110D` is unsupported by anything in these binaries and `bootloader_usb_id` stays `null` |
| **RACE frame structure** and the CRC scheme | **Answered in full.** Envelope, endianness, HID report framing; **no CRC on the frame**; a CRC8 per 256-byte page inside the write payload; `Crc32.NET.dll` is never referenced by the updater at all |
| **Erase** — partition model, addressing, completion | **Answered.** 4 KB blocks, absolute byte addresses, one command per block, completion read from a separate MSB-first bitmap (`0x0433`). Residue: reply offsets (Gap 22), block-list construction (Gap 29), `Dual` reply (Gap 16) |
| **Write** — chunk size, addressing, flow control | **Answered.** 256-byte pages, 261-byte records, 2 per frame, absolute addresses, all-`0xFF` pages skipped; **acked per frame with an address echo, pipelined 4 deep** — neither stop-and-wait nor streamed. Residue: Gap 30 |
| **Verify** — the post-write CRC exchange | **Answered, and the answer is that it does not exist.** `0x1C01` is a device-side self-check; no hash crosses the wire after the write. ⚠ This is a load-bearing negative result, not a gap |
| **Reset & re-enumeration** — command, PID transitions, timing | **Answered as an absence** for the command; **no PID transition** (same VID/PID throughout); ⚠ **timing is Gap 9 and is blocked** |
| **Dual / three-image ordering**, and the 2.4 GHz relay | **Order answered in full** — both session builders enumerated task-for-task; dongle session, then headset agent then partner, never interleaved. ⚠ **The relay premise is refuted** — two USB devices, two sessions, no relay wrapper, and the wizard tells the user to connect each in turn |
| **Device-version read**, and EEPROM `0x0030` | **Exchange answered in full** (`0x1C07`, one role byte, ASCII reply, `"<agent> <partner>"`). The same-field question is ⚠ **undetermined** and unanswerable statically — Gap 25, one read-only experiment wide |

## Gaps

The complete ledger. **This section's completeness is this document's real
value** — a gap that is written down is one experiment away from closing, and a
gap that is not is a way to brick a device.

**Gap numbers are cited by number from the prose above. Keep them stable —
append new gaps at the end, and mark a resolved gap resolved in place rather
than renumbering around it.** No renumbering has occurred and every `Gap N`
citation in the prose resolves. **Task 7 appended 27–34** and changed no existing
number or subject; those eight are `unknown`s that became visible only when the
tasks were read against each other, or that an earlier section noted in passing
(`its respParser was not traced`, `not read`) without ever gapping.

⚠ **One existing gap's *answer* was corrected, and that is disclosed here rather
than silently overwritten: Gap 1.** It was `resolved` with "the flash path does
**not** use the XML engine". Two tasks in the session builders do. The subject
and the number are untouched; the answer is not the one an earlier revision of
this document gave, and anyone who built on the old answer should re-check.
Gaps **7, 27 and 32** moved from open/narrowed to `resolved` in the same pass —
each by running a command an earlier task had prescribed and not executed.

🚧 **Departure from that rule, disclosed:** Task 5 **rewrote the subjects** of
Gaps 4, 11 and 12 rather than only their status. Gap 4's original subject —
"whether `QUERY_IS_SECURE` implies a signed-image gate" — became unanswerable
once that identifier turned out to be Windows SDK debris, so the gap was
re-pointed at the question it was *meant* to ask; 11 and 12 were tightened
similarly. The numbers and the citations are untouched, but a reader diffing this
table against an earlier revision will find the wording moved, and that is
deliberate rather than accidental.

**Status** is `open` (untouched), `narrowed` (part settled, residue named),
`blocked` (not resolvable by static RE at all) or `resolved` (answered, with the
authoritative section named). Where a gap has a findings section, the section is
authoritative and the row is a pointer.

| # | status | Gap | What would settle it / what settled it |
|---|---|---|---|
| 1 | **resolved** ⚠ **answer corrected** | Whether the flash path goes through the XML engine (`RaceXmlCommand` / `CommandRunner` / `SlicePack`) rather than `AirohaBaseTask` / `BaseRacePacket` | ⚠ **Partly — the earlier "No" was wrong.** FOTA/storage use `BaseRacePacket`, but **two session-builder tasks are XML tasks**: `LEAGetLinkTypeTask` `0x2CB3`, `CheckPartnerExistence` `0x0D00` |
| 2 | **resolved** | Whether the three images are driven as `Dual` commands, relayed frames, or both | Dongle = own `LOCAL` session; headset master + slave = one `DUAL` session (*Per-PID image selection*). `Dual` is carried by **distinct race IDs**, not relay wrapping — the wrapper is a separate `0x0D01` envelope reached only from two link-selector values. Residue → Gap 17 |
| 3 | **resolved** | RACE frame field order, width and offsets; all numeric opcodes | *The RACE frame, byte for byte* and *The opcode book* — envelope, endianness, HID report framing and all 23 FOTA/storage/MCU opcodes, each verified twice and located in the DLL |
| 4 | narrowed | Whether the device gates FOTA on a signed image, and whether the host must satisfy it | 🚧 **The premise was false** — `QUERY_IS_SECURE` is Windows SDK debris. **Host side is closed:** no signature, nonce, key or challenge anywhere (*Secure boot, revisited*). **Residue:** whether the device's bootloader validates a signature inside the image — needs vendor docs |
| 5 | **resolved** | The roles of `initializeSDK`'s two `unsigned short` arguments, and `InitParam`'s members | `AirohaSDK::CreateHandler` reads `InitParam`'s first two `uint16`s as **vid, pid** and builds `LinkParam(linkType = 3, mtu = 59, vid, pid, "")`. *The HID report* |
| 6 | blocked | What RHO expands to and what triggers it | Airoha documentation or a capture. Neither the managed layer nor the library expands it |
| 7 | **resolved** | Whether `Dual` commit is reachable outside `AirohaRelayFotaControl`; which class serves a `LOCAL`/`DUAL` HID session | **`AirohaBaseDevice::startDataTransfer` switches on `this+0x1ec`**, the recipient byte: **0/1 → `AirohaFotaControl` → `startSingleFotaExt`**, **4/5/6 → `AirohaRelayFotaControl` → `startDualFotaExt`** |
| 8 | narrowed | Value names for `LinkTypeEnum` (no `enum_to_string`) | Two values observed in construction sites: **HID = 3** (`AirohaSDK::CreateHandler`), **UART = 2** (`UartPhysical`). The rest are still unnamed |
| 9 | blocked | Erase duration, re-enumeration timing after commit, and recovery semantics after a failed write | ⚠ Unanswerable without hardware; no recovery path exists on this device. The vendor's 40 s watchdog is a UI prompt, **not** a measured bound. Task 5 adds only per-command timeouts (9,000 ms on the long FOTA commands, 2,000 ms otherwise, 3 retries) |
| 10 | open | What `setDfuMode` / `SetDfuModeEx` does, and why the updater never calls it | Task 5 confirmed there is **no** bootloader-entry command in the opcode book, so whatever these do is off the flash path. Reading them is still unfinished |
| 11 | **resolved** | Whether the agent and partner images go out interleaved or sequentially | **Strictly sequential, agent first.** Two partition lists, two tasks, two consecutive `addTask` calls. 🚧 This row read the relocations Gap 27 then claimed were never taken; the two contradicted each other for one revision |
| 12 | **resolved** | Whether `ApplyNewFirmwareEx`'s `battery_level` (hardcoded `20`) is a device gate or host-side advice | **Host-side advice.** The level never reaches the wire; `startCommitProcess` compares it locally and raises `BATTERY_LEVEL_LOW` itself. ⚠ An implementation that drops the check loses a safety margin the vendor kept. *Commit* |
| 13 | **resolved** | The field layout of `Result.extra3` for `QUERY_DUAL_FOTA_INFO` — the host splits the headset version on its first space, so there are ≥2 fields | **Exactly two fields**, `"<agent> <partner>"`, joined by one space literal, each the `0x1C07` payload bytes verbatim — the device emits ASCII and the DLL formats nothing. *The version field, and whether it is OpenRazer's* |
| 14 | **resolved** | Whether the protocol supports **resuming** an interrupted write | **No byte-offset resume exists.** The marker brackets the ordinary session builder; "resumable" means stage-skipping plus 4 KB partition skipping, both re-derived by hashing at session start. *Resumability, answered*. ⚠ This does not make an interrupted flash recoverable — see Gap 9 |
| 15 | open | The `SkipType` enum's value names | Only `SkipNone` appears in `.rdata`; `EnumUtility::enum_to_string<SkipType>` is declared but not defined in the objects inspected. One branch returns a bare `2` |
| 16 | open | `DualRaceDiffFlashPartitionErase`'s response layout | Its `respParser` was not traced. The single-erase reply (`0x0404`) is documented; the `Dual` reply is not |
| 17 | open | What the packet object's link-selector field actually is, and why its `DUAL`-shaped value emits **no** channel byte | *Caveat:* the branch table is confirmed but its enum identity is not, and value 4 contradicts the HID chunker's assumption that frame byte 0 is the channel. *The link-selector field*. Needs the field traced back to `SetTargetDeviceEx` in the DLL |
| 18 | **resolved** | The **CRC8 parameters** for each 256-byte program page | poly **`0x31`**, init **`0x00`**, refin **false**, ⚠ refout **true**, xorout `0x00`; check("123456789") = **`0x45`**. The `0x98` at the call site is the polynomial in **Koopman form**, not an init. *The per-page CRC8, in full* |
| 19 | **resolved** ⚠ **wrong premise corrected** | Numeric values behind the FOTA states written by `0x1C06` / returned by `0x1C04` | ⚠ **The `STATUS_*` names were the wrong enum.** Wire = `StageEnum` `0x200→0x201→0x210→0x211` (success `0x211`); `STATUS_*` is a host-side UI enum, never sent. *The state values written and queried*. Residue: `StageEnum` names for `0x201/0x210/0x211` |
| 20 | open | The FOTA **ping cadence** | `FotaPingTask` builds exactly one ping and carries no timer; the interval lives in the control loop |
| 21 | open | The meaning of the `packet_type` `0x10` bit, of the storage-type byte echoed from the inquiry reply, and of the relay wrapper's two address bytes | Three small semantic unknowns that do not block an implementation — the values are all either constant or echoed — but that nothing in the library names |
| 22 | open | The exact byte offsets of the length and address echoes in the **erase** (`0x0404`) response | *Caveat:* only their presence, order and width are confirmed; the parser needs re-reading to the byte. *Erase* |
| 23 | **narrowed** | Whether the device also accepts RACE traffic on the **interrupt** endpoints, or only via `SET_REPORT`/`GET_REPORT` | **Receive half settled on hardware** (*First RACE traffic*): nothing arrived on interrupt IN `0x84` in 2 s; `GET_REPORT(Input)` answered at once. **Residue:** interrupt OUT is untestable here — `:1.5` has none |
| 24 | **resolved** | How many components this `0x1C07` version string has, and whether it carries the `v` prefix the host strips | **Four components, no `v` prefix** — `1.3.3.0`, 7 ASCII bytes, read from `1532:0576` on 2026-08-09 (*First RACE traffic*). Confirms on hardware what the host-side normaliser could only imply |
| 25 | **resolved** | Whether EEPROM `0x0030` (OpenRazer, 2 bytes) and the Airoha `0x1C07` version are the same field | **Different fields.** EEPROM reads `1.0`; `0x1C07` reads `1.3.3.0` on the same device, same session (*First RACE traffic*). ⚠ The device is therefore already current while `check` calls it outdated — see `docs/known-issues.md` |
| 26 | open | What `RACE_READ_NVDM_VERSION` (`0x0A0C`, `nv_id 0x1001`) actually returns | The updater raises it as `CHIP_SETTING` (9001) and uses it only as a readiness signal, never reading the payload. A second version-shaped field whose content and relation to `0x1C07` are both unread |
| 27 | **resolved** — residue named | ⚠ **The whole `DUAL` session — the headset's.** `startDualFotaExt`'s task order, plus the `Dual` reply layouts | **Order confirmed**: 17 constructions, 17 `addTask` calls, slots matching one-to-one in a **non-monotonic** sequence. Task 1 is dongle-conditional, so the headset session is 16. **Residue: the `Dual` replies are unread** (Gap 16) |
| 28 | **resolved** | ⚠ **The read-back command's layout** — `RACE_STORAGE_PAGE_READ` (`0x0403`) / `RaceReadPage` / `ReadDumpDataTask` | **Disassembled** (*The read-back command, byte for byte*): request `[len u16=0x0100][addr u32 LE]`; reply = status, 3 unread, validated u32 address echo (mismatch → error `0x26`), 256 data. The vendor never runs it. Residue: bytes 1–3 |
| 29 | **narrowed** | How the host's **4 KB block list** is built: one record per partition or one whole-region, and how offsets map onto `PartitionData` | **Confirmed:** start-before-inquiry (Gap 31) and the inquiry-reply header. **Unresolved:** `RaceFotaInquiry::respParser` has no partition loop; the one-vs-many and offset→4 KB math live in the **untraced** `AirohaFotaControl` |
| 30 | open | ⚠ **How the partner (slave) image is distinguished on the wire.** Inferred to be the storage-type byte, since `CheckIntegrityTask` picks between `+0x48`/`+0x49` by image index — but the partner task's source for payload byte 0 was never traced | Diff the partner and agent `genCmd`s. Static. ⚠ Getting this wrong writes the slave image into the master's flash |
| 31 | narrowed | What `0x1C08` and `0x1C06` actually **change on the device**, and whether a read-only probe prefix can be abandoned safely | **The static half is read:** `QueryFotaStartInfoTask` and its `Dual` twin build `0x1C08` **before** the inquiry — the vendor never inquires without opening. **Residue: the device-side effect** |
| 32 | **resolved** | `LEAGetLinkTypeTask` — **the first task in the session order emits no command in the opcode book** | It emits **`RACE_DONGLE_GET_LINK_TYPE`, `0x2CB3`**, `packet_type 0x05`, header-only — an **XML-engine** command, hence its absence from the book and the correction to Gap 1. Dongle-only. *Stage A* step 6 |
| 33 | open | ⚠ **Abort semantics.** `CancelTask`'s request payload is unread; `RaceStop`/`RaceStopInd` are *inferred* device-initiated. Whether `0x1C03` leaves a mid-session device usable is unknown | The closest thing to a stop lever a flasher would have, and the one FOTA command whose payload nobody read. Static for the payload; the *effect* needs hardware (Gap 9) |
| 34 | **resolved** | Which HID **interface** on `1532:0576` / `1532:0577` carries report ID `0x06` | Sole HID interface `:1.5` = `/dev/hidraw2`, one endpoint `0x84` interrupt **IN**. Descriptor read: vendor page `0xFF13` declares **`0x06` Output** and **`0x07` Input**, 61 data bytes each (*First RACE traffic*). **Dongle `0577` still unread** — recorded as Gap 36 |
| 35 | open ⚠ **attempted, not closed** | Whether replies to commands **other than `0x1C07`** also pack an `0x5B` ack ahead of the `0x5D` event, and whether the ack can arrive alone | `0x1C07` packs both in one report (*First RACE traffic*). Every command a flasher parses depends on this. ⚠ **The 2026-08-11 dongle ladder tried and could not answer it**: the only non-`0x1C07` command sent (`0x1C00`) drew an **empty report**, so there were no frames to observe (*The read-only ladder on the dongle*). Needs a command the device will actually answer — which today means resolving the cold-rejection question first |
| 36 | **resolved** | The dongle `1532:0577`'s HID interface, endpoints and report descriptor | Sole HID interface `:1.5` = `/dev/hidraw2`, one endpoint `ep_84` interrupt **IN** (no interrupt OUT); descriptor declares `0x06` **Output** and `0x07` **Input** on vendor page `0xFF13`, 61 data bytes each — same shape as the headset. Read passively from sysfs 2026-08-10, then **confirmed by traffic** on 2026-08-11: both transport gates passed and a `SET_REPORT`/`GET_REPORT` round trip completed (*The read-only ladder on the dongle*) |
| 37 | open | ⚠ **Why the device does not answer `0x1C00` cold.** Two candidates the one observation cannot separate: the FOTA session (`0x1C08`, Gap 31) is required, or a readiness precondition such as `RACE_READ_NVDM_VERSION` `0x0A0C` (Gap 26) is | Observed 2026-08-11: a byte-exact inquiry drew an empty input report from `1532:0577` (*The read-only ladder on the dongle*). ⚠ **Not to be resolved by sending `0x1C08`** — it writes device state two steps before the erase. `0x0A0C` is read-shaped but is **not** in `READ_ONLY_OPCODES`; adding it is a spec decision, not a debugging step |

## How Task 5 was actually done (confidence: confirmed — method)

The cycle plan routed this task through the Ghidra GUI on `AirohaHidCoreDll.dll`.
That route was unavailable (no GUI) and, as it turns out, unnecessary. Two
cheaper sources carried the whole answer:

1. **`AirohaHidCoreLib.lib` is not a stripped blob — it is a 330-member archive
   of MSVC COFF objects, one per class, with full symbols and relocations.**
   Task 3 ran `strings` over it and never opened it as an archive. Extracting the
   members turns every question of the form *"what opcode does `RaceCommit`
   emit?"* into a two-line `llvm-objdump` on a named 300-byte function.
2. **The vendor's own `RACE_*` enum, with values, survives in the objects'
   CodeView debug records** as `S_CONSTANT` entries — name and numeric value
   together. This is the opcode book, written by Airoha, not inferred by anyone.

Ghidra was still used, on the DLL, for the cross-check below and for callers.

🚧 **`.lib` findings are only usable because the DLL was proved to contain the
same code.** The cycle rule is *the DLL is ground truth*. Rather than take the
`.lib` on trust, every opcode was searched for **as a byte pattern** in
`AirohaHidCoreDll.dll`. The pattern is the constructor idiom: `mov r32, imm32`
(`B8+r`) carrying the race ID, immediately followed by `mov [base+0xBC], r16`
(`66 [41] 89 /r BC 00 00 00`) — the store to the packet object's **`+0xbc`**
race-id field — across every base register and with or without a REX.B prefix.

**All 23 FOTA/storage/MCU race IDs were found. 22 of them appear exactly once;
`0x1C03` appears three times**, which is expected and not a conflict — three
packet classes (`RaceCancel`, `RaceStop`, `RaceStopInd`) share that ID. No race
ID matched at two sites with different values anywhere. The frame builder's
constants (`0x5A`/`0x5B` defaults, the 9,000 ms FOTA timeout, the HID report-ID
store) were located the same way. The two files agree; nothing in this document
rests on the `.lib` alone.

*Caveat on the counting:* occurrence counts are a property of the pattern, not of
the binary — a looser pattern (say, any `mov r32, imm32` anywhere near a `+0xbc`
store) finds more sites, including non-constructor uses. The pattern above is
stated so the count is reproducible.

Where the DLL and the `.lib` **disagree**: nowhere that was tested. The one
place the two sources genuinely diverge is *string content*, not code — the DLL
drops the `RACE_FOTA_*` / `RACE_STORAGE_*` name literals Task 4 measured as
absent, because those names only ever existed as **debug-record enumerator
names**, never as runtime strings. See the next section.

Reproduce with:

```bash
mkdir -p ~/.cache/razerfw/t5/objs && cd ~/.cache/razerfw/t5/objs
# GNU ar lists these members but extracts them empty; llvm-ar works, and it
# reports the member names with BACKSLASHES (x64\Release\Foo.obj).
llvm-ar t ~/.cache/razerfw/updater-extracted/AirohaHidCoreLib.lib \
  | while read -r m; do llvm-ar p \
      ~/.cache/razerfw/updater-extracted/AirohaHidCoreLib.lib "$m" \
      > "${m##*\\}"; done
llvm-objdump -d -r --no-show-raw-insn RaceCommit.obj   # opcode is one immediate
```

Expected: 330 objects, ~100 MB. Tooling: `llvm-ar` / `llvm-objdump` /
`llvm-nm` / `llvm-undname` from **LLVM 22.1.8**, Ghidra **12.1.2**.

Caveat on Ghidra headless: `analyzeHeadless` **refuses a project path containing
a dot-prefixed element**, so `~/.cache/...` fails with *"Path element starting
with '.' is not permitted"*. The project for this pass lives at
`/home/buga/rzghidra-proj`, outside the cache, for that reason alone.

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

## Handoff to Tasks 4–5 (completed)

🚧 **Historical.** Task 5 has landed and supersedes the search plan below; this
section is kept as the record of what was searched and why, per the reservation
comment at the end of this file. **New work items belong in Gaps, not here.**
Two of its judgements are worth carrying forward: Route B (structural) was indeed
the productive path, and the "dead" string searches were dead for the reason
given in *Two Task 3 findings were Windows SDK debris* — those names were never
runtime strings in the first place.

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

🚧 The casualty judged most expensive at the time was **`QUERY_IS_SECURE`**, on
the reasoning that Gap 4 would decide the verdict and could not be reached by
string search. 🚧 **The reasoning was sound and its premise was false**: the
identifier is Windows SDK debris and was never Airoha's (*Two Task 3 findings
were Windows SDK debris*). Recorded because "the string is missing from the DLL"
was the first symptom, and the right response would have been to ask *why*.

The advice to read *The embedded RACE command book* before disassembling was
correct and was followed.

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

### What Task 5 was told to resolve, in order — and what happened

Recorded as written, with outcomes. 🚧 **These are not live instructions.**

1. **The frame layout** — start from the command book, cross-check against the
   validator. *Done; the command book was indeed the cheapest route.*
2. **Version read** — read-only, the only operation safely probed against
   hardware. *Done.*
3. **`QUERY_IS_SECURE` (Gap 4) and resumability (Gap 14)**, "the two unknowns
   that may moot everything else". *Gap 14 resolved — no byte-offset resume.
   Gap 4 dissolved on the host side: its subject was a Windows SDK enumerator,
   so this instruction pointed at a lead that never existed.*
4. **Erase / write / commit** — ⚠ irreversible; document, do not design against
   them until 1–3 are settled. *Followed: documented, never sent.*

### 🚧 For Task 4 — closed

Task 3 posed three questions here. All are now answered where they belong:

1. **Which control class the updater instantiates** (Gap 2) and **whether `Dual`
   commit is relay-only** (Gap 7) — *On which control class is instantiated*.
   Neither is answerable from the managed layer; both stay with Task 5.
2. **Call order and timing**, including the wait after commit — *The flash
   sequence*.
3. The **version-read path** the answers rest on — *The version-read path*.

<!-- ====================== MAINTENANCE CONTRACT (Task 7) ======================

  The eight-task RE cycle is COMPLETE. This comment replaces the one written for
  Tasks 6-7; everything either of them asked for has been done. There are no
  outstanding instructions in this file, and nothing here is a work item.

  WHAT THIS DOCUMENT IS NOW:

    A finished static-RE deliverable with a verdict of NOT YET, a reconstruction
    of the flash sequence, and 34 gaps of which 5 block execution, 4 block safe
    execution, and 2 are irreducible. It is not an implementation spec. The next
    cycle that touches this protocol needs its OWN reviewed spec; this file is
    input to that spec, not a substitute for one.

  DOCUMENT ORDER, and why it is what it is:

    orientation (status, THE VERDICT, no-capture caveat, labels, contents)
    -> Task 3 findings + the Task 5 correction to them (Windows SDK debris)
    -> Task 4 findings (orchestration, resumable-write note, command book)
    -> Task 5 wire protocol, in operation order
    -> Task 6 the version field
    -> Task 7 Reconstruction, then "Why the verdict is 'not yet', in full"
    -> Gaps
    -> method (How Task 5 was actually done; Reproducing the extraction)
    -> Handoff to Tasks 4-5 (completed) - frozen history, always last

  The VERDICT sits third from the top on purpose: its reader is someone about to
  flash a device with no recovery route, and a verdict at 95% depth is a verdict
  they may never reach. The reasoning is at the end; the answer is at the top.
  If the verdict ever changes, BOTH places change, and so does the status table.

  Method and history live at the END. Do not put them in front of findings; that
  has been fixed twice now.

  CONVENTIONS THAT MUST SURVIVE ANY FUTURE EDIT:

  - Gap numbers 1-34 are cited by number from the prose. Keep them stable.
    Append new gaps as 35+. Mark a resolved gap resolved IN PLACE, naming the
    section that resolved it. If you must change a gap's SUBJECT rather than its
    status, disclose it in the table, as the note under the Gaps preamble does.
    Task 5 rewrote the subjects of 4, 11 and 12; Task 7 changed none, but it did
    CORRECT THE ANSWER of Gap 1, which is disclosed the same way. An answer that
    turns out to be wrong is not a status change and must not be edited quietly.

  - BEFORE ADDING A GAP, CHECK WHETHER IT IS UNRUN RATHER THAN UNKNOWN. Gaps 27
    and 32 were both filed as open blockers and both were closed by running one
    llvm-objdump that an earlier task had already prescribed. Gap 27's closure
    corrected FOUR errors in the reconstruction of the headset session. An unrun
    command written down as an unknown overstates the distance to a working
    implementation, in the direction that looks prudent.
  - Closing a gap is not a status edit alone: the counts in the status table,
    in "Counting the gaps" and in this comment all have to move with it.
  - Every H2 findings section carries its own "(confidence: ...)" label.
    "confirmed as an absence" obliges you to state WHAT WAS SEARCHED.
  - A heading-level warning glyph means ONE thing: this section describes an
    operation that modifies flash or activates an image. Exactly three sections
    qualify (Erase, Write, Commit). The Reconstruction SEQUENCES those three and
    deliberately does not take the glyph - see the note under "Contents". Do not
    add a fourth unless it is genuinely a new destructive operation. Analytic
    caution is "*Caveat:*"; process/status is the construction glyph.
  - 391-character line ceiling.
  - Worked frame examples use the convention stated under "The RACE frame":
    offset 0 is the channel byte, and examples are labelled "frame (w/ channel):"
    or "race frame:".
  - Update the status table at the top AND the "Contents" list when you add or
    move a section.
  - No firmware blob, .exe or DLL content committed (CLAUDE.md constraint 1).
    Findings, field layouts, opcode values and report layouts are fine.

  ============================================================================ -->
