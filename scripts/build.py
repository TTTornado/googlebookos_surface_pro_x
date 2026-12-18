#!/usr/bin/env python3
"""Compatibility filename for the single Linux 6.18 LTS build entry.

Subcommands: doctor / prepare-base / prepare-platform / prepare-venus / prepare-camera / prepare-sensors / prepare-firmware / prepare-efi / prepare-runtime / verify / package / compile / import-private / full-image /
stock-user / disk-image. The full-image flow builds the clean stock Googlebook OS
hybrid whole disk (HSUM multi-user, OOBE preserved, ext4 FBE v2; KernelSU is excluded
from builds and custom wallpaper is opt-in). Hybrid is the only graphics selection. See
docs/STANDARD-BUILD.md. Historical obsolete disk/model/kernel options
remain rejected; they must not rebuild an obsolete kernel runtime.
"""
from pathlib import Path
import runpy
import sys

if __name__ == '__main__':
    if sys.argv[1:2] == ['doctor']:
        sys.dont_write_bytecode = True
    runpy.run_path(str(Path(__file__).with_name('build-lts.py')), run_name='__main__')
