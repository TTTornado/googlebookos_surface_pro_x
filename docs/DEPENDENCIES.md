# Hybrid 6.18: Dependency Sources, Windows Collection, and Offline Handoff

Applies to the shared Surface Pro X SQ1/SQ2 image (preserving camera, auto-brightness, auto-rotation, and touch). Windows handles downloading, read-only extraction, and packaging; Linux x86_64 handles ARM64 cross-compilation.

## Local input layout

Use `private/` under the repository for local assets. Create subdirectories on demand. Keep tracked recipes in `configs/`, submodules in `upstream/` and unique originals outside `out/` and temporary directories. Existing files stay in place.

| Directory | Purpose |
|---|---|
| `downloads/` | Default Windows collector read cache, flat by manifest `file`. Override with `-CacheDirectory`. Downloads go to the selected collection output |
| `sources/` | Standalone checkouts including qebspil and the two bare AOSP repositories cached by `prepare-platform` |
| `dependency-import/` | Verified offline bundle with original structure |
| `surface-oem-export/`, `surface-prepared/` | Original shared OEM export and normalized assets |
| `build-inputs/` | Prepared build inputs, relocatable with `--private-root` |
| `mica-ota-cache/` | Android OTA base cache |
| `toolchains/` | Optional fallback for `sdk/`, `android-ndk-r28c/` and cross compilers under `bin/` |

Leave signing directories in place and outside raw dependency archives. Run [doctor](BUILD.md) for checks. With a custom input root, informational inventory uses sibling directories. Project tool fallbacks remain relative to the repository.

### Tool discovery

- SDK order is `--android-sdk`, `SQ2_ANDROID_SDK`, `ANDROID_HOME`, `ANDROID_SDK_ROOT`, standard installations, cache, legacy workspace and optional project directory. Both standard `platforms/android-35` + `build-tools/35.x` and extracted `android-35` + `android-15` layouts work. The latter needs `source.properties` for revision detection.
- NDK order is `--android-ndk`, `SQ2_NDK_LLVM` (LLVM directory), `ANDROID_NDK_HOME`, `ANDROID_NDK_ROOT`, `NDK_HOME`, PATH, side-by-side SDK installation, system, cache and project. Target r28c. Individual tool overrides `SQ2_ANDROID_CC` and `SQ2_AIDL_BIN` apply separately. Automatic discovery skips incompatible revisions. Fix explicit paths flagged by doctor.
- Kernel prefix order is `--cross-compile`, `CROSS_COMPILE`, PATH, project `toolchains/bin/`, then the input archive. GNU-EFI still needs AArch64 GCC and objcopy on PATH. Doctor and full-image search `JAVA_HOME/bin` first. Other host tools use PATH. Offline bootstrap and component recipes can still specify isolated workspaces.

## 1. By Source Category

