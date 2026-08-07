# Upstream report: Ornata V3 X reports `v0.0` firmware ~30% of the time

Prepared 2026-08-07 for [openrazer/openrazer](https://github.com/openrazer/openrazer).
Everything here was measured on real hardware with read-only commands.

This file is a draft to paste into an issue or PR — it is not filed yet.

---

## Summary

On a **Razer Ornata V3 X** (`1532:02a2`, `USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT`),
reading `firmware_version` returns **`v0.0` on about 30% of reads** instead of
the correct `v2.0`. It is silent: no kernel warning, no error to userspace, and
`v0.0` is a plausible-looking version that every consumer accepts.

The cause is that `razer_get_report_params()` gives this keyboard a **600 µs**
inter-report wait, and this device needs **~2 ms**. When the host reads too
early the device answers `RAZER_CMD_BUSY` (`0x01`), and `razer_send_payload()`
deliberately treats BUSY as success, so `razer_attr_read_firmware_version()`
formats `arguments[0..1]` out of a buffer the device never filled.

## Evidence

Two read-only experiments, both sending only `command_class 0x00` /
`command_id 0x81` with transaction id `0xFF` — the exact request
`razer_attr_read_firmware_version()` builds — issued over `hidraw` with
`HIDIOCSFEATURE`/`HIDIOCGFEATURE` so the raw response header is visible.

### 1. It is the wait, not the interface

`razer_get_report_params()` has no case for `0x02a2`, so it falls to `default:`
and uses `report_index = 0x01`. Our own tool addresses interface 2 (the only
interface on this keyboard that declares a 90-byte vendor Feature report). That
made the interface an obvious suspect. It is not the cause.

n = 40 per cell, round-robin so drift affects every cell equally:

| condition | result |
|---|---|
| interface 2 @ 31 ms | 40/40 `status=0x02` → `v2.0` |
| interface 2 @ 600 µs | 26/40 ok, **14/40 `status=0x01`** → `v0.0` |
| interface 1 @ 31 ms | 40/40 `status=0x02` → `v2.0` |
| interface 1 @ 600 µs | 27/40 ok, **13/40 `status=0x01`** → `v0.0` |

The two interfaces are indistinguishable at both waits.

**This matters for anyone tempted by the obvious patch.** Adding
`USB_DEVICE_ID_RAZER_ORNATA_V3_X` and `USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT` to
the existing `report_index = 0x02` case group — which is where the other Ornata
V3 variants live — would fix **nothing**, because that group uses
`RAZER_BLACKWIDOW_CHROMA_WAIT_US` too. Only the interface would change.

### 2. The threshold is between 1 ms and 2 ms

Same request, sweeping only the wait, n = 40 each, round-robin:

| wait | busy `0x01` | ok `0x02` | busy rate |
|---:|---:|---:|---:|
| 600 µs | 12 | 28 | **30 %** |
| 1 ms | 5 | 35 | **12 %** |
| 2 ms | 0 | 40 | 0 % |
| 4 ms | 0 | 40 | 0 % |
| 8 ms | 0 | 40 | 0 % |
| 16 ms | 0 | 40 | 0 % |
| 31 ms | 0 | 40 | 0 % |

Cleanly monotonic — consistent with "the device needs longer to prepare its
answer", and not with contention or addressing.

By the rule of three, 0/40 bounds the failure rate below ~7.5% at 95%
confidence; it does not establish zero. So the proposed tier is **4900 µs**,
about 2.5× the observed clean point, rather than 2 ms sitting on the edge.

### 3. It is not daemon contention

An earlier round of the same measurement through `firmware_version` gave
**11/40 zeros with `openrazer-daemon` stopped entirely**, against 9/40 and 13/40
with it running. Stopping the daemon changes nothing, so this is the kernel read
path alone, not the daemon polling the device concurrently. Spacing the reads
1 s apart also does not help (6/20).

### 4. Nothing is logged

Across 120 reads producing 44 zeros, the driver emitted **no kernel messages at
all**. That is expected once the mechanism is clear —
`print_erroneous_report()` is called on every *failure* path, and by the
driver's own reckoning nothing failed — but it is worth stating, because it is
why this has gone unnoticed: there is no signal anywhere that a read was bad.

## Why it is more than cosmetic

`v0.0` parses, passes validation, and compares as older than any real version.
Anything that decides "is this device up to date" from `firmware_version` will
silently decide wrongly about a third of the time, in the direction of believing
the device is out of date.

## Proposed fix

Two options. They are independent and (1) does not require (2).

### Option 1 — a wait tier for the V3 X variants (minimal, targeted)

```diff
--- a/driver/razerkbd_driver.h
+++ b/driver/razerkbd_driver.h
@@
 #define RAZER_BLACKWIDOW_CHROMA_WAIT_US 600
 #define RAZER_BLACKWIDOW_V3_WIRELESS_WAIT_US 4900
 #define RAZER_DEATHSTALKER_V2_WIRELESS_WAIT_US 4900
 #define RAZER_FIREFLY_WAIT_US 900
+/*
+ * The Ornata V3 X answers RAZER_CMD_BUSY if read sooner than ~2ms after the
+ * SET_REPORT. Measured: 30% busy at 600us, 12% at 1ms, 0/40 at 2ms and above.
+ */
+#define RAZER_ORNATA_V3_X_WAIT_US 4900
```

```diff
--- a/driver/razerkbd_driver.c
+++ b/driver/razerkbd_driver.c
@@ static void razer_get_report_params(...)
         *report_index = 0x02;
         *response_index = 0x02;
         *wait = RAZER_DEATHSTALKER_V2_WIRELESS_WAIT_US;
         break;
+    case USB_DEVICE_ID_RAZER_ORNATA_V3_X:
+    case USB_DEVICE_ID_RAZER_ORNATA_V3_X_ALT:
+        *report_index = 0x01;
+        *response_index = 0x01;
+        *wait = RAZER_ORNATA_V3_X_WAIT_US;
+        break;
     default:
         *report_index = 0x01;
         *response_index = 0x01;
         *wait = RAZER_BLACKWIDOW_CHROMA_WAIT_US;
         break;
```

`USB_DEVICE_ID_RAZER_ORNATA_V3_X` (`0x0294`) is included on the assumption that
the sibling SKU behaves the same — it shares every other case in this driver
with `_ALT`. **I do not have that variant and have not tested it.** If you would
rather not take that on faith, dropping that one line still fixes the device
actually measured.

⚠ **Note the deliberate choice to keep `report_index = 0x01`**, matching the
`default:` these PIDs currently fall through to. The measurements above show the
interface makes no difference *for this read*. They say nothing about writes —
lighting effects, `device_mode`, and everything else routed through the same
function — and those were not tested. Changing the interface as a drive-by would
be an untested change to every control transfer this keyboard receives. This
patch changes exactly one thing.

### Option 2 — stop treating BUSY as success unconditionally (general)

This is the reason the bug is silent, and fixing it would help every device that
is occasionally slow, not just this one:

```c
/* Some commands respond with 'busy' but succeed. Treat it as success. */
if (response->status == RAZER_CMD_SUCCESSFUL ||
    response->status == RAZER_CMD_BUSY)
    return 0;
```

`razer_send_payload()` already has a 5-attempt / 10 ms retry loop immediately
around this. BUSY genuinely means "ask again", so the natural change is to retry
on BUSY and fall back to the current accept-as-success only once the retries are
exhausted — strictly better than today's behaviour and backward compatible for
whatever devices depend on that line (plausibly *write* commands, where BUSY
really can accompany success).

I have **not** submitted a patch for this, because that line looks deliberate
and I do not have the hardware coverage to know what depends on it. Flagging it
for a maintainer who does.

## Likely scope beyond this device

`RAZER_BLACKWIDOW_CHROMA_WAIT_US` (600 µs) is the wait for nearly every keyboard
in `razer_get_report_params()`, including the `default:` branch. Any keyboard
whose firmware occasionally needs longer will show the same silent `v0.0`, and
nobody would report it, because `v0.0` looks like an answer rather than an
error. If option 2 is taken, that whole class is covered at once.

## Reproducing

Read `firmware_version` in a loop and count:

```sh
for i in $(seq 60); do cat /sys/bus/hid/devices/*1532:02A2*/firmware_version; done | sort | uniq -c
```

The raw-response measurements above came from
[`tools/ornata_zero_probe.py`](../../tools/ornata_zero_probe.py) in this
repository, which talks to `hidraw` directly so the `status` byte is visible.

## Environment

| | |
|---|---|
| device | Razer Ornata V3 X, `1532:02a2`, firmware `2.0` |
| driver | `openrazer-driver-blackshark-3.12.1` (`modinfo razerkbd` → 3.12.1) |
| daemon | `openrazer-daemon` 3.12.2 |
| kernel | 7.1.4-1-cachyos |

Also present, and worth mentioning only so it is not mistaken for a second bug:
the daemon **exits** when this keyboard is attached unless it can open
`/dev/input/by-id/usb-Razer_Razer_Ornata_V3_X-event-kbd`
(`_KeyboardKeyManager` raises `PermissionError`, the udev collector thread dies,
and the daemon stops for *every* device, not just this one). Adding the user to
`input` fixes it, but note that a terminal re-login is not sufficient —
`user@1000.service` retains its old supplementary groups, so it needs
`loginctl terminate-user` or a reboot. A clearer error, or surviving the failure
for one device, would have saved some time.
