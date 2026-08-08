# razerfw First Public Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship razerfw 0.1.0 to PyPI and the AUR so a stranger can install it, run `check`, and flash the one wire-confirmed device (Ornata V3 X) — with every other device refused by the trust gate unless they pass `--allow-untested`.

**Architecture:** No new mechanism. The existing index `trust` field and the existing `--allow-untested` gate already implement the tiered model; this plan promotes the one proven device, adds the release scaffolding (license, metadata, CI, publish workflow, AUR packaging), and rewrites the stale README into the stranger-facing front door.

**Tech Stack:** Python ≥3.11, setuptools, `python -m build` + twine, GitHub Actions with PyPI trusted publishing, Arch PKGBUILD + sysusers.d/udev.

**Spec:** `docs/superpowers/specs/2026-08-08-razerfw-first-release-design.md`

**Commit style (project convention):** imperative subject, body explaining *why*. End every commit body with:

```
Co-Authored-By: Claude Opus 5 (1M context) <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_015LRiF7ZxVyBhUXYEA7BN91
```

---

### Task 1: Promote the Ornata to maintainer-verified (TDD)

The 2026-08-08 flash (`docs/hardware-notes.md`, "The first flash") is exactly the evidence the index header demands. Promotion happens in two places on purpose — the YAML and a pinning test — so a future promotion must be a conscious act in both.

**Files:**
- Modify: `tests/index/test_shipped_index.py` (the `assert entry.trust is Trust.UNTESTED` line inside `test_ornata_v3_x_is_indexed`, near line 154)
- Modify: `src/razerfw/index/devices.yaml` (the `trust: untested` line of the `1532:02a2` entry, near line 151)

- [ ] **Step 1: Update the Ornata assertion and add the pinning test**

In `tests/index/test_shipped_index.py`, inside `test_ornata_v3_x_is_indexed`, change:

```python
    assert entry.trust is Trust.UNTESTED
```

to:

```python
    # Promoted 2026-08-08: the maintainer flashed 2.01.00 successfully and the
    # device read it back (docs/hardware-notes.md, "The first flash").
    assert entry.trust is Trust.MAINTAINER_VERIFIED
```

Then add this new test at the end of the file:

```python
def test_only_the_ornata_is_trusted_above_untested():
    """The default flash path permits exactly the devices with a wire-confirmed
    successful flash. Today that is the Ornata V3 X alone (2026-08-08,
    docs/hardware-notes.md, "The first flash"). Raising any other entry above
    `untested` must be a conscious act here as well as in the YAML: update this
    list with the new USB ID and cite the evidence in the index entry."""
    trusted = [
        d.usb_id
        for d in Index.load(shipped_path()).devices
        if d.trust is not Trust.UNTESTED
    ]
    assert trusted == ["1532:02a2"]
```

(`Index`, `Trust`, and `shipped_path` are already imported at the top of this file.)

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd /home/buga/Dev/razerfw-updater && .venv/bin/python -m pytest tests/index/test_shipped_index.py -v`
Expected: `test_ornata_v3_x_is_indexed` and `test_only_the_ornata_is_trusted_above_untested` both FAIL (trust is still `UNTESTED` in the YAML).

- [ ] **Step 3: Edit the index**

In `src/razerfw/index/devices.yaml`, in the `1532:02a2` entry, change:

```yaml
    trust: untested
```

to:

```yaml
    trust: maintainer-verified  # 2026-08-08: maintainer flashed 2.01.00 and read it
                                # back (docs/hardware-notes.md, "The first flash")
```

- [ ] **Step 4: Run the full suite to verify everything passes**

Run: `.venv/bin/python -m pytest`
Expected: all tests pass. (An existing invariant test asserts that any entry above `untested` lists firmware — the Ornata does, so it stays green.)

- [ ] **Step 5: Commit**

```bash
git add tests/index/test_shipped_index.py src/razerfw/index/devices.yaml
git commit  # subject: "Promote the Ornata V3 X to maintainer-verified"
            # body: cite the 2026-08-08 flash as the evidence, and note the
            # pinning test that makes future promotions a two-place change.