| Source | Dependency / Purpose | Acquisition & Preparation |
|---|---|---|
| This project's public source | 6.18 adaptation patches, SoundWire/CAMSS/ALS/SLPI drivers, Camera HAL/ISP, sensor SubHal, touch wizard, graphics/video wrappers | Pinned commit of [this repository](https://github.com/lhf1a/googlebookos_surface_pro_x). |
| Other public repositories | Firmware tools, `gbos-vm` reference, `minigbm`, `cutils/log` headers, `hexagonrpc`, submodules, and nested configs | `configs/hybrid-dependencies.json.repositories` pins HTTPS URLs and commits; Windows script saves Git bundles. |
| Official / upstream downloads | Googlebook `mica` recovery, Cuttlefish security components, Mesa, `libdrm`, `libsepol`, NDK r28c, SDK API35/build-tools35 | Manifest `downloads` pins URLs/hashes (from `configs/sources.lock.json` and `configs/graphics-sources.lock.json`). |
| Shared OEM hardware assets | ADSP audio firmware, CDSP, SLPI, GPU vendor, WLAN/BT, modem/MCFG, sensor model configs, ALS default calibration | Original Surface Windows DriverStore or official recovery image Windows directory; collected once across SQ1/SQ2. |
| OEM Windows boot file | `tcblaunch.exe` | Read-only copy from `Windows/System32`; Build `start.efi` and `qebspilaa64.efi` from source and separately import the EL2 pair. |
| Third-party archived QTI binaries | Quest 2 v77 `gralloc`/`metadata`, `libgsl`/`adreno_utils`, native Vulkan/QGL, etc. | Pinned OTA build `51584880050400150` in `configs/quest2-full-donor-candidate.json`, enabled via `-IncludeThirdParty`. |
| QTI/AOSP public source builds | Display/HWC/SDM, `mapper5`/allocator, OMX, HIDL, Stagefright | Built using in-repo scripts with matching Android platform headers and link libraries. |
| Platform dependencies | Camera AIDL, HIDL, mapper and allocator headers, sensor HAL link libraries | `prepare-platform` uses pinned AOSP sources and Mica libraries. The full camera bundle also needs Quest graphics libraries. |
| In-repo kernel rebuild recipe | Official 6.18.60 + project delta + out-of-tree module source and DT overlays | `configs/hybrid-kernel-source.json`, `patches/kernel-6.18-surface-baseline.patch`, `source-dependencies/kernel-6.18/`. |
| Separately prepared inputs | Surface launchers, firmware inventory, Android/QTI runtime and HALs | The first standard full-image build completed on 2026-12-18 using public-source and Microsoft recovery inputs. The default build reads neither a pre2 disk nor a legacy board DTS. |

The Linux 6.3 `surface_kernel` lock is a historical baseline only and is not downloaded as the 6.18 source. ALS default optical calibration extracts only the CRC-checked 1480-byte model data from `SurfaceLightSensor.sys`.

### Android/QTI Source Split

| Role | Pinned Source / Recipe | What Enters Hybrid |
|---|---|---|
| Android base & framework | `mica` recovery `16471258`, Cuttlefish `16373615`, `quest2-hidl-build.json` (AOSP `android-16.0.0_r1`), `frameworks/av` `e2f098935447ca4945946de5cb69db843fe3f003` | Base partitions, software KeyMint/Gatekeeper, source-built HIDL support, patched Stagefright/P010 paths |
| Quest 2 v77 proprietary core | `quest2-full-donor-candidate.json`, `quest2-v77-graphics-reference.json` (`V@0819.0` / `GIT@274d25476a`) | `gralloc.kona`, `gralloccore`, `qdMetaData`, `qcodec2_utils`, `gsl`, `adreno_utils`, native QTI Vulkan/QGL (redirected by `build-quest2-native-vulkan.py`; desktop EGL/GLES uses Mesa) |
| QTI CAF + AOSP source HALs | SM8350 display `e9bbe9a980d408af36b52f2abaae7c35647b7425`; SM8250 media `05f3cd8dbfa66f2e79ffda3cb294697374510160`; oculus kernel headers `6f22d8e7cb7b48f3026f72bc3dbefef787a62ecc`; `mapper5` recipe | `build-sm8350-display.py` (HWC/SDM), `build-quest2-mapper5.py` (mapper/allocator), `build-sm8250-omx.py` (OMX) |
| Mesa / libdrm | Mesa 26.2.4, libdrm 2.4.133, NDK r28c, `gbos-vm` `mapper5` patch | Freedreno EGL/GLES, Turnip, shared `libdrm` |
| In-repo glue | `probe/graphics` & `scripts/` | Vulkan routing, Mesa→QTI gralloc bridge, linear RGB layout façade, SDM backlight redirect, `dma_heap`/ION and Vulkan memory adaptation |

### prepare-venus

[venus-firmware.json](../configs/venus-firmware.json) pins the supported images. Select one profile per input root.

