# Hardware notes

Empirical findings from real devices. Update when new hardware is tested.

## Razer BlackShark V3 Pro

Presents two USB product IDs for the same physical headset, switching live with
connection mode:

- `1532:0576` — "BlackShark V3 Pro USB", USB-cable mode. **Flash target.**
- `1532:0577` — "BlackShark V3 Pro", 2.4 GHz wireless dongle mode.

- hidraw node: typically `/dev/hidraw6` (varies with re-enumeration).
- Interfaces 0–4: USB Audio Class. Interface 5: HID control channel.
- OpenRazer binds `razerkraken` to this device.

### Transaction ID

Probed with `tools/probe_transaction_id.py` on 2026-07-24.

**PID probed:** 1532:0577 (wireless dongle mode, what was connected)
**hidraw node:** /dev/hidraw6

| Candidate | Result |
|---|---|
| 0x1F | `DriverError: device returned status 0x00, expected 0x02` |
| 0xFF | `DriverError: device returned status 0x00, expected 0x02` |
| 0x3F | `DriverError: device returned status 0x00, expected 0x02` |
| 0x08 | `DriverError: device returned status 0x00, expected 0x02` |

**Confirmed transaction ID:** none — the standard protocol is the wrong protocol
for this device (see below).
**Firmware version read (direct hidraw):** not achievable with the standard
protocol.
**Firmware version read (OpenRazer sysfs):** **`v1.0`** — confirmed 2026-07-24 via
`sudo cat .../firmware_version` and `sudo razerfw check`, which printed
`1532:0577  1.0  -  no firmware known`. This is the first end-to-end read of the
headset's firmware through the tool, via OpenRazer cooperation.

Note: the sysfs node is `root:root` `0440` on this machine, so the read needed
`sudo`. OpenRazer normally chowns its attributes to the `openrazer` group; that
did not happen here (possibly the wireless bind/unbind flapping). A follow-up
could ship a udev rule granting our group read on Razer `firmware_version`
attributes so `check` needs no elevation.

> **Superseded — see "Phase 2 findings (2026-07-24) → Read path" below.** The
> node became group-readable on this machine; `razerfw check` reads `1.0`
> unprivileged and needs no `sudo`.

### Why the standard-protocol probe failed

Consistent `status 0x00` across every transaction ID (with a *valid checksum* —
otherwise it would be a checksum error) means the device echoed back an
unprocessed buffer: it never understood the request. The cause is not the
transaction ID — it is the whole report format.

The **Kraken / BlackShark family does not use the standard 90-byte
`command_class 0x00 / command 0x81` report.** OpenRazer's `razerkraken_driver.c`
reads firmware with a **custom `razer_kraken_request_report`**: report id `0x04`,
destination `0x20`, address `0x0030`, length `0x02`, **25 ms delay** after the
SET_REPORT before reading, and the value is displayed as `"v%x.%x"` (hex).

Consequences:
- Our `KrakenDriver` currently implements the *standard* protocol and therefore
  cannot read this device directly. It is effectively a "standard-protocol
  reader", misnamed; it would work for a device family that does speak the
  standard firmware command, but not for actual Kraken devices.
- Reading the BlackShark's firmware directly requires implementing the
  `razer_kraken_request_report` protocol above — deferred. Meanwhile the tool
  reads firmware via **OpenRazer cooperation** (D-Bus `getFirmware`, or the
  `firmware_version` sysfs node the `razerkraken` kernel driver populates). See
  CLAUDE.md constraint 6.

> **Both consequences are superseded (phase 2) — see
> `src/razerfw/drivers/kraken.py`.** `KrakenDriver` implements the real
> `razer_kraken_request_report` protocol described above, so it is no longer a
> misnamed standard-protocol reader (that role is now `drivers/standard.py`), and
> the direct read is no longer deferred. The *diagnosis* above — why the standard
> protocol returns `status 0x00` here — is still current. What the direct read
> hits on this machine instead is driver contention; see "Phase 2 findings →
> Direct Kraken read" below.

### OpenRazer state on the test machine (2026-07-24)

- Kernel `razerkraken` (3.12.1) is bound and *has* read the firmware
  (`.../0003:1532:0577.001A/firmware_version` exists, `0440` root-gated).
- OpenRazer **daemon** (3.12.1) is running but `razer.devices.getDevices()`
  returns `[]` — the wireless headset is rapidly bind/unbind flapping in the
  daemon log and never stably registers, so the clean D-Bus `getFirmware` route
  is not usable in this state. A daemon restart, or switching to the USB cable
  (`0576`, stabler), may make it register. The sysfs route works with `openrazer`
  group membership.

### Bootloader

Unknown. Requires observing the device in bootloader mode (`lsusb -v`) to
determine its PID and whether it presents a standard USB DFU interface
(class 0xFE, subclass 0x01). See CLAUDE.md open questions.

> **Superseded 2026-08-09 — there is no bootloader mode to observe.** Static RE
> of the vendor's flash path found **no bootloader-entry command and no second
> PID**: the device is flashed over its normal VID/PID in its normal mode, and
> the master spec's guessed `1532:110D` is unsupported by anything in the
> vendor's binaries. `bootloader_usb_id` stays `null` — not "until we see it",
> but because there is nothing to see. Confirmed as an absence; see "BlackShark
> V3 Pro — flash protocol (static RE)" below.

## Phase 2 findings (2026-07-24)

All confirmed on the BlackShark V3 Pro, daemon **active**, device on the wireless
dongle (`1532:0577`) at `/dev/hidraw6`.

### Read path (three-source cascade)

- **`razerfw check` reads firmware `1.0` unprivileged** (no sudo). D-Bus returned
  `None` and the direct read timed out, so the value came from the **sysfs**
  source — the `firmware_version` node is now group-readable on this machine (it
  was root-gated in phase 1). End-to-end validation of the constraint-6 cascade.
- **D-Bus `getFirmware`: `None`** even with the daemon active — the flapping
  wireless headset still isn't registered over D-Bus (`getDevices` empty). The
  source degrades gracefully to `None` as designed; unprivileged D-Bus reads
  remain unvalidated on this machine.
- **Direct Kraken read: TIMED OUT** (`DriverError: no input report from
  /dev/hidraw6 within 1.0s`). The request output report is sent, but no response
  input report reaches our passive hidraw `read()` — almost certainly the bound
  `razerkraken` kernel driver (and/or the polling daemon) consumes it first. The
  `razer_kraken_request_report` framing/driver logic is correct and unit-tested;
  only the on-hardware round-trip is blocked by driver contention. It is the
  cascade's last-resort source, so this causes no regression. See
  `docs/known-issues.md`.

### Battery

