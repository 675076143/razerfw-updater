# razerfw contributor pipeline — design

**Date:** 2026-08-08
**Status:** approved by maintainer (this conversation)
**Depends on:** the master design
(`2026-07-24-razer-firmware-updater-design.md`) and the first-release spec
(`2026-08-08-razerfw-first-release-design.md`), whose out-of-scope list named
this as the next milestone candidate.

## Goal

Grow the index beyond the maintainer's desk. Concretely: **a stranger with an
unindexed Razer device can run one command that verifies their device against
their own hardware, emits a ready-to-PR index entry, and — if they can point
at Razer's updater for it — pins its provenance and, for updater families
razerfw fully understands, drafts the blob entries deterministically; CI then
verifies the PR without the maintainer owning the device.**

The index is the universality bottleneck (three devices today). This
milestone builds the growth machinery; it changes nothing about what may be
flashed.

## The contribution tiers

A reality check shaped this design: every blob in today's index is
`RESOURCE`-sourced — rebuilt from .NET resource tables whose keys and
encodings were discovered by decompiling each updater. No tool can automate
that for an arbitrary new updater, and a blob entry is a **write
authorization** (constraint 3). Therefore:

- **Tier 1 — recognition.** USB ID, family driver, transaction id, name.
  Enough for `check` to read the device's firmware version. Verified by
  actually reading the version off the contributor's connected device — a
  wrong driver/tid produces no clean reply and no entry.
- **Tier 2 — provenance.** Tier 1 plus a `FirmwareRelease` carrying Razer's
  updater URL, its pinned sha256, and the release version — with
  **`blobs: []`**, which the schema already accepts. `check` gains
  outdated-detection for the device; `update` has nothing it may write.
  An **inventory report** (extracted file list, .NET resource key names,
  sizes, sha256s) accompanies the PR as the head start for a later RE pass.

**Blob entries are never *heuristically* authored.** A blob entry is a
write authorization (constraint 3), and a plausible guess must never become
one. But there is a third tier that stays on the right side of that line:

- **Tier 3 — drafted blobs (known updater families only).** When the
  updater belongs to a family razerfw understands end to end — today the
  `CustomerFWU2Point5` framework the Ornata and DeathAdder updaters share —
  its `DeviceUpdater.resources` metadata declares, per device: `PID`, `VID`,
  `DevFWVer`, the image key family (`Dev<N>FWLine*` with `Dev<N>FWLineNum`),
  and whether extra images exist (`DevFWUpdate`/`ExtraFWUpdate`/
  `FlashFWUpdate`). Selecting the image by matching the contributor's
  *actual connected PID* against the updater's *own declared PIDs*,
  assembling it with the existing `INTEL_HEX_LINES` assembler, and
  validating every record checksum is **derivation from vendor metadata,
  not guessing**. See "Guided blob drafting" below for the exact rules and
  the refusal conditions. Everything outside that family remains expert RE,
  seeded by the inventory report.

## The path to flashable

The tiers exist because "indexed" and "updatable" are separated by two gaps
that close differently per device class, and each funnel stage is done by
the person best placed to do it:

1. **Only the device owner** can provide what tiers 1–2 capture: the
   verified USB-ID/driver/tid pairing (proven by reading their hardware)
   and the pinned updater. Without this nobody can start.
2. **Blobs** come from tier 3 automatically (known updater family), or from
   a remote RE pass seeded by the inventory report (anyone skilled, no
   hardware needed). Gap 2 — the flash *protocol* — is family-level:
   already wire-proven for keyboards, written-but-unproven for mouse
   receivers, nonexistent for Airoha headsets; no contribution closes it,
   only maintainer decisions under constraint 7.
3. **The owner returns** and flashes their own device with
   `--allow-untested`, files the successful-flash report, and the entry is
   promoted to `community-tested` — now flashable for everyone.

For keyboards — the largest Razer category, and the one family with a
wire-proven flash path — the funnel is short: contribute with drafted
blobs → maintainer reviews the PR → owner flashes → trusted. CONTRIBUTING.md
states this funnel explicitly so contributors know exactly what their PR
enables and what still stands between it and `update` working.

## CLI surface

### `razerfw contribute`

```
razerfw contribute --device 1532:XXXX --driver standard --transaction-id 0x1f \
    [--name "Razer …"] [--updater-url URL] [--updater-version 2.01.00] \
    [--draft-blobs] [-o entry.yaml]
```

Non-interactive, all flags explicit, matching the CLI's house style
(`allow_abbrev=False`, exit-code discipline). Strictly read-only on
hardware — no `--confirm-*` flags exist anywhere in this milestone.

- The device must be connected. Its name comes from the USB product string;
  `--name` overrides.