- For experimental Microsoft recovery builds, run `python3 scripts/build.py prepare-venus --profile 00079` after preparing the recovery export. The source is `private/surface-prepared/surface-assets/firmware/qcom/msft/surface/pro-x/qcvss8180.mbn`. Device validation is pending.
- For the historical baseline, run `python3 scripts/build.py prepare-venus --profile 00042 --download`. This verifies the file from a pinned linux-surface commit. Omit `--download` with a cached `private/downloads/venus-00042.mbn`.

Use `--inputs` for the original input parent and `--private-root` for staging. Identical reruns are allowed. Use a new root to switch versions. Pass the resulting `PRIVATE_ROOT/kernel-6.18/firmware/qcom/venus-5.2/venus.mbn` to `--venus-firmware` for sensor builds, standalone `compile` or `rebuild-hybrid-venus.py`. Standalone driver builds default to 00042. Standard `full-image` reads the staged image and checks EFI metadata and the kernel module digest. Rebuild both the sensor EFI and Venus driver after changing versions.

### prepare-firmware

After normalizing the Microsoft recovery export and running `prepare-venus` and `prepare-sensors`, run `python3 scripts/build.py prepare-firmware`. The default input is `private/surface-prepared/`. Use `--inputs` for its parent and `--private-root` to relocate `private/build-inputs/`.

- `RESOURCE-MANIFEST.json` records provenance and SHA-256 for ADSP, CDSP, LTE MPSS, Wi-Fi-only MPSS and the selected Venus image. Their paths under `kernel-6.18/firmware/` match the device tree. The Wi-Fi-only model uses `qcmpss8180_nm.mbn` under `pro-x-cas/`.
- The sensor bundle supplies SLPI and the dual-model EFI. SLPI must match the exported digest. Runtime WLAN board data and Bluetooth files are separate.
- Identical inputs can be verified again. Use a fresh input root when changing firmware. Device authentication and operation require hardware testing.

### prepare-efi

Prepare `kernel-6.18/gnu-efi/`. Run `python3 scripts/build.py prepare-efi --router-only` to build just `start.efi` with SQ1/SQ2 selection and own-device LTE support.

Run `python3 scripts/build.py prepare-efi --el2-inputs private/el2` with `el2launch.efi` and `kernel-options.txt` from the same build. Supply original SQ2Nat paths and `sq2.vulkan=qcom` for graphics selection during assembly. Checks cover ARM64 PE, embedded paths, matching arguments and rescue routing. Output goes to `kernel-6.18/EFI/SQ2Nat/`. No automatic donor search or replacement of differing inputs occurs.

The standard build uses Microsoft's exported `tcblaunch.exe`. If the EL2 directory contains a copy, it must match byte for byte. Without one, `tcb_compared=false` indicates no comparison. When a paired historical EL2 launcher requires a different signed `tcblaunch.exe`, pass `--use-paired-tcb` to explicitly stage it into `kernel-6.18/EFI/SQ2Nat/tcblaunch.exe` (verified as a signed AArch64 PE32+ rather than mixed silently). Matching or paired files still require EL2 and rescue boot tests on real devices.

### prepare-runtime

This P0 command builds components. Prepare Mica, the platform, Microsoft recovery assets, Venus, sensors and ESP firmware first. The default input parent is `private/`. Set `--inputs` to the parent of `downloads/`, `sources/`, `surface-prepared/` and `build-inputs/`. Use a dedicated Linux directory. The default is `~/.cache/spx-runtime`, configurable via `SPX_RUNTIME_ROOT` or `--work`.

```sh
python3 scripts/build.py prepare-runtime --fetch-only
python3 scripts/build.py prepare-runtime --work "$HOME/.cache/spx-runtime-new"
python3 scripts/build.py prepare-runtime --work "$HOME/.cache/spx-runtime-new" --publish
```

