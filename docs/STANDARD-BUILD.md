# Hybrid Standard Build Flow and Artifacts

Default Hybrid build, Windows dependency preparation, and credential-free full-disk assembly.

## 1. Sole Product Line

- Standard entrypoint: `python3 scripts/build.py`; omitting the subcommand defaults to `full-image`.
- Graphics only allows `hybrid`: Mesa GLES/Turnip + QTI gralloc/mapper5/HWC, preserving the dual Vulkan selection policy.
- SQ1/SQ2 share the Linux 6.18.60 Image, matching modules, and initramfs; SMBIOS routing selects the device DT frequency configuration.
- Camera, auto-brightness, auto-rotation, and the touch wizard are required capabilities.
- `compile` builds kernel components; `verify/package` verifies/copies the legacy pinned package; `--esp-only` outputs only the boot partition.
- General delivery rules are in [DEVELOPMENT](DEVELOPMENT.md).

## 2. Build Order

Dependency sources, read-only Windows extraction, unified download packaging, and Linux import are in [DEPENDENCIES](DEPENDENCIES.md).

```text
AOSP platform dependencies + prepared Microsoft recovery inputs
 ├─ Camera source → driver/AIDL/Camera HAL/ISP/mapper/allocator → camera/CAMERA.json
 └─ Sensor source + shared OEM assets → modules/SubHal/overlay/RPC/SLPI EFI → sensors/sensors-bundle.json
                                   ↓
full-image: prepare kernel source → display/A6xx patches → Image/modules/DTB → out-of-tree modules/depmod
                                   ↓
Rebuild matching modules (or explicitly reuse completed components) → Hybrid graphics integration → build/verify/reuse touch wizard → install camera/sensors
                                   ↓
Venus suspend handshake module + desktop-services.jar patch + one-time suspend settings migration
                                   ↓
Remove personal credentials and preserve setup → rebuild initramfs → pair EFI, SLPI firmware and device trees
                                   ↓
Mica system slices + fresh userdata/metadata → GPT and ESP readback → disk image and OTA
```

Camera and sensor bundles must be prepared before the full kernel build. Sensor SLPI firmware, model configs, and default optical calibration are shared between SQ1/SQ2 and prepared once.

## 3. Input Inventory

| Input | Purpose |
| --- | --- |
| `mica/MICA-RECOVERY.json`, `mica/android/` | Verified system slices and framework inputs. Use `--template` only for legacy layouts. |
| `kernel-6.18/source/SOURCE.json`, `source.tar.gz` | Kernel / out-of-tree module source |
| ARM64 cross-compiler | Use the installed toolchain when available. The kernel build supplies the device tree. |
| `full-image-runtime/records.json`, `files/` | Shared Mesa/QTI/audio-video inputs |
| `camera/CAMERA.json` and ELFs | Front/rear camera modules, provider, mapper/allocator |
| `sensors/sensors-bundle.json` and files | ALS/accelerometer/SLPI/RPC/configs |
| `mica/android/desktop-services.jar` | Original framework JAR from the same Android build |
| Android platform interfaces, generated headers, link libs, NDK/SDK | Camera/sensor/touch userspace builds |

Camera config template: `configs/camera-build.example.json`; fields and ABI requirements are in [CAMERA-BUILD](CAMERA-BUILD.md). Sensor commands and shared inputs are in [SENSORS](SENSORS.md).

## 4. Execution Entrypoints

Prepare the recovery files and signing inputs as described in [Dependencies](DEPENDENCIES.md). Use a fresh output directory on a Linux filesystem. Omit download flags if the inputs are cached.

```sh
python3 scripts/build.py prepare-base --download
python3 scripts/build.py prepare-platform --download
python3 scripts/build.py prepare-camera --download
python3 scripts/build.py prepare-venus --profile 00079
python3 scripts/build.py prepare-sensors --download
python3 scripts/build.py prepare-firmware
python3 scripts/build.py prepare-efi --el2-inputs private/el2
python3 scripts/build.py prepare-runtime
python3 scripts/build.py prepare-runtime --publish
python3 scripts/build.py doctor --inputs
python3 scripts/build.py full-image --output FRESH_LINUX_OUTPUT --jobs 8
```

EL2 requires a matched set of files. P0 used the historical TCB with the explicit `--use-paired-tcb` option on `prepare-efi`. See [pairing requirements](DEPENDENCIES.md#prepare-efi). Both [prepare-runtime](DEPENDENCIES.md#prepare-runtime) commands must use the same working directory. Back up and move aside any conflicting inputs before publishing.

To reuse completed components, generate an explicit hash manifest with `full_image_reuse.py`, then run:

```sh
python3 scripts/build.py --reuse-components REUSE.json --private-root PREPARED_INPUTS --output FRESH_LINUX_OUTPUT
```

When only Venus needs refreshing, run `rebuild-hybrid-venus.py` first:

```sh
python3 scripts/rebuild-hybrid-venus.py --reuse-components PREVIOUS_REUSE.json --kernel-build MATCHED_KOUT --source PREVIOUS_VENUS_SOURCE --output FRESH_VENUS_OUTPUT
python3 scripts/build.py --reuse-components FRESH_VENUS_OUTPUT/REUSE.json --private-root PREPARED_INPUTS --output FRESH_IMAGE_OUTPUT
```

When no affected source has changed, `full_image_reuse.py --assembled-runtime PREVIOUS_INITRAMFS` can explicitly reuse compiled small helpers.

## 5. Artifact Hierarchy and First-Boot Cleanup

| Path (relative to OUTPUT) | Meaning |
| --- | --- |
| `kernel-build/`, `kernel-export/` | Kernel build tree, Image, module stage, DTB, and command records |
| `camera-sensors/`, `camera-camss/`, sensor module dir | Component outputs matching this kernel build |
| `paired/EFI/SQ2Nat/` | First-pass paired boot bundle |
| `paired/EFI/SQ2Nat/PRIVACY.json` | Credential removal and first-time setup policy |
| `disk/work/esp-tree/` | ESP tree after storage adaptation, normal/rescue entries, and SQ1/SQ2 routing |
| `disk/surface-pro-x-6.18-hybrid-generic.img(.gz)` | Full sparse disk image and compressed image |
| `disk/IMAGE-MANIFEST.json`, `disk/LAYOUT.json` | Image result and partition layout |
| `FULL-IMAGE.json`, `BUILD-COMMANDS.json` | End-to-end result, commands, and log locations |

`PRIVACY.json` records `first_setup_preserved=true` and `first_setup_skipped=false`. The image removes inherited accounts, Wi-Fi and SSH credentials and creates fresh `userdata` and `metadata`. Normal boot starts with SSH disabled and the root password locked. Rescue mode enables SSH with a fixed password. Use it only on a trusted network.

The touch calibration wizard is built from `probe/touch-calibration/`; during reuse builds, if only wizard Java/Manifest files change, the old APK is invalidated and rebuilt. See [IMAGE](IMAGE.md) for current artifact details and boundaries.