`charge_level` is a **0–255** raw value (per OpenRazer's client convention, and
confirmed by the maintainer). `battery_from_sysfs` scales it `round(raw/255*100)`.
A live sample read `22` with `charge_status = -1` in wireless mode — battery
reporting looks unreliable while on the dongle (possibly stale during a flap).

### Updater / firmware (RE)

Razer's official BlackShark V3 Pro updater (**v1.3.3_r1**, an Airoha-chipset .NET
app) was located, downloaded, and decompiled. Latest firmware is **v1.3.3**; the
device reads `1.0` → outdated. Full findings, hashes, and the flash-architecture
notes are in `docs/re/blackshark-v3-updater.md`. That document covers the .NET
orchestration; the **on-wire protocol underneath it is now reversed too** — see
the section immediately below.

## Razer BlackShark V3 Pro — flash protocol (static RE, 2026-08-09)

⚠ **Do not attempt a capture-less flash of this headset today.** That is the
feasibility verdict of `docs/re/airoha-flash-protocol.md`, *Feasibility verdict
— not yet* (the section immediately after that document's status table). It is
**not** a "no": nothing found says a Linux flash of this device is impossible,
or even far away, and the protocol is specified end to end. It rests on two
facts that no further reading removes — **verification is device-side only**
(`0x1C01` is a self-check whose entire verdict is one status byte; no hash or
CRC crosses the wire after the write, so a device reporting pass on a bad flash
is indistinguishable from one reporting pass on a good one) and **an interrupted
flash is terminal** on the only unit there is. ⚠ Everything below is **specified
and validated against nothing**: no capture, no hardware, no device I/O.

The shape of it. The wire protocol is Airoha **RACE** carried over HID with
**report id `0x06`** in 62-byte reports, driven by `SET_REPORT`/`GET_REPORT` on
**EP0** — ⚠ *not* a hidraw `write()`, which takes the interrupt path instead and
is not the same transfer. There is **no bootloader-entry command, no reset
command and no PID transition**: the session is opened inside the running
firmware, and — *inferred*, not confirmed — the device reboots itself after
commit and re-enumerates on the same VID/PID, the host only waiting. ⚠ **"No
reset command" is a statement about the RACE opcode book, and the host does
issue one reset:** after a *successful headset commit only*, the updater calls
`AirohaCommandLib.dll!ResetDevice(VID, PID)` once. What that does on the wire has
never been read, and it is **not** a bootloader escape and **not** a recovery
path — it cannot rescue a device stranded mid-flash and must not be ported as
though it could. How long the reboot takes is unknown and unknowable without
hardware (Gap 9); the vendor's 40 s is a UI prompt, not a protocol bound. The
2.4 GHz relay premise is **refuted**, not merely unresolved — the three images do
not flow over one connection: the dongle (`1532:0577`) is flashed as its own USB
device with `donglefw.bin`, and the headset (`1532:0576`) over **its own USB
connection** with two images (master as *agent*, then slave as *partner*, never
interleaved); the vendor's own wizard tells the user to connect each in turn.
Erase is `0x0404` with a **4096-byte** granule at absolute addresses, one command
per block. Write is `0x0402` in **256-byte pages**, each page carrying a
**CRC8** — poly `0x31`, init `0x00`, refin false, ⚠ **refout true**, xorout
`0x00`; check("123456789") = `0x45`. ⚠ **`0x1C08` opens the FOTA session *before*
the inquiry**, not after: the vendor never inquires without opening first, and
that ordering is the one an implementer is most likely to get backwards.

The full document carries the byte-for-byte frame, all 23 opcodes, both session
orders task-for-task, an end-to-end reconstruction, a 34-row gap ledger (12
resolved, 3 narrowed, 17 open, 2 blocked), and a **read-only ladder** of four
commands that could confirm the frame, the geometry and the image reproduction on
real silicon without writing anything. razerfw cannot run even that today: it has
no RACE framing, and `transport/usbfs.py` is hardcoded to Feature type, report id
`0x00` and 90-byte reports (see the Ornata section below).

## Razer DeathAdder V2 X HyperSpeed (2026-08-06)

The project's first **dedicated test device** — not a daily driver. `1532:009c`
is the **2.4 GHz HyperSpeed receiver**: the mouse itself is AA-powered and has no
USB port, so the dongle is what enumerates.

| Property | Value |
|---|---|
| USB ID | `1532:009c` (receiver). Razer's updater also names `009D`, which is **not a USB PID at all**: it is the *mouse's* BLE PnP product id, paired with vendor `068E`, not Razer's `1532`. It never appears on USB and must not be indexed as a USB ID — see `docs/re/deathadder-v2-x-updater.md` |
| HID interfaces | five; control channel is `0003:1532:009C.000F` → `/dev/hidraw6` |
| Control-node identification | its report descriptor declares a 90-byte vendor Feature item; the other four declare 63-byte or generic-desktop reports |
| Access | `/dev/hidraw6` opens **read-write unprivileged** via a uaccess ACL — no sudo, no udev rule needed on this machine |
| Kernel driver | OpenRazer `razermouse` (3.12.1), bound |
| Protocol | standard 90-byte report, **transaction id `0x1f`** |
| Inter-report wait | 31 ms (`RAZER_NEW_MOUSE_RECEIVER_WAIT_*`); OpenRazer has four tiers — 600 µs, 31 ms, 59.9 ms (Viper), 400 ms (Atheris) |
| Vendor updater | v1.02.00_r2 (2025-07-09), covers `009C`+`009D` |

### Read-path validation — all three cascade sources agree (2026-08-06)

The first device on which **every** constraint-6 source works. The BlackShark
fails two of the three, so the cascade had never been fully exercised before.

| Source | Result |
|---|---|
| OpenRazer D-Bus `getFirmware` | **`1.0`** — and it *registers*, unlike the flapping BlackShark |
| OpenRazer sysfs `firmware_version` | **`1.0`**, readable unprivileged |
| Direct hidraw (`StandardDriver`, tid `0x1f`) | **`1.0`** |

Re-confirmed **2026-08-07** with the completed index entry, giving the first
end-to-end `check` on this family — control node descriptor-**verified**
(`control_verified: True`), all three sources `1.0`:

```
DEVICE                                  USB ID     CURRENT  LATEST   STATUS
Razer Razer DeathAdder V2 X HyperSpeed  1532:009c  1.0      1.02.00  outdated
```

Exit code `1` is `EXIT_OUTDATED`, the documented contract — not a failure.
Whether `1.0` and `1.02.00` are the same version *field* is still unproven; see
`docs/known-issues.md`. Between the two runs the mouse fell asleep and every
source failed with status `0x04` — also in known-issues.

The direct read succeeds **with the `razermouse` kernel driver bound and the
daemon running**. This is the opposite of the BlackShark's behaviour, and the
reason is the report type, not the device: the standard protocol is a
`SET_FEATURE`/`GET_FEATURE` pair, which is request/response and cannot be
consumed by another reader, whereas the Kraken protocol's response is an *input*
report that the bound kernel driver drains first (see `docs/known-issues.md`).

⚠ **`systemctl --user stop openrazer-daemon` does not test OpenRazer absence.**
`org.razer` is D-Bus-activatable, so the next `getFirmware` call simply restarts
the daemon — a "stopped daemon" run still returned `1.0` over D-Bus. A genuine
OpenRazer-absent test would have to unbind the kernel driver, which was not done.
What *is* established: the direct hidraw read does not depend on the daemon.

### Detection caveat: verified vs guessed control node

`detect_devices` sets `DetectedDevice.control_verified` only when a node's report
descriptor actually declares the 90-byte control report. **Kraken-family devices
can never match** — their protocol uses a 37-byte output report and declares no
such Feature item — so a BlackShark always resolves via the lowest-numbered-node
fallback with `control_verified is False`. That is expected, not a regression.

*(That Kraken claim is reasoned from the protocol, not observed: the headset was
not attached during this checkpoint. Confirm when it next is.)*

No write path may treat a fallback node as a control interface.

### Bootloader

Unknown, and **deliberately not probed**. Entering bootloader mode is
irreversible without a working flasher, and with no Windows machine there is no
vendor updater to re-drive a stranded device. See the phase-3a′ spec.

### Version-command probe (2026-08-07, read-only, maintainer-authorised)

Sent both version commands to `/dev/hidraw6` directly. Both answered
`status 0x02`. **No write, no bootloader entry** (constraint 7).

| command | `data_size` | tid | reply `args[0..7]` |
|---|---|---|---|
| `0x81` (OpenRazer's) | 2 | `0x1f` | `01 00 …` |
| `0x93` (updater's `GetFWVersion`) | 8 | `0x00` | `01 00 07 00 00 00 00 00` |
| `0x93` again | 8 | `0x1f` | `01 00 07 00 00 00 00 00` |

Results:

- **The receiver's firmware is `1.00.07`.** The shared bytes (`01 00`) are
  identical across both commands, so OpenRazer's 2-byte read is the updater's
  3-byte version with the patch byte dropped — **the same field**. The
  version-scheme question for this device is closed; see `docs/known-issues.md`.
- The second triple reads `0.00.00`, matching the RE's finding that
  `IsUpdateFlash()` is False here and only the nxp triple is used.
- **The transaction id made no difference** to `0x93`. This firmware appears not
  to validate it. Read-command evidence only — it does not settle whether `0x04`
  behaves the same way — but if the tid is ignored generally, the margin between
  a routine `device_mode` write and irreversible bootloader entry is the **mode
  byte alone**. Constraint 7 gets stricter on this evidence, not looser.

### BLE read path to the *mouse* (2026-08-07, read-only)

The mouse was switched to Bluetooth mode by the maintainer and is bonded to this
host. Everything below is **read-only**: passive GATT reads plus one `GET_FWVER`
command frame. `ENTER_BL` was never sent (constraint 7).

`C5:71:C9:95:30:9E` — "DA V2 X".

**Confirmed on hardware, upgrading inferences from the static RE:**

- **PnP ID (`0x2a50`) reads `02 8E 06 9D 00 01 00`** → vendor-id-source USB,
  **vendor `068E`, product `009D`**, version `0001`. The RE's claim that `009D`
  is a *Bluetooth* PnP id under vendor `068E` — not a Razer USB PID — is now
  observed, not inferred. Manufacturer string (`0x2a29`) is `"Razer"`.
- **Razer's proprietary service is reachable from BlueZ**:
  `52401523-f97c-7f90-0e7f-6c6f4e36db1c`, with `…1524` (write), `…1525`
  (read/notify) and **`…1526` (read/notify)** — the third characteristic is not
  mentioned in the RE and its purpose is unknown.
- `0000FE59` (Nordic DFU) is **absent in application mode**, as expected — it
  appears only in the bootloader.

**The mouse's own firmware version is `1.00.07`** — the first time razerfw has
read the mouse rather than the receiver. Method: subscribe to notifications on
`…1525`, write `00 00 00 00 00 81 00 00` to `…1524`, take the reply whose bytes
satisfy Razer's own guard (`a[0] >= 1 && a[7] == 0x02`):

```
01 00 07 00 00 00 00 02  d1 e6 c5 b7 8d 60 e7 09 17 ac c9 2c
^^ ^^ ^^              ^^
1  00 07          success
```

⚠ **The guard is load-bearing.** Several transient notifications arrive on the
same characteristic with `a[7]` of `0x01` or `0x03` and partial payloads
(`00 04 00 …`, `01 00 00 …`). Taking the first notification, or a plain
`ReadValue` of the characteristic, yields a **wrong** version — `0.04.00` in one
observed case. A port must subscribe and filter, not read.

Bytes `[8..19]` were constant across every reply (`d1 e6 c5 b7 …`); purpose
unknown.

**So both halves of this product are on `1.00.07` against a `1.02.00` target** —
the receiver (read over USB HID, `0x93`) and the mouse (read over BLE GATT).

## Razer Ornata V3 X (2026-08-07)

`1532:02a2`, a wired membrane keyboard. The project's third device family and the
first `razerkbd` one — added specifically to test the phase-3a′ claim that "the
next standard-protocol device is an index entry with zero code changes". It was:
`razerfw/` needed no change at all.

OpenRazer names this PID `USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT`. The non-ALT
`0x0294` is a different SKU, is **not** indexed, and has never been seen here.

### Interfaces

Three HID interfaces on one USB port:

| node | interface | declares the 90-byte vendor Feature report | OpenRazer sysfs attrs |
|---|---|---|---|
| hidraw6 | if0 | no | no |
| hidraw8 | if1 | no | no |
| **hidraw9** | **if2** | **yes** | **yes** (`firmware_version`, `device_type`, …) |

`detect_devices()` picks **hidraw9** with `control_verified=True`, purely from the
report descriptor — the same node OpenRazer independently chose for its
attributes. That is the detection layer's first confirmation on a device it was
not designed against.

⚠ **OpenRazer sends its control transfers to interface 1, not interface 2.**
`razer_get_report_params` (`razerkbd_driver.c`) has no case for this PID, so it
falls to `default:` → `report_index = 0x01`, which is the wIndex of the USB
control message, i.e. the interface number. So OpenRazer attaches attributes to
if2 but talks to if1. Both answer; the divergence may be behind the flaky sysfs
read below.

### Permissions — unlike the mouse receiver

`/dev/hidraw{6,8,9}` are `crw------- root root` with **no uaccess ACL**. Keyboards
are deliberately excluded from `uaccess` (a readable keyboard hidraw node is a
keylogger), where the DeathAdder receiver got one and opened read-write
unprivileged. **The direct hidraw read on this family needs root**, and any
non-root read path would need a udev rule of its own.

OpenRazer's `firmware_version` sysfs node is still readable unprivileged via the
`openrazer` group, so `check` works as a normal user through that source.

### Read path — all three sources verified 2026-08-07

- **Direct hidraw (`StandardDriver`, transaction id `0xff`)** — **`2.0` on 20 of
  20** reads, under `sudo`, against hidraw9. This is the source that actually
  exercises the index-driven transaction id; a green `check` alone would not,
  because the layered reader tries OpenRazer first.
- **OpenRazer sysfs** — reads `v2.0`, but returns **`v0.0` on ~30% of reads**.
  An OpenRazer-path fault, not the device's: its 600 µs inter-report wait is too
  short for this firmware, which replies `status 0x01` (`RAZER_CMD_BUSY`), and
  `razer_send_payload` treats BUSY as success. razerfw's 31 ms wait reads clean
  40/40 on **both** interfaces. Settled 2026-08-07 —
  see `docs/known-issues.md`.
- **D-Bus** — **now verified working**, and it agrees: `getFirmware` on
  `/org/razer/device/SI2620F70906632` returns `v2.0`, alongside
  `getDeviceName` = "Razer Ornata V3 X" and `getDeviceType` = "keyboard". That
  closes the phase-3a′ three-source verification: all three sources answer and
  all three agree on `2.0`.
- ⚠ **But D-Bus inherits the `v0.0` defect**, 12 zeros in 40 calls. The daemon's
  `getFirmware` is a thin wrapper over the same kernel node
  (`openrazer_daemon/dbus_services/dbus_methods/all.py:66` →
  `get_driver_path('firmware_version')`), so it is the same bug seen through a
  second window, not a second bug. Because D-Bus is *first* in the cascade and
  succeeds with a wrong answer rather than failing, `razerfw check` end to end now
  reports `0.0` on roughly 1 run in 6.

#### Getting the daemon up — the `input` group, and why a re-login was not enough

The daemon used to crash while adding this keyboard: `PermissionError` opening
`/dev/input/by-id/usb-Razer_Razer_Ornata_V3_X-event-kbd` (→ `event18`, mode
`root:input 0660`). `_KeyboardKeyManager` throws, the udev collector thread dies,
and the daemon **stops entirely** — so with this keyboard plugged in, OpenRazer
was down for *every* device.

`usermod -aG input buga` has since been done and `getent group input` confirms
membership. **It still was not enough.** The running session's credentials never
picked the group up — `id` in an existing shell showed no `input`, and more
importantly the **systemd user manager** (`user@1000.service`) had already been
started with the old supplementary groups, so `systemctl --user start
openrazer-daemon` kept failing identically. A terminal re-login does not fix
this; the user manager persists across it. What is needed is
`loginctl terminate-user buga` (or a reboot), so `user@1000.service` restarts and
re-reads the group list.

The workaround that does work without that, and is what the verification above
was run under:

```
sg input -c 'openrazer-daemon'
```

`sg` spawns a shell with the supplementary group added, inheriting
`DBUS_SESSION_BUS_ADDRESS`, so the daemon registers `org.razer` on the same
session bus. Verified: it reached `Serving DBus` — the first time with this
keyboard attached — registered `0003:1532:02A2.0018` (interface 2) as
`RazerOrnataV3X_Alternate`, and was still alive on every subsequent check.

### Delay tier — 600 µs, not 31 ms

`razer_get_report_params` gives keyboards `RAZER_BLACKWIDOW_CHROMA_WAIT_US`
(600 µs). `StandardDriver._DELAY_S` is 31 ms, the DeathAdder receiver's tier. The
mismatch is harmless **in this direction**: waiting past a device's minimum costs
latency, never correctness. So the phase-3a′ caveat "provided it is on the same
31 ms tier" is stricter than reality — 31 ms is an upper bound covering both the
600 µs and 31 ms tiers. A device needing *more* than 31 ms (Viper 59.9 ms,
Atheris 400 ms) is still the case that forces `_DELAY_S` to become per-device.

### Firmware

Razer ships an updater: **v2.01.00**, against the device's **2.0** — genuinely
outdated. `docs/re/ornata-v3-x-updater.md` has the extraction; the flash protocol
is **not** reversed, and the DeathAdder's is not transferable (different, newer
`FWUpdaterDLL.dll`).

### Bootloader

The updater declares `BLPID1`/`BLPID2` = **`1532:110E`** — the same value the
DeathAdder receiver's updater declares. **Observed on a bus 2026-08-07** during
the D2 round-trip (see the section at the end of this file): it enumerates
~1 s after `EnterDeviceMode`, carries the application PID in `bcdDevice`
(`0x02a2`), and presents **one endpoint-less HID interface that Linux `usbhid`
refuses to bind** — so no hidraw node ever exists for it, and every
hidraw-based razerfw path (detection, `recover`, the flash) is unreachable on
Linux as written. `bootloader_usb_id` is now `"1532:110e"` in the index.

⚠ Updated 2026-08-07 (pre-run): a recovery path for this keyboard is
**specified** — Razer's updater probes the bootloader PID before the
application PID and re-flashes whatever it finds, over stock HID
(`docs/re/ornata-v3-x-updater.md`). Post-run rider: on Linux that path needs a
**usbfs/EP0 transport**; over hidraw it is impossible for this device.

⚠ **Corrected 2026-08-09.** The rider above used to end "a usbfs/EP0 transport
razerfw **does not yet have**", and that has been false since
`src/razerfw/transport/usbfs.py` landed: it implements `SET_REPORT`/`GET_REPORT`
over `USBDEVFS_CONTROL`, was wire-confirmed 2026-08-07 ("The EP0 probe" below,
5/5 identical bytes against hidraw) and carried the 2026-08-08 flash. What *is*
true is narrower: every parameter is fixed — `wValue 0x0300` is report **type 3
(Feature), report id `0x00`**, and both directions assert `len == REPORT_SIZE`,
which is **90**. That is exactly right for this keyboard and for this
bootloader. It is also why the transport cannot carry a **report-id-`0x06`,
62-byte Airoha RACE frame** without being parameterised on report type, id and
size — a port that simply points it at the BlackShark's Airoha interface would
send a 90-byte Feature report with the wrong id, not a RACE frame.

⚠ **And it is slightly worse than "parameterise three constants", which is worth
knowing before anyone scopes that work.** `UsbfsTransport.send_output_report` and
`read_input_report` **raise unconditionally** — the class implements the Feature
control path and nothing else. A RACE Output-type frame still travels as a
*control* transfer (`wValue` type 2, id `0x06`), so the work is a new
control-transfer path beside the existing one, not a matter of calling the
output-report method that is already there. It is not there.

### Version-command probe (2026-08-07, read-only, maintainer-authorised)

Settles **R3** in `docs/re/ornata-conformance-review.md`: does razerfw read the
same firmware field Razer's own updater compares against?
`tools/ornata_version_probe.py`, n=20 per condition on `/dev/hidraw9`, 31 ms
wait, round-robin, **with the OpenRazer daemon running**.

| condition | reply |
|---|---|
| `0x81` `ds 2` tid `0xff` — razerfw, OpenRazer | `ds=2  02 00 00 00 00 00 00 00` |
| `0x87` `ds 8` tid `0x00` — Razer's updater (devtype 2) | `ds=8  02 00 02 00 00 00 00 00` |
| `0x87` `ds 8` tid `0xff` | `ds=8  02 00 02 00 00 00 00 00` |

**60/60 deterministic. No `RAZER_CMD_BUSY` at all**, with the daemon polling the
same node — consistent with the earlier sweep putting this device's threshold
between 1 ms and 2 ms.

Four things it establishes:

1. **Same field.** `0x87`'s `arguments[0..1]` is `02 00`, exactly what `0x81`
   returns. razerfw's version gate is not reading something else.
2. **This keyboard is on `2.00.02`.** `GetDevFWVer` renders `arguments[0..2]` as
   `{0:D}.{1:D2}.{2:D2}`. `FormFWUStep1` asks for the `arguments[4..6]`
   rendering first — here `00 00 00`, i.e. the literal string `"0.00.00"` — and
   falls back to `arguments[0..2]` on exactly that string, so Razer's updater
   reads `2.00.02` as well. Against the index's `2.01.00`, **`check`'s
   "outdated" is correct on the merits**, not merely in the safe direction.
3. **`0x81` drops the patch byte.** razerfw shows `2.0` where Razer shows
   `2.00.02`. Harmless for this release and safe in almost every direction — a
   two-byte read pads to `(major, minor, 0)`, which is `<=` any real patch level.
   It is wrong only for a target sharing major *and* minor with the device and
   differing in the patch byte with the device ahead. No such entry exists.
4. **This firmware does not validate the transaction id on reads.** `0x87`
   answered identically at `0x00` and `0xff`. Same as the DeathAdder receiver's
   `0x93`. Weak evidence toward R4 — it is a read command, and says nothing
   about whether the *bootloader* validates it.

⚠ **And the part that reaches beyond this device:** this is the project's first
on-the-wire confirmation of a row from the flash-protocol command table
(`docs/re/razer-mouse-flash-protocol.md`). Class, id, `data_size`, "no arguments
sent", and the managed layer's rendering were all predicted from the
disassembly and all observed exactly. It proves nothing about the DFU rows
directly. It is the first evidence that the method which produced them yields
correct rows.

### The D2 round-trip (2026-08-07, maintainer-authorised, executed)

`razerfw roundtrip --confirm-bootloader-entry`, the first bootloader entry in
the project's history. Full line-by-line record:
`~/.cache/razerfw/roundtrip-20260807-215943.md` (plus two rehearsal records
alongside it). Outcome: **the device entered, sat in the bootloader for
~5 minutes, exited on its own, and came back on `2.0` unharmed.** `DFUExit`
was never sent. Timeline (kernel log, `usb 1-8`):

| time | event |
|---|---|
| 21:59:44.0 | `EnterDeviceMode(mode=1)` sent — and **acknowledged, `status 0x02`**, ~2 ms later |
| 21:59:44 | application (`02a2`, device 14) disconnects; **`1532:110e` enumerates as device 15** — entry-to-bootloader is ~1 s |
| 21:59:44 | `usbhid 1-8:1.0: couldn't find an input interrupt endpoint` — no driver binds, no hidraw node appears |
| 22:00:34 | razerfw's 50 s `wait_for_bootloader` times out (it watches hidraw, where nothing can appear) and fails out, declining to do anything further |
| 22:04:43 | **the bootloader exits by itself** (t+299 s): device 15 disconnects |
| 22:04:44 | `1532:02a2` re-enumerates as device 16, `bcdDevice 2.00`, all three interfaces, `razerkbd` binds — the keyboard is a keyboard again |

What it settled, in order of importance:

1. **`EnterDeviceMode` sets no sticky "update pending" state.** The single
   assumption the round-trip's safety case rested on, and it held: the
   application image survived entry and the bootloader returned to it
   unprompted. An idle bootloader **self-heals**.
2. **The bootloader is a control-endpoint-only HID device.** Descriptor set
   (captured in the observation record): one interface, class 03, **zero
   endpoints**, HID descriptor advertising a 22-byte report descriptor
   (contents unread — that needs an EP0 `GET_DESCRIPTOR`, which needs the
   usbfs transport). Windows HID drives EP0-only devices; Linux `usbhid`
   refuses them. **Consequence: razerfw cannot speak to this bootloader at
   all today.** Detection, `recover` and the flash path all assume hidraw.
   Stage 5 needs a usbfs/EP0 transport (`/dev/bus/usb/...`, SET_REPORT/
   GET_REPORT control transfers; the node was owner-`buga` here, so possibly
   not even root-only).
3. **`1532:110e` is real** — first observation; now in the index. `bcdDevice`
   is `0x02a2`, the application PID, i.e. the 2022 updater's `GetBCDPID`
   identity answer is carried passively in the device descriptor.
4. **Entry is acknowledged before the reboot** (`status 0x02`, ~2 ms), where
   the vendor's own code expects no answer. razerfw treats either as fine.
5. **Exit trigger is unestablished (n=1):** the operator pressed keys around
   the exit, but t+299 s is suspiciously close to a 5-minute inactivity
   watchdog, and keys cannot reach the host (no endpoints) though the MCU
   scans its matrix internally. Either way the exit exists and is benign.

What it did **not** settle: whether the bootloader answers `0x10`/`0x80`
(identify) or `DFUExit` — no transport, so no DFU-mode command has still ever
been sent. R2 (retry budget) and R4 (bootloader tid validation) stand.

Operational riders from the same run: the OpenRazer daemon-stop path was
rewritten first (it failed closed under sudo — `systemctl --user` as root,
plus a daemon started outside systemd via `sg input`; the process table is
now the judge), and the kernel-log window needed
`journalctl -kf --grep 'usb|hid'` because an unrelated NVMe AER flood
(`0000:02:00.0`, correctable, thousands/min) drowns everything on this
machine.

### The EP0 probe (2026-08-07, read-only, PASSED)

`sudo ./.venv/bin/python tools/ornata_ep0_probe.py --detach`, run the same
evening as D2 to answer the question D2 created: razerfw now has a
usbfs/EP0 transport, but does it actually work?

Testing it against the bootloader is the expensive way. This is the cheap
way — the Ornata in **application** mode carries the same 90-byte control
report on interface 2, so the whole usbfs stack can be exercised against a
device that is a working keyboard throughout and cannot end up in a
bootloader. It reads the firmware version twice, over both transports, and
compares. Nothing but reads: `GET_DESCRIPTOR(report)` and the
`0x00`/`0x81` version query razerfw already sends on every `check`.

| transport | reads | result |
|---|---|---|
| hidraw (the one already trusted) | 5/5 | `02 00` |
| EP0 / usbfs (the one under test) | 5/5 | `02 00` |

**MATCH.** What that confirms, on hardware:

1. **The usbfs transport puts the right bytes on the wire.** ioctl numbers,
   `struct usbdevfs_ctrltransfer` packing, `wValue`, and the 90-byte framing —
   including the thing a port gets wrong, that the report-ID byte lives in
   `wValue` and the payload is the bare 90, not hidraw's 91. All of it was
   *inferred* before this run and is now observed.
2. **usbfs requires the interface claim even for a standard `GET_DESCRIPTOR`.**
   This was an open question. All three interfaces returned `EBUSY` without
   `--detach`; with the kernel driver temporarily unbound from that one
   interface, every one answered. ⚠ **It does not affect the bootloader**,
   which has no driver bound to detach — that is the entire reason the
   transport exists. It affects only tools that reach for usbfs on a device
   the kernel is already driving, as this probe does.
3. **`declares_standard_control_report` picked interface 2 over EP0** — the
   same interface hidraw detection picks, arrived at by a completely
   different path (descriptor fetched from the device rather than read out of
   sysfs). Descriptor lengths cross-check exactly: if0 = 61, if1 = 159,
   if2 = 94, matching hidraw6/8/9. Two independent methods, one answer.
4. The sudo cache fix holds: observations landed in
   `~/.cache/razerfw/roundtrip-20260807-225015.md`, owned by the invoking
   user and timestamped, with no re-download.

**What it does *not* confirm, and the distinction matters.** The transport is
wire-confirmed **in application mode, carrying an application-mode command**.
The bootloader has still never been spoken to, and **no DFU-mode command has
ever reached any device** — identify (`0x10`/`0x80`) and `DFUExit`
(`0x10`/`0x05`) remain unsent. What this run removes is the *transport* as a
source of doubt: if a usbfs round-trip fails, the framing is no longer a
plausible cause. R2 (retry budget) and R4 (bootloader tid validation) are
untouched, and every DFU row in the command table remains RE-only.

⚠ It is also **not** authorisation. D2 covered the hidraw round-trip that was
executed. Whether it covers a usbfs re-run — the one that would finally send
identify and `DFUExit` — is a fresh maintainer decision. Ask; do not infer it.

### The usbfs round-trip (2026-08-07, maintainer-authorised, executed, CLEAN)

`sudo ./.venv/bin/razerfw roundtrip --confirm-bootloader-entry`, re-run once
the usbfs transport existed. Record:
`~/.cache/razerfw/roundtrip-20260807-232220.md`. **It closed in 1.693 s.**
This is the run that finally sent DFU-mode commands — the first in the
project's history to reach any Razer device.

| t+ | event |
|---|---|
| 0.050 | `EnterDeviceMode(mode=1)` sent |
| 0.052 | **acknowledged, `status 0x02`**, ~2 ms — same as the first run (n=2) |
| 0.807 | re-enumerated as `1532:110e`, `bcdDevice 2.a2`, `usbhid: couldn't find an input interrupt endpoint` (n=2) |
| 0.808 | **22-byte report descriptor read over EP0 — the first time anyone has seen it** |
| 0.808 | `control_verified=True` |
| 0.813 | **`identify` (`0x10`/`0x80`) → `0x02a2`** ⭐ first DFU-mode command ever answered |
| 0.813 | `DFUExit` (`0x10`/`0x05`) sent |
| 1.191 | exit **answered, `status 0x01`** (BUSY) — after ~378 ms |
| 1.693 | back as `1532:02a2`; `razerkbd` binds hidraw6/8/9; keyboard is a keyboard |

**1. R1′ is answered, and it is the good answer.** The bootloader's descriptor
is 22 bytes:

```
05 01        Usage Page (Generic Desktop)
09 03        Usage (0x03 — undefined on this page)
a1 01        Collection (Application)
  06 00 ff     Usage Page (Vendor-defined 0xff00)
  09 02        Usage (0x02)
  15 00        Logical Minimum (0)
  25 01        Logical Maximum (1)
  75 08        Report Size (8)
  95 5a        Report Count (90)
  b1 01        Feature
c0           End Collection
```

The vendor block is **byte-identical** to the one the application's interface 2
declares — `0600ff0902150025017508955ab101c0`, the same sixteen bytes, verified
by comparison. The bootloader is the application's control interface wrapped in
a bare application collection. So `declares_standard_control_report` returns
True, `control_verified` is True, and **`recover` would accept this device.**
The recovery net exists. That was the worst-consequence unknown in the project
and it has landed the right way up.

⚠ **The capture only worked because it went over EP0.** In bootloader mode the
sysfs sweep listed hidraw0–5 and hidraw7 — the Ornata's own three nodes (6, 8,
9) had vanished with the application device. Not one line of the sweep is about
the bootloader. Had the descriptor capture still been sysfs-only, this run would
have produced a complete-looking log with R1′ unanswered, and the entry would
have been spent for nothing.

**2. `identify` works exactly as reversed.** `0x10`/`0x80` at transaction id
`0x00`, answered `0x02a2` — the application PID, matching `bcdDevice` and the
index. ~5 ms. The first DFU-row prediction to survive contact with a device.

**3. `DFUExit` answers, and it answers `status 0x01`.** The RE predicted
silence; the vendor sets `getrepretry = 1` because it does not expect a reply.
It got one, and the status is BUSY, not `0x02` success — **yet the device
exited correctly.** razerfw judges the exit by re-enumeration and never gates on
the status, which is the design decision that made this a clean run instead of a
false failure. A strict `status == 0x02` check would have reported a successful
exit as a failure and invited a retry. Keep it that way.

**4. The exit exchange took ~378 ms** against `_DFU_DELAY_S = 0.002`. All of it
is wire time: the device stalls EP0 while rebooting. ⚠ This is not an R2 answer
— DFUExit is the one command guaranteed to be slow — but it is the first
evidence that a DFU-mode command on this device can take **~100× the assumed
inter-report delay** and **~10× the whole ~36 ms per-command retry budget**.
Erase is the next candidate for that behaviour and it is the one where running
out of budget strands the device.

**5. Latent, not yet harmful: `wait_for_usb_id` returns too early.** The log
says `returned as 1532:02a2 on None` — it matched the USB device the instant it
appeared, before `usbhid`/`razerkbd` bound and the hidraw nodes existed. Nothing
opens that device today (`recover` uses only its `usb_id`, for a message), so
this is a hazard rather than a bug. Any future code that wants to *talk* to the
device right after a flash must wait for a node, not just a PID.

**Still open after this run:** R2 (erase retry budget), R4 (the bootloader was
only ever addressed at tid `0x00`, so nothing was learned about whether it
validates the id), and the self-exit trigger — the bootloader was exited
deliberately after 0.9 s and never idled, so the ~299 s question is untouched.
**Erase, program and verify remain RE-only.** Three of the five DFU rows have
still never been sent.

### A third round-trip, then the first flash (2026-08-08)

**The round-trip was re-run once more, the morning of the flash**, mostly to
reconfirm R1′ was not a fluke and to get a second `DFUExit` timing:
`sudo .venv/bin/razerfw roundtrip --confirm-bootloader-entry`, record
`~/.cache/razerfw/roundtrip-20260808-124143.md`, **closed in 1.689 s** (the
2026-08-07 run closed in 1.693 s).

| t+ | event |
|---|---|
| 0.000 | target `1532:02a2` on `/dev/hidraw9`, `control_verified=True` |
| 0.032 | application-mode version read: `2.0` |
| 0.048 | `EnterDeviceMode(mode=1)` sent — the irreversible command |
| 0.051 | entry acknowledged, `status 0x02` |
| 0.803 | re-enumerated as `1532:110e` on `None` |
| 0.804 | bootloader's 22-byte report descriptor read over EP0 — same bytes as 2026-08-07 (`05010903a1010600ff0902150025017508955ab101c0`) |
| 0.804 | `control_verified=True` — `recover` would accept this device, again |
| 0.808 | `identify` (`0x10`/`0x80`) → `0x02a2` |
| 0.808 | `DFUExit` (`0x10`/`0x05`) sent |
| 1.187 | exit answered, `status 0x01` (BUSY), after **379 ms** |
| 1.689 | back as `1532:02a2` |

Nothing new here: R1′ reconfirmed byte-for-byte, `identify` correct again,
`DFUExit` answering BUSY on a good exit again. The one new data point is
timing — **`DFUExit` has now been measured three times: 378, 379, 378 ms**,
tight enough to read as a property of the command (the device stalls EP0
while rebooting), not noise from one run.

### The first flash (2026-08-08, D3, maintainer-authorised and executed)

`sudo .venv/bin/razerfw update --confirm-flash --allow-untested`, following
`docs/ornata-d3-runbook.md`. Record:
`~/.cache/razerfw/flash-20260808-124355.md`. **It succeeded end to end in
4.111 s** — the first firmware write in the project's history, and the first
time `DFUErase`, `DFUProgram` and `DFUVerify` have ever been sent to a device.

| t+ | event |
|---|---|
| 0.000 | target `1532:02a2` on `UsbfsDevice(usb_id='1532:110e', node=/dev/bus/usb/001/021, interface=0, bcd_device=674)` |
| 0.000 | image 19736 bytes, sha256 `abb2f88b…`, verified on disk |
| 0.005 | pre-flight `DFUVerify 0x00002000` → `280c00109d210000a1210000a3210000`, 5 ms |
| 0.009 | pre-flight `DFUVerify 0x00003000` → `03d022290cd000207047c1000d4a4118`, 5 ms |
| 0.014 | pre-flight `DFUVerify 0x00005000` → `4f8f1c491a48c860bff34f8ffee7002c`, 5 ms |
| 0.019 | pre-flight `DFUVerify 0x00006d00` → `ffffffffffffffffffffffffffffffff`, 5 ms |
| 0.225 | `DFUErase 0x00002000..0x00006d18` → `ok`, **206 ms** |
| 1.705 | program walk: 309 commands, min 4 ms, max 22 ms, mean 5 ms, **0 retries** |
| 3.229 | verify walk: 309 commands, min 4 ms, max 123 ms, mean 5 ms, **0 retries** |
| 3.608 | `DFUExit` → returned in **378 ms** (status is never a gate) |
| 4.111 | returned as `1532:02a2` |

Afterwards, `razerfw check` reported the device **up-to-date**, reading `2.1`
against the indexed `2.01.00`. (`2.1` is what the pre-fix `0x81` read renders
this firmware as; the pre-flash read the same session captured was `2.0`, so
the minor byte genuinely changed. `OrnataDriver.read_version`'s `0x87`
override, which shows the full `2.01.00`, landed *after* this run — `check`
run today shows `2.01.00` directly.)

**1. `0x00002000` is a live ARM Cortex-M vector table, not an echo.**
Little-endian: initial stack pointer `0x10000c28`, reset handler `0x0000219d`,
then two more handler addresses (`0x000021a1`, `0x000021a3`). `0x00006d00`
reading all-`0xff` is the blank tail beyond the written image. Together these
are the first bytes anyone has read out of this device's flash that are
obviously *flash contents* rather than a canned or looped-back reply.

**2. `DFUExit` now has three measurements: 378, 379, 378 ms.** Consistent
enough to treat as characteristic of the command, not an artifact of one run.

**3. The erase took 206 ms.** ⚠ **Do not overclaim this.** It is comfortably
inside the 5 s wall-clock budget stage 5 gave `DFUErase`, and it is roughly 6×
the vendor's own ~36 ms per-command allowance (3 sends × (2 ms + 5 polls ×
2 ms)) — but the record cannot distinguish *why*: 206 ms of the device
blocking EP0 for the whole erase (the mechanism `DFUExit` already
demonstrates) and 206 ms of BUSY-and-retry polling look identical from here.
State the number and the ambiguity. This is R2, answered as a measurement,
not as proof the 5 s hedge was necessary.

