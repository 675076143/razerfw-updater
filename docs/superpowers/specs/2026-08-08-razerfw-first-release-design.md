# razerfw first public release — design

**Date:** 2026-08-08
**Status:** approved by maintainer (this conversation)
**Depends on:** the master design
(`2026-07-24-razer-firmware-updater-design.md`), the first successful flash
(`docs/hardware-notes.md`, "The first flash", 2026-08-08).

## Goal

Make razerfw useful to someone who is not the maintainer. Concretely, the
milestone: **a stranger can install razerfw from PyPI or the AUR, run
`check`, and flash a device — where the default permits only exact USB IDs
with a wire-confirmed successful flash, and everything else refuses with a
named opt-in flag.**

This is the first step toward "universal updating tool for Razer devices",
and it was chosen over the alternatives (flashing the maintainer's remaining
devices; attacking the BLE/Airoha transport gaps; fwupd integration) because
universality for this project comes from other people's devices, not from
the three on the maintainer's desk. Extending flash coverage to the
DeathAdder receiver or the BlackShark remains governed by constraint 7 and
is explicitly out of scope here.

## What already exists (and is kept unchanged)

Most of the safety model this milestone needs was already built:

- **Trust tiers live in the index** — `trust: untested | community-tested |
  maintainer-verified` per device, with meanings documented in
  `src/razerfw/index/devices.yaml`'s header and the rule "never raise a
  trust tier without evidence".
- **The gate exists and is tested** — `update` and `recover` refuse an
  `untested` entry unless `--allow-untested` is passed
  (`core/preflight.py::trust_block`, `core/recover.py`).
- **The structural gates are untouched** — `update` refuses any family whose
  driver lacks `enter_bootloader` (keeps flash off the BlackShark and
  DeathAdder with no index data involved); sha256 verification has no
  bypass (constraints 2–3); `--confirm-flash` separates dry runs from
  writes; the flock, daemon stop/start, and preflight gates all stand.

A design decision, made explicit: the trust tier **stays in the index**
rather than moving to a code-level allowlist. The property the maintainer
wanted — promotion is a reviewed change, not a user-editable knob — already
holds, because the index ships inside the package: raising a tier is a PR
plus a release, exactly like editing a constant. Migrating it would be churn
with no safety gain.

## Changes

### 1. Trust promotion

- `1532:02a2` (Ornata V3 X): `trust: untested` → `maintainer-verified`.
  Evidence: the 2026-08-08 flash — `DFUErase`/`DFUProgram`/`DFUVerify` all
  wire-confirmed, device read back `2.01.00`
  (`docs/hardware-notes.md`, "The first flash";
  `~/.cache/razerfw/flash-20260808-124355.md`).
- Every other entry stays `untested`.
- A test pins this state: the Ornata entry is `maintainer-verified`; all
  other indexed devices are refused by the trust gate without
  `--allow-untested`. The test should fail if a future entry is added at a
  tier above `untested` without the test being updated — promotion must be
  a conscious act in two places.

After this change, the default flash path permits precisely the one
wire-confirmed device. No new mechanism.

### 2. License

**GPL-2.0-or-later.** A `LICENSE` file (full GPLv2 text) plus
SPDX metadata in `pyproject.toml`. Rationale: the ecosystem this lives in is
GPL-2.0 (OpenRazer) and LGPL-2.1+ (fwupd, the eventual phase-4 target); the
drivers were informed by OpenRazer's protocol constants; and copyleft keeps
forks of a safety-critical flasher auditable.

### 3. PyPI packaging

The name `razerfw` is unclaimed on PyPI (checked 2026-08-08).

- `pyproject.toml` gains: `license`, `readme`, `authors`, `classifiers`,
  `project.urls` (the GitHub repo), keywords. Version stays `0.1.0` for the
  first release.
- Build: `python -m build` (sdist + wheel). The index YAML is already
  package data. **No firmware blobs are ever in the package** — firmware is
  downloaded from Razer at runtime (constraint 1 unaffected).
- Publish: GitHub Actions **trusted publishing** on a `v*` tag — no
  long-lived API tokens.
- New flag: `razerfw --version`, so bug reports identify the build.

### 4. AUR packaging

`packaging/aur/PKGBUILD`, package name `razerfw`, building from the PyPI
sdist. Unlike pip it can install system integration properly:

- udev rule → `/usr/lib/udev/rules.d/99-razerfw.rules`
- `sysusers.d` snippet creating the `razerfw` group, so the manual
  `groupadd` in the udev rule's comment is unnecessary on Arch.

Verified locally with `makepkg` on the maintainer's CachyOS machine; no
Arch container in CI for now.

### 5. CI

A GitHub Actions workflow (the repo has none today):

- On push/PR: run the full test suite (624 tests, no hardware needed).
  Known caveat, already documented: the oracle test
  (`tests/fetch/test_shipped_index_hashes.py`) skips without
  `~/.cache/razerfw`, so CI green does not include it.
- On push/PR: `python -m build` + `twine check`, so a broken package cannot
  reach a tag.
- On `v*` tag: build and publish to PyPI via trusted publishing.

### 6. README rewrite and safety docs

The current README is stale — it still says flashing "has never been
observed on a real wire", false since 2026-08-08. It becomes the front door
for strangers:

- What razerfw is; honest status: `check` works broadly, flashing is
  wire-proven on exactly one device (Ornata V3 X).
- Install: `pipx install razerfw` / AUR; udev rule for non-Arch users.
- Quickstart: `check`, then the flash walkthrough — dry run first, then
  `sudo razerfw update --confirm-flash`.
- **Safety model section:** what the trust tiers mean; what
  `--allow-untested` actually signs you up for; stated plainly that
  recovery from a *failed* flash has never been exercised on real hardware
  (nothing has ever failed mid-flash).
- Promotion path: a successful-flash report (GitHub issue template asking
  for device, USB ID, versions before/after, and the flash record file)
  can move a device to `community-tested`; `maintainer-verified` requires a
  maintainer's own hardware.

### 7. Explicitly out of scope

- Contributor tooling for adding new devices to the index (updater URL
  discovery, blob extraction verification workflow) — the next milestone
  candidate, not this one.
- Flashing the DeathAdder receiver or the BlackShark — each needs its own
  maintainer decision under constraint 7.
- BLE/Nordic DFU, Airoha RE, fwupd `.cab`/plugin, GUI, distro-official
  packages, artifact signing beyond PyPI defaults.

## Error handling

No new device-facing error paths — this milestone adds no device I/O. The
new failure surfaces are release-time: CI fails a broken build before a tag;
`twine check` catches bad metadata; the trust-pinning test catches an
accidental promotion. `--version` has no failure mode beyond argparse.

## Testing

- TDD for the code-level changes (trust pinning test, `--version`).
- CI as §5; packaging smoke-tested by building in CI on every push.
- PKGBUILD: manual `makepkg` + install + `razerfw check` on CachyOS.
- The existing 624 tests continue to run without hardware.

## Success criteria

1. `pipx install razerfw` on a clean machine → `razerfw check` lists a
   connected Razer device.
2. AUR package installs; udev rule and group work without manual steps
   beyond adding the user to the group.
3. On an Ornata V3 X: `sudo razerfw update` shows a dry run;
   `--confirm-flash` is permitted by the trust gate with no extra flags.
4. On any other indexed device: `update` refuses, naming
   `--allow-untested`.
5. README describes the real, current state of the project.
