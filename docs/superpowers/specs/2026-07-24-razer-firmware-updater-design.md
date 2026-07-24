# razerfw — Linux Firmware Updater for Razer Devices

**Date:** 2026-07-24
**Status:** Approved design, ready for implementation planning

## Problem

Razer peripherals cannot have their firmware updated from Linux. There is no
supported path and no community tool that fills the gap:

- **Razer ships Windows-only updaters.** Firmware is distributed as per-model
  `Firmware Updater.exe` files behind individual support pages. There is no
  Linux build and no machine-readable feed.
- **fwupd/LVFS does not cover Razer.** fwupd supports 200+ vendors; Razer is not
  among them. A request for Razer to join LVFS was posted to Razer Insider in
  November 2024 and received no reply. Locally, `fwupdmgr get-devices` reports
  zero Razer devices.
- **OpenRazer is out of scope.** It exposes a read-only `firmware_version` sysfs
  attribute but has no write path, and firmware flashing is not on its roadmap.
  Its remit is lighting, DPI, and macros.
- **No native flasher exists.** The only community updater projects found are
  Windows/C#: `kleborgn/ViperV2ProFWU` and
  `ProbablyXS/razer-kiyo-pro-firmware-updater-fix`.

The only method that works today is running the Windows updater in a VM with USB
passthrough — with the caveat that the device re-enumerates as
`1532:110D "Razer Bootloader"` mid-update, so passthrough must follow the
physical port (`usb-host,hostbus=N,hostport=P`) or an entire USB controller must
be handed over via VFIO. Passthrough by VID:PID breaks the update halfway.

## Goals

Build **`razerfw`**: a reusable Linux tool that detects connected Razer devices,
reports whether their firmware is outdated, and flashes updates.

- Reusable across device families, not a single-device script.
- CLI first; GUI later.
- Firmware sourced from Razer's official downloads at runtime, never
  redistributed.
- Safe by default. This tool can brick hardware; the safety gates are the
  product.

### Non-goals

- Replacing OpenRazer. `razerfw` does not manage lighting, DPI, or macros.
- Supporting Razer laptops/BIOS, phones, or the Kiyo Pro webcam (UVC, a
  different mechanism).
- Any unattended or background operation.

## Development context

The only Razer hardware available for development is a **Razer BlackShark V3 Pro
USB (`1532:0576`)** — a wireless headset:

- Composite device: interfaces 0–4 are USB Audio Class, interface 5 is HID with
  64-byte reports. Interface 5 is the control channel.
- Currently bound to OpenRazer's `razerkraken` driver at `/dev/hidraw6`.
- Wireless headsets typically carry two firmware images (headset + dongle),
  flashed in sequence.
- It is the developer's daily-driver audio device. There is no sacrificial test
  unit.

Razer publishes a BlackShark V3 firmware updater (RZ04-05410x), so an official
binary exists to reverse.

**Consequence for the design:** almost everything must be developable and
testable without writing to the device.

## Approach

A standalone Python package with a deliberate seam for a future fwupd plugin.

Considered and rejected:

- **fwupd plugin in C from the start.** Would provide `fwupdmgr`, GNOME
  Software/KDE Discover, caching, and an upstream path for free. Rejected as a
  starting point for two reasons: the edit-rebuild-reinstall-restart-daemon loop
  is slowest exactly where iteration matters most (protocol reverse
  engineering), and fwupd expects signed `.cab` archives, which conflicts with
  runtime extraction of Razer's `.exe`. Remains the correct **phase 4**
  destination once the protocol is proven for several device families.
- **Wine wrapper around Razer's updater.** Community reports are consistent that
  Wine cannot do the raw USB passthrough these updaters require. It would also
  create a permanent dependency on a closed binary and produce no reusable
  knowledge.

Python is chosen over Rust for the reverse-engineering iteration loop (REPL
against real hardware) and for ecosystem alignment with OpenRazer.

## Architecture