**4. Zero retries, across all 618 program+verify commands.** Nothing in this
run exercised the retry machinery: no individual `retry N/10 …` line was ever
emitted, no partial-walk summary, no mid-write-failure record, and — because
nothing failed — no use of the recovery path this whole safety design exists
to protect. **A clean flash is not evidence any of that machinery works.**

**5. The verify walk's outlier is worth noting, not worrying about.** One
chunk took 123 ms against a 5 ms mean — a 25× spike, on a command that
otherwise behaved identically 308 other times. Nothing went wrong. It is the
first evidence this device can occasionally take far longer than typical for
an otherwise-ordinary command, which matters for choosing future timeouts.

**6. The post-flash version confirmation did not fire — a real bug, now
fixed.** The record's "should now be on 2.01.00" is a hedge, not a read-back,
because `update`'s delegation to the inner `recover` call silently dropped
`read_version`, which defaults to `None` ("skip the confirmation"). Fixed the
same day, `21066ed`. The bug did not affect the flash itself — only whether it
told you, at the end, what it should already have checked.

**What this run did not test**, plainly:

- **The retry machinery.** Zero retries means the individual retry log lines,
  the partial-walk summaries, and the mid-write-failure record path were
  never exercised.
- **Recovery from an actual failure.** The recovery net's *accept*-path was
  exercised for real — `update` delegates the write to `recover` on the
  freshly-entered bootloader, and it worked — but nothing ever failed, so
  recovering a device stranded mid-erase or mid-program has still never
  happened.