```

---

### Task 2: LICENSE file and pyproject metadata

There is currently no license at all — a release blocker. Decision from the spec: **GPL-2.0-or-later**.

**Files:**
- Create: `LICENSE` (full GPLv2 text)
- Modify: `pyproject.toml` (replace the whole file with the version below)

- [ ] **Step 1: Fetch the canonical GPLv2 text**

```bash
cd /home/buga/Dev/razerfw-updater
curl -sSf -o LICENSE https://www.gnu.org/licenses/gpl-2.0.txt
head -3 LICENSE   # expect: "GNU GENERAL PUBLIC LICENSE / Version 2, June 1991"
```

- [ ] **Step 2: Replace `pyproject.toml` with:**

```toml
[build-system]
requires = ["setuptools>=77"]
build-backend = "setuptools.build_meta"

[project]
name = "razerfw"
version = "0.1.0"
description = "Linux firmware updater for Razer peripherals"
readme = "README.md"
license = "GPL-2.0-or-later"
license-files = ["LICENSE"]
authors = [{ name = "rashidmya", email = "bugasocial@proton.me" }]
requires-python = ">=3.11"
dependencies = ["PyYAML>=6.0"]
keywords = ["razer", "firmware", "updater", "hidraw", "linux"]
classifiers = [
    "Development Status :: 3 - Alpha",
    "Environment :: Console",
    "Intended Audience :: End Users/Desktop",
    "Operating System :: POSIX :: Linux",
    "Programming Language :: Python :: 3",
    "Topic :: System :: Hardware",
]

[project.urls]
Homepage = "https://github.com/rashidmya/openrazer-firmware-updater"
Issues = "https://github.com/rashidmya/openrazer-firmware-updater/issues"

[project.scripts]
razerfw = "razerfw.cli.main:main"

[tool.setuptools.packages.find]
where = ["src"]

