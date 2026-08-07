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
never hides one. The device is very likely genuinely pre-1.3.3. No flash happens,
so a mis-labelled "outdated" has no dangerous consequence.

**What forces a fix:** a real flash + re-read. The dynamic USB capture that was
supposed to settle this is **blocked permanently** (no bare-metal Windows — see
`docs/re/blackshark-v3-usb-capture.md`), so nothing short of flashing the device
will compare the two readings. If they turn out to disagree, the Kraken driver may
need to read the updater's version field instead. See
`docs/re/blackshark-v3-updater.md`.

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

> **Updated 2026-08-07 (second session), after the OpenRazer daemon was brought
> up for the first time with this keyboard attached.** Two things changed. The
> defect is **not sysfs-specific** — it reaches D-Bus too, because the daemon's
> `getFirmware` just reads the same kernel node (`dbus_methods/all.py:66`:
> `self.get_driver_path('firmware_version')`). And the *mechanism* is now
> narrowed by a decisive negative result, recorded under "What the kernel log
> rules out" below. The two candidate causes named in the original entry (wait,
> interface) are still both live, but they are no longer the only candidates.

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

Both smell like the same oversight: the Ornata V3 (non-X) has an explicit case
setting `report_index = 0x02`, and the V3 X variants were never added.

Confirmed against the installed source (`openrazer-driver-blackshark-3.12.1`,
which is the module actually loaded here — `modinfo razerkbd` reports 3.12.1):

- `USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT` is `0x02A2` (`razerkbd_driver.h:113`),
  our device, and `USB_DEVICE_ID_RAZER_ORNATA_V3_X` is `0x0294`.
- The `report_index = 0x02` case group in `razer_get_report_params`
  (`razerkbd_driver.c:352`) lists `ORNATA_V3` (`0x02A1`), `ORNATA_V3_ALT`
  (`0x028F`) and `ORNATA_V3_TENKEYLESS` (`0x02A3`) — and **neither X variant**.
  So `0x02a2` falls to `default:`, which sets `report_index = 0x01`.
- ⚠ **The wait is the same in both branches.** The `0x02` group and `default:`
  both use `RAZER_BLACKWIDOW_CHROMA_WAIT_US` (600 µs). So adding the X variants
  to that case group would change **only** the interface. That is evidence
  against the wait hypothesis *as the thing upstream got wrong*, though not
  against 600 µs being too short for this device in absolute terms.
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

razerfw's `StandardDriver` is immune to *both* shapes for reasons already in the
code: it requires `status == 0x02` exactly, and rejects `data_size < 2` with the
comment "an ACK carrying no payload would read as firmware 0.0 — a device error
dressed up as a plausible version". Note the consequence, though: if the
underlying phenomenon were identical on our path, razerfw would surface ~30%
`DriverError`s, not the 20/20 clean reads observed. So something about
interface 2 and/or 31 ms genuinely does avoid the condition, rather than merely
detecting it.

### The probe that settles it — not yet run

`tools/ornata_zero_probe.py` is a 2×2 factorial over exactly the two remaining
variables — {interface 2 (`hidraw9`), interface 1 (`hidraw8`)} × {31 ms,
600 µs} — round-robin so drift hits every condition equally, dumping the **raw**
response header (status, transaction id, remaining packets, data_size,
`arguments[0..1]`) rather than a rendered version string. That last part is what
tells `status 0x01 BUSY` apart from `status 0x02` with an empty payload; no
existing tool on either side reports it.

It sends `command_class 0x00` / `command_id 0x81` and nothing else, asserted
in-line so the restriction is auditable rather than merely intended.

**It has not been run.** It needs root, because the Ornata's hidraw nodes are
`root:root 0600` — a keyboard gets no uaccess ACL — and sudo here requires a
password the agent cannot supply:

```
sudo ./.venv/bin/python tools/ornata_zero_probe.py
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

**Upstream:** the fix depends on which cause the probe confirms. If it is the
interface, it is a two-line patch adding `USB_DEVICE_ID_RAZER_ORNATA_V3_X` and
`USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT` to the existing `report_index = 0x02` case
group in `razer_get_report_params`, and is worth reporting to OpenRazer. If it is
the `RAZER_CMD_BUSY`-as-success path, the fix is larger and more contentious —
that line is deliberate and presumably load-bearing for other devices, so the
right change is probably to retry on BUSY rather than to stop accepting it, or
at minimum to refuse to render a version from a reply whose `data_size` is 0.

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