- **Whether a device that fails mid-`program` still answers `identify`.**
  Unchanged; nothing failed.
- **R4, bootloader transaction-id validation.** Every DFU command in this
  run, like every one before it, went out at `0x00`.
- **The bootloader's self-exit trigger.** The whole flash took 4.111 s and
  never idled.
- **Whether the DeathAdder receiver's bootloader is also EP0-only.** A
  different device, untouched by this run.

### The recovery-net rehearsal (2026-08-08)

**`recover` was executed against hardware for the first time, standing on
its own, and it works.** With the keyboard held in its bootloader by
`roundtrip --confirm-bootloader-entry --pause-in-bootloader`, a second
terminal ran `sudo .venv/bin/razerfw recover --allow-untested` and got:

```
dry run: would write 19736 bytes to 1532:02a2 at 0x00002000. Re-run with --confirm-flash to write.
```

That line is the whole recovery decision sequence short of the write itself:
`find_bootloader` on the endpoint-less usbfs device → `verify_control_interface`
over EP0 → `open_driver` → `identify_bootloader` returning `0x02a2` →
index-entry resolution from that reply → the trust gate → USB blob selection
→ image download and sha256 verification → stop at the confirm boundary.

Its significance is the Task 8 fix, exercised independently of a real flash
for the first time. `_recover_locked` used to refuse any device whose
`control_verified` was `False`; detection's usbfs sweep is passive, so a
bootloader-mode device **always** arrived `False` — meaning `recover` refused
the exact device it exists to rescue. The 2026-08-08 flash exercised the fix
too, but only as a delegation inside `update`, on a bootloader `update` had
just entered itself. This run is the first time bare `recover` reached a
bootloader it did not put the device into.