- The first command caches dependencies including third-party Quest 2 v77 ranges. The [Ubuntu Noble ARM64 lock](../configs/runtime-ubuntu-arm64.json) fixes package versions and digests.
- The second command runs Mesa, Android base and QTI builds offline in a fresh directory, then checks and assembles components. Use `--assemble-only` to recheck prepared components or `--stage` for individual steps. Rebuild in a fresh directory after source or input changes. Output hashes alone cannot establish source freshness.
- Advanced Control, SystemUI and Radio default to the existing `SPX_ADVANCED_CONTROL_KEYSTORE` or `private/advanced-control/signing.keystore`. Missing keys stop signing. Assembly compares both RRO signers with Advanced Control. Check historical signers before updating deployed devices.
- [Display inputs](../configs/runtime-display-inputs.json) pin seven v77 interface libraries and nine Mica originals. Composer and Mesa share libdrm. Assembly checks payloads, originals, native OMX output mode and direct library names for graphics and Wi-Fi. Android namespace visibility and APEX contents still need boot validation.
- The third command verifies component outputs and boot order, then writes `RUNTIME.json`, `records.json` and `files/` under `private/build-inputs/full-image-runtime/`. Existing outputs must match. Preserve an older tree under another name before updating. Keep `BASE.json` in the intermediate directory.
- IPA firmware comes from the Microsoft recovery `qcipa8180` package and shares the retained firmware path with Venus. Full assembly uses LTE and video modules from the same kernel export under `lib/modules/`. No separate .ko inputs are needed. LTE uses only the local device's EFI cache and skips rescue mode and Wi-Fi-only devices.
- `records.json` stores newc metadata. Link targets are file bodies. No host device nodes are created. Software KeyMint is experimental and provides no hardware-backed key protection.

Checks resolve Linux ELF interpreters and direct dependencies against the staged libraries. Android linker namespaces still require validation with the complete graphics payload.

### prepare-platform

After `prepare-base`, run `python3 scripts/build.py prepare-platform --download` on Linux x86_64 with Python 3.12+, Git, curl, erofs-utils, SDK Build Tools 35 and NDK r28c. Overrides include `--android-sdk`, `--android-ndk` and `--private-root`. For Windows downloads followed by offline WSL builds, split this into two steps.

1. On Windows run `python scripts/build.py prepare-platform --fetch-only` to collect and verify the inputs. Files go to `private/downloads/` and two shallow bare repositories go to `private/sources/`. Use `--inputs` on both sides to select a different parent directory.
2. In WSL run `python3 scripts/build.py prepare-platform`. This verifies Mica slices, temporarily extracts only `system_a` and keeps 15 link libraries. After success, `doctor --toolchains`, GNSS and face builds discover the platform headers and Binder library automatically.

The default workspace is `~/.cache/spx-platform`. To rebuild, export `SPX_PLATFORM_ROOT` pointing at a fresh Linux path and keep it set for subsequent commands. See `PLATFORM.json` for input pins and artifact hashes and `BOOTSTRAP.json` for step logs. Collection, offline import and builds use `configs/hybrid-dependencies.json`. Gitiles archives with a `git_tree` pin are checked by content, path and Git file mode. Other downloads use raw file hashes. Offline packages retain whole-package and per-file SHA-256 checks.

This step has no pre2 input, Quest firmware download or signing key generation. The sensor RRO, RPC, EFI, kernel modules and camera graphics libraries remain separate.

### Quest 2 Download and Extraction