```
razerfw/
├── transport/        byte-level device I/O — knows nothing about firmware
│   ├── hidraw.py       open /dev/hidrawN, feature report get/set
│   ├── report.py       Razer 90-byte report framing, checksum, transaction IDs
│   └── bootloader.py   find devices sitting in bootloader mode (shifted PID)
├── drivers/          one module per device family — the reusability seam
│   ├── base.py         RazerDriver ABC
│   ├── kraken.py       headsets (BlackShark V3 Pro = first driver)
│   └── registry.py     USB PID → driver class
├── index/            what firmware exists, for which device
│   ├── devices.yaml    the community-maintained index
│   └── resolver.py     detected device → index entry
├── fetch/            getting an actual firmware image
│   ├── download.py     fetch official .exe, verify sha256, cache
│   └── extract.py      SFX unpack (7z/innoextract) → locate + verify blob
├── core/             orchestration
│   ├── device.py       DetectedDevice model
│   └── session.py      detect → resolve → fetch → flash pipeline
└── cli/main.py       check / update / extract / recover
```

### Commands

| Command | Purpose | Touches device |
|---|---|---|
| `razerfw check` | List devices, current vs latest firmware | read-only |
| `razerfw update <selector>` | Flash a device | **write** |
| `razerfw extract <selector>` | Download + unpack firmware blob, no device I/O | no |
| `razerfw recover <selector>` | Re-drive a flash on a bootloader-mode device | **write** |

**Device selector.** Commands accept either a USB ID (`1532:0576`) or a hidraw
path (`/dev/hidraw6`). If exactly one Razer device is present the selector may be
omitted; if more than one is present it is required, and an ambiguous selector is
an error rather than a guess.

### The driver interface

This is the reusability seam. Everything outside `drivers/` is generic.

```python
class RazerDriver(ABC):
    def read_version(self) -> Version: ...
    def enter_bootloader(self) -> None: ...
    def flash(self, image: bytes, progress: Callable) -> None: ...
    def verify(self, image: bytes) -> bool: ...
    def reset(self) -> None: ...
```

Adding a device family is one new driver module, one index entry, and one line
registering the driver in `drivers/registry.py`'s `_DRIVERS` map. Nothing in
`resolver.py` or `session.py` changes — they are driver-agnostic and keyed by the
`driver:` string. (A future refactor could auto-discover drivers via
`__init_subclass__` or entry points and drop the registry edit, making it
literally "module + index entry".)

### Key decisions

**OpenRazer cooperation (revised 2026-07-24).** The original design avoided any
OpenRazer dependency and read every device directly over `/dev/hidraw*`. Real
hardware forced a revision: the Kraken/BlackShark family does not use the standard
firmware-read report at all (it uses a custom `razer_kraken_request_report`), so a
direct standard-protocol read returns `status 0x00`. Rather than reverse-engineer
every family's protocol, `razerfw` now *cooperates* with OpenRazer, which has
already solved them:

- **Reads (`check`)** try OpenRazer first — its D-Bus API (`org.razer` →
  `getFirmware`), then its kernel `firmware_version` sysfs node — and fall back to
  a direct hidraw read for families whose protocol we've implemented and where
  OpenRazer is absent. OpenRazer is an *optional* dependency: the tool degrades to
  direct hidraw when it isn't present, and never requires it to read a device we
  can talk to directly.

**OpenRazer is an active hazard during flashing — which we now manage.** Its
`razerkraken` driver is bound to the test headset and its daemon polls the device.
A poll landing mid-flash could corrupt the write. `update` (phase 2/3) therefore
**stops the OpenRazer daemon, flashes with exclusive access, then restarts it** —
automated daemon lifecycle management rather than a bare refusal to run.

**Privileges via udev rule, not sudo.** Ship a rule granting a `razerfw` group
write access to Razer hidraw nodes. `check` is read-only. (Reading firmware via
OpenRazer's D-Bus needs no elevation at all; the sysfs fallback needs `openrazer`
group membership.)

**Privileges via udev rule, not sudo.** Ship a rule granting a `razerfw` group
write access to Razer hidraw nodes. `check` is fully read-only.

