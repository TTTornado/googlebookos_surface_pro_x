# Build

The sole default product line is **Hybrid**: SQ1/SQ2 share Linux `6.18.60-sq2-android1`, Mesa GLES/Turnip + QTI gralloc/mapper5/HWC + native OMX. See [DEVELOPMENT](DEVELOPMENT.md) for general delivery rules.

## 1. Entrypoint

Run the read-only checks on x86_64 Linux or WSL. Both entry points share the same implementation. They never install tools, download assets, generate keys or create input directories.

```sh
python3 scripts/doctor.py --verbose
python3 scripts/build.py doctor --json
python3 scripts/doctor.py --toolchains
python3 scripts/doctor.py --inputs --private-root private/build-inputs
```

- The default checks base tools and prepared inputs for a fresh Hybrid image. Both filters can be combined. Exit **0** means selected checks passed, **2** indicates blockers or invalid arguments, and **1** indicates a diagnostic error. Auxiliary tools and optional HAL platform inputs produce warnings. JSON always reports `build_verified: false`.
- `--inputs` reuses importer checks for manifests, referenced files, camera and sensor bundles. Module checks may call `modinfo`. OEM counts come from local manifests without rehashing all assets. Component reuse, alternate Mica OTA bases, signing consistency and hardware validation are outside the check.
- Both full-image and doctor accept `--android-sdk`, `--android-ndk` and `--cross-compile`. See [dependencies](DEPENDENCIES.md) and [toolchains.json](../configs/toolchains.json). Successful full-image commands save a local `BUILD-ENVIRONMENT.json` with Git commit, detected tools, versions, paths and default manifest hashes. Keep it local. These hashes do not cover every file or custom input override.

Built-in audio applies `prepare-sq2-primary-audio.py` by default after runtime library replacement: 48 kHz PRIMARY uses 10 ms frame writes, and the physical playback proxy retains at least a 5760-frame buffer request. Input is a microphone-fixed donor HAL; reusing an already-fixed version skips re-patching, and unknown inputs fail explicitly at build time. See [Internal Speakers](SPEAKER-LOUDNESS.md) for boundaries.

```sh
python3 scripts/build.py --private-root PREPARED_INPUTS --output FRESH_LINUX_OUTPUT
```

