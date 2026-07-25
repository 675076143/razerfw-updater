# BlackShark V3 Pro — Windows capture runbook (Part 3, bare-metal)

Follow this on **real Windows** (Windows-To-Go USB, another PC, or dual-boot) to
capture Razer's official updater flashing the headset **`1.0 → 1.3.3`** with
**USBPcap**, then bring the capture back to the Linux box for Part 4.

> ⚠ **One-shot, irreversible, daily-driver device.** After `1.3.3` there is no
> downgrade — no second attempt. Verify every **CHECKPOINT** before you click the
> flash. A botched flash strands the device in bootloader mode, which Razer's own
> updater re-drives from (its documented recovery) — but the goal is to not get
> there. You are doing an update you are due anyway.

## What we need out of this (bring all of it back)
1. **`capture.pcapng`** — the USBPcap capture spanning the whole flash.
2. The updater's **log** — `Logs\<date>.log` next to the updater `.exe`.
3. The **version strings** the updater shows: current vs target, for **dongle and
   headset** (answers the version-scheme question — write down exactly what it
   displays, e.g. "current 1.0" or "0.2.0").
4. (Optional) the **bootloader-mode PIDs** seen during re-enumeration — we can also
   extract these from the capture on the Linux side.

## 0. Get the files onto Windows
The verified updater and this runbook are on your **"New Volume"** drive (the NTFS
data disk, same one visible from Linux):
- `razerfw\updater.exe` — sha256 `998f5f91764dbafa212ff4cfc2a4aebf80cc179042cc22ce2e05fff47e9080d4`
- `razerfw\blackshark-v3-windows-capture-runbook.md` — this file

Verify the updater in a Command Prompt before using it:
```
certutil -hashfile X:\razerfw\updater.exe SHA256
```
It must print `998f5f91764dbafa212ff4cfc2a4aebf80cc179042cc22ce2e05fff47e9080d4`
(`X:` = whatever letter the "New Volume" drive gets). If it differs, you have a
different updater build — note the actual hash; still fine as long as it targets
`1.3.3`.

## 1. Install Wireshark + USBPcap
- Install **Wireshark** from https://www.wireshark.org (64-bit).
- During setup, **check "Install USBPcap"** (the USB capture driver). If it was
  already installed without it, re-run the installer and add it.
- **Reboot** if the installer asks (the USBPcap driver needs it).

## 2. Connect the hardware (dongle-first — this matters)
The updater is **dongle-first**: on launch it waits for the **2.4 GHz dongle
(`1532:0577`)**, flashes it, then prompts you to connect the **headset via USB-C
(`1532:0576`)** for the headset firmware.
- Plug in the **dongle**.
- **Power the headset ON and confirm it's paired** to the dongle (connected).
- Have the **USB-C cable ready** for when it asks for the headset.
- Do **not** unplug the dongle at any point during the process.

## 3. Find the right USBPcap interface
USBPcap captures **per root hub** (`USBPcap1`, `USBPcap2`, …). Open Wireshark; in
the interface list you'll see the USBPcap entries.
- To find which hub your Razer device is on: click each `USBPcapN` and watch the
  little traffic sparkline while you wiggle the device, **or** just capture **all
  USBPcap interfaces at once** (select them all in Wireshark) — noisier but
  guarantees you don't miss the device or its bootloader re-enumeration. Recommended:
  **capture all USBPcap interfaces.**

## 4. Start capturing (BEFORE flashing)
- In Wireshark, select the USBPcap interface(s) → **Start** (blue shark fin).
- **CHECKPOINT:** the packet count rises when you interact with the headset/dongle.
  Capturing is confirmed *before* any flash.

## 5. Launch the updater and reach detection
- Run `updater.exe` (**Run as administrator** — raw HID access needs it).
- It should detect the **dongle** and show its current firmware version.
- **CHECKPOINT — all green before you flash:**
  - Wireshark capturing, packet count rising.
  - Updater detects the dongle and shows a current version.
  - Updater `.exe` hash verified (step 0).
  - Headset powered on + paired.
- **Write down the current + target versions shown** (dongle now; headset will show
  when it reaches that stage).

## 6. Flash (`1.0 → 1.3.3`)
- Start the update. Expected sequence:
  1. **Dongle** flashes → it re-enumerates to bootloader mode and back.
  2. Updater prompts **"connect the headset via USB-C"** (`switchtousbmode`) →
     connect the headset cable.
  3. **Headset + headset-slave** flash → headset re-enumerates to bootloader and back.
- Let it run fully to success. **Keep Wireshark capturing across the entire thing**,
  including **both** re-enumerations. Don't unplug the dongle.

## 7. Save everything
- Stop the capture (red square). **File → Save As → `capture.pcapng`** onto the
  **"New Volume"** drive: `X:\razerfw\capture.pcapng`.
- Copy the updater's **`Logs\<date>.log`** to `X:\razerfw\` too.
- (Optional) In Device Manager (View → Devices by connection) you may spot the
  bootloader device's VID/PID during re-enum — note it if easy. We can also pull it
  from the capture.

## 8. Back on Linux
Boot back into CachyOS and, in a razerfw session, say the capture is ready. The
files are on the shared drive at `/run/media/buga/New Volume/razerfw/`. We then:
- Move `capture.pcapng` + log to `~/.cache/razerfw/` (**outside the repo — it
  contains firmware**).
- Run **Part 4**: `tools/scrub_capture.py` distils it into the committed, scrubbed
  golden trace (I'll adjust the tshark field list for USBPcap's format), extract the
  bootloader PIDs, and reconcile the redacted firmware volume against the indexed
  image sizes. Then Ghidra (Part 5) + close-out (Part 6).

## Gotchas
- USBPcap grabs the **whole root hub** → lots of unrelated traffic; we filter it out
  in Part 4. Capturing everything is fine.
- The capture **contains firmware** — keep it off the repo (constraint 1).
- If the updater doesn't detect even on bare metal: confirm the headset is **on +
  paired**, run the updater **as admin**, and try unplug/replug the dongle with the
  updater open (it detects on a hot-plug *arrival* event).
