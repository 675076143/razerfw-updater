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

## Firmware version scheme may not be comparable across sources

**Where:** the `check` comparison of `current` (device read) vs `latest` (index).

**What:** OpenRazer reads firmware from EEPROM `0x0030` as **2 BCD bytes**
(`v%x.%x` → `1.0`). Razer's updater instead reads the device version over the
Airoha HID protocol and compares against a **3-part** string (the BlackShark V3
Pro target is `1.3.3`), with a hardcoded quirk (`"0.2.0"` → `"1.1.1.0"`). It is
**not proven** the two are the same field. So `check` currently shows the device
(`1.0`) as **outdated** vs `1.3.3`.

**Why deferred / safe:** "outdated" is the safe direction — it surfaces an update,
never hides one. The device is very likely genuinely pre-1.3.3. No flash happens
in phase 2, so a mis-labelled "outdated" has no dangerous consequence.

**What forces a fix:** phase 3. The dynamic USB capture will read the device
version the updater's way; comparing that against EEPROM `0x0030` settles whether
the schemes align. If they don't, the Kraken driver may need to read the updater's
version field instead. See `docs/re/blackshark-v3-updater.md`.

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