#### Getting there took three fixes, each found on hardware

The rehearsal is worth documenting as a sequence, because each failure was
the same mistake in a different resource: `roundtrip` holding something its
own rehearsal needed.

1. **No window at all.** `roundtrip --confirm-bootloader-entry` entered,
   identified and exited in one uninterruptible call, so a second terminal
   could never act. Fixed by adding `--pause-in-bootloader` (`1c5b592`):
   enter → identify → wait for the operator → `DFUExit`.
2. **The process lock.** The pause held `/run/lock/razerfw.lock` for its
   whole duration, so `recover` reported *"another razerfw process holds
   /run/lock/razerfw.lock"* before ever touching the device. Fixed by
   releasing the lock for the pause and re-acquiring it best-effort
   afterwards (`5cf2a48`) — best-effort because re-acquisition must never
   gate `DFUExit`.
3. **The USB interface claim.** `UsbfsTransport._claim()` issues
   `USBDEVFS_CLAIMINTERFACE`, which fails `EBUSY` while another process holds
   the interface, and `roundtrip` never closed the bootloader driver it had
   opened for `identify`. `recover` reported *"could not be verified as
   declaring the standard 90-byte control report -- either its report
   descriptor does not declare one, or nothing could read the descriptor at
   all."* Fixed by closing the transport for the pause and reopening it
   afterwards, retried then fatal (`00efa23`).

