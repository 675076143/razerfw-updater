# razerfw

Linux firmware tooling for Razer peripherals.

Razer ships Windows-only firmware updaters, is absent from LVFS/fwupd, and
OpenRazer has no firmware write path. `razerfw` aims to close that gap.

**Status: `check` is usable; flashing is written but not usable.**

`razerfw check` works — it detects Razer devices, reads the running firmware
version, and reports whether it's outdated against a bundled device index. It
also flags a device stranded in bootloader mode. It is strictly read-only and
makes no network requests.

**Do not attempt to flash anything with this yet.** `razerfw update` and
`razerfw recover` are implemented, tested against a simulated device, and
deliberately unproven: every byte they send was reverse-engineered from Razer's
Windows updater and **none of it has ever been observed on a real wire**. They
have not been run against hardware even once, and a failed flash on a Razer
peripheral is not obviously recoverable. They are dry runs by default and write
only behind `--confirm-flash`; that flag guards against a slip, not against the risk.
Treat them as unreleased.

## Install

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

Reading a device's firmware version uses a HID *feature report*, which requires
opening the hidraw node read-write — so even the read-only `check` needs device
access. Grant it with the shipped udev rule:

```bash
sudo groupadd -f razerfw && sudo usermod -aG razerfw "$USER"
sudo cp packaging/udev/99-razerfw.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
# log out and back in for the group change to take effect
```

Without this you'll see `unreadable` rows; you can also run under `sudo` as a
one-off.

## Usage

```bash
razerfw check
```

Illustrative output (a real `CURRENT` version requires the per-device protocol id
to be confirmed against hardware — see `docs/hardware-notes.md`):

```
DEVICE                   USB ID     CURRENT  LATEST  STATUS
-----------------------  ---------  -------  ------  -----------------
Razer BlackShark V3 Pro  1532:0577  2.05     -       no firmware known
```

Exit codes: `0` all current (or nothing to check) · `1` something outdated ·
`2` no devices found · `3` error · `4` a device is unreadable or stranded in
bootloader mode.

Set `RAZERFW_DEBUG=1` to get a full traceback instead of a one-line error, for
bug reports.

## Notes on Razer hardware

- Some devices present **different USB product IDs by connection mode** and switch
  live. The BlackShark V3 Pro is `1532:0576` on its USB cable and `1532:0577` on
  the 2.4 GHz wireless dongle — the same headset. Both are in the index so `check`
  recognises it either way; firmware (a later phase) is flashed over the cable PID.
- `razerfw` talks to `/dev/hidraw*` directly and does **not** depend on OpenRazer.
  If the OpenRazer daemon is running it polls the same device, which can interfere
  with a read; stop it if results look inconsistent.

## Design

See `docs/superpowers/specs/2026-07-24-razer-firmware-updater-design.md` for the
full design, and `docs/hardware-notes.md` for empirical per-device findings.

`razerfw check` is read-only and makes no network requests — the device index
ships with the package.

## Contributing a device

Add an entry to `src/razerfw/index/devices.yaml`. Leave `trust: untested` unless
you have actually flashed the device successfully. A device that presents a
separate wireless/USB PID gets one entry per PID (see the BlackShark V3 Pro).
Never commit firmware blobs.
