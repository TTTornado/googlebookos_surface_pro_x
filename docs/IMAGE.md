# Image Policy, Layout, and Touch Calibration

The default build is Hybrid, with SQ1/SQ2 sharing Linux `6.18.60-sq2-android1`. See [BUILD](BUILD.md) for build commands.

## First-Boot Policy

First boot preserves Android setup and sign-in. Touch calibration is manual by default. With `sq2.calibration_autolaunch=1`, the system checks whether to prompt for calibration after the foreground administrator completes setup.

The image removes inherited accounts, Wi-Fi and SSH credentials and creates fresh `userdata` and `metadata`. Normal boot starts with SSH disabled and the root password locked. Rescue mode enables SSH with a fixed password. Use it only on a trusted network.

`PRIVACY.json` records `first_setup_preserved=true` and `first_setup_skipped=false`.

## Touch Calibration Wizard

Built from `probe/touch-calibration/` source with a bilingual Chinese/English UI, preserving swipe, rest, single-finger tap, coordinate, and thumb detection flows along with confirm/undo behavior. Automatic iterative optimization is disabled by default: zero false touches and residual signals are reported separately, no re-test is forced without parameter changes, and coordinate/thumb tests are on-demand; learned profiles are stored under a key derived from device + screen + descriptor.

When only wizard Java/Manifest files change, `full_image_reuse.prepared_runtime` invalidates the old APK for rebuild while reusing graphics glue libraries and the `userdata` resize tool.

## Partition Layout and Verification

The P0 disk image defaults to 8 GiB. See `disk/LAYOUT.json` for the exact partition sizes of your build.

- `super` occupies 4 GiB and contains six `_a` EROFS slices.
- `metadata`: 64 MiB
- `misc`: 4 MiB
- `SQ2PROBE`: 1 GiB
- `userdata` starts at about 2.93 GiB and expands to fit the target disk on first boot.

Verify compressed image integrity:

```sh
gzip -t surface-pro-x-6.18-hybrid-generic.img.gz
```
