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

## OpenRazer's sysfs read returns `v0.0` about a quarter of the time (Ornata V3 X)

**Where:** the **sysfs** cascade source for `1532:02a2`. Observed on real
hardware, 2026-08-07. **razerfw's own direct read is unaffected** — see below.

**What:** reading OpenRazer's `firmware_version` node repeatedly returns `v0.0`
instead of `v2.0` on roughly a quarter to a third of reads:

| condition | zeros |
|---|---|
| back-to-back reads | 9 / 40 |
| reads spaced 1 s apart | 6 / 20 |
| daemon stopped entirely | 11 / 40 |

Not a rate effect and not daemon polling contention — the last row was measured
with `openrazer-daemon` down, so it is OpenRazer's *kernel* read path alone.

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

**Why it matters more than it looks:** `0.0` is a *plausible* version. It parses,
it passes every validation razerfw has, and it compares as older than anything.
So `check` reports `0.0` / `outdated` with no error on those reads. For a
read-only tool that is cosmetic. For the phase-3b flasher, gating a write on a
version read that is wrong a quarter of the time means deciding to reflash an
already-current device — the failure is silent and in the *unsafe* direction for
a device with no recovery path.

**Why it does not block phase 3a′:** the cascade's direct-hidraw source is clean
here, and a flasher must not trust a single version read anyway. But a flasher
must **not** take the sysfs value as authoritative for this family.

**What would settle the cause:** re-run the direct read with `_DELAY_S` forced to
600 µs, and separately against interface 1 (hidraw8) at 31 ms. Both are read-only
(`command_class 0x00` / `command_id 0x81` only). If the short wait reproduces the
zeros, the upstream fix is a wait-tier entry in `razer_get_report_params` and is
worth reporting to OpenRazer.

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
