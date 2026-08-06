# BlackShark V3 Pro — USB flash capture notes (Part 3)

> ## Status: **BLOCKED INDEFINITELY — no Windows machine available** (2026-08-06)
>
> This capture is **not pending; it is abandoned.** Everything below establishes
> that it can only be done on **bare-metal Windows**, and the maintainer has no
> Windows machine and none is coming. There is therefore **no golden trace**, and
> `ReplayTransport` has no oracle to validate against.
>
> Phase 3a's Part 3 was **superseded** by
> `docs/superpowers/specs/2026-08-06-razerfw-phase3a-mouse-static-re-design.md`,
> which pivots to **static-only RE** on a second device. The outcome of that pivot
> is `docs/re/razer-mouse-flash-protocol.md` — a byte-level protocol read out of
> `FWUpdaterDLL.dll`, with **no capture behind any of it**.
>
> The runbook below is kept **verbatim and still valid**: if a Windows machine
> ever appears, it is the method to follow, and the golden-trace tooling
> (`transport/golden_trace.py`, `tools/scrub_capture.py`) is built and waiting.

Provenance and method for the phase-3a dynamic capture of Razer's official updater
flashing the headset `1.0 → 1.3.3`. No firmware bytes here; the raw capture stays
outside the repo.

## ⚠ Finding: the flash CANNOT be driven through a VM or Wine (2026-07-25)

The phase-3a spec assumed a Windows guest under qemu/KVM (or VirtualBox) with USB
passthrough would drive the flash while host `usbmon` captured it. **In practice
the updater never even detected the device through any virtualized/translated USB
stack.** Attempts, in order:

- **VirtualBox** — the guest's Device Manager enumerated the headset, but Razer's
  updater never completed its Airoha HID handshake. Contributing factors found: the
  **Oracle Extension Pack was not installed** (so only USB 1.1/OHCI passthrough was
  available; xHCI was enabled but non-functional), and this is a **full-speed (12M)
  composite audio+HID device**. Switching the controller and broadening the USB
  filter (VID `1532`, blank PID — needed so the filter survives the mid-flash
  re-enumeration) did not make the updater detect it.
- **qemu/KVM** — `-device usb-host,vendorid=0x1532` passed the device cleanly (udev
  `OWNER` rule for host access; disk reused from the VirtualBox VDI via
  `qemu-img convert`). Device present in the guest, **updater still did not detect**.
- **Wine on the host** — the updater is **.NET Framework 4.7.2** P/Invoking into
  **native Airoha USB DLLs**; community reports + our setup confirm this vendor-HID
  flash path does not work under Wine's HID translation. Not pursued to a flash.
- **No bare-metal Windows on this machine** — the only NTFS partition (`sda2`,
  "New Volume") is a data drive; the sole bootloader is Limine (CachyOS).

**Root cause (working conclusion):** the Airoha updater's flash handshake is
timing/enumeration-sensitive in a way that host-side USB passthrough and Wine do
not reproduce faithfully. **Bare-metal Windows is required to run the updater.**

Not fully ruled out as a *contributing* factor: device state (the `0577` is a
wireless receiver — the headset must be powered on and paired; the updater is also
**dongle-first**, see below). But the virtualization limitation is the dominant,
well-documented blocker.

## Revised capture method: bare-metal Windows + USBPcap

- Run Razer's updater on **real Windows** (another PC, a Windows-To-Go USB, or a
  dual-boot install). The updater is the `v1.3.3_r1` build, `.exe` sha256
  `998f5f91764dbafa212ff4cfc2a4aebf80cc179042cc22ce2e05fff47e9080d4`.
- Capture with **USBPcap** (bundled with Wireshark on Windows), on the root hub the
  headset/dongle sit under, spanning the whole flash incl. the re-enumeration to
  bootloader mode. Save `capture.pcapng`.
- Bring `capture.pcapng` back to this Linux box for **Part 4** distillation. Our
  scrubber (`tools/scrub_capture.py`) reads it via `tshark`; USBPcap uses a
  different pseudo-header than Linux usbmon, so the `-e` field list in
  `parse_tshark_fields` / `run_tshark` will need a small adjustment for USBPcap
  (e.g. `usb.transfer_type`, `usb.capdata`, and the setup fields still exist; verify
  direction/endpoint fields). The scrub/redaction + firmware-free guard are
  format-agnostic. **The capture stays outside the repo (contains firmware).**

## Updater workflow notes (from the .NET decompile — matters for the capture)

- **Dongle-first.** `Is Headset Only` = FALSE for this device, so on launch the
  updater calls `IsDongleConnected()` and waits for the **`0577` dongle**; in its
  dongle stage it *ignores* the headset. It flashes the dongle, then prompts to
  connect the headset via USB-C (`switchtousbmode` / `connectheadsetusetypec`) and
  flashes the headset + headset-slave. Detection is a real Airoha HID handshake
  (`InitializeAirohaSDKEx` / `GetDeviceHandleEx`), not mere USB enumeration.
- So a complete capture flashes **all three images** (dongle + headset-master +
  headset-slave) and re-enumerates **twice** (dongle bootloader, headset bootloader)
  — record both bootloader PIDs.
- Keep the dongle plugged throughout (`nounglugdongle` / `donotunplugcontrolhub`).
- The updater logs verbosely via log4net to a `Logs\<date>.log` next to the exe —
  grab it alongside the capture; it narrates each stage.

## If a real-Windows capture stays infeasible

Phase 3a degrades to **static-only RE**: reverse the Airoha flash protocol from
`FWUpdaterDLL.dll` / `AirohaHidCoreDll.dll` in Ghidra (Part 5) and write
`blackshark-v3-flash-protocol.md` from that alone. The golden-trace fixture and the
version-scheme confirmation are then deferred to whenever a bare-metal capture (or
the eventual real flash) becomes possible. The index completion (Part 1) and the
golden-trace tooling (Part 2) already landed and are unaffected.
