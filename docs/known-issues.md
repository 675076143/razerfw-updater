# Known issues

Deferred defects with a decision attached. Each entry says why it is safe to
defer and what would force it to be fixed.

## RESOLVED (phase 2)

- **`sha256: null` coerces to the string `"None"` (index loader).** A required
  field present with a `None` value (e.g. `sha256:` with nothing after it) coerced
  to `"None"` instead of raising `missing required field`. Fixed in
  `src/razerfw/index/schema.py` `_require_str` (`key not in raw or raw[key] is
  None`), as a prerequisite for phase-2 checksum verification. Commit `5bc7adc`.
- **Version rendering: 2-component reads vs 3-component index entries.** A hardware
  read (`1.0`) beside an index entry (`1.0.0`) looked like a mismatch though they
  compare equal. First attempted with a `Version.padded()` normalizer, then
  reversed per the maintainer's preference for **vendor-exact display**: the table
  shows the raw device/vendor strings and the authoritative STATUS column conveys
  up-to-date/outdated. Commits `691a923` (padded) → `eda44a8` (vendor-exact).

## Firmware version scheme may not be comparable across sources (BlackShark)

**Where:** the `check` comparison of `current` (device read) vs `latest` (index).

**What:** OpenRazer reads firmware from EEPROM `0x0030` as **2 BCD bytes**
(`v%x.%x` → `1.0`). Razer's updater instead reads the device version over the
Airoha HID protocol and compares against a **3-part** string (the BlackShark V3
Pro target is `1.3.3`), with a hardcoded quirk (`"0.2.0"` → `"1.1.1.0"`). It is
**not proven** the two are the same field. So `check` currently shows the device
(`1.0`) as **outdated** vs `1.3.3`.

**Why deferred / safe:** "outdated" is the safe direction — it surfaces an update,
never hides one. ⚠ **The next sentence was wrong and is kept for the record:**
"The device is very likely genuinely pre-1.3.3." It is not — the live read on
2026-08-10 returned `1.3.3.0`, i.e. already current. No flash happens, so a
mis-labelled "outdated" still has no dangerous consequence *today*; see the
RESOLVED subsection for why it would have had one for a flasher.

**What forces a fix:** wanting `check` to compare like with like on this family.
⚠ **A flash is no longer what settles it, and this paragraph used to say it was.**
It read "a real flash + re-read … nothing short of flashing the device will
compare the two readings", on the premise that the blocked USB capture was the
binding constraint. Static RE has since replaced both halves of that: what
settles it is **one read-only round trip**, and the capture is not what is
missing. See below. If the two readings turn out to disagree, the Kraken driver
may need to read the updater's version field instead —
`docs/re/blackshark-v3-updater.md`, and now
`docs/re/airoha-flash-protocol.md`.

### SHARPENED 2026-08-09 — undetermined, and unanswerable from binaries

Static RE of the Airoha flash protocol did not resolve this, and established why
it cannot be resolved that way: **the vendor's updater never reads EEPROM
`0x0030` at all.** That is a *confirmed absence* with a stated search —
case-insensitive `eeprom` over `AirohaHidCoreDll.dll`, `AirohaHidCoreLib.lib`
and `AirohaCommandLib.dll` (zero hits in each), and `eeprom` plus the literal
`0030` over the fully decompiled `RazerHeadsetFirmwareUpdater.exe` (zero hits).
For the BlackShark PIDs the managed layer's only device-version source is the
Airoha read. **No static artefact can relate the two fields, because no static
artefact touches both.** Full reasoning:
`docs/re/airoha-flash-protocol.md`, *The verdict on EEPROM `0x0030`*.

**So the permanently-blocked USB capture is no longer the binding constraint.**
The remaining gap is **one read-only round trip wide**: send the RACE `0x1C07`
version frame on the Airoha HID interface of `1532:0576` with `role = 0x00` and
again with `role = 0x01`, take `data_len` from the reply, print the payload as
ASCII, and compare against what `razerfw check` prints for the same device. If
the agent string begins `1.0` the two agree on major and minor and the mouse
answer repeats here; anything else (`1.2.5`, a `v` prefix, four components) and
they are different fields. Either way it is a **read**: no session opened,
nothing erased, nothing written.

