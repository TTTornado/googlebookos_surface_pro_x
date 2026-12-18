#!/usr/bin/env python3
"""Build the Surface framework overlay that exposes accelerometer rotation policy."""
from pathlib import Path
import toolchains
import argparse, os, subprocess
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('toolchains',type=Path,nargs='?')
p.add_argument('--android-sdk',type=Path)
p.add_argument('output',type=Path)
p.add_argument('--keystore',type=Path,help='explicit local build signing key; never packaged')
a=p.parse_args();root=Path(__file__).resolve().parents[1]
key = (a.keystore or Path(os.environ.get(
    'SPX_ADVANCED_CONTROL_KEYSTORE', root/'private/advanced-control/signing.keystore'))).resolve()
if not key.is_file():
    raise FileNotFoundError('Existing overlay signing key required: '+str(key))
sdk = a.android_sdk
if not sdk and a.toolchains:
    staged = a.toolchains.resolve()/'sq2-graphics/sdk'
    if staged.is_dir():
        sdk = staged
platform,tools=toolchains.sdk_paths(toolchains.find_sdk(sdk)[0])
out=a.output.resolve();out.mkdir(parents=True,exist_ok=False)
src=root/'probe/sensors/overlay'
def run(*args):subprocess.run(list(map(str,args)),check=True)
run(tools/'aapt2','compile','--dir',src/'res','-o',out/'resources.zip')
run(tools/'aapt2','link','--manifest',src/'AndroidManifest.xml','-I',platform,'--auto-add-overlay','-o',out/'unsigned.apk',out/'resources.zip')
run(tools/'zipalign','-f','-P','16','4',out/'unsigned.apk',out/'aligned.apk')
run(tools/'apksigner','sign','--ks',key,'--ks-pass','pass:android','--key-pass','pass:android','--out',out/'spx-sensors-overlay.apk',out/'aligned.apk')
run(tools/'apksigner','verify','--print-certs',out/'spx-sensors-overlay.apk')
