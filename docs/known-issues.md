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

**Why deferred / safe:** unchanged, and the evidence still favours the receiver
genuinely being on `1.00.xx`: a device on `1.02.00` would plausibly answer `0x81`
with `01 02`, which OpenRazer would render `v1.2`, and we observe `v1.0`. `check`
errs outdated either way. But that reading now rests on the two commands agreeing,
which is **not established** — it is unproven rather than merely uninspected.

**What forces a fix:** nothing urgent, and unlike the BlackShark it is cheap to
settle: send `class 0x00 / id 0x93 / data_size 8 / transaction_id 0x00` to the
device from Linux and compare `args[0..2]` against `0x81`'s `args[0..1]`. That is
**read-only** — no write, no bootloader entry, no violation of constraint 7.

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