**razerfw cannot run it today**, and what is missing is smaller than it sounds.
There is no RACE framing anywhere — no frame builder, no opcode table, no `0x06`
report path — and `src/razerfw/transport/usbfs.py`, which already does exactly
the `SET_REPORT`/`GET_REPORT` path this needs and is hardware-validated, is
hardcoded to **Feature type, report id `0x00`, 90-byte reports**, where a RACE
frame is report id **`0x06`** at **62** bytes. So it is framing plus
parameterisation, not a transport from scratch — and it belongs to a reviewed
driver spec, not to an ad-hoc probe. Tracked as **Gap 25**, with **24** (how
many components this device's version string actually has) and **26** (a second
version-shaped field, `RACE_READ_NVDM_VERSION`, that nothing reads).

⚠ **And "same field" would still not make the two readings interchangeable.**
That part is *confirmed* and is independent of the question above: for
`1532:0576` the vendor reads `0x1C07` **twice**, `role 0x00` then `role 0x01`,
and gates the flash on the **partner** version — the second field — while
`KrakenDriver.read_version` returns a single role-less value. Whatever `1.0` is,
it is not the quantity `OnCompareDeviceVersion` compares. "Outdated is the safe
direction" is unchanged, and is still why this is safe to defer.

### ✅ RESOLVED 2026-08-10 — different fields, and `check` compares the wrong one

The read-only round trip described above was built and run. `1532:0576`,
`/dev/hidraw2`, RACE `0x1C07`, roles `0x00` and `0x01`. Nothing was written.

| source | reads | field |
|---|---|---|
| OpenRazer / EEPROM `0x0030` — what `check` uses | `1.0` | 2 BCD bytes |
| Airoha `0x1C07` role `0x00` (agent) | `1.3.3.0` | 7 ASCII bytes |
| Airoha `0x1C07` role `0x01` (partner) | `1.3.3.0` | 7 ASCII bytes |

**They are different fields.** Not two encodings of one: four components against
two, ASCII against BCD, and no shared prefix. This also answers Gap 24 — four
components, no `v` prefix — on hardware rather than by inference.

⚠ **The operational consequence, and it is the point of this entry: the device
is already current, and `check` says it is outdated.** The index's latest is
`1.3.3`; the device reports `1.3.3.0`. `check` compares the EEPROM's `1.0`
against `1.3.3` and prints **outdated**.

Today that is still harmless — no razerfw write path can reach this family
(`kraken` has no reversed flash protocol; the `0576` release is refused as
multi-image; both pinned by tests). But it inverts the safety argument for a
*flasher*: "outdated is the safe direction" holds for a tool that only reports.
For a tool that writes, a false "outdated" is the dangerous direction — it is
exactly the case the vendor's own at-or-above-target abort exists to prevent,
and a flasher trusting this comparison would write a device that needs no write.

**What this now forces, before any BlackShark flasher ships:** `check` must
either read the Airoha field for this family or stop claiming a comparison it
cannot make. The transport to do it exists and is tested
(`src/razerfw/transport/race.py`, `drivers/race_probe.py`); wiring it into
`KrakenDriver.read_version` is a driver change, and the partner-vs-agent
question above decides *which* of the two values a flasher may compare.

Two transport facts came out of the same run, both unfindable statically, both
recorded in `docs/re/airoha-flash-protocol.md`, *First RACE traffic, observed on
hardware*: replies arrive under HID report ID **`0x07`** (not the `0x06` used to
transmit), and one reply report packs **two** RACE frames — an `0x5B` ack ahead
of the `0x5D` event. Each failed as a silent 2 s timeout, indistinguishable from
a device that was not answering at all.

## `1532:0577` is the dongle, not a second name for the headset