- `--driver` must exist in the driver registry; `--transaction-id` is
  schema-range-checked. Both are contributor-supplied; CONTRIBUTING.md maps
  device classes to the right OpenRazer source location (keyboards: `0xFF`
  family-wide; mice: the per-model table in `razermouse_driver.c`;
  headsets: `kraken`).
- Success path: version read verifies the pairing → YAML entry emitted to
  stdout (or `-o`), `trust: untested`, `firmware: []` — plus printed PR
  instructions.
- With `--updater-url`: download to the cache, pin sha256, extract (7z SFX
  + .NET resources walk), write the inventory report to
  `~/.cache/razerfw/contribute-<usbid>-<timestamp>.md`, and emit the
  release. The release **version comes from the updater's own metadata**
  (`DevFWVer` for the matched device) when the known-family parse
  succeeds; `--updater-version` is required only when it does not, and if
  both are available they must agree — a mismatch is an error, not a
  preference.
- `--draft-blobs` (requires `--updater-url`) opts into tier 3: emit drafted
  blob entries under the rules in "Guided blob drafting". Without the flag,
  the release has `blobs: []` even when drafting would have been possible —
  authoring a write authorization is opt-in, per the project's
  explicitness rule.

### `razerfw index verify`

```
razerfw index verify [--network] [--changed-since REF] [--device 1532:XXXX]
```

The same verification core exposed directly. Base: load/schema-validate the
index (free via `Index.load`). `--device`: live-read a connected device
against its entry. `--network`: download each pinned URL, re-check the
updater sha256, and verify every claimed blob hash — the oracle's logic,
callable outside pytest. `--changed-since REF` restricts verification to
entries that differ from `REF`'s index, so unrelated runs do no network I/O.

### `check`

One hint line when a connected Razer device is not in the index, pointing at
`razerfw contribute`.

## Guided blob drafting (known updater families only)

Drafting is **deterministic or it does not happen**. The rules:

1. **Family identification.** The extracted updater must contain a
   `DeviceUpdater.resources` whose metadata parses under the
   `CustomerFWU2Point5` scheme (the layout established by the Ornata RE,
   `docs/re/ornata-v3-x-updater.md`, shared by the DeathAdder updater).
   Anything else → refuse: "updater family unknown; inventory written, RE
   needed".
2. **Device selection by declared PID.** The metadata's per-device `PID`
   entries are matched against the PID of the contributor's connected
   device (the one `contribute` just verified by reading). Exactly one
   `Dev<N>` must match; zero or several → refuse. This is the design-out
   of the multi-device-updater trap: the Ornata's own updater carries a
   second device's image (`0294`), and selection by the device actually
   on the bus makes picking it impossible.
3. **Single-image devices only.** The matched device's metadata must
   declare `DevFWUpdate=1, ExtraFWUpdate=0, FlashFWUpdate=0`. Multi-image
   devices (BlackShark: three images; DeathAdder: receiver + BLE mouse
   pair) → refuse: their transport/role assignments are exactly the part
   that needs human RE.
4. **Assembly and validation.** The image is assembled with the existing
   `INTEL_HEX_LINES` assembler (`line_key=Dev<N>FWLine`,
   `count_key=Dev<N>FWLineNum`), which already validates every Intel-HEX
   record checksum, record contiguity, and derives `start_address`. Any
   validation failure → refuse.
5. **Output.** The drafted blob carries `role`, `source: resource`,
   `encoding: intel_hex_lines`, the derived keys, `start_address`,
   `transport: usb`, and the sha256 of the assembled image. The entry and
   the report are both marked **DRAFT — not flash-tested**; `trust`
   remains `untested`, so the layered gates (trust tier, family
   `enter_bootloader` support, `--confirm-flash`, PR review) all still
   stand between the draft and any write.

**The oracle for the drafter itself:** run against the Ornata's updater
with device PID `02a2`, it must reproduce the hand-RE'd blob entry in
today's index **byte-for-byte** (same keys, same start address, same
sha256). That test gates the feature: if the drafter cannot re-derive the
one entry we know is correct, it does not ship.

### `update` on a provenance entry

`update` must refuse a release with no USB-transport blobs with a message
saying why ("release pins provenance only; no flashable image is indexed").
The plan verifies whether the current refusal already reads acceptably and
adjusts the message if not.

## Modules

- **`src/razerfw/index/emit.py`** (new) — serialize an `IndexEntry` to YAML
  (plain mapping, key order matching `devices.yaml` convention). Pure;
  tested by round-trip: `emit → Index.load → equal entry`.
- **`src/razerfw/index/verify.py`** (new) — `verify_entry(entry, *,
  network: bool, device: DetectedDevice | None) -> list[Finding]` plus an
  index-level wrapper handling `--changed-since`. Reuses the driver
  registry + transport for reads and the `fetch` stack
  (`download_firmware`, `extract`, `verify_blob`) for network checks. The
  oracle test's verification logic is factored here so pytest and the CLI
  share it.