[The archive index](https://cocaine.trade/Quest_2_firmware) pins build `51584880050400150` (ZIP SHA256 `f09e3a0de4d5c345975b0869d0049a339fba820cb178039287120e7247775e1b`). By default, only the 96,436-byte prefix and 84,162,032-byte vendor range are downloaded; pass `-FullDonorArchive` for the full 1,172,543,128-byte archive.

On Linux, `rebuild-quest2-v77-vendor.py` and `extract-quest2-v77-reference.py` handle vendor rebuild and read-only `debugfs` extraction (see [PROVENANCE](PROVENANCE.md) for donor provenance), chained by `hybrid_bootstrap.py --stage quest`.

### Official Channels

- [Microsoft Surface Pro drivers](https://support.microsoft.com/en-us/surface/drivers-firmware/download-drivers-and-firmware-for-surface-pro) (Pro X uses Windows Update)
- [Microsoft recovery image](https://support.microsoft.com/en-us/surface-recovery-image)
- [linux-surface firmware tool](https://github.com/linux-surface/aarch64-firmware)
- [Official NDK downloads](https://developer.android.com/ndk/downloads) (this project pins r28c Linux x86_64)

## 2. Original Surface Windows: Unified Entrypoint

Requires Git for Windows, system `curl.exe`/`tar.exe`, and PowerShell 5.1+; use NTFS/exFAT with sufficient space (~7.6 GB of downloads). Run PowerShell as Administrator if DriverStore access is denied.

```powershell
# Preview manifest (offline, creates no output)
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps -Plan

# Download, extract, and package (Output must not exist)
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps -IncludeThirdParty

# Use a local cache directory
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps-2 -CacheDirectory D:\spx-download-cache
```

Outputs are `D:\spx-deps.tar`, `.sha256.json`, and the expanded directory; `MANIFEST.json` records per-file SHA256, size, source commits, and `unresolved` items.

Offline device asset export:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Export-SurfaceHybridDependencies.ps1 -Output D:\spx-oem
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Prepare-HybridDependencies.ps1 -Output D:\spx-deps-3 -SurfaceExport D:\spx-oem
# Or point to an unpacked official recovery Windows tree
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\Export-SurfaceHybridDependencies.ps1 -Output D:\spx-oem-recovery -WindowsRoot E:\recovery\Windows
```

Exporting accesses only DriverStore packages matching specified INF prefixes and `tcblaunch.exe`, excluding accounts, Wi-Fi, SSH keys, registry, or modem NV/EFS. If same-named files differ across driver versions, Linux import reports a conflict; select the matching version and re-collect.

### Local Supplementary Archives

Merge explicitly listed regular files via `-LocalInputs D:\local-inputs.json`:

```json
{
  "files": [
    {
      "id": "qti-v77-vendor",
      "path": "D:\\authorized-donors\\vendor.img",
      "sha256": "<actual 64-char SHA256 of the file>",
      "provenance": "<actual source, version, and purpose>",
      "personal_state_absent": true
    }
  ]
}
```

`-SkipDownloads`/`-SkipRepositories`/`-SkipSurface` support segmented troubleshooting; failed downloads retain `.part` for inspection, and retries require a new Output path.

## 3. Copy to Build Host and Verify

Linux host requirements: Ubuntu 24.04 x86_64, Python 3.12+, `python3-venv`, Git, `patch`, GCC/G++, `make`, `aarch64-linux-gnu` toolchain, `ninja`, `pkg-config`, `flex`/`bison`, `glslang-tools`, JDK, `patchelf`, and device-tree/ELF/EROFS tools. Copy the tar and SHA256 receipt to `downloads/`, keeping build outputs on a Linux filesystem:

```sh
python3 scripts/import-hybrid-dependencies.py \
  --archive downloads/spx-deps.tar --sha256 SHA256 \
  --output private/dependency-import
```

Import verifies the outer archive, member sizes/hashes, and download locks, then generates `SURFACE-PREPARATION.json`, organizes DSP/SLPI firmware and model sensor configs, and runs the CRC calibration extractor.

Example of restoring Git source:

```sh
git clone private/dependency-import/repositories/hexagonrpc.bundle upstream/hexagonrpc
git -C upstream/hexagonrpc checkout --detach da7a3742ab8d5273a281b70ee11f16fb2cb6a690
```

`device_faker` config is provided separately as `device_faker_config.bundle`; submodules for other repos must be prepared per their gitlinks. Unpack/build NDK/SDK ZIPs and Mesa tarballs per [CAMERA-BUILD](CAMERA-BUILD.md) and [SENSORS](SENSORS.md).

### Import a standalone Surface recovery export

On WSL Ubuntu 24.04, point the importer at the directory containing `SURFACE-EXPORT.json`. Use a fresh output path.

```sh
sudo apt-get install python3-libfdt qemu-user patchelf ninja-build pkg-config glslang-tools
python3 scripts/import-hybrid-dependencies.py --surface-export private/surface-oem-export \
  --output private/surface-prepared
python3 scripts/import-hybrid-dependencies.py --private-root private/build-inputs \
  --cross-compile aarch64-linux-gnu-
```

The importer checks inventory, sizes and SHA-256 before publishing `SURFACE-PREPARATION.json` and `surface-assets/`. It retains raw firmware and validates Wi-Fi MPSS separately. Sensor OEM readiness still requires a HAL build. Keep individual EFI files in staging because `import-private` requires a fresh EFI destination.

The last command checks the default clean build inputs. Omit `--cross-compile` for automatic selection. Missing inputs return 2. For runtime files the report lists the first ten missing paths and the total count. A successful preflight still requires an actual build.

## 4. From Empty Build Directory to Image

1. Clone this repository and pinned submodules, install Linux build dependencies, and complete the Windows handoff.
2. Install `dpkg`, `erofs-utils` and build prerequisites on x86_64 Linux/WSL. Run `python3 scripts/build.py prepare-base --download`. The default cache is `private/downloads/`. For offline use pass `--downloads private/dependency-import/downloads` without the download flag. Conflicting cached or generated files stop preparation.
3. Run [prepare-platform](#prepare-platform). Prepare matching kernel and external source, GNU-EFI, Surface launchers, firmware and sanitized runtime. The kernel exports its own board DTB. Standard builds consume Microsoft's exported `tcblaunch.exe` and the paired EFI from the sensor bundle.
4. Run `python3 scripts/build.py prepare-camera` to generate `camera/CAMERA.json` per [camera packaging](CAMERA-BUILD.md). Add `--download` to fetch missing third-party v77 ranges. After selecting Venus, run `python3 scripts/build.py prepare-sensors --download` to generate `sensors/sensors-bundle.json` per [sensor packaging](SENSORS.md).
5. Run [prepare-firmware](#prepare-firmware) and [prepare-efi](#prepare-efi).
6. Run `python3 scripts/build.py doctor --inputs` for missing dependencies. The importer below also checks build inputs.

`prepare-base` checks the Mica 16471258 ZIP and raw disk digests, GPT, LP and six active partitions before extracting framework and property files. Allow about 7.6 GB for the ZIP and 19.2 GB logical size for the temporary raw disk. Only slices and extracted inputs remain in the prepared base. GRUB uses Ubuntu 24.04 `grub-common` (amd64) and `grub-efi-arm64-bin` (arm64) 2.12-1ubuntu7.3 with digests checked against signed package indexes. Extraction and `grub-mkimage` run in a temporary directory without installing a host bootloader. Surface-specific EFI launchers are still required.

```sh
python3 scripts/import-hybrid-dependencies.py --private-root private/build-inputs
```

6. Run the default Hybrid build (delivery rules in [STANDARD-BUILD](STANDARD-BUILD.md)):

```sh
python3 scripts/import-hybrid-dependencies.py --private-root private/build-inputs \
  --build --build-output /home/USER/spx-build/hybrid-001 --jobs 8
```

## 5. Offline Bootstrap Stages

Run directly after import or invoke `hybrid_bootstrap.py` per stage (using a fresh `--work` directory each time):

```sh
python3 scripts/import-hybrid-dependencies.py \
  --archive downloads/spx-deps.tar --sha256 SHA256 \
  --output private/dependency-import \
  --bootstrap-work /home/USER/spx-build/sources-001 --bootstrap-stage sources

python3 scripts/hybrid_bootstrap.py --imported private/dependency-import \
  --work /home/USER/spx-build/quest-001 --stage quest
```

| Stage | Operations Performed |
|---|---|
| `sources` | Offline clone/checkout from Windows Git bundles, verifying pinned commits |
| `toolchains` | Verifies and unpacks NDK/SDK and Mesa/libdrm archives, preserving executable bits and internal symlinks |
| `kernel` | kernel.org 6.18.60 + project patch + external source, producing `SOURCE.json`/`source.tar.gz` |
| `platform` | Compiles AIDL, camera provider, mapper/allocator, sensor HIDL HAL, and rotation overlay, producing source-only camera inputs |
| `mesa` | Uses offline Python wheels and `--wrap-mode=nodownload` to build 6 ARM64 libraries (EGL/GLES/Turnip/libdrm) |
| `quest` | Verifies prefix/vendor ranges or splits full ZIP, runs 131-operation rebuild and read-only `debugfs` extraction |
| `android` | Verifies `mica` ZIP/RAW and Cuttlefish sparse `super`, extracts slot A partitions and platform files |
| `glue` | Compiles two ARM64 glue libraries with `--ndk` and organizes `runtime-overlay/` |
| `assemble` | Explicitly reuses completed components and runtime to produce a full disk image |
| `all` | Runs source preparation stages sequentially; exits non-zero at the end because clean-room HWC/OMX/runtime preparation is not yet closed |

The generic boot payload also requires `spx-boot-gnu-efi.bundle`: after checkout, pass `sources/spx-boot-gnu-efi` as `--boot-gnu-efi` or place it at `kernel-6.18/gnu-efi` (do not replace `qebspil-gnu-efi` used by the SLPI loader).

Standalone stage verification example:

```sh
python3 scripts/hybrid_bootstrap.py --stage mesa \
  --imported private/dependency-import --ndk NDK_DIRECTORY \
  --work /home/USER/spx-build/mesa-001 --jobs 8
```

## 6. Sensor Extraction and Component Reuse Assembly

Run `Prepare-HybridDependencies.ps1 -Output D:\spx-dependencies -IncludeThirdParty` on original SQ1 or SQ2 Windows (or `Export-SurfaceHybridDependencies.ps1 -Output D:\spx-oem -RequireSensors` for OEM files only) to extract from `Windows\System32\DriverStore\FileRepository`:

- `surfaceprox_subextscss.inf_*`: `qcslpi8180.mbn` (SLPI firmware)
- `surfaceprox_sensorsconfig.inf_*`: 23 model configs (22 JSONs and `config_list.txt`)
- `surfacelightsensor.inf_*`: `SurfaceLightSensor.sys` (1480-byte model default optical calibration extracted on Linux import)

Imported assets reside under `surface-assets/sensors/` and `surface-assets/firmware/qcom/msft/surface/pro-x/`. Missing items or version conflicts halt packaging and record details in `SURFACE-EXPORT.json`; update via Windows Update or point `-WindowsRoot X:\Windows` to a complete recovery directory.

Sensor runtime and full-disk reuse assembly:

1. Run `scripts/build-spx-sensor-runtime.py` with `--surface-assets`, `--kernel-components`, `--platform-components`, `--sources-root` (`hexagonrpc`, `qebspil`, `qebspil-gnu-efi`, `qebspil-dtc`), and `--venus-firmware` to generate the full sensors bundle (pass `--reuse-rpc` / `--reuse-efi` to skip rebuilding RPC/EFI).
2. If only Venus needs refreshing, run `rebuild-hybrid-venus.py` per [SUSPEND](SUSPEND.md).
3. Record artifact SHA256s with `full_image_reuse.py` and build the full image (`SQ2_ANDROID_SDK` required for the touch wizard):

```sh
python3 scripts/full_image_reuse.py --kernel KERNEL_EXPORT --camera CAMERA_COMPLETE \
  --sensors SENSOR_BUNDLE --mesa MESA_RUNTIME --glue GLUE_OVERLAY --output reuse.json
python3 scripts/build.py --reuse-components reuse.json --private-root PREPARED_INPUTS --output BUILD_OUTPUT
# or
python3 scripts/hybrid_bootstrap.py --stage assemble --reuse-components reuse.json --private-root PREPARED_INPUTS --work BUILD_WORK
```

See [BUILD](BUILD.md) for further build details.
