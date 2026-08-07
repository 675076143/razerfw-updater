# Feasibility: flashing the DeathAdder V2 X HyperSpeed mouse over Nordic Secure DFU from Linux

Desk research. **The body below performed no device I/O** — no Bluetooth scan, no
connect, no pairing, no writes. Two dated **addenda at the end** do report
hardware results (a read-only GATT session, and an offline package build); read
them for what has since been confirmed on the device. This document decides
whether the BLE half of
`docs/re/deathadder-v2-x-updater.md` is a safer first flash target than the USB
receiver half documented in `docs/re/razer-mouse-flash-protocol.md`.

Read those two first. This one only answers "is the BLE path survivable", and it
answers it from Nordic's own documentation and SDK source, not from the device.

## Confidence labels

Same convention as the sibling RE docs:

- **confirmed** — read directly out of a primary source (Nordic documentation,
  nRF5 SDK source, a repository's own metadata), cited with a URL. Reproducible
  by anyone.
- **inferred** — a reasonable reading that the cited sources do not prove.
- **unknown** — not established. Listed under **Open questions**.

⚠ **Nothing in the body below has been observed on this hardware** (the addenda
are the exception — see the header). Every claim about the *generic* Nordic
bootloader is confirmable; every claim about **Razer's build of that bootloader**
is at best inferred, because Razer's `sdk_config.h` is not something static RE of
the Windows updater can reach. In particular, nothing about the **bootloader**
has been observed: the addendum's GATT session reached the *application*, which
is a different program.

## Which bootloader are we talking about? — narrowed

The init packet decoded in `docs/re/deathadder-v2-x-updater.md` carries
`sd_req = [202]` and `hw_version = 52`. Cross-referencing Nordic's own FWID
table:

| field | value | meaning | confidence |
|---|---|---|---|
| `sd_req` | 202 = `0xCA` | **`s140_nrf52_7.0.1`** | **confirmed** — the FWID list in [`pc-nrfutil/nordicsemi/__main__.py`](https://github.com/NordicSemiconductor/pc-nrfutil/blob/master/nordicsemi/__main__.py) maps `0xCA` → `s140_nrf52_7.0.1` (and `0xCB` → `s132_nrf52_7.0.1`) |
| `hw_version` | 52 | nRF52 series; must **exactly** equal the bootloader's `NRF_DFU_HW_VERSION` | **confirmed** — `nrf_dfu_ver_validation.c` rejects with `NRF_DFU_EXT_ERROR_HW_VERSION_FAILURE` on `!=` |
| `boot_validation[0].type` | 1 | `VALIDATE_CRC` | **confirmed** — `boot_validation_type_t` in [`nrf_dfu_types.h`](https://github.com/DiUS/nRF5-SDK-15.3.0-reduced/blob/master/components/libraries/bootloader/dfu/nrf_dfu_types.h) is `NO_VALIDATION=0, VALIDATE_CRC=1, VALIDATE_SHA256=2, VALIDATE_ECDSA_P256_SHA256=3` |

S140 v7.0.1 ships in **nRF5 SDK 16.0.0**. S140 runs on nRF52840 / nRF52833 /
nRF52820 / nRF52811. So:

- **confirmed:** this is an **nRF5-SDK-era Secure DFU bootloader, SDK 16.0.0
  vintage** (or a later SDK repackaged against the same SoftDevice). It is *not*
  nRF Connect SDK / MCUboot — none of the nRF Connect SDK DFU documentation
  applies, and Nordic's own mobile DFU library explicitly does not cover NCS
  firmware.
- **inferred:** the silicon is one of the S140-capable nRF52 parts. The presence
  of `boot_validation` in the init packet additionally puts the *packaging* tool
  at nRF5 SDK 15.3.0 or later, consistent with 16.0.0.
- **unknown:** the exact part. `sd_req` names the SoftDevice, not the die.

This resolves most of the "which Nordic part / SoftDevice" open question carried
in `docs/re/deathadder-v2-x-updater.md`. Everything below is quoted from SDK
15.3.0–17.x documentation and 15.3.0 source; the bootloader library changed very
little between 15.3 and 17.x, but where a claim is version-sensitive it says so.

---

## 1. What Nordic Secure DFU guarantees on interruption

### 1.1 The transfer is resumable by design

**confirmed.** The Secure DFU protocol is an object-transfer protocol, not a
stream. Per Nordic's [DFU protocol
page](https://docs.nordicsemi.com/bundle/sdk_nrf5_v17.0.2/page/lib_dfu_transport.html):

> The Select request triggers the last transferred object of the specified object
> type to be selected, and it also requests information about the object (the
> maximum size, the current offset, and the current CRC). If there is no valid
> object of that type, the object type is still selected, and in this case, the
> returned CRC and offset are zero.

and

> The DFU controller must keep track of the amount of data that has been
> transferred, and based on the returned offset and CRC it can determine whether
> the data has been transferred completely and when it can send the Execute
> request.

Razer's own updater uses exactly this: `docs/re/deathadder-v2-x-updater.md`
records that `06 01`/`06 02` (Select) returning a matching offset+CRC lets it
**resume rather than restart**. So a dropped link is a resume, not a restart, and
certainly not a brick — provided the device is still in the bootloader.

**confirmed:** an aborted DFU (`NRF_DFU_EVT_DFU_ABORTED`) makes the bootloader
reset — see `dfu_observer()` in
[`nrf_bootloader.c`](https://github.com/DiUS/nRF5-SDK-15.3.0-reduced/blob/master/components/libraries/bootloader/nrf_bootloader.c).
What happens after that reset is decided entirely by §1.2 and §1.5.

### 1.2 Dual-bank vs single-bank — the crux

**confirmed**, from Nordic's [Dual-bank and single-bank
updates](https://docs.nordicsemi.com/bundle/sdk_nrf5_v16.0.0/page/lib_bootloader_dfu_banks.html)
(nRF5 SDK 16.0.0; identical wording back to 12.x):

- Dual-bank stores the received firmware in free memory and copies it into place
  during activation. It is *"the preferred method of updating firmware, because
  the current application is retained until the new firmware is verified and
  activated"*. If the transfer fails, **you can still reboot the device and start
  the existing application.**
- Single-bank overwrites the existing application in place. *"If an error occurs
  during a single-bank update, no valid application will be left on the device,
  and the device stays in DFU mode in the bootloader, where the firmware update
  process can be retried."*

Selection rules, **confirmed** from the same page:

- If `NRF_DFU_SINGLE_BANK_APP_UPDATES` is set, single-bank is preferred.
- Otherwise **all updates are dual-bank** — *unless* the new image does not fit in
  the free space, in which case the bootloader deletes the application to make
  room and the update degrades to single-bank automatically.

So the two configurations differ in **how bad the intermediate state is**, and
**not at all in whether it is recoverable**. Both end with the device in the
bootloader, retryable. That is the single most important sentence in this
document.

- **unknown** which of the two Razer's bootloader uses. It is a compile-time
  `sdk_config.h` value in a binary we do not have.
- **inferred, weakly:** dual-bank is more likely. The application is 95,380 bytes
  (~93 KB); S140 v7.0.1 occupies roughly 150 KB; the bootloader plus settings and
  MBR params costs on the order of 28 KB. On a 512 KB (nRF52833) or 1 MB
  (nRF52840) part that leaves comfortable room for a second bank. On a 192 KB
  part it would not — but a 192 KB part cannot host a 150 KB S140 plus a 93 KB
  app at all, so the part is almost certainly ≥512 KB. This is an argument from
  arithmetic, not from Razer's configuration, and it should not be leaned on.

### 1.3 Power loss during *activation* is separately handled

**confirmed.** Activation (the bank-1 → bank-0 copy in a dual-bank update) is the
one window where the running application is genuinely destroyed. Nordic states in
the [Bootloader
page](https://docs.nordicsemi.com/bundle/sdk_nrf5_v16.0.0/page/lib_bootloader.html)
that the bootloader *"ensures that copying is power fail-safe"*: progress is
written to the settings page every N pages, and *"progress stored in the settings
page allows the bootloader to resume copying the new firmware in case of
interruption (reset)"*. For bootloader updates the MBR performs the copy
(`SD_MBR_COMMAND_COPY_BL`) and continues or restarts it after any reset.

So the worst case in the activation window is: reboot → bootloader sees a partial
copy → finishes it → boots. Not a brick.

**Caveat, confirmed:** DevZone has a long-standing report that the bootloader
settings page can be [corrupted by a power-cycle during the settings
write](https://devzone.nordicsemi.com/f/nordic-q-a/24729/dfu-bootloader-s-settings-can-become-corrupt-after-a-power-cycle),
typically from brownout / undebounced reset rather than clean power removal. SDK
15+ mitigates this with a settings **backup page**
(`nrf_dfu_settings_write_and_backup`). A corrupt settings page means "no valid
app" → §1.5 → DFU mode. Still recoverable, still not a brick.

**Relevant to this device:** the mouse is AA-powered (`docs/hardware-notes.md`).
Battery death mid-flash is a realistic interruption, not a hypothetical one. It
lands in exactly the cases above.

### 1.4 The bootloader is never overwritten by an application update

**confirmed**, and this is the load-bearing safety property.

Two independent reasons:

1. **The package contains no bootloader.** The decoded init packet has
   `type = 0 (APPLICATION)`, `bl_size = 0`, `sd_size = 0`
   (`docs/re/deathadder-v2-x-updater.md`). There is no bootloader image to write.
   The bootloader's own version check confirms the separation: `fw_version_ok()`
   in
   [`nrf_dfu_ver_validation.c`](https://github.com/DiUS/nRF5-SDK-15.3.0-reduced/blob/master/components/libraries/bootloader/dfu/nrf_dfu_ver_validation.c)
   compares against `s_dfu_settings.bootloader_version` only for non-application
   types.
2. **The bootloader hardware-protects itself before doing anything.** Per Nordic's
   [Secure boot and firmware
   updates](https://docs.nordicsemi.com/bundle/sdk_nrf5_v17.0.2/page/lib_secure_boot.html):
   nRF52 devices have a BPROT or ACL peripheral that disables write access to
   flash until the next reset, and *"write access cannot be enabled again once
   disabled except through a reset"*. The bootloader *"uses this functionality to
   protect itself and the MBR as soon as it boots"*.

**Therefore an app-only DFU cannot brick the bootloader.** Combined with §1.5,
this means the device can always be talked to again.

The residual, **unknown** risk is silicon-level: a flash-write failure inside the
bootloader's own pages caused by something other than the DFU (a genuinely dying
part), and whether Razer disabled BPROT/ACL. Neither is actionable.

### 1.5 With no valid application, the bootloader always enters DFU mode

**confirmed**, read directly from `dfu_enter_check()` in
[`nrf_bootloader.c`](https://github.com/DiUS/nRF5-SDK-15.3.0-reduced/blob/master/components/libraries/bootloader/nrf_bootloader.c):

```c
static bool dfu_enter_check(void)
{
    if (!app_is_valid(crc_on_valid_app_required()))
    {
        NRF_LOG_DEBUG("DFU mode because app is not valid.");
        return true;
    }
    ...
```

The invalid-app test is **first and unconditional** — it is not gated on any
`NRF_BL_DFU_ENTER_METHOD_*` config, so no vendor configuration can turn it off.

And the inactivity timeout does not defeat it. Nordic's
[Bootloader page](https://docs.nordicsemi.com/bundle/sdk_nrf5_v16.0.0/page/lib_bootloader.html)
states: *"If there is no valid application present on the device, the reset due to
inactivity timeout will immediately put the target in DFU mode after reset."*
(Source agrees: `inactivity_timeout()` → `bootloader_reset(true)` → boot →
`dfu_enter_check()` → true.)

`app_is_valid()` here uses the boot validation recorded at install time. Because
this package declares `boot_validation.type = VALIDATE_CRC` (§0), a **partially
written or corrupted application fails the CRC at every boot** and the device
falls into DFU mode rather than jumping into garbage. That is the correct and
desired failure mode.

### 1.6 Signature and hash: rejected *before* anything is destroyed

**confirmed**, from
[`nrf_dfu_validation.c`](https://github.com/DiUS/nRF5-SDK-15.3.0-reduced/blob/master/components/libraries/bootloader/dfu/nrf_dfu_validation.c):

- The **signature** (ECDSA-P256/SHA-256 over the init command), the
  `hw_version`, the `sd_req` and the `fw_version` are all checked in
  `nrf_dfu_validation_prevalidate()`, which runs when the **init command object
  is executed** — i.e. after ~143 bytes have been transferred and **before any
  firmware data is accepted**.
- Erasure of the existing application happens in `nrf_dfu_cache_prepare()`, which
  is only reached from `update_data_addr_get()` **after** prevalidation returns
  success. The source carries the comment *"An init command should not be written
  to flash until after it's been checked here."*
- The **SHA-256 of the image** is checked in `postvalidate()` **after the whole
  data object has been received** and before activation. On failure it calls
  `nrf_dfu_bank_invalidate(&s_dfu_settings.bank_1)` — the bank is marked invalid
  and the image is **never executed**.

Practical consequences:

- Presenting a wrong, corrupt, or third-party-modified package is **safe**: it is
  rejected at the init-command stage, the running application is not touched, and
  the device is left exactly as it was. Testing the handshake with a deliberately
  bad package is therefore a cheap way to prove the transport works without
  risking the app — see Open questions.
- A truncated/corrupted *data* transfer is caught by the hash before execution.
- Nothing is ever executed that Razer did not sign.

### 1.7 One sharp edge: `fw_version = 65535`

**confirmed** from `fw_version_ok()` in `nrf_dfu_ver_validation.c`:

```c
if (!NRF_DFU_APP_DOWNGRADE_PREVENTION)      return true;
else if (p_init->fw_version >  s_dfu_settings.app_version) return true;
else if (p_init->fw_version == s_dfu_settings.app_version) return NRF_DFU_APP_ACCEPT_SAME_VERSION;
else                                        return false;
```

Razer's init packet declares `fw_version = 65535` (`0xFFFF`), the maximum. After a
**successful** install, `s_dfu_settings.app_version` becomes 65535, so re-flashing
the same package is an *equal*-version update, accepted only if
`NRF_DFU_APP_ACCEPT_SAME_VERSION` is set in Razer's bootloader (**unknown**).

Why this is a sharp edge but **not** a brick risk:

- `app_version` is only updated on a *successful* install. An interrupted or
  failed flash does not bump it, so **a retry of the same package after a failure
  always passes the version check.** The recovery loop is unaffected.
- The failure it *can* cause is refusing to re-flash an already-installed
  1.02.00, and that refusal happens at the init-command stage (§1.6), before any
  erase. Harmless.
- **inferred:** Razer presumably relies on `ACCEPT_SAME_VERSION` being enabled, or
  their own tool could not re-run either.

### 1.8 Summary answer to question 1

**Yes, Nordic Secure DFU is genuinely recoverable from an interrupted transfer,
and the dual/single-bank distinction changes the severity of the intermediate
state but not the recoverability.** In every documented failure path the device
ends up in the bootloader, advertising, and willing to accept a retry. The
bootloader is hardware-protected against being overwritten by an application
update, and bad images are rejected before execution — and, in the wrong-package
case, before the existing application is even erased.

The qualifier that matters: **this is a property of Nordic's bootloader, and we
have never seen Razer's build of it run.** All of §1 is confirmed for the generic
SDK bootloader; none of it is confirmed for this device.

---

## 2. Can it be driven from Linux over BlueZ?

### 2.1 Nordic's own tooling: no

**confirmed.** `nrfutil dfu ble` does not talk to a generic Bluetooth adapter. It
drives a Nordic nRF5 device flashed with **connectivity firmware** over a serial
port (`-ic NRF52`, plus a connectivity COM port), i.e. it needs Nordic hardware —
see the DevZone thread [nrfutil DFU BLE and connectivity
firmware](https://devzone.nordicsemi.com/f/nordic-q-a/22149/nrfutil-dfu-ble-and-connectivity-firmware).
The modern `nrfutil` (v7+) reaches the same code through
`nrfutil install nrf5sdk-tools`, which wraps the legacy implementation, so the
requirement is unchanged.

**confirmed:** the legacy implementation,
[`NordicSemiconductor/pc-nrfutil`](https://github.com/NordicSemiconductor/pc-nrfutil),
is **archived** on GitHub (`archived: true`, last push 2023-01-17).

**confirmed:** Nordic has stated they will not provide a BlueZ implementation. In
[BLE Secure DFU Controller based on
BlueZ](https://devzone.nordicsemi.com/f/nordic-q-a/38560/ble-secure-dfu-controller-based-on-bluez),
Nordic's Einar Thorsrud answers that the company does not maintain BLE DFU
implementations beyond nrfutil / the mobile libraries / nRF Connect, and points
developers at the DFU protocol documentation to write their own.

So there is **no vendor-supported headless-Linux path**. The protocol is fully
documented and third-party implementations exist.

### 2.2 Third-party implementations

Activity data below is **confirmed** — read from the GitHub API on 2026-08-07
(`pushed_at`, `stargazers_count`, `archived`).

| Project | Language / stack | Secure DFU? | Nordic HW needed? | Last push | ★ | Assessment |
|---|---|---|---|---|---|---|
| [`infsoft-locaware/nrfdfu`](https://github.com/infsoft-locaware/nrfdfu) | C; **BlueZ ≥5.49 via libsystemd sd-bus** (+`blzlib`) | **yes** — ships the SDK's `nrf_dfu_req_handler.h`; implements `OBJECT_CREATE 0x01`, `CRC_GET 0x03`, `OBJECT_EXECUTE 0x04`, `OBJECT_SELECT 0x06`, `RESPONSE 0x60` and the full extended-error string table | **no** | 2023-01-02 | 27 | **The closest prior art to what razerfw would need.** Correct transport (BlueZ D-Bus, not gatttool), complete Secure DFU, consumes an `nrfutil` zip. Dormant, small audience, but the code is the reference to port from. |
| [`bringert/nrf5-ota-dfu-python`](https://github.com/bringert/nrf5-ota-dfu-python) | Python; **`bleak`** (BlueZ D-Bus backend on Linux) | yes (legacy + secure) | **no** | 2024-10-07 | 2 | Most recent Python implementation and the right language for razerfw. Essentially unreviewed (2 stars); treat as a worked example, not a dependency. Its own TODO list is open. |
| [`thegecko/web-bluetooth-dfu`](https://github.com/thegecko/web-bluetooth-dfu) | TypeScript; Web Bluetooth | yes; advertises *"continuation of failed transfers"* and init-packet skipping | no | 2024-06-11 | 117 | Most-starred independent Secure DFU implementation. Web Bluetooth in Chrome on Linux goes through BlueZ, so it is a real Linux path — and a plausible **emergency GUI fallback**. Not embeddable in a CLI. |
| [`fanoush/dsd6-ota-dfu-python`](https://github.com/fanoush/dsd6-ota-dfu-python), [`foldedtoad/ota-dfu-python`](https://github.com/foldedtoad/ota-dfu-python) | Python; **`gatttool`** subprocess | yes | no | 2019-10-29 / 2018-11-03 | 3 / 13 | The ancestors of the above. Abandoned, and built on `gatttool`, which BlueZ deprecated. Do not build on these. |
| [`recrof/nrf_dfu_py`](https://github.com/recrof/nrf_dfu_py) | Python; `bleak` | **no — legacy DFU only** | no | 2026-02-26 | 23 | Actively maintained but the wrong protocol. Not applicable. |
| [`NordicSemiconductor/Android-DFU-Library`](https://github.com/NordicSemiconductor/Android-DFU-Library) | Kotlin/Java, Android | yes (legacy + secure) | no | **2026-08-06** | 853 | Nordic's own, actively maintained (pushed the day before this research). Not a Linux path — but the **rescue path**. See §3.3. |
| [`NordicSemiconductor/IOS-DFU-Library`](https://github.com/NordicSemiconductor/IOS-DFU-Library) | Swift, iOS | yes | no | **2026-08-06** | 588 | Same, for iOS. |

### 2.3 Is the transport itself a problem for BlueZ?

**inferred, high confidence.** No. The Secure DFU transport needs exactly three
GATT primitives: notify on the control point (`8EC90001`), write-with-response on
the control point, and write-**without**-response on the packet characteristic
(`8EC90002`). All three are first-class in BlueZ's `org.bluez.GattCharacteristic1`
D-Bus interface and in `bleak`. The 20-byte chunking Razer uses is just the ATT
MTU-23 default; a larger negotiated MTU only makes it faster, and the protocol is
offset/CRC-checked either way.

The one thing razerfw does not get for free is a **DFU package builder**: Razer
ships `Madison_Mouse.dat` + `Madison_Mouse.bin` loose, whereas every third-party
tool consumes an `nrfutil` zip (`manifest.json` + `application.dat` +
`application.bin`). Constructing that zip is trivial, offline, and verifiable
without hardware.

### 2.4 Summary answer to question 2

**Driving Secure DFU from a plain Linux host is possible and has been done, but
by nobody with institutional weight.** Nordic's own tools require Nordic hardware
and Nordic has declined to provide a BlueZ implementation. The best available
prior art is a dormant 27-star C project on BlueZ sd-bus and a 2-star Python
project on `bleak`. A razerfw implementation would be a *port with references*,
not an integration — and the reference implementations that are actually
maintained run on phones.

---

## 3. What could still go wrong for *this* device

This is the question the whole exercise turns on: **if we enter DFU mode and the
Linux transfer then fails or turns out to be unsupported, is the mouse stuck?**

### 3.1 Entering DFU mode is a Razer step — but it is a step we can already do

**confirmed** from `docs/re/deathadder-v2-x-updater.md`: DFU entry is two GATT
writes to Razer's proprietary characteristic `52401524-…` — `ENTER_BL` =
`00 02 00 00 01 02 00 00`, then `01 00`. The bytes are known. There is no
proprietary DLL involved on the mouse side: `FWUpdaterDLL.dll` is not used at all
for the BLE half.

So "entering DFU is a Razer step" is true but **cheap**: it is two
`org.bluez.GattCharacteristic1.WriteValue` calls. It does not require Windows, it
does not require reverse-engineering anything further, and unlike the receiver's
`EnterDeviceMode` it is not buried in an opaque native library.

### 3.2 Crucially, DFU entry is *self-clearing* and reversible

**confirmed**, read directly from `dfu_enter_flags_clear()` in
[`nrf_bootloader.c`](https://github.com/DiUS/nRF5-SDK-15.3.0-reduced/blob/master/components/libraries/bootloader/nrf_bootloader.c):

```c
if (NRF_BL_DFU_ENTER_METHOD_BUTTONLESS &&
   (s_dfu_settings.enter_buttonless_dfu == 1))
{
    // Clear DFU flag in flash settings.
    s_dfu_settings.enter_buttonless_dfu = 0;
    APP_ERROR_CHECK(nrf_dfu_settings_write(NULL));
}
```

The buttonless-DFU request flag is stored in flash, and the bootloader **clears it
on the boot that consumes it** — the file comment says the flags are checked
"only once after reset". Combined with §1.5, this gives:

> **If we send `ENTER_BL` and then write nothing, the device returns to the
> application on the next reset** — whether that reset comes from the inactivity
> timeout (`inactivity_timeout()` → `bootloader_reset(true)`), from a DFU abort,
> or from the user pulling the AA battery. The application is still valid, so
> `dfu_enter_check()` returns false and the bootloader boots it.

**This is the decisive asymmetry with the receiver.** On the receiver,
`EnterDeviceMode(1)` puts the device into `1532:110E` and, per Gap 7 of
`docs/re/razer-mouse-flash-protocol.md`, *"nothing in the DLL suggests a watchdog
or auto-revert"* — the only known exit is a successful `DFUExit` after a
successful program. On the mouse, doing nothing is a valid exit.

Caveats:

- **unknown** whether Razer set `NRF_BL_DFU_INACTIVITY_TIMEOUT_MS = 0`
  (disabled). If they did, the timeout escape is gone — but the battery-pull
  escape is not, because it is a plain reset and the flag has already been
  cleared in flash.
- **inferred:** the flag is cleared *before* the DFU starts, so the escape holds
  even if the transfer is attempted and fails, as long as the application was
  never erased (i.e. dual-bank, or single-bank before the erase). Once the
  application *has* been erased, §1.5 takes over and the device stays in DFU —
  which is the state §3.3 addresses.

### 3.3 The rescue path is not Razer's Windows tool

The premise of the question — "stuck in a bootloader that only Razer's Windows
tool can drive out of" — **does not hold**, because after `ENTER_BL` there is
nothing Razer-specific left:

- **confirmed** (`docs/re/deathadder-v2-x-updater.md`): the bootloader exposes the
  stock Nordic service `0000FE59`, stock characteristics `8EC90001`/`8EC90002`,
  stock opcodes, stock `60 <op> <result>` framing, and a genuine `dfu-cc`
  protobuf init packet with a real ECDSA-P256 signature. The updater's DFU stage
  is written against WinRT GATT, not against a Razer library.
- **confirmed** (`docs/re/deathadder-v2-x-updater.md`): the exact `.dat` and
  `.bin` Razer signs are already extracted and **cryptographically verified** —
  the init packet's `app_size` (95,380) and SHA-256 match the extracted image
  byte for byte.

Therefore **any** Secure DFU controller can finish the job. In particular Nordic's
own Android and iOS DFU libraries — the two most-used, most-tested Secure DFU
implementations in existence, both pushed to the day before this research — will
drive it from a phone, given an `nrfutil`-format zip built from those two files.

**inferred:** the maintainer almost certainly has a phone; the maintainer
definitively does not have Windows. The rescue path for the BLE mouse is
therefore *strictly better* than the rescue path for the USB receiver, which is
**empty**.

### 3.4 What genuinely remains dangerous

Honest list. Each of these is **unknown**, and each would degrade the picture:

1. **Does the bootloader require an encrypted/bonded link?**
   `NRF_DFU_BLE_REQUIRES_BONDS` is a compile-time option we cannot see. Evidence
   it is **off** (inferred, moderately strong): the bootloader advertises at
   **BD_ADDR + 1**, which is precisely the behaviour Nordic documents for the
   no-bonds configuration — *"If there is no bonding supported in the bootloader
   (`NRF_DFU_BLE_REQUIRES_BONDS=0`), the address will be increased by one"*, done
   to defeat the peer's GATT service cache
   ([Buttonless Secure DFU Service](https://docs.nordicsemi.com/bundle/sdk_nrf5_v17.0.2/page/service_dfu.html)).
   The manual "Add `DfuDAV2X` in Windows Bluetooth Settings" step is then best
   explained as a Windows/WinRT platform requirement rather than a bootloader
   one — Windows historically required pairing for GATT and still does for
   devices requesting encryption
   ([Windows Developer Blog](https://blogs.windows.com/windowsdeveloper/2017/01/13/new-bluetooth-features-in-creators-update-gatt-server-bluetooth-le/)).
   **But this is an inference from an address arithmetic detail, not a fact.** If
   bonds *are* required, BlueZ can still pair — it is not a blocker, only extra
   work — but the Windows-only-bond-transfer variant would be.
2. **Dual-bank or single-bank** (§1.2). Changes how ugly the intermediate state
   is, not whether it is recoverable.
3. **Whether Razer modified the bootloader.** Everything visible is stock, but the
   updater only shows the host side. A Razer-patched bootloader that, say,
   rejects unknown controllers is not excluded by anything here.
4. **Whether the mouse can be put into Bluetooth mode reliably.** The updater's UI
   requires holding left+right+middle while switching the mode slider. If the
   mouse ends up in the bootloader, it is *not a mouse* until DFU completes — the
   flash must be driven from a machine that does not need that mouse.
5. **`NRF_DFU_APP_ACCEPT_SAME_VERSION`** (§1.7). Cosmetic; fails safe.
6. **Nothing has been observed on a wire**, for either path. The BLE path's
   advantage is that its protocol is a published standard with independent
   implementations; the receiver path's bytes come from one Ghidra pass on a
   binary whose decompiler output was demonstrably lossy
   (`docs/re/razer-mouse-flash-protocol.md`, "Tooling caveat").

### 3.5 Summary answer to question 3

**The DFU-entry step does not reintroduce the receiver's unrecoverable risk.**
Entering DFU is two known GATT writes; leaving DFU without flashing is automatic
(the entry flag self-clears, and the inactivity timeout or a battery pull returns
the device to a still-valid application); and if the application *is* destroyed,
the bootloader is hardware-protected, keeps advertising, and can be finished by
any Secure DFU controller — including Nordic's actively-maintained phone apps,
using the exact signed blobs we have already extracted and hash-verified.

The scenario that would make path 2 as dangerous as path 1 requires Razer's
bootloader to be non-stock in a way nothing in the RE suggests, *and* the phone
rescue to be unavailable.

---

## 4. Does the signed package help or hurt us?

**confirmed.** The bootloader verifies the init command's ECDSA-P256/SHA-256
signature against a **public key compiled into the bootloader image**
(`nrf_dfu_validation.c`; Nordic's [Secure boot and firmware
updates](https://docs.nordicsemi.com/bundle/sdk_nrf5_v17.0.2/page/lib_secure_boot.html)
describes the MBR + bootloader as the system's Root of Trust, protected by
BPROT/ACL). Razer holds the private key.

Consequences, stated plainly:

- **We can only ever flash images Razer has signed.** A modified, recompiled, or
  home-built firmware is impossible without Razer's private key. Custom firmware
  is off the table permanently.
- **A modified image cannot brick the device either.** It is rejected at the
  init-command stage before any erase (§1.6).
- **For razerfw this is a feature.** It satisfies constraint 3 ("never write a
  firmware blob whose sha256 is absent from the index") in hardware: the device
  itself enforces the same property, independently of our index. It also means
  the extracted `.bin` in our index is provably *the* image Razer signed — the
  init packet's SHA-256 is a stronger oracle than anything we have for the
  BlackShark or the receiver.
- **It also bounds the blast radius of a razerfw bug.** No sequencing mistake on
  our side can install an image Razer did not sign.

---

## 5. Risk comparison: receiver-over-USB vs mouse-over-BLE

The practical output. `1532:009C` receiver on the left; the `009D` mouse on the
right.

| | **Receiver — USB HID, Razer proprietary** | **Mouse — BLE, Nordic Secure DFU** |
|---|---|---|
| Protocol provenance | One Ghidra pass on a 2020-vintage 6.6 MB PE32 DLL whose decompiler output was **demonstrably lossy in five places, including the success return code** | Published Nordic standard, documented by the vendor, with independent third-party implementations to diff against |
| Observed on a wire? | **No** | **No** (but the protocol has been, by everyone else) |
| Image integrity guarantee | Read-back compare in host software; the DLL's own `DFUVerify` status is **discarded by Razer's caller** | **ECDSA-P256 + SHA-256 verified by the device**, before execution; wrong image rejected before any erase |
| Erase before validation? | Erase is step 1 (`DFUErase(start,end)`), unconditional | **No** — signature checked first, erase only after (§1.6) |
| Bootloader entry | `REPORT(0x00,0x04,2,mode=1)` — one byte away from OpenRazer's clamped `device_mode`; **irreversible as far as anyone knows** | Two known GATT writes; **self-clearing**, reverts on timeout or battery pull if nothing was written (§3.2) |
| Exit without flashing | **Unknown that one exists.** Gap 7: *"whether anything short of a successful `DFUExit` returns it to application mode"* is unanswered; no watchdog or auto-revert found | **Confirmed** — inactivity timeout / reset with a valid app boots the app |
| Behaviour after a failed program | **Unknown** (Gap 7, *"the gap that matters most"*) | **Confirmed** — stays in DFU, retryable; resume via Select offset+CRC |
| Can the bootloader be destroyed? | Unknown; erase range is host-supplied (`StartAddr`/`EndAddr` from the HEX file) | **No** — app-only package, plus BPROT/ACL self-protection (§1.4) |
| Bootloader PID / identity | `1532:110E`, **vendor-declared, never observed** | `DfuDAV2X` at BD_ADDR+1, **vendor-declared, never observed** |
| Rescue if we fail | **None.** No Windows machine, no second controller, no published tool | **Nordic's Android/iOS DFU apps**, actively maintained, driving the same signed blobs we already extracted |
| Host tooling maturity on Linux | Would be written from scratch against unvalidated RE | Port from a dormant BlueZ C implementation and a `bleak` Python one; protocol independently specified |
| Timing unknowns | Re-enumeration delay (Gap 5), erase duration vs a 3×5 polling budget (Gap 6), `delaytime` PID-conditional | Resume-driven; no host-side timing constants to guess |
| Device is the maintainer's daily driver? | Receiver: annoying to lose, not the audio device | Mouse: annoying to lose, and unusable while in DFU |

The pattern: **for the receiver, the three things that decide whether a mistake is
survivable are all `unknown`. For the mouse, all three are `confirmed` — for the
generic bootloader.**

---

## 6. Recommendation

**The BLE path is a genuinely safer first target, and the DFU-entry step does not
reintroduce the receiver's unrecoverable risk.** Recommended, with conditions.

The reasoning in one paragraph: every failure mode of the mouse path terminates in
"device sits in a hardware-protected bootloader, advertising, waiting for a
retry", and that state is exitable by three independent means (retry from Linux,
retry from a phone running Nordic's own maintained library, or — if nothing was
written yet — simply waiting or pulling the battery). Every failure mode of the
receiver path terminates in a state whose exit is explicitly recorded as unknown,
with no second controller in existence for this maintainer. The mouse path also
inherits a cryptographic correctness oracle the receiver path does not have.

**But this is a recommendation about *relative* risk, and it is built on a
generic-bootloader argument, not on this device.** The honest headline answer to
"is it safe enough to build" is:

> **Cannot be fully determined without testing on hardware.** What *can* be
> determined without hardware — and has been — is that the mouse path's failure
> modes are documented, bounded, and rescuable, whereas the receiver path's are
> not. That is a strong ordering, not a green light.

### ⚠ This intersects CLAUDE.md constraint 7 — read before acting on anything below

**Constraint 7 forbids sending a bootloader-entry command to any device until a
reviewed flasher exists, "not as a probe".** Everything in this section that
involves `ENTER_BL` — Recommendation 2, and Open questions 2, 3 and 4 — is
**blocked by that constraint today.** Nothing in this document authorises them,
and no agent should treat this research as permission.

What this research *does* do is put a qualification on constraint 7's stated
reason. The constraint is justified by "Razer's Windows updater is the only known
tool that can drive a device in bootloader mode, and there is no Windows machine
here". That is **confirmed true for the receiver** and **not true for the
mouse** (§3.3): the mouse's bootloader is stock Nordic Secure DFU, and Nordic's
own maintained Android/iOS libraries can drive it with the signed blobs already
in hand. Whether that difference warrants narrowing constraint 7 to the receiver
is a **maintainer decision**, to be made explicitly in conversation — not
something to infer from this file. The three sub-claims it would rest on
(bootloader is stock, bonds not required, phone rescue actually works) are all
still `inferred` or `unknown`, and Open question 7 is the only one of them that
can be closed with zero device I/O.

Recommendation 1 and Open question 7 are entirely offline and are **not** blocked.

### Conditions, in order

1. **Do not send `ENTER_BL` until the rescue path is proven end-to-end offline.**
   Build the `nrfutil` zip (`manifest.json` + `application.dat` +
   `application.bin`) from the extracted, hash-verified blobs, and confirm a
   phone-side Secure DFU app accepts and parses it. This costs nothing and needs
   no device.
2. **Prove the transport before proving the flash.** §1.6 means a *deliberately
   invalid* init command (e.g. one byte of the signature flipped) is rejected
   before any erase and leaves the device untouched. That is a real, non-
   destructive end-to-end test of connect → notify → Create → write → response
   framing, on the actual bootloader. It is the highest-value experiment
   available and it does not risk the application.
3. **Treat `ENTER_BL` as gated, per-instance, explicit confirmation** — the same
   discipline CLAUDE.md already demands for hardware writes. Even though it is
   reversible, it makes the mouse unusable until it is undone.
4. **Never send the receiver's `EnterDeviceMode(mode=1)`.** Nothing in this
   research improves that path. The `0x00`/`0x04` safety note in
   `docs/re/razer-mouse-flash-protocol.md` stands unchanged.
5. **Do not build a razerfw BLE transport on `gatttool`.** BlueZ D-Bus (directly
   or via `bleak`) only.
6. Preserve the phase-3 discipline: golden traces and `ReplayTransport` first.
   The BLE path is *easier* to trace than the USB one — BlueZ can capture HCI
   with `btmon`/`wireshark` on the same machine that drives the transfer, so
   unlike the BlackShark there is no bare-metal-Windows blocker.

### What this does *not* recommend

It does not recommend flashing the mouse. It recommends that **if** a Razer flash
path is ever attempted on this hardware, the mouse-over-BLE path is the one to
build and validate first, and the receiver path should wait for either a capture
or a sacrificial receiver.

---

## Open questions

| # | Question | Status | What would settle it |
|---|---|---|---|
| 1 | **Dual-bank or single-bank** in Razer's bootloader | unknown | Only observable during a real update (the Select-data response's `max_size` is the per-object chunk size, not the bank size, so it does not reveal this). Or: dump the bootloader — not possible without debug access. |
| 2 | **Is `NRF_DFU_BLE_REQUIRES_BONDS` off?** | inferred off, from the BD_ADDR+1 advertising behaviour | A single connect attempt to the bootloader from BlueZ after `ENTER_BL`. Requires DFU entry, so it is not free — but it is reversible (§3.2). |
| 3 | **Is `NRF_BL_DFU_INACTIVITY_TIMEOUT_MS` non-zero?** Decides whether the "do nothing and it comes back" escape is automatic or needs a battery pull | unknown | Enter DFU, write nothing, wait. Reversible either way. |
| 4 | **Is the bootloader stock?** | inferred stock, from stock UUIDs/opcodes/framing and a genuine `dfu-cc` package | The invalid-signature probe in Recommendation 2 — a stock bootloader answers `60 01 <ext-error>` with a recognisable extended error code. **Non-destructive.** This is the single highest-value test. |
| 5 | **`NRF_DFU_APP_ACCEPT_SAME_VERSION`** — can 1.02.00 be re-flashed after it is installed? | unknown | Re-run the init-command stage after a successful install. Fails safe; low priority. |
| 6 | **Which nRF52 part** | inferred: an S140-capable part, ≥512 KB flash | Not needed. `sd_req = 0xCA` already pins the SoftDevice; the die does not matter to a DFU controller. |
| 7 | **Does a phone-side Secure DFU app accept a zip built from Razer's `.dat`/`.bin`?** | **mostly closed 2026-08-07** — see below | Remaining step needs a phone: load the built zip into nRF Connect / nRF Device Firmware Update and confirm it parses. |
| 8 | **Can the mouse's current firmware version be read at all from Linux?** | **✅ CLOSED 2026-08-07 — yes.** Read `1.00.07` over BlueZ GATT, read-only. See the addendum below and `docs/hardware-notes.md`. | — |

### The smallest test that would settle the headline question

**Question 8, then question 4.** Together they cost one read-only GATT session
plus one reversible DFU entry with a deliberately-invalid init command, and they
answer: can BlueZ reach Razer's proprietary service; can BlueZ reach the
bootloader; is the bootloader stock enough to reject a bad package the way the SDK
says it should. If all three hold, everything in §1 transfers from "confirmed for
Nordic's bootloader" to "confirmed for this device", and the recommendation
hardens from *relative* to *absolute*. If any fails, stop — and the receiver path
is no better.

Neither test writes firmware. Neither is a flash. **Question 8 is read-only.
Question 4 requires `ENTER_BL` and is therefore blocked by constraint 7** until
the maintainer says otherwise — see the warning in §6. Both are device I/O and
out of scope for this document, which performed none.

---

## Addendum 2026-08-07 — the rescue package is built and validates (offline)

Open question 7's offline half is done. A standard `nrfutil`-layout package was
assembled from the already-extracted, hash-verified blobs and validated by
parsing it exactly as a Nordic DFU host library does. **No device was touched.**

Package (kept **outside the repo**, at
`~/.cache/razerfw/deathadder-fw/DeathAdderV2X_mouse_1.02.00_rescue.zip`,
sha256 `34795c0ced802d221e60a78f269da3dd87c8e8e81c2b180d975ffe7ea4ee6c9b`):

```
manifest.json      148 B   {"manifest":{"application":{"bin_file":…,"dat_file":…}}}
application.dat    143 B   Madison_Mouse.dat  (2aaa2fe6…)
application.bin  95380 B   Madison_Mouse.bin  (d1e0274f…)
```

Init packet decoded from the raw protobuf — every field the device checks:

| field | value | note |
|---|---|---|
| signature type | `0` | ECDSA_P256_SHA256, 64-byte signature present |
| `fw_version` | `65535` | the sharp edge flagged in §1.7 |
| `hw_version` | `52` | nRF52 |
| `sd_req` | `[202]` = `0xCA` | `s140_nrf52_7.0.1`, pinning the SDK generation |
| `fw_type` | `0` | APPLICATION |
| **`bl_size`** | **`0`** | **independently confirms §1.4 — an application update cannot touch the bootloader** |
| `app_size` | `95380` | **equals** the image length |
| `hash_type` / hash | `3` (SHA256) | byte-reversed digest **equals** `sha256(application.bin)` |

**Status: `confirmed` that the package is a well-formed, correctly signed Nordic
Secure DFU application package**, self-consistent on both cross-checks the
bootloader itself performs (size and hash). What is **not** yet confirmed is the
last mile — that a phone app *in practice* loads it — which needs a phone and is
the only part of question 7 still open. That step requires no hardware risk: the
app can be pointed at the zip and allowed to fail to find a device.

Nothing here weakens the §6 conditions or constraint 7. It closes the
**precondition** for condition 1 — the rescue package now exists and is provably
well-formed — rather than authorising anything downstream of it.

---

## Addendum 2026-08-07 (2) — open question 8 closed on hardware, read-only

The mouse was switched to Bluetooth mode by the maintainer. **No DFU entry, no
`ENTER_BL`, no writes to flash** — passive GATT reads plus one `GET_FWVER`
command frame, guarded so no other frame could be sent.

**Result: yes, BlueZ can reach and drive Razer's proprietary BLE service, and the
mouse's own firmware version is `1.00.07`.** Full detail in
`docs/hardware-notes.md`. What this changes here:

| was | now |
|---|---|
| §3.1 "entering DFU mode is a Razer step — but a step we can already do" was **inferred** from the decompile | The *transport* half is **confirmed**: BlueZ reaches `52401523-…`, writes to `…1524`, and receives notifications on `…1525` with the vendor's own success framing. Only `ENTER_BL` itself remains untried. |
| `009D` = BLE PnP PID under vendor `068E` — **inferred** from the decompile | **confirmed** — the device's own PnP ID characteristic (`0x2a50`) reads `02 8E 06 9D 00 01 00`. |
| Mouse firmware version — **unknown**, no read path | **`1.00.07`**, read from Linux. Both halves of the product are on `1.00.07` against the `1.02.00` target. |

Two cautions for anyone building on this:

1. **Subscribe, do not read.** A plain `ReadValue` on `…1525`, or taking the
   first notification, returns a *wrong* version — `0.04.00` was observed. Several
   transient replies carry `a[7]` of `0x01`/`0x03`. Razer's guard
   (`a[0] >= 1 && a[7] == 0x02`) exists for this reason and must be reproduced.
2. A third characteristic **`52401526-…` (read/notify)** exists that the static RE
   did not mention. Purpose unknown.

**This does not move the constraint-7 decision.** It confirms the transport and
the read path; it says nothing about whether Razer's bootloader is stock, which
is open question 4 and still needs `ENTER_BL`. The recommendation in §6 stands
exactly as written, with its conditions in order.