- Omitting the subcommand defaults to `full-image`; `--graphics` only accepts `hybrid`.
- The default 8 GiB disk contains compacted `super`, `metadata`, `misc`, `SQ2PROBE` and `userdata`. Adjust sizes with `--size-gib` and `--esp-mib`. Preserving the original 39 partitions requires `--template PATH --preserve-template-layout`.
- `compile` builds kernel components only; `verify`/`package` verify/copy the legacy pinned package; `--esp-only` outputs only the boot partition.
- Output must be a fresh directory on a Linux filesystem; do not run source builds directly on NTFS/9p.
- Dependency preparation runs on an original SQ1/SQ2 Windows installation; see [DEPENDENCIES](DEPENDENCIES.md).
- Boot origin EFI is built from GNU-EFI source: prepare [the matching revision](https://github.com/ncroxon/gnu-efi/tree/aeee48d838d40e8ef787748d5dc066ea2fb99dbe) at `PRIVATE_ROOT/kernel-6.18/gnu-efi`, or pass `--boot-gnu-efi DIR`. The Linux host requires `patchelf`, `make`, and AArch64 GCC/binutils supporting `efi-app-aarch64`.
- Reusing a completed source-compiled kernel via `--reuse-components` requires `patches/spx-portable-boot/` fixes and matching modules; the boot ESP must be writable to record the boot origin.

### Stock Googlebook OS User Policy & Optional Extensions

Foreground users can view status and choose Vulkan drivers for their own apps. Device-wide settings, touch calibration changes, OTA operations and internal disk installation require Android's `FLAG_ADMIN`. Neither user ID 0 nor 10 grants privileges by itself. Switching to the background system user is unnecessary. Helpers recheck the foreground user when handling writes and deny requests if the identity changes or required permissions cannot be verified. Automatic calibration prompts also require a foreground administrator who has completed setup.

`full-image` always compiles from pure KSU-free kernel source (`--reuse-components` may be used for fast reuse; `patches/kernel-6.18-surface-baseline.patch` and `configs/kernel-6.18-hybrid.config` exclude all KernelSU code and config options) and builds clean stock Googlebook OS: HSUM multi-user policy, stock SetupWizard/Login, ext4 FBE v2 (`fileencryption=aes-256-xts:aes-256-cts:v2`) on `/data`, stock lockscreen behavior, and manual touch calibration (automatic calibration launch only triggers when `sq2.calibration_autolaunch=1` is present on the kernel cmdline). KernelSU (`--with-ksu`, `--kernel-mode prebuilt`, and KSU module bundling options) is removed from builds (users needing KernelSU should patch/install it post-build), and `FULL-IMAGE.json` records `kernel_purity` (`python3 tools/kernel_purity_audit.py --image <Image> --initramfs <initramfs.cpio.gz> --strict-clean --json`):

- `--with-custom-wallpaper`: bind-mount `DefaultWallpaperOverlayMica.apk`.
- `--disable-fbe`: omit `fileencryption=aes-256-xts:aes-256-cts:v2` from `/data` in `fstab`.

To convert an existing `pre2` `EFI/SQ2Nat/initramfs.cpio.gz` into the clean stock baseline (verifying `ota-files.tsv` SHA-256 first, using Python 3.11+ and `sh`, and keeping normal/rescue archives and `userdata` isolated):

```sh
python3 scripts/build.py stock-user --base initramfs.cpio.gz \
  --expected-base-sha256 "$INITRAMFS_SHA256" \
  --output out/stock-user-clean/initramfs.cpio.gz
```

`stock-user` strips legacy single-user, HOME-rewrite, first-boot setup-skip, and lockscreen-fabrication hooks, strips KernelSU userspace and custom wallpaper, enables ext4 FBE v2 on `/data`, and syncs the multi-user + `FLAG_ADMIN`-guarded `touch-calibration-boot`, `spx-advanced-control-boot`, and `spx-ota-boot` helpers by default (optional flags: `--with-wallpaper`, `--disable-fbe`, `--no-sync-helpers`).

- Validation status: QEMU cold-reboot end-to-end validation with stock `SyntheticPasswordManager`, `gatekeeper_nonsecure`, `keystore2`/`sq2_keymint`, and `vold` ext4 FBE v2 passed (`out/research/android-fbe/FRAMEWORK.md`); full GUI, SetupWizard, login, and user switching on real SQ1/SQ2 hardware still await device testing.
- With ADB authorized, run `python3 tools/stock_user_status.py -s <serial>` before setup, after switching users, and after unlocking following a reboot to inspect foreground user, setup, unlock state, service processes, and encryption properties (a `null` field means unavailable or unknown). The `pre2` donor still uses software Gatekeeper and KeyMint, so do not confuse passing FBE tests with hardware-backed credential security; test only with throwaway accounts and isolated storage.

## 2. Private Inputs

Default root `private/build-inputs/` (relocatable via `--private-root`):

```text
RESOURCE-MANIFEST.json
mica/MICA-RECOVERY.json
mica/slices/                       # Six official slot A partitions
mica/android/                      # Matching framework JARs, properties and SELinux contexts
kernel-6.18/
  source/SOURCE.json, source.tar.gz
  firmware/, EFI/SQ2Nat/, bootloader/BOOTAA64.EFI, gnu-efi/
  toolchain.tar.gz                 # kernel compiler fallback archive
full-image-runtime/
  INPUTS.json, records.json, files/
camera/CAMERA.json + ELF
sensors/sensors-bundle.json + files
```

On x86_64 Linux or WSL, prepare the Android base from Google recovery and ARM64 GRUB from pinned Ubuntu packages. Omit `--download` with a populated cache. This step only creates inputs. See [dependencies](DEPENDENCIES.md) for runtime, firmware, launchers and HALs.

```sh
python3 scripts/build.py prepare-base --download
python3 scripts/build.py prepare-platform --download
python3 scripts/build.py prepare-camera --download
# Experimental Microsoft firmware requires the prepared OEM export
python3 scripts/build.py prepare-venus --profile 00079
python3 scripts/build.py prepare-sensors --download
python3 scripts/build.py prepare-firmware
python3 scripts/build.py prepare-efi --el2-inputs private/el2
python3 scripts/build.py doctor --inputs
```

[prepare-runtime](DEPENDENCIES.md#prepare-runtime) builds the components. Run `python3 scripts/build.py prepare-runtime --publish` with the same `--work` to verify and stage full-image inputs. Move any different existing version to a backup location first.

The historical baseline uses [00042](DEPENDENCIES.md#prepare-venus). Rebuild both the sensor EFI and kernel modules when switching Venus versions.

The platform step compiles the camera provider, sensor sub-HAL, GNSS and face services. The camera step explicitly downloads two third-party Quest 2 v77 ranges. Omit `--download` with a populated cache. For Windows downloads and offline WSL builds, see [platform inputs](DEPENDENCIES.md#prepare-platform) and [camera packaging](CAMERA-BUILD.md). Supply the [paired EL2 inputs](DEPENDENCIES.md#prepare-efi). Use `prepare-efi --router-only` to build just the model router. Full builds also require the runtime.

The standard build uses the paired kernel export `dtbs/qcom/sc8180x-surface-pro-x.dtb` and the repository GPU policies. The models share the kernel and initramfs. The default uses `surface-prepared/surface-assets/EFI/SQ2Nat/tcblaunch.exe` beside the input root and the sensor bundle's paired `qebspilaa64.efi`. Select upgraded slices with `--mica-ota-base`.

Legacy builds require an explicit `--template PATH`, legacy `kernel-6.18/board.dts`, EFI and framework inputs (`suspend/desktop-services.jar`, `typec/services.jar`). Add `--preserve-template-layout` to keep the complete layout. Use a separate fresh input root for legacy imports to avoid overwriting generated GRUB.

Component input sources:

| Component | Preparation | Notes |
| --- | --- | --- |
| Camera | `scripts/build.py prepare-camera` | Reuses the prepared platform. Full-image builds compile the matching modules. See [CAMERA-BUILD](CAMERA-BUILD.md) |
| Sensors | `scripts/build.py prepare-sensors` | ALS/accelerometer/SLPI/RPC/overlay, see [SENSORS](SENSORS.md) |
| Type-C / Multi-display / ADB | Default `full_image_typec.py`, rebuilds matching modules from source + native Settings entry | Shared `services.jar` and Java/smali/SDK tools, see [TYPEC](TYPEC.md) |
| Suspend | Process `mica/android/desktop-services.jar` during assembly | Original JAR from the same Android system, see [SUSPEND](SUSPEND.md) |

Missing inputs fail explicitly; do not bypass ABI/pairing checks by altering version numbers or reusing old modules.

## 3. Build Order

```text
Shared platform dependencies + matching 6.18 kernel build tree
 ├─ Camera source → driver/AIDL/HAL/ISP/mapper/allocator → camera/CAMERA.json
 └─ Sensor source + shared OEM assets → modules/SubHal/overlay/RPC/SLPI EFI → sensors-bundle.json
                                   ↓
full-image: prepare kernel source → display/A6xx patches → Image/modules/DTB → out-of-tree modules/depmod
                                   ↓
Rebuild matching modules (or explicitly reuse components) → Hybrid graphics integration → touch wizard → install camera/sensors
                                   ↓
Venus suspend handshake + desktop-services.jar patch + one-time suspend settings migration
                                   ↓
Strip personal credentials and retain first-time setup → rebuild initramfs → pair EFI/SLPI firmware/device DT
                                   ↓
Mica system partitions + fresh userdata/metadata → GPT/ESP/filesystem readback → IMG/IMG.GZ/manifests
```

Camera and sensor bundles must be prepared before the full kernel build.

## 4. Reusing Completed Components

```sh
python3 scripts/build.py --private-root PREPARED_INPUTS --reuse-components REUSE.json --output FRESH_LINUX_OUTPUT --jobs 8
```

The reuse manifest is generated by `full_image_reuse.py` with explicit hashes; it reuses Image/all modules, camera, sensors, Mesa, and glue while still performing full disk assembly and verification. When only the touch wizard Java/Manifest changes, the old APK is automatically invalidated and rebuilt.

When only Venus needs refreshing, rebuild it first before reusing:

```sh
python3 scripts/rebuild-hybrid-venus.py --reuse-components PREV_REUSE.json \
  --kernel-build MATCHED_KOUT --source PREV_VENUS_SOURCE --output FRESH_VENUS_OUTPUT
python3 scripts/build.py --reuse-components FRESH_VENUS_OUTPUT/REUSE.json \
  --private-root PREPARED_INPUTS --output FRESH_IMAGE_OUTPUT
```

## 5. Artifacts

| Path (relative to OUTPUT) | Meaning |
| --- | --- |
| `kernel-build/`, `kernel-export/` | Kernel build tree, Image, module stage, DTB, and command records |
| `camera-sensors/`, `camera-camss/` | Component outputs matching this kernel build |
| `paired/EFI/SQ2Nat/` | First-pass paired boot bundle |
| `paired/EFI/SQ2Nat/PRIVACY.json` | Identity cleanup and first-time setup skip record |
| `disk/work/esp-tree/` | ESP tree after storage adaptation, normal/rescue entries, and SQ1/SQ2 routing |
| `disk/surface-pro-x-6.18-hybrid-generic.img(.gz)` | Full sparse disk image and compressed archive |
| `disk/IMAGE-MANIFEST.json`, `disk/LAYOUT.json` | Image result and partition layout |
| `ota/surface-pro-x-6.18-hybrid-ota-*.tar.gz`, `ota/OTA-MANIFEST.json`, `ota/SHA256SUMS` | OTA update archive, file manifest, and checksums |
| `FULL-IMAGE.json`, `BUILD-COMMANDS.json` | End-to-end result, commands, and log locations |

## 6. First Boot and Privacy

After Android finishes booting and the current user is user 0, `surface-first-boot` sets `device_provisioned=1` / `user_setup_complete=1`, disables installed setup wizards, and launches HOME; on success it writes `/data/system/surface-first-boot-v1`, otherwise it retries next boot.

The image strips inherited accounts, Wi-Fi, and SSH credentials, locks root, disables SSH by default, and uses fresh userdata/metadata without disabling captive portal detection or pre-provisioning networks. Skipping Android first-time setup does not skip the standalone touch calibration wizard. See [IMAGE](IMAGE.md) for details.

### Hybrid Source Build: QCOM Submission Optimization

Default source builds append MSM shared submission patches and GPUVM reservation v2 patches to the Adreno patch series. QCOM userspace is built from repository source and the GSL donor in private inputs, requiring Android NDK AArch64 API 35 clang (configurable via `SQ2_ANDROID_CC`), `readelf`, and `patchelf` supporting `--rename-dynamic-symbols`.

Hybrid continues to use Mesa GLES/Turnip, QTI gralloc/mapper5/HWC, and native OMX. Regular apps opening MSM via QCOM/GSL enable `VM_BIND` by default; system, isolated, and SDK sandbox UIDs are excluded. BO sharing policy remains `exclude`, reusing sync preparation templates when handle, access flags, queue, and sharing state match while re-collecting fences per submission.

### OMX Low-Latency Remote Control

The bridge maps `LOWLATENCY_MODE` to Venus zero-display-latency control. When decoding has not started, OMX warm-up stop returns only VB2 buffers held by software without sending FLUSH to an unstarted firmware session; active sessions still wait for real HFI confirmation. Updates require rebuilding and packaging the bridge library and paired `venus-dec.ko`.

## 7. Boundaries

### Advanced Settings: Vulkan Configuration, Performance Mode, and Touch

The Hybrid full image builds and installs `SurfaceAdvancedControl.apk` from `probe/advanced-control/` and integrates `/bin/spx-advanced-control-boot` into initramfs, switching UI strings automatically between Chinese and English.

- **Top-level selection page**: Includes **Vulkan Configuration**, **Performance Mode**, and **Touch**.
- **Vulkan Configuration**: Supports changing global default policy (Auto Policy / MESA / Qcom in `persist.sq2.vulkan.driver`; system UIDs `< 10000` and `com.android.systemui` remain forced onto Mesa Turnip) and per-app overrides (`persist.sq2.vulkan.app.<user>.<package>`, overridden apps pinned to top); environment/boot overrides, rescue mode, and Zygote protection take precedence, and changes apply on next app launch.
- **Performance Mode**: Dynamically reads governors commonly supported across all cpufreq policy domains, applying via the built-in root bridge and persisting to `/data/vendor/spx-advanced-control/cpu_governor` for automatic restore on boot (skipped in rescue mode or `sq2.cpufreq=0`); hardware thermal protection remains enabled.
- **Touch**: Provides a **Ghost-Touch Patch** master toggle (preserving `.noise` samples and writing `.noise.disabled` while clearing `/run/iptsd-noise/active` and reloading `iptsd`), current calibration summary, **Recalibrate** (`org.surface.touchcalibration.unified`), **Export Calibration Data** (`.spkcal`), **Apply Calibration from File**, and **Clear Calibration Data**.

Build APK standalone: `python3 scripts/full_image_advanced_control.py --output OUTPUT/SurfaceAdvancedControl.apk`. Signing keystore is at `private/advanced-control/signing.keystore` (or via `SPX_ADVANCED_CONTROL_KEYSTORE`). Reuse builds recompile the Vulkan router, Advanced Settings APK, and refresh bridge scripts.

### Rescue Mode (`spx-rescue` / `sq2.rescue=1`)

The default kernel enables `r8152` (built-in) and `usbnet` / `ax88179_178a` / `cdc_ether` / `cdc_ncm` / `rndis_host` (modules), with rescue components integrated in initramfs (`scripts/full_image_rescue.py`, `probe/rescue/`):

- **Halts before Android init**: After discovering the boot disk and `/media/esp`, stays in the rescue console before mounting Android partitions or starting `/system/bin/init`.
- **SSH (Rescue Mode only)**: Starts Dropbear (port 22) allowing public keys (`/root/.ssh/authorized_keys`, auto-importing `/media/esp/rescue/authorized_keys` or `/media/esp/authorized_keys`) and rescue-only in-memory default password `000000`.
- **USB NIC & Wi-Fi TUI**: Loads attached USB NICs with DHCP, brings up `wifi-services`, `ath10k_snoc`, and `wpa_supplicant`, provides static ARM64 `/bin/spx-wifi-tui` for Wi-Fi connection and live network/SSH status, and offers `spx-rescue-usb-gadget start|stop` for lower-port USB NCM gadget mode.
- **Continue booting Android**: Running `start-android` (alias `continue-android`, or `b` in `wifi-tui`; supports `--safe` / `--stop-ssh` / `--umount`) runs `spx-rescue-handoff` to tear down rescue networking/gadget, restore normal boot parameters, and execute `exec native-handoff /newroot`.

### System Update (OTA) and Update Package Build

- **Full builds produce OTA packages by default**: `python3 scripts/build.py --output FRESH_OUTPUT` invokes `scripts/build_ota_package.py` after `disk/` to generate `FRESH_OUTPUT/ota/` (supports `--ota-mode auto|delta|esp|full`, `--ota-baseline PREV_BUILD_OR_MANIFEST`, `--ota-version VER`, `--skip-ota`).
- **Build standalone**: `python3 scripts/build.py ota --build-output BUILD_OUT [--previous-manifest PREV/ota/OTA-MANIFEST.json] --output OTA_OUT`.
- **Automatic slimming**: In `auto` mode, if `super` is unchanged, only deduplicated updated files and manifests (`ota-manifest.json`, `ota-manifest.kv`, `ota-files.tsv`) are packed without `super.img`; `--previous-manifest` packs only changed/added files plus `DEL` entries; when `super` changes or `--mode full` is used, `payload/super.img` is included.
- **Keeping data**. Packaging checks the target initramfs user profile, fstab and policy marker. Only schema 2 archives qualify. The updater verifies the installed profile and each user’s FBE v2 directory before online ESP updates and repeats the check offline for super updates. Both system update and ADB require .tar.gz OTA archives, including for clean installs. Diagnostic --disable-fbe builds omit OTA packages.
- **One-click ADB upgrade**: Windows uses `tools/Upgrade-GooglebookViaAdb.ps1` (or `.cmd`), Linux/macOS uses `sh tools/upgrade-googlebook-via-adb.sh -p <package> [--wipe-data]`, verifying compatibility and free space, backing up `EFI/SQ2Nat`, and triggering a two-stage reboot for offline update.
- **Install to Internal Disk (Clean install from USB)**: `InternalDiskInstallActivity` invokes `/bin/spx-internal-install` and `/bin/spx-ota-tool` via `/bin/spx-ota-boot`. Enabled only when booted from USB with a standard 5-partition source and a sufficiently large internal non-USB disk; rebuilds a fresh 5-partition GPT, streams and SHA-256-verifies `super`, writes standalone `EFI/BOOT/grub.cfg`, formats `metadata`/`userdata`/`SQ2PROBE`, and prompts to power off and unplug USB before cold-booting.

### Full-Disk Acceptance Boundaries

- Default builds produce artifacts only without running test suites, full-disk decompression checks, or SHA manifests; compile errors and format/ABI/pairing constraints still abort the build.
- Proprietary libraries and firmware are distributed under their respective licenses; see [PROVENANCE](PROVENANCE.md) for sources and [STANDARD-BUILD](STANDARD-BUILD.md) for full pipeline details.