⚠ **Worth calling out on its own: that third refusal message was correct and
did not mislead.** The truth was "nothing could read it" (`EBUSY`), not "the
descriptor is wrong," and the message deliberately declined to assert which.
That tri-state wording came out of a code review of the Task 8 fix, and this
is the first time it earned its keep on hardware — a real refusal that
looked exactly like R1′ coming back the bad way, and wasn't. The message has
since been extended to name a busy interface as a likely cause.

A fourth fix (`59adb77`) closed a `KeyboardInterrupt` gap in the device
re-open retry loop: that loop runs for real wall-clock seconds, and an
operator's Ctrl-C landing inside it would have propagated past the sequence's
own exception handling with no record of the keyboard's state.

#### The measurements

From `~/.cache/razerfw/roundtrip-20260808-*.md`:

| record | pause | released by | `DFUExit` | notes |
|---|---|---|---|---|
| `124143` | — | — | 379 ms | plain round-trip, predates the pause flag |
| `140924` | 36.469 s | Enter | 378 ms | lock still held → `recover` blocked before reaching the device |
| `141938` | 30.192 s | **Ctrl-C** | 379 ms | lock released; interface still claimed |
| `142041` | 9.433 s | **Ctrl-C** | 378 ms | same |
| `143343` | 50.934 s | **Ctrl-C** | 378 ms | both released → **`recover` succeeded**; device re-opened, attempt 1/5 |

