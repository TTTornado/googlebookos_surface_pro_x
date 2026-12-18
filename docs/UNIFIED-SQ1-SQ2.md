# Unified SQ1 and SQ2 build

The standard build produces one 8 GiB disk image. Both models share Linux 6.18.60, kernel modules, the initramfs and Android system slices. First boot preserves stock setup. The image excludes lab accounts and SSH identities.

## Boot and model differences

- **Model selection**. GRUB offers normal and rescue entries. The [EFI router](../probe/virtualization/spx-model-select.c) selects boot files using the detected model.
- **Device trees**. The [profile generator](../scripts/full_image_models.py) reads the DTB from the current kernel build. GPU limits are 661 MHz for SQ1 and 700 MHz for SQ2. High CPU frequency steps and IPA nodes still need comparison.
- **Cellular hardware**. LTE and Wi-Fi-only MPSS files have separate paths. Selection depends on local hardware, so the SoC alone cannot determine the variant. Calibration data stays on the device.
- **Firmware pairing**. P0 uses Venus 00079 from Microsoft recovery media. EL2 still requires matching boot files supplied explicitly. See [EFI inputs](DEPENDENCIES.md#prepare-efi).

## Build and validation

Follow the [standard build guide](STANDARD-BUILD.md). Check `BOARD-SOURCE.json`, `FULL-IMAGE.json` and `disk/LAYOUT.json` in the output directory. P0 passed offline checks and image readback. Cold boot, rescue, networking and suspend still require hardware testing on both models. See the [roadmap](ROADMAP.md).
