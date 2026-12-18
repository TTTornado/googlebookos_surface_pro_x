"""Assemble the sensor runtime for source-kernel builds using normalized Surface assets."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

import toolchains as tc
from prepare_platform import acquire_repositories, check_platform, checkout_repositories

REPOS = ('hexagonrpc', 'qebspil', 'qebspil-gnu-efi', 'qebspil-dtc')


def arguments(parser, private):
    parser.add_argument('--private-root', type=Path, default=private)
    parser.add_argument('--inputs', type=Path, default=tc.ROOT/'private')
    parser.add_argument('--android-sdk', type=Path)
    parser.add_argument('--keystore', type=Path, help='existing sensor signing key (default: Advanced Control)')
    parser.add_argument('--cross-compile')
    parser.add_argument('--jobs', type=int, default=min(8, os.cpu_count() or 1))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--download', action='store_true', help='fetch missing pinned repositories')
    mode.add_argument('--fetch-only', action='store_true', help='cache and verify only the four source repositories')


def check_oem(prepared):
    from full_image_sensors import FIRMWARE, model_configs
    from hybrid_bootstrap import digest
    report = json.loads((prepared/'SURFACE-PREPARATION.json').read_text())
    assets = prepared/'surface-assets'
    if report.get('sensor_oem_ready') is not True:
        raise ValueError('Incomplete Surface sensor export')
    names = {FIRMWARE, 'sensors/spx-tcs3430-golden.bin'} | {'sensors/'+n for n in model_configs()}
    for name in sorted(names):
        if report['files'].get(name, {}).get('sha256') != digest(assets/name):
            raise ValueError('Surface sensor checksum mismatch: '+name)
    return assets


def prepare(args):
    from hybrid_bootstrap import Bootstrap, digest
    inputs = args.inputs.resolve()
    private = args.private_root.resolve()
    target = private/'sensors'
    if not args.fetch_only and (target.exists() or target.is_symlink()):
        raise ValueError('Sensor target already exists: '+str(target))
    spec = json.loads((tc.ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
    pins = acquire_repositories(inputs, spec, REPOS, args.download or args.fetch_only)
    if args.fetch_only:
        return {'verified': pins}

    import full_image_sensors as sensors
    import venus_firmware as venus
    root = tc.platform_root()
    receipt = check_platform(root, spec, 'sensor-hal/sensors.spx.so')
    assets = check_oem(inputs/'surface-prepared')
    firmware = private/venus.ESP_PATH
    data = firmware.read_bytes()
    venus.identify(data)
    prefix = tc.cross_prefix(args.cross_compile)
    if not prefix or args.jobs < 1:
        raise ValueError('A cross compiler and positive --jobs are required')
    logs = tc.ROOT/'out'
    logs.mkdir(exist_ok=True)
    b = Bootstrap(inputs, Path(tempfile.mkdtemp(prefix='sensors-', dir=logs))/'build')
    b.report.update(platform_sha256=receipt, repositories=pins, venus_sha256=digest(firmware),
                    hardware_tested=False)
    with tempfile.TemporaryDirectory(prefix='spx-sensors-') as tmp:
        work = Path(tmp)
        overlay = work/'overlay'
        cmd = [sys.executable, tc.ROOT/'scripts/build-spx-sensor-overlay.py', overlay]
        if args.keystore:
            cmd.extend(['--keystore', args.keystore.resolve()])
        if args.android_sdk:
            cmd.extend(['--android-sdk', args.android_sdk.resolve()])
        b.run('sensor-overlay', cmd)
        checkout_repositories(b, REPOS, pins, work)
        runtime = work/'runtime'
        try:
            b.run('sensor-runtime', [
                sys.executable, tc.ROOT/'scripts/build-spx-sensor-runtime.py', '--source-only',
                '--surface-assets', assets, '--sources-root', work/'sources', '--platform-components', root,
                '--overlay', overlay/'spx-sensors-overlay.apk', '--venus-firmware', firmware,
                '--cross-compile', prefix, '--jobs', args.jobs, '--output', runtime])
        finally:
            if (runtime/'BUILD.json').is_file():
                shutil.copyfile(runtime/'BUILD.json', b.work/'BUILD.json')
        with tempfile.TemporaryDirectory(dir=private) as stage:
            bundle = Path(stage)/'sensors'
            shutil.copytree(runtime/'sensors', bundle)
            files = sensors.load(bundle, source_build=True)
            venus.verify_efi(data, files['qebspilaa64.efi'])
            b.report['manifest_sha256'] = digest(bundle/'sensors-bundle.json')
            b.save()
            bundle.rename(target)
    return {'sensors': str(target), 'receipt': str(b.work/'BOOTSTRAP.json'),
            'modules_require_source_build': True}