**No daemon.** `razerfw` is a one-shot CLI.

## Data flow

### `razerfw check` — read-only, safe

```
scan /sys/class/hidraw + USB for VID 0x1532
  → registry: PID → driver
  → driver.read_version() over hidraw
  → index lookup: latest version, URL, checksums
  → table: device | current | latest | status
```

Status is one of: `up-to-date`, `outdated`, `unknown device`, `no index entry`,
or `IN BOOTLOADER`. The last is surfaced prominently — a device stranded by a
failed flash is when the tool is most needed.

### `razerfw update <selector>`

```
check pipeline
  → preflight gates (see Safety)
  → download official .exe → verify sha256 → cache in ~/.cache/razerfw
  → extract SFX → locate blob → verify blob sha256
  → CONFIRM with user: "1.02.00 → 1.04.00, this can brick your device"
  → driver.enter_bootloader() → await re-enumeration → flash() → verify() → reset()
  → re-read version, report result
```

### `razerfw extract`

Downloads and extracts a firmware blob without touching the device. This covers
most of the reverse-engineering loop at zero risk.

### `razerfw recover`

Re-drives a flash against a device found in bootloader mode.

## Metadata index

A single schema-validated YAML file, community-maintained:

```yaml
schema_version: 1
devices:
  - name: "Razer BlackShark V3 Pro"
    usb_id: "1532:0576"
    driver: kraken
    trust: untested            # untested | community-tested | maintainer-verified
    bootloader_usb_id: null    # discovered during RE
    notes: "Wireless headset; flash over USB only"
    firmware:
      - version: "1.04.00"
        url: "https://dl.razerzone.com/.../FirmwareUpdater.exe"
        sha256: "…"            # of the .exe as Razer ships it
        blobs:                 # wireless devices commonly ship two images
          - role: headset
            path: "Resources/headset.bin"   # path inside extracted SFX
            sha256: "…"
          - role: dongle
            path: "Resources/dongle.bin"
            sha256: "…"
```

**`trust` is an enum, not a boolean.** A reusable tool will inevitably carry
entries for hardware no maintainer owns. `untested` entries refuse to flash
without `--allow-untested`.

**Multi-blob is modelled from day one.** The first target device is exactly the
case that breaks a single-image assumption; dongle and headset firmware are
separate and order-dependent.

The index format is designed so it can later emit fwupd `.cab` files without
restructuring.

**Distribution.** `devices.yaml` ships inside the installed package. The tool
does **not** fetch or self-update the index over the network — updating the index
means updating `razerfw`. This keeps the trust boundary at package install time
and means `check` performs no network I/O at all. A future `--index <path>`
override supports local development.

**Version comparison.** Razer version strings are dotted numeric
(e.g. `1.02.00`). Comparison splits on `.` and compares component-wise as
integers, with missing components treated as zero. Any version string that fails
to parse is reported as `unknown` rather than guessed at — a comparison failure
must never present itself as "up to date".

## Safety

| Gate | Behavior |
|---|---|
| OpenRazer daemon running / driver bound | Hard block; instructs user to stop + unbind |
| Wireless device not on USB cable | Hard block (devices with a wireless link only) |
| Battery < 50% | Hard block (only where the driver can read a battery level) |
| `.exe` or blob checksum mismatch | Hard block — no override flag exists |
| `trust: untested` | Requires explicit `--allow-untested` |
| Concurrent razerfw process | Lockfile refusal |
| Final confirmation | Interactive; prints version delta and brick warning |

Non-negotiable properties:

- **No auto-update and no background service.** Ever.
- **No flag that skips checksum verification.**
- **Never write a blob whose sha256 is absent from the index.**

### Recovery

An interrupted flash leaves the device in bootloader mode, which is also the
flashing state, so it is usually recoverable. `check` surfaces `IN BOOTLOADER`
and `razerfw recover` re-drives the flash. Every attempt is logged to
`~/.local/state/razerfw/flash.log` with byte counts and outcome. Documented last
resort remains the Windows updater in a VM with port-based USB passthrough.

