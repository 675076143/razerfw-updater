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
at Razer's updater for it — pins its provenance; CI then verifies the PR
without the maintainer owning the device.**

The index is the universality bottleneck (three devices today). This
milestone builds the growth machinery; it changes nothing about what may be
flashed.

## The two contribution tiers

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

**Blob entries are never auto-authored.** Filling `blobs` remains expert
work (maintainer or skilled contributor, per updater), reviewed exactly like
the Ornata's was. Auto-authoring from encoding heuristics was considered and
rejected: it converts plausible guesses into write authorizations.

## CLI surface

### `razerfw contribute`

```
razerfw contribute --device 1532:XXXX --driver standard --transaction-id 0x1f \
    [--name "Razer …"] [--updater-url URL --updater-version 2.01.00] [-o entry.yaml]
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
- `--updater-url` and `--updater-version` come together or not at all.
  When present: download to the cache, pin sha256, extract (7z SFX + .NET
  resources walk), write the inventory report to
  `~/.cache/razerfw/contribute-<usbid>-<timestamp>.md`, and emit the
  release with `blobs: []`.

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
- **`src/razerfw/core/contribute.py`** (new) — thin orchestration:
  detect → verify-by-read → optional download/extract/inventory →
  emit + report. No new device-I/O or network primitives.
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

- **`CONTRIBUTING.md`** (new): the two tiers with exact commands; the
  per-device-class guide to `--driver`/`--transaction-id`; what the
  inventory report is for; the PR checklist (entry pasted, `index verify`
  output attached, no blobs claimed, `trust: untested` untouched).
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
- All paths follow the CLI's existing exit-code discipline.

## Testing

- TDD throughout. Existing fakes cover transport reads and download
  openers, so `contribute` and `index verify` get CLI-level tests without
  hardware or network.
- `emit.py`: round-trip property test against every entry in the shipped
  index.
- `verify.py`: unit tests with temp index files for each finding type;
  the oracle test keeps passing after its logic moves.
- One manual rehearsal: `index verify --network` against the real index
  must reproduce the oracle's green from the local cache/CDN.

## Out of scope

- Auto-authoring blob entries (rejected above).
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
4. A PR changing one entry triggers the CI job, which downloads only that
   entry's updater and goes green/red on its hashes.
5. `check` hints at `contribute` for unindexed Razer devices.
6. `update` against a provenance-only entry refuses with the
   provenance-only message.