- **`src/razerfw/fetch/draft.py`** (new) — the tier-3 drafter:
  `draft_blobs(resources: dict, device_pid: str) -> DraftResult`, where
  `DraftResult` is either drafted `Blob`s + the metadata-declared version,
  or a named refusal reason. Pure function over an already-extracted
  resource dict; reuses `assemble.py` for assembly/validation. Every
  refusal rule from "Guided blob drafting" lives here, tested
  individually.
- **`src/razerfw/core/contribute.py`** (new) — thin orchestration:
  detect → verify-by-read → optional download/extract/inventory →
  optional draft → emit + report. No new device-I/O or network
  primitives.
- `cli/main.py` — two new subparsers wired in the existing pattern.

## CI: PR verification

A new workflow job on pull requests touching
`src/razerfw/index/devices.yaml`:

- checkout with history depth sufficient to diff against the base branch;
- install the package and `p7zip` (already a declared flash-path
  dependency);
- run `razerfw index verify --network --changed-since <base>`.

Only changed entries incur network I/O. The job is **blocking**: a CDN
flake surfaces as a download failure (distinguishable from a hash
mismatch) and a re-run clears it. Downloads are ephemeral — never cached
as artifacts, never uploaded — consistent with the project's
no-redistribution posture.

## Docs

- **`CONTRIBUTING.md`** (new): **the funnel first** — what each tier
  enables and what still stands between it and `update` working, per
  device class — then the three tiers with exact commands; the
  per-device-class guide to `--driver`/`--transaction-id`; what the
  inventory report is for; the PR checklist (entry pasted, `index verify`
  output attached, drafted blobs marked DRAFT, `trust: untested`
  untouched).
- **`.github/PULL_REQUEST_TEMPLATE.md`** (new): a short device-contribution
  checklist mirroring CONTRIBUTING.md.
- **README**: the "Contributing a device" section shrinks to a pointer at
  CONTRIBUTING.md plus the `contribute` one-liner.

## Error handling

- Device absent → named error listing the Razer devices that *are*
  connected; nonzero exit.
- Version read fails → "driver/transaction id likely wrong for this
  device"; no entry emitted; nonzero exit.
- Download sha mismatch → the existing `ChecksumMismatch`, surfaced
  verbatim.
- Extraction succeeds but no known structure → inventory still written,
  marked "no known encoding — RE needed"; the provenance entry is still
  emitted (its claims — URL and sha256 — are intact).
- `--draft-blobs` refused (unknown family, PID unmatched or ambiguous,
  multi-image device, assembly validation failure) → the named reason is
  printed and written into the report; the provenance entry is still
  emitted with `blobs: []`. A refusal is a normal outcome, not an error
  exit.
- `--updater-version` disagrees with the metadata's `DevFWVer` → error,
  nothing emitted.
- All paths follow the CLI's existing exit-code discipline.

## Testing

- TDD throughout. Existing fakes cover transport reads and download
  openers, so `contribute` and `index verify` get CLI-level tests without
  hardware or network.
- `emit.py`: round-trip property test against every entry in the shipped
  index.
- `verify.py`: unit tests with temp index files for each finding type;
  the oracle test keeps passing after its logic moves.
- `draft.py`: one unit test per refusal rule (synthetic resource dicts),
  plus the gating oracle: against the Ornata updater's real resources
  (local cache; skips like the existing oracle when absent), drafting for
  PID `02a2` reproduces the shipped index's blob entry exactly —
  same keys, same `start_address`, same sha256.
- One manual rehearsal: `index verify --network` against the real index
  must reproduce the oracle's green from the local cache/CDN.

## Out of scope

- Heuristic blob authoring — drafting outside the known-family rules
  above, guessing encodings, or emitting blobs for multi-image devices.
- Scraping Razer's site to find updater URLs.
- BLE anything; flash-behavior changes of any kind; trust-promotion
  automation.

## Success criteria

1. On a machine with an unindexed Razer device: `razerfw contribute` with
   correct driver/tid emits an entry that pastes into `devices.yaml` and
   passes `index verify`.
2. With a wrong tid, `contribute` refuses and emits nothing.
3. With `--updater-url`, the emitted release pins url+sha256, `blobs: []`,
   and the inventory report exists and lists resource keys.
3a. With `--draft-blobs` on the Ornata's own updater (PID `02a2`), the
   drafted blob entry is byte-for-byte identical to the shipped index's.
3b. With `--draft-blobs` on the same updater but a non-matching device
   PID, drafting refuses with the PID-unmatched reason and the entry is
   emitted with `blobs: []`.
4. A PR changing one entry triggers the CI job, which downloads only that
   entry's updater and goes green/red on its hashes.
5. `check` hints at `contribute` for unindexed Razer devices.
6. `update` against a provenance-only entry refuses with the
   provenance-only message.