## Reverse-engineering method

Ground truth comes from two sources, used together:

1. **Static.** Unpack the SFX (`7z x`), identify managed vs native
   (`file`/CLI header). Razer's updaters are commonly .NET/C# WinForms —
   `ViperV2ProFWU` confirms `.cs`, `.resx`, and a `CustomerFirmwareUpdater`
   folder. Decompile with `ilspycmd` to read the flashing state machine directly.
   Native binaries fall back to Ghidra.
2. **Dynamic.** Run the official updater in a Windows VM with USB passthrough
   while capturing on the **host** with `usbmon` + `tshark`. Host-side capture
   observes every packet the guest sends.

Static decompilation explains *why*; the capture proves *what*. Both are
required before writing to hardware.

`dotnet` and `dfu-util` are not currently installed and will be needed.

**Open question to resolve early:** whether the Razer bootloader presents a
standard USB DFU interface (class `0xFE`, subclass `0x01`) or a proprietary HID
protocol. `lsusb -v` against a device in bootloader mode answers this. If DFU,
the flashing layer shrinks dramatically.

## Testing

Flashing cannot run in CI. The validation method produces the test oracle for
free.

- **Pure unit tests** — report framing and checksums, index schema validation,
  version comparison, SFX extraction against a fixture archive, blob
  verification. The majority of the codebase, tested with zero hardware.
- **Golden-trace replay** — the usbmon/tshark capture of Razer's official updater
  becomes a fixture. A `ReplayTransport` feeds recorded device responses to the
  driver and asserts our outbound bytes match the official updater's, packet for
  packet. This turns the RE artifact into a regression test and is how confidence
  is earned before touching hardware.
- **Emulator** — evaluate `meeuw/razer-emulator` as a target so `check` can be
  exercised end-to-end without hardware.
- **Hardware checklist** — a documented manual procedure. Successful completion
  is what promotes a device's `trust` tier, keeping the index's claims tied to
  evidence.

CI runs everything except the hardware checklist.

## Legal

The tool downloads Razer's official updater at runtime and extracts firmware
locally. Firmware blobs are **never** committed to the repository or
redistributed. Reverse engineering for interoperability is the basis for the
protocol work. This keeps distro packaging and eventual fwupd upstreaming viable.

## Phasing

1. **`check`** — `transport`, `index`, `core`, `drivers.read_version()`, and the
   `check` command. Read-only, zero risk, immediately useful. Flashing methods on
   `RazerDriver` exist but raise `NotImplementedError`.
2. **RE loop** — `fetch` + the `extract` command, decompilation, VM capture,
   golden traces. Still no writes to hardware.
3. **Flashing** — `update` and `recover`, safety gates, BlackShark V3 Pro as the
   first driver with a flash implementation.
4. **Later** — GUI, fwupd `.cab` export / plugin.

**Scope of the first implementation plan: phase 1 only.** Phases 2–4 each get
their own plan, because phase 2's findings will change phase 3's design in ways
that cannot be specified up front.

## References

- OpenRazer — https://github.com/openrazer/openrazer
- OpenRazer USB protocol RE wiki —
  https://github.com/openrazer/openrazer/wiki/Reverse-Engineering-USB-Protocol
- fwupd / LVFS — https://fwupd.org/
- Razer Insider LVFS request (unanswered, Nov 2024) —
  https://insider.razer.com/razer-support-45/support-for-the-linux-vendor-firmware-service-70097
- "Razer doesn't care about Linux" —
  https://blogs.gnome.org/hughsie/2018/02/11/razer-doesnt-care-about-linux/
- Razer Bootloader `1532:110D` — https://devicehunt.com/view/type/usb/vendor/1532/device/110D
- `kleborgn/ViperV2ProFWU` — https://github.com/kleborgn/ViperV2ProFWU
- Razer firmware updater downloads —
  https://mysupport.razer.com/app/answers/detail/a_id/4166/