**Where:** the `1532:0577` entry in `src/razerfw/index/devices.yaml` (and that
file's header comment), and what `check` reports for that PID.

**What:** the note read "Same headset as 1532:0576, enumerated on the 2.4 GHz
wireless dongle". The vendor's updater treats it as a **distinct device**: its
own image (`donglefw.bin`), its own `LOCAL` flash session, and its own version
check against its own resource target. Meanwhile `razerfw check`
reads **`1.0`** from `0577` — observed once, read-only, 2026-08-09 — through the
same EEPROM `0x0030` path that reports `1.0` for `0576`. So the same value is
shown for two devices the vendor versions separately, and the note is at least
imprecise about whose firmware is being reported.
*Caveat:* one reading, one device, and no claim here about which component's
firmware `0x0030` actually describes on either PID. See
`docs/re/airoha-flash-protocol.md`, *What the device reported today* and
*Per-PID image selection*.

### FIXED 2026-08-09 — the naming and `flash_usb_id`

`1532:0577` carried `flash_usb_id: "1532:0576"` ("flash over the USB-cable PID,
not this one"), which is right only if `0577` is the headset seen through a
dongle. It is not, so that field pointed **the dongle's flash at the headset**.
Corrected: each PID now flashes over itself. The entry is renamed to "Razer
BlackShark V3 Pro Wireless Dongle", and the note and the file header comment
now describe two devices flashed in two passes rather than one headset in two
connection modes.

Confirmed from two independent directions before changing anything: the static
RE stages the dongle's flash on `1532:0577` itself with `donglefw.bin` (Stage A)
and only the headset's two images over `0576` (Stage B); and Razer's own
procedure (`mysupport.razer.com` answer 20270) says to plug the dongle into the
PC on its own and update it **first**, then connect the headset by cable and
update it second. `1532:0576` was also re-observed on hardware as the headset's
own direct-cable PID.

The corrected fact is now pinned by
`tests/index/test_shipped_index.py::test_blackshark_entries_each_flash_over_their_own_pid`,
which previously asserted the wrong model.

*Note this was a **permitting** change:* `usb_cable_block` passes when the
device PID equals `flash_usb_id`, so a device on `0577` is no longer blocked by
that gate. It changes nothing reachable, because `supports_bootloader_entry`
answers `False` for `kraken` and **both** write commands consult it before any
index field is read — the family is refused upstream of this gate entirely.

**Still open — which firmware `0x0030` reports on each PID.** `razerfw check`
reads **`1.0`** from `0577` (observed once, read-only, 2026-08-09) through the
same EEPROM path that reports `1.0` for `0576`, so the same value is shown for
two devices the vendor versions separately. Nothing here claims which
component's firmware `0x0030` describes on either PID.

### ⚠️ CORRECTION 2026-08-11 — the `1.0` is a **hardcoded string**, not a reading

**Everything above and below that describes `1.0` as "OpenRazer's EEPROM `0x0030`
read" is wrong for this device on this machine, and the real answer is worse.**
Read the driver actually bound here:

`/usr/src/openrazer-driver-blackshark-3.12.1/driver/razerkraken_driver.c`,
`razer_attr_read_firmware_version`, lines 1135-1140:

```c
if (device->usb_pid == USB_DEVICE_ID_RAZER_BLACKSHARK_V3 ||
    device->usb_pid == USB_DEVICE_ID_RAZER_BLACKSHARK_V3_WIRED ||
    device->usb_pid == USB_DEVICE_ID_RAZER_BLACKSHARK_V3_PRO ||
    device->usb_pid == USB_DEVICE_ID_RAZER_BLACKSHARK_V3_PRO_WIRED) {
    return sprintf(buf, "v1.0\n");
}
```

**For every BlackShark V3 PID the driver returns the literal string `v1.0` and
never touches the device.** The `0x0030` request struct is constructed on the
line above and then never used on this path. There is no EEPROM read, no BCD
decode, no device I/O of any kind — the number is a placeholder compiled into a
kernel module.

Three facts that pin this down:

- The loaded module is **`razerkraken` 3.12.1**, from the third-party
  **`openrazer-driver-blackshark`** DKMS package
  (`/lib/modules/7.1.6-1-cachyos/updates/dkms/razerkraken.ko.zst`).
- **Upstream OpenRazer 3.12.2 does not support this device at all** — grepping
  `/usr/src/openrazer-driver-3.12.2/` for `0576`, `0577` and `BLACKSHARK_V3`
  returns **zero hits**. Upstream's generic kraken path *does* read EEPROM
  `0x0030`; it just never runs for a BlackShark V3 Pro, because upstream does
  not bind one.
- So the fork exists precisely to add these PIDs, and it stubs the firmware
  version rather than implementing it.

⚠ **This also explains the "same value on two separately-versioned devices"
observation without needing any theory about what field `0x0030` holds.** Both
PIDs are in that `if`, so both return the same literal. The earlier conclusion —
that `0x0030` and `0x1C07` are "different fields" — was right that the two
numbers are unrelated, but wrong about the mechanism: **for this device there is
no second field, because there is no second read.**

⚠ **razerfw's own `KrakenDriver.read_version` does perform the real `0x0030`
exchange** (`src/razerfw/drivers/kraken.py`), but `read_version_layered`'s
constraint-6 cascade takes the OpenRazer sysfs answer first, so the direct read
never executes for this family. **What EEPROM `0x0030` actually contains on a
BlackShark V3 Pro is therefore still unread by anything** — a genuinely open
question, and a cheap read-only one, since razerfw already implements the
exchange.

### ✅ RESOLVED 2026-08-11 — the dongle's real version, and it is current

The read-only ladder was run against `1532:0577` over `/dev/hidraw2`
(`race_ladder_probe`, rung 1 only reached the device successfully). The dongle's
Airoha field reads **`1.3.3.0`**, against the vendor's `1.3.3` target.

| PID | what `check` shows | where that comes from | Airoha `0x1C07` |
|---|---|---|---|
| `1532:0576` headset | `1.0` | ⚠ hardcoded `sprintf(buf, "v1.0\n")` in the driver | `1.3.3.0` (agent **and** partner) |
| `1532:0577` dongle | `1.0` | ⚠ the same hardcoded literal | `1.3.3.0` (agent) |

⭐ **So every Airoha component in this system is already at the vendor's target,
and `check` calls all of them outdated.** The `1.0` shown for both PIDs is the
unrelated EEPROM field, which is why it is identical for two devices the vendor
versions separately — the note above was right to call it imprecise, and the
imprecision is now measured rather than suspected. Razer's own updater would
refuse to write either device, by its at-or-above-target abort.

This does not say which component `0x0030` describes on either PID — only that
on **both** it is not the field the vendor compares. See
`docs/re/airoha-flash-protocol.md`, *The read-only ladder on the dongle*.

**Why safe:** `0577` still carries no release, so `check` prints "no firmware
known" and nothing is gated on the value. No razerfw write path can reach this
family — `KrakenDriver` has no `enter_bootloader`, and the `0576` release is
refused as multi-image. Both pinned by tests.

**What forces a fix on the remainder:** the same read-only `0x1C07` experiment
as the entry above, which needs the RACE transport from the next spec — not a
flash. Separately, the release's `dongle` image is still indexed under `0576`
because all three ship in one `.exe` and razerfw has no multi-image path;
splitting it onto this entry belongs with the multi-image spec.

## The mouse updater and OpenRazer read the version with *different commands*

**Where:** the same `check` comparison, for `1532:009c` — device reads `1.0`, the
index carries `1.02.00`.

**What:** this started as the same "probably the same field, just unverified"
assumption as the BlackShark entry. Static RE of `FWUpdaterDLL.dll` sharpened it
into something worse: the two are **not the same command at all** (both
confirmed — `docs/re/razer-mouse-flash-protocol.md`).

| | Updater `GetFWVersion` | OpenRazer |
|---|---|---|
| `command_class` | `0x00` | `0x00` |
| `command_id` | **`0x93`** | **`0x81`** |
| `data_size` | **`8`** | **`2`** |
| `transaction_id` | **`0x00`** | **`0x1f`** |
| bytes rendered | `args[0..2]` → `M.NN.PP` | `args[0..1]` → `v%d.%d` |

The `0x93` reply carries **two** independent 3-byte version triples (`args[0..2]`
and `args[4..6]`); `args[3]` and `args[7]` are unexplained.

### ✅ RESOLVED 2026-08-07 — they read the same field

Settled exactly as proposed, by a **read-only** probe on real hardware
(maintainer-authorised; no write, no bootloader entry). Both commands sent to
`/dev/hidraw6`, both answered `status 0x02`:

| command | reply `args[0..7]` | rendered |
|---|---|---|
| `0x81`, `data_size 2`, tid `0x1f` | `01 00 …` | `v1.0` (OpenRazer) |
| `0x93`, `data_size 8`, tid `0x00` | `01 00 07 00 00 00 00 00` | nxp **`1.00.07`**, flash `0.00.00` |

**The shared bytes are identical (`01 00`).** OpenRazer's 2-byte read is simply
the updater's 3-byte version with the patch byte dropped — the same field, read
two ways. So:

- **The receiver's real firmware is `1.00.07`**, and the index target is
  `1.02.00`. `check`'s "outdated" is therefore **correct on the merits**, not
  merely erring in the safe direction.
- The second triple (`args[4..6]`) reads `0.00.00`, consistent with the RE's
  finding that `IsUpdateFlash()` is False for this product and only the nxp
  triple is used. `args[3]`/`args[7]` are `0x00` here and remain unexplained.

**Also observed, and it matters for constraint 7:** `0x93` returned the *same*
answer at transaction id `0x00` and `0x1f` — this device's firmware appears not
to validate the transaction id at all. That is evidence from a **read** command
and does **not** establish the same for `0x04` (`set_device_mode`), so Gap 12 in
`docs/re/razer-mouse-flash-protocol.md` stays open. But it points the wrong way
for safety: if the tid is ignored generally, then the margin between OpenRazer's
routine `device_mode` write and irreversible bootloader entry is the **mode byte
alone**, not two bytes. Treat constraint 7 as *more* absolute, not less.

**Follow-up worth considering (not done):** `check` could read `0x93` and display
the vendor-exact `1.00.07` instead of the truncated `1.0`, which is the
vendor-exact display the maintainer preferred in the resolved phase-2 entry
above. It needs a per-device capability marker — `0x93` is `devtype`-specific
(other devtypes take `0x87`) — so it is a change to the index schema and the
driver, not a one-liner.

## A HyperSpeed receiver returns status `0x04` when its mouse is asleep

**Where:** all three read sources, for `1532:009c`. Observed on real hardware.

**What:** when the paired wireless mouse is asleep, off, or out of range, the
receiver answers the firmware query with status **`0x04`** (OpenRazer's
`RAZER_CMD_TIMEOUT`) — the receiver itself is fine, but *its* request to the mouse
timed out. Every source fails: the direct hidraw read raises, and **OpenRazer's
own D-Bus and sysfs reads fail too**. This is device behaviour, not a razerfw
fault; there is nothing to fix on our side.

**Why deferred / safe:** it is transient and self-correcting — wake the mouse and
the read succeeds. The failure is loud, not silent, so no wrong version is ever
reported.

**Mitigation shipped:** `transport/report.py`'s `STATUS_MESSAGES` decodes the
Razer status bytes, so `0x04` now surfaces as "the paired/wireless device did not
respond -- check it is powered on and in range" rather than a bare hex code.

## OpenRazer returns `v0.0` about a third of the time (Ornata V3 X)

**Where:** the **sysfs** *and* **D-Bus** cascade sources for `1532:02a2` —
i.e. sources 1 and 2 of 3. Observed on real hardware, 2026-08-07.
**razerfw's own direct read is unaffected** — see below.

### ✅ ROOT CAUSE FOUND 2026-08-07 — the 600 µs wait, and BUSY read as success

Settled by `tools/ornata_zero_probe.py`, a 2×2 factorial over the two candidate
causes, n = 40 per cell, round-robin. Read-only (`0x00`/`0x81` only).

| condition | result |
|---|---|
| **if2 @ 31 ms** (razerfw) | 40/40 `status=0x02`, `v2.0` |
| **if2 @ 600 µs** | 26/40 ok, **14/40 `status=0x01`, `v0.0`** |
| **if1 @ 31 ms** | 40/40 `status=0x02`, `v2.0` |
| **if1 @ 600 µs** (OpenRazer) | 27/40 ok, **13/40 `status=0x01`, `v0.0`** |

**It is the wait. The interface is irrelevant** — if1 and if2 behave identically
at both waits, which kills the interface hypothesis outright and, with it, the
"add the X variants to the `report_index = 0x02` case group" fix that looked
obvious. That patch would have changed nothing.

**The mechanism is exactly the third candidate.** Every single failure is
`status = 0x01` = `RAZER_CMD_BUSY`. The device is saying "I have not prepared
the answer yet"; 600 µs is simply too short for this firmware. OpenRazer then
throws that away:

```c
/* Some commands respond with 'busy' but succeed. Treat it as success. */
if (response->status == RAZER_CMD_SUCCESSFUL ||
    response->status == RAZER_CMD_BUSY)
    return 0;
```

and formats `arguments[0..1]` out of a buffer the device never filled.

⚠ **Note what does *not* protect against this.** The busy reply carries
`data_size = 2`, not 0. So `StandardDriver`'s `data_size < 2` guard — written
against "an ACK carrying no payload would read as firmware 0.0" — would **not**
catch it. Only the strict `status == 0x02` check does. Both guards are worth
keeping, but the reason razerfw is clean here is the status check alone.

Two further consequences worth carrying:

- **`RAZER_CMD_BUSY` is a real, live status byte on real hardware**, not a
  theoretical one. `transport/report.py`'s `STATUS_MESSAGES` already describes
  `0x01` as "device is still busy with a previous command"; that is now
  observed, not inferred.
- **This is probably not Ornata-V3-X-specific.** 600 µs
  (`RAZER_BLACKWIDOW_CHROMA_WAIT_US`) is OpenRazer's default for nearly every
  keyboard, including the Ornata V3 non-X in the `report_index = 0x02` group. Any
  keyboard whose firmware sometimes needs longer would show the same silent
  `v0.0`, and nobody would notice, because `v0.0` is plausible.

### The threshold: between 1 ms and 2 ms

`tools/ornata_zero_probe.py --sweep`, n = 40 per wait, round-robin, on the
control interface:

| wait | busy `0x01` | ok `0x02` | busy rate |
|---:|---:|---:|---:|
| 600 µs | 12 | 28 | **30 %** |
| 1 ms | 5 | 35 | **12 %** |
| 2 ms | 0 | 40 | 0 % |
| 4 ms | 0 | 40 | 0 % |
| 8 ms | 0 | 40 | 0 % |
| 16 ms | 0 | 40 | 0 % |
| 31 ms | 0 | 40 | 0 % |

Cleanly monotonic, which is what a "the device needs longer to prepare the
answer" story predicts and what a contention or addressing story would not.
**This keyboard needs roughly 3× the 600 µs OpenRazer gives every keyboard.**

⚠ **`0/40` is not `0%`.** By the rule of three, zero failures in 40 samples only
bounds the true rate below about **7.5 %** at 95 % confidence. So 2 ms is
"clean as far as this test can see", not proven safe, and an upstream wait tier
should carry margin rather than sit on the observed edge. See the patch for the
value chosen and why.

> Earlier note, kept because its reasoning still holds: the defect is **not
> sysfs-specific** — it reaches D-Bus too, because the daemon's `getFirmware`
> just reads the same kernel node (`dbus_methods/all.py:66`:
> `self.get_driver_path('firmware_version')`).

**What:** reading OpenRazer's `firmware_version` node repeatedly returns `v0.0`
instead of `v2.0` on roughly a quarter to a third of reads:

| condition | zeros |
|---|---|
| back-to-back reads | 9 / 40 |
| reads spaced 1 s apart | 6 / 20 |
| daemon stopped entirely | 11 / 40 |
| sysfs, daemon **running** (2026-08-07 pm) | 13 / 40, 25 / 60, 19 / 60 |
| **D-Bus**, daemon running | 12 / 40 |
| **`razerfw check` end to end** | 5 / 30 |

Not a rate effect and not daemon polling contention — the "daemon stopped" row
was measured with `openrazer-daemon` down, so it is OpenRazer's *kernel* read
path alone. The daemon being up neither causes nor cures it.

The last row is the one that matters: because D-Bus is the *first* source in the
constraint-6 cascade and it succeeds (returning a wrong answer rather than
failing), `razerfw check` never falls through to its own clean direct read. The
cascade's ordering is fixed by constraint 6 and is correct in general; it just
means razerfw currently inherits this defect wholesale on this family.

razerfw's direct `StandardDriver` read over hidraw returned **`2.0` on 20 of 20**
samples in the same session. The two paths differ in two ways, either of which
could be the cause, and this has not been narrowed down:

- **Wait:** OpenRazer waits `RAZER_BLACKWIDOW_CHROMA_WAIT_US` (600 µs) between
  the SET and the GET; `StandardDriver` waits 31 ms. A 600 µs read that lands
  before the device has answered would see a zeroed buffer.
- **Interface:** `razer_get_report_params` (`razerkbd_driver.c`) has no case for
  this PID, so it takes the `default:` branch and addresses **interface 1**.
  razerfw's descriptor-based detection picks **interface 2**, which is the only
  interface declaring the 90-byte vendor Feature report *and* the one OpenRazer
  attaches its own sysfs attributes to.

Both smelled like the same oversight: the Ornata V3 (non-X) has an explicit case
setting `report_index = 0x02`, and the V3 X variants were never added. **That
guess was wrong** — see the root cause above. It is kept here because the source
reading below is still accurate and because the ⚠ bullet is what pointed at the
right answer.

Confirmed against the installed source (`openrazer-driver-blackshark-3.12.1`,
which is the module actually loaded here — `modinfo razerkbd` reports 3.12.1):

- `USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT` is `0x02A2` (`razerkbd_driver.h:113`),
  our device, and `USB_DEVICE_ID_RAZER_ORNATA_V3_X` is `0x0294`.
- The `report_index = 0x02` case group in `razer_get_report_params`
  (`razerkbd_driver.c:352`) lists `ORNATA_V3` (`0x02A1`), `ORNATA_V3_ALT`
  (`0x028F`) and `ORNATA_V3_TENKEYLESS` (`0x02A3`) — and **neither X variant**.
  So `0x02a2` falls to `default:`, which sets `report_index = 0x01`.
- ⚠ **The wait is the same in both branches** — the `0x02` group and `default:`
  both use `RAZER_BLACKWIDOW_CHROMA_WAIT_US` (600 µs) — so adding the X variants
  to that case group would change **only** the interface. This was written as
  evidence against the wait hypothesis *as the thing upstream got wrong*, with
  the caveat "though not against 600 µs being too short for this device in
  absolute terms". **The caveat turned out to be the answer.** Upstream's
  mistake is not a missing case entry; it is that no keyboard wait tier is long
  enough for this device, and that BUSY is swallowed when one isn't.
- Transaction id is not a confounder: `razer_attr_read_firmware_version`
  hardcodes `0xFF`, which is exactly what our index entry carries.

### What the kernel log rules out

Across 120 sysfs reads producing 44 zeros, OpenRazer's kernel driver logged
**nothing at all** — `journalctl -k` shows zero lines mentioning `razer` in the
entire journal, across every boot. The channel was verified live rather than
assumed: the kernel journal carried 34,540 priority-4 (warning) messages in the
same period, and the one `suppressed` notice in the measurement window was
`aer_ratelimit`, a per-callsite ratelimit state in the PCIe AER code that cannot
suppress `hid_warn` from another subsystem.

That matters because `razer_send_payload` (`razerkbd_driver.c:422`) calls
`print_erroneous_report` — a `hid_warn`, priority 4 — on **every** failure path:
invalid report length, a response whose `command_class`/`command_id`/
`remaining_packets` do not echo the request, and status `0x03` FAILURE, `0x04`
TIMEOUT, `0x05` NOT_SUPPORTED or anything unrecognised. It also retries five
times before giving up. None of that fired.

So the zeros are **not** a garbled, mismatched, or error-status response. The
only two paths that return success silently are:

```c
/* Some commands respond with 'busy' but succeed. Treat it as success. */
if (response->status == RAZER_CMD_SUCCESSFUL ||   /* 0x02 */
    response->status == RAZER_CMD_BUSY)           /* 0x01 */
    return 0;
```

followed by `sysfs_emit(buf, "v%d.%d\n", response.arguments[0], response.arguments[1])`.

**Therefore: the device returns a well-formed reply that correctly echoes the
command, with `arguments[0..1]` both zero, and a status of either `0x02` or
`0x01`.** This is a third candidate cause the original entry did not consider,
and it is independent of both the wait and the interface: OpenRazer deliberately
accepts `RAZER_CMD_BUSY` as success, and never inspects `data_size` at all, so a
"busy, no payload yet" answer is rendered as a confident `v0.0`.

This reasoning held, and the probe confirmed the `0x01` BUSY branch specifically.
One detail it got wrong is worth keeping straight: `StandardDriver` is **not**
protected by its `data_size < 2` guard, because the busy reply carries
`data_size = 2`. Only the strict `status == 0x02` check saves it.

The reasoning above also predicted that if the phenomenon were identical on
razerfw's path we would see ~30% `DriverError`s rather than 20/20 clean reads —
so something about interface 2 and/or 31 ms had to be *avoiding* the condition,
not merely detecting it. That was right, and it is the 31 ms.

### The probe

`tools/ornata_zero_probe.py`. Default mode is the 2×2 factorial that settled
this: {interface 2 (`hidraw9`), interface 1 (`hidraw8`)} × {31 ms, 600 µs},
round-robin so drift hits every condition equally, dumping the **raw** response
header (status, transaction id, remaining packets, data_size, `arguments[0..1]`)
rather than a rendered version string. That last part is the whole reason the
cause was identifiable — it is what tells `status 0x01 BUSY` apart from
`status 0x02` with an empty payload, and no tool on either side reports it.

`--sweep` walks a wait ladder (600 µs → 1 → 2 → 4 → 8 → 16 → 31 ms) on the
control interface, to find the shortest wait this device answers reliably at.
Run 2026-08-07; results in "The threshold" above.

Both modes send `command_class 0x00` / `command_id 0x81` and nothing else,
asserted in-line so the restriction is auditable rather than merely intended.
They need root, because the Ornata's hidraw nodes are `root:root 0600` — a
keyboard gets no uaccess ACL:

```
sudo ./.venv/bin/python tools/ornata_zero_probe.py --sweep
```

**Why it matters more than it looks:** `0.0` is a *plausible* version. It parses,
it passes every validation razerfw has, and it compares as older than anything.
So `check` reports `0.0` / `outdated` with no error on those reads. For a
read-only tool that is cosmetic. For the phase-3b flasher, gating a write on a
version read that is wrong a quarter of the time means deciding to reflash an
already-current device — the failure is silent and in the *unsafe* direction for
a device with no recovery path.

**Why it does not block phase 3a′:** razerfw's own direct read is clean here, and
a flasher must not trust a single version read anyway. But a flasher must **not**
take *either* OpenRazer source — sysfs or D-Bus — as authoritative for this
family. The original entry said "the sysfs value"; that was too narrow.

**Upstream.** The obvious-looking patch — adding the X variants to the
`report_index = 0x02` case group — is now known to be **useless**: the interface
makes no difference. The real fix is one or both of:

1. **A longer wait tier for these PIDs.** Mechanical and uncontroversial, but it
   needs the sweep number first, and it only helps the two X variants.
2. **Retry on `RAZER_CMD_BUSY` instead of accepting it.** More correct and it
   fixes every affected device at once, because BUSY genuinely means "ask again"
   and `razer_send_payload` already has a 5-attempt / 10 ms retry loop sitting
   right there. It is also more contentious, since that line is deliberate and
   presumably load-bearing for *write* commands where BUSY really does accompany
   success. The safe form is to retry while BUSY and fall back to today's
   accept-as-success only after the retries are exhausted — strictly better than
   current behaviour, and backward compatible.

Worth reporting either way. Note the likely blast radius: 600 µs is OpenRazer's
default for nearly every keyboard, so any keyboard that occasionally needs longer
has been silently reporting `v0.0` to somebody.

## Direct Kraken read times out with the kernel driver bound

**Where:** `KrakenDriver.read_version()` over `HidrawTransport` (the cascade's
last-resort source).

**What:** the direct `razer_kraken_request_report` read (output report → 25 ms →
input report) **times out on real hardware** (`no input report within 1.0s`) while
OpenRazer's `razerkraken` kernel driver is bound and its daemon is polling — the
input report is consumed by the kernel driver before our passive hidraw `read()`
sees it. The framing and driver logic are correct and fully unit-tested; only the
on-hardware round-trip is blocked by driver contention.

**Why deferred / safe:** this source is *last* in the constraint-6 cascade (D-Bus
→ sysfs → direct). On this machine sysfs delivers the read, so there is **no
functional regression** — the direct read only matters when OpenRazer is absent.

**What forces a fix:** wanting an OpenRazer-independent read on a machine without
the daemon. Options for phase 3: temporarily unbind the `razerkraken` driver, or
find the response via a mechanism hidraw's passive `read()` can capture. Recorded
in `docs/hardware-notes.md`.