Three findings worth drawing out beyond "it worked":

- **`DFUExit` is now measured six times** counting the flash's own: 379, 378,
  379, 378, 378, 378 ms. Tight enough to state as a settled property of the
  command (the device stalls EP0 while rebooting), not an artifact of any one
  run.
- ⭐ **The operator released the pause with Ctrl-C three times out of four**,
  not Enter, and each time the log recorded *"interrupted (Ctrl-C) --
  proceeding to DFUExit, not stranding the device"* and the keyboard returned
  as `1532:02a2` cleanly. The narrow `KeyboardInterrupt`/`EOFError` catch
  around `pause()` was written defensively, for a hazard nobody expected to
  hit routinely — it turns out to be the **normal** way an operator ends the
  pause, not an edge case. That is an argument for never "simplifying" that
  catch away, and for describing the feature (in the runbook, in any future
  UI text) as "press Enter or Ctrl-C" rather than "press Enter."
- **The bootloader tolerated 50.9 s idle without self-exiting** — the
  longest deliberate idle observed yet. That raises the lower bound on the
  t+299 s self-exit question without answering it: it neither distinguishes
  an inactivity watchdog from an absolute timer, nor closes much of the gap
  to 299 s. Record the bound; the question stays open.

**What this proves, and what it does not.** `recover`'s *accept* path —
finding an endpoint-less bootloader, verifying its control interface over
EP0, resolving the index entry, and stopping cleanly at the dry-run boundary
— is now proven on hardware, twice over (this rehearsal, and the flash's own
delegation). **Recovery from an actual mid-flash failure remains completely
untested.** Nothing has ever gone wrong mid-flash, on this device or any
other, so the retry machinery, the partial-walk summaries, the mid-write
failure record, and `recover --confirm-flash` against a genuinely
half-written device are all still unexercised. Do not read this section as
"recovery works" — read it as "the net has been shown to reach the device it
would need to catch."