[tool.setuptools.package-data]
razerfw = ["index/*.yaml"]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-v"
```

(`license = "<SPDX>"` + `license-files` is PEP 639, hence the `setuptools>=77` bump. Everything below `[project.scripts]` is unchanged from the current file.)

- [ ] **Step 3: Verify the package still builds and metadata is valid**

```bash
.venv/bin/pip install --upgrade build twine
.venv/bin/python -m build
.venv/bin/python -m twine check --strict dist/*
```

Expected: sdist + wheel build; `twine check` reports PASSED for both. Then clean up: `rm -rf dist/`.

- [ ] **Step 4: Verify the wheel does not contain firmware**

```bash
.venv/bin/python -m build --wheel -o /tmp/claude-1000/-home-buga-Dev-openrazer-firmware-updater/105116b3-8f53-4acb-9fa8-720ac4b10b46/scratchpad/dist
python3 -m zipfile -l /tmp/claude-1000/-home-buga-Dev-openrazer-firmware-updater/105116b3-8f53-4acb-9fa8-720ac4b10b46/scratchpad/dist/*.whl | grep -vi -E "\.py|\.yaml|dist-info|/$" || echo OK
```

Expected: `OK` (only code, the index YAML, and metadata — constraint 1 holds by construction, but look anyway).

- [ ] **Step 5: Run the test suite** (`.venv/bin/python -m pytest`) — expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add LICENSE pyproject.toml
git commit  # subject: "License under GPL-2.0-or-later and complete packaging metadata"
            # body: why GPL (OpenRazer/fwupd ecosystem, auditable forks of a
            # safety-critical flasher), and that razerfw is unclaimed on PyPI.
```

---

### Task 3: `razerfw --version` (TDD)

Bug reports from strangers need to identify the build.

**Files:**
- Modify: `tests/cli/test_main.py` (add one test; add `import pytest` at the top — it is not currently imported)
- Modify: `src/razerfw/cli/main.py` (version helper + `--version` argument on the top-level parser, which is built in `main()` near line 376)

- [ ] **Step 1: Write the failing test**

At the top of `tests/cli/test_main.py`, add `import pytest` (above the existing `from pathlib import Path`). Then add:

```python
def test_version_flag_prints_version_and_exits_zero(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert capsys.readouterr().out.startswith("razerfw ")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py::test_version_flag_prints_version_and_exits_zero -v`
Expected: FAIL — argparse errors on the unrecognized `--version` (SystemExit code 2, not 0).

- [ ] **Step 3: Implement**

In `src/razerfw/cli/main.py`, extend the existing `from importlib.resources import files` import area with:

```python
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version
```

Add below the `EXIT_*` constants:

```python
def _version_string() -> str:
    # An uninstalled tree (running from a checkout without `pip install -e .`)
    # has no distribution metadata; say so rather than crash.
    try:
        return f"razerfw {_package_version('razerfw')}"
    except PackageNotFoundError:
        return "razerfw (not installed)"
```

In `main()`, immediately after the top-level parser is constructed (`parser = argparse.ArgumentParser(prog="razerfw", description=__doc__, allow_abbrev=False)`), add:

```python
    parser.add_argument("--version", action="version", version=_version_string())
```

- [ ] **Step 4: Run the test to verify it passes**

Run: `.venv/bin/python -m pytest tests/cli/test_main.py -v`
Expected: all pass, including the new test (the venv has razerfw installed editable, so the metadata branch is the one exercised).

- [ ] **Step 5: Commit**

```bash
git add tests/cli/test_main.py src/razerfw/cli/main.py
git commit  # subject: "Add razerfw --version"
            # body: strangers' bug reports need to identify the build.
```

---

### Task 4: README rewrite

The current README is actively wrong — it says flashing "has never been observed on a real wire" (false since 2026-08-08) and that razerfw "does not depend on OpenRazer" (constraint 6 was revised: reads cooperate via D-Bus/sysfs). Replace it wholesale.

**Files:**
- Modify: `README.md` (full replacement below)

- [ ] **Step 1: Replace `README.md` with:**

```markdown
# razerfw

Linux firmware updater for Razer peripherals.

Razer ships Windows-only firmware updaters, is absent from LVFS/fwupd, and
OpenRazer has no firmware write path. `razerfw` closes that gap: it detects
connected Razer devices, reports whether their firmware is outdated, and — for
devices with a proven flash path — updates them.

**Status:** `check` works broadly. Flashing is implemented end to end and has
been wire-proven on exactly **one** device: the Razer Ornata V3 X keyboard
(`1532:02a2`), flashed successfully on 2026-08-08. Every other device in the
index is `untested` and refused by default.

## Install

From PyPI:

```bash
pipx install razerfw
```

On Arch and derivatives, the AUR package installs the udev rule and the
`razerfw` group automatically:

```bash
# via your AUR helper, e.g.:
paru -S razerfw
sudo usermod -aG razerfw "$USER"   # then log out and back in
```

On other distros, reading a device version needs read-write access to its
hidraw node (HID feature reports require `O_RDWR` even for reads). Either run
under `sudo`, or install the shipped udev rule from the repo:

```bash
sudo groupadd -f razerfw && sudo usermod -aG razerfw "$USER"
sudo curl -sSf -o /etc/udev/rules.d/99-razerfw.rules \
  https://raw.githubusercontent.com/rashidmya/openrazer-firmware-updater/master/packaging/udev/99-razerfw.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
# log out and back in for the group change to take effect
```

Note: keyboards' hidraw nodes are root-only on most distros regardless (no
uaccess ACL), and flashing always requires root.

## Checking firmware

```bash
razerfw check
```

```
DEVICE                   USB ID     CURRENT  LATEST   STATUS
-----------------------  ---------  -------  -------  ---------
Razer Ornata V3 X        1532:02a2  2.01.00  2.01.00  current
```

`check` is strictly read-only and makes no network requests — the device index
ships with the package. Exit codes: `0` all current (or nothing to check) ·
`1` something outdated · `2` no devices found · `3` error · `4` a device is
unreadable or stranded in bootloader mode.

If OpenRazer is installed, `check` reads through it first (D-Bus, then sysfs)
and falls back to talking to the device directly. It works fine without it.

## Flashing

**Read this section before flashing anything.**

`razerfw update` is a dry run by default: it downloads Razer's official
updater, verifies it against a pinned sha256, extracts and verifies the
firmware image, and tells you what it *would* do. Nothing touches the device.

```bash
sudo razerfw update          # dry run — always do this first
sudo razerfw update --confirm-flash
```

A real flash stops the OpenRazer daemon, puts the device in bootloader mode,
erases, programs, verifies, reboots the device, and confirms the new version.
A per-run record is written under `~/.cache/razerfw/` — keep it; it is what a
bug report needs.

### The safety model

Every indexed device carries a trust tier:

| tier | meaning | default |
|---|---|---|
| `maintainer-verified` | a maintainer flashed this exact USB ID successfully | flashable |
| `community-tested` | a user reported a successful flash | flashable |
| `untested` | nobody has flashed this with razerfw | **refused** |

`--allow-untested` overrides the refusal. Understand what it signs you up for:
the flash protocol was reverse-engineered from Razer's Windows updater, and on
an untested device **you are the first person to try it**. A failed flash may
leave the device in bootloader mode; `razerfw recover` exists and has been
proven on a healthy bootloader, but **recovery from a genuinely failed flash
has never been exercised** — nothing has ever failed mid-write. A bricked
device is a real possibility.

Independent structural gates (no flag relaxes these): firmware images are
sha256-verified against the index before any device is touched; devices whose
family has no proven bootloader-entry path are refused regardless of tier; and
`--confirm-flash` is required for any write.

### Getting your device trusted

Flashed your device successfully with `--allow-untested`? Open a
[successful-flash report](https://github.com/rashidmya/openrazer-firmware-updater/issues/new?template=flash-report.yml)
with your `razerfw --version`, the USB ID, versions before/after, and the flash
record from `~/.cache/razerfw/`. That is the evidence for promoting the device
to `community-tested`, which unlocks it for everyone.

## Contributing a device

Add an entry to `src/razerfw/index/devices.yaml`: the device's USB ID, its
family driver, and the vendor updater's URL and sha256. Leave
`trust: untested` — tiers are only raised with flash evidence. A device that
presents separate wireless/USB PIDs gets one entry per PID (see the BlackShark
V3 Pro). **Never commit firmware blobs** — images are downloaded from Razer
and rebuilt locally at runtime, and are never redistributed.

## Troubleshooting

- `unreadable` rows → device access; see Install for the udev rule, or `sudo`.
- `RAZERFW_DEBUG=1` prints a full traceback instead of a one-line error.
- A device stuck showing a `1532:110e`-style bootloader ID → `razerfw check`
  will flag it and print the exact `recover` command.

## Design

Full design: `docs/superpowers/specs/2026-07-24-razer-firmware-updater-design.md`.
Empirical per-device findings: `docs/hardware-notes.md`. License: GPL-2.0-or-later.
```

- [ ] **Step 2: Sanity-check the claims against the code**

Run: `.venv/bin/razerfw --version && .venv/bin/razerfw check; echo "exit: $?"`
Expected: version prints; the table renders (with the Ornata `current` if attached). No claim in the README should contradict what you see.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit  # subject: "Rewrite README for the first public release"
            # body: the old text predated the first flash and claimed the write
            # path had never touched a wire; now it is the stranger-facing
            # front door with an explicit safety model.
```

---

### Task 5: Successful-flash issue template

**Files:**
- Create: `.github/ISSUE_TEMPLATE/flash-report.yml`

- [ ] **Step 1: Create `.github/ISSUE_TEMPLATE/flash-report.yml`:**

```yaml
name: Successful flash report
description: >-
  Report a successful flash so the device's trust tier can be raised to
  community-tested. Only file this if the device works and reads back the
  new version.
title: "[flash report] "
labels: ["flash-report"]
body:
  - type: input
    id: device
    attributes:
      label: Device name
      placeholder: Razer Ornata V3 X
    validations:
      required: true
  - type: input
    id: usb-id
    attributes:
      label: USB ID
      placeholder: "1532:02a2"
    validations:
      required: true
  - type: input
    id: razerfw-version
    attributes:
      label: Output of `razerfw --version`
    validations:
      required: true
  - type: input
    id: version-before
    attributes:
      label: Firmware version before the flash
    validations:
      required: true
  - type: input
    id: version-after
    attributes:
      label: Firmware version after (from `razerfw check`)
    validations:
      required: true
  - type: textarea
    id: record
    attributes:
      label: Flash record
      description: >-
        Paste the flash record razerfw wrote under ~/.cache/razerfw/
        (flash-YYYYMMDD-HHMMSS.md). It contains no personal data — only
        command timings and device replies.
    validations:
      required: true
```

- [ ] **Step 2: Validate the YAML parses**

Run: `.venv/bin/python -c "import yaml; yaml.safe_load(open('.github/ISSUE_TEMPLATE/flash-report.yml')); print('ok')"`
Expected: `ok`

- [ ] **Step 3: Commit**

```bash
git add .github/ISSUE_TEMPLATE/flash-report.yml
git commit  # subject: "Add successful-flash issue template"
            # body: this is the evidence pipeline for community-tested promotions.
```

---

### Task 6: CI workflow (tests + package check)

The repo currently has no CI at all.

**Files:**
- Create: `.github/workflows/ci.yml`

- [ ] **Step 1: Create `.github/workflows/ci.yml`:**

```yaml
name: CI

on:
  push:
    branches: [master]
  pull_request:

jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11", "3.14"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
      - run: pip install -e . pytest
      # NOTE: the blob oracle (tests/fetch/test_shipped_index_hashes.py) skips
      # without ~/.cache/razerfw, so green CI does NOT cover it. Deliberate:
      # it needs Razer's updaters, which are never committed (constraint 1).
      - run: pytest

  package:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.14"
      - run: pip install --upgrade build twine
      - run: python -m build
      - run: twine check --strict dist/*
```

- [ ] **Step 2: Validate the YAML parses**

Run: `.venv/bin/python -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml')); print('ok')"`
Expected: `ok`

- [ ] **Step 3: Rehearse both jobs locally**

```bash
.venv/bin/python -m pytest          # expected: all pass
.venv/bin/python -m build && .venv/bin/python -m twine check --strict dist/* && rm -rf dist/
```

Expected: build + twine both clean.

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/ci.yml
git commit  # subject: "Add CI: test matrix and package check"
            # body: note the oracle-test skip caveat so nobody reads green CI
            # as covering the blob hashes.
```

---

### Task 7: PyPI publish workflow (trusted publishing)

**Files:**
- Create: `.github/workflows/publish.yml`

- [ ] **Step 1: Create `.github/workflows/publish.yml`:**

```yaml
name: Publish to PyPI

on:
  push:
    tags: ["v*"]

jobs:
  publish:
    runs-on: ubuntu-latest
    environment: pypi
    permissions:
      id-token: write   # PyPI trusted publishing (OIDC) — no API tokens
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.14"
      - run: pip install --upgrade build
      - run: python -m build
      - uses: pypa/gh-action-pypi-publish@release/v1
```

- [ ] **Step 2: Validate the YAML parses**

Run: `.venv/bin/python -c "import yaml; yaml.safe_load(open('.github/workflows/publish.yml')); print('ok')"`
Expected: `ok`

- [ ] **Step 3: Commit**

```bash
git add .github/workflows/publish.yml
git commit  # subject: "Add PyPI publish workflow on version tags"
            # body: trusted publishing via OIDC, so no long-lived tokens exist.
```

---

### Task 8: AUR packaging (PKGBUILD + sysusers)

Built from the GitHub tag tarball (not the PyPI sdist) so `packaging/` is in the source tree, letting the package install the udev rule and group properly.

**Files:**
- Create: `packaging/sysusers/razerfw.conf`
- Create: `packaging/aur/PKGBUILD`
- Create: `packaging/aur/.gitignore`

- [ ] **Step 1: Create `packaging/sysusers/razerfw.conf`:**

```
g razerfw -
```

- [ ] **Step 2: Create `packaging/aur/PKGBUILD`:**

```bash
# Maintainer: rashidmya <bugasocial@proton.me>
pkgname=razerfw
pkgver=0.1.0
pkgrel=1
pkgdesc="Linux firmware updater for Razer peripherals"
arch=('any')
url="https://github.com/rashidmya/openrazer-firmware-updater"
license=('GPL-2.0-or-later')
depends=('python' 'python-yaml')
makedepends=('python-build' 'python-installer' 'python-wheel' 'python-setuptools')
source=("$pkgname-$pkgver.tar.gz::$url/archive/refs/tags/v$pkgver.tar.gz")
# Run `updpkgsums` after the v0.1.0 tag exists; 'SKIP' must never be released.
sha256sums=('SKIP')

build() {
  cd "openrazer-firmware-updater-$pkgver"
  python -m build --wheel --no-isolation
}

package() {
  cd "openrazer-firmware-updater-$pkgver"
  python -m installer --destdir="$pkgdir" dist/*.whl
  install -Dm644 packaging/udev/99-razerfw.rules \
    "$pkgdir/usr/lib/udev/rules.d/99-razerfw.rules"
  install -Dm644 packaging/sysusers/razerfw.conf \
    "$pkgdir/usr/lib/sysusers.d/razerfw.conf"
}
```

- [ ] **Step 3: Create `packaging/aur/.gitignore`** (makepkg artifacts must never be committed — constraint 1 adjacency):

```
*.tar.gz
*.tar.zst
pkg/
src/
.SRCINFO
```

- [ ] **Step 4: Lint the PKGBUILD**

Run: `cd packaging/aur && namcap PKGBUILD 2>/dev/null || bash -n PKGBUILD && echo "syntax ok"; cd ../..`
Expected: no errors (`namcap` if installed, else at least a bash syntax check). Full `makepkg` verification happens in Task 9 once the tag exists.

- [ ] **Step 5: Commit**

```bash
git add packaging/sysusers/razerfw.conf packaging/aur/PKGBUILD packaging/aur/.gitignore
git commit  # subject: "Add AUR packaging with udev and sysusers integration"
            # body: why the GitHub tarball (packaging/ isn't in the sdist) and
            # that sha256sums is filled by updpkgsums at release time.
```

---

### Task 9: Release 0.1.0 (partially manual — maintainer at the wheel)

Ordering matters: the PyPI trusted publisher must exist **before** the tag push, or the publish workflow fails.

⚠ **The GitHub repository was renamed to `rashidmya/razerfw-updater` on 2026-08-08**,
after this plan was written. Steps below use the new name; the old name still
appears in this file's earlier quoted code blocks, which record what was
specified rather than what shipped — the committed `pyproject.toml`,
`README.md` and `PKGBUILD` all carry the new URLs. The rename matters most in
Step 3: a trusted publisher registered against the old repository name will not
match the OIDC claim, and the publish job will fail.

**Files:**
- Modify: `packaging/aur/PKGBUILD` (real sha256 after the tag exists)

- [ ] **Step 1: Full local verification**

```bash
.venv/bin/python -m pytest          # expected: all pass (630+ after this plan)
.venv/bin/python -m build && .venv/bin/python -m twine check --strict dist/* && rm -rf dist/
```

- [ ] **Step 2: Push master and confirm CI is green**

```bash
git push origin master
# then: https://github.com/rashidmya/razerfw-updater/actions
```

- [ ] **Step 3 (MANUAL, maintainer): Register the PyPI trusted publisher**

On https://pypi.org → account → Publishing → "Add a new pending publisher":
- PyPI project name: `razerfw`
- Owner: `rashidmya` · Repository: `razerfw-updater`
- Workflow name: `publish.yml` · Environment name: `pypi`

Also create the `pypi` environment in the GitHub repo settings (Settings → Environments → New environment → `pypi`).

- [ ] **Step 4: Tag and push**

```bash
git tag -a v0.1.0 -m "razerfw 0.1.0 — first public release"
git push origin v0.1.0
```

Expected: the publish workflow runs and https://pypi.org/project/razerfw/ appears.

- [ ] **Step 5: Verify a clean install**

```bash
pipx install razerfw && razerfw --version && razerfw check; pipx uninstall razerfw
```

Expected: version `razerfw 0.1.0`; `check` lists connected Razer devices.

- [ ] **Step 6: Finish and dogfood the AUR package**

```bash
cd packaging/aur
updpkgsums                 # fills the real sha256 from the GitHub tag tarball
makepkg -si                # build + install locally on CachyOS
sudo udevadm control --reload-rules && sudo udevadm trigger
razerfw --version && razerfw check
cd ../.. && git add packaging/aur/PKGBUILD
git commit  # subject: "Pin the 0.1.0 tarball hash in the PKGBUILD"
git push origin master
```

- [ ] **Step 7 (MANUAL, maintainer): Publish to the AUR**

Needs an AUR account with an SSH key. From `packaging/aur`:

```bash
git clone ssh://aur@aur.archlinux.org/razerfw.git /tmp/claude-1000/-home-buga-Dev-openrazer-firmware-updater/105116b3-8f53-4acb-9fa8-720ac4b10b46/scratchpad/aur-razerfw
cp PKGBUILD /tmp/claude-1000/-home-buga-Dev-openrazer-firmware-updater/105116b3-8f53-4acb-9fa8-720ac4b10b46/scratchpad/aur-razerfw/
cd /tmp/claude-1000/-home-buga-Dev-openrazer-firmware-updater/105116b3-8f53-4acb-9fa8-720ac4b10b46/scratchpad/aur-razerfw
makepkg --printsrcinfo > .SRCINFO
git add PKGBUILD .SRCINFO && git commit -m "razerfw 0.1.0" && git push
```

- [ ] **Step 8: Update CLAUDE.md's Current state**

Record: 0.1.0 released to PyPI and AUR; Ornata promoted to `maintainer-verified` with the pinning test; README rewritten; the "no queued implementation work" sentence replaced by the actual next candidates (contributor tooling; receiver/BlackShark decisions under constraint 7). Commit.

---

## Success criteria (from the spec)

1. `pipx install razerfw` on a clean machine → `razerfw check` lists a connected Razer device.
2. AUR package installs; udev rule + group work without manual `groupadd`.
3. Ornata V3 X: `sudo razerfw update` dry-runs; `--confirm-flash` is permitted by the trust gate with no extra flags.
4. Any other indexed device: `update` refuses, naming `--allow-untested`.
5. README describes the real, current state of the project.
