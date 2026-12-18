#!/usr/bin/env python3
"""Read-only Linux/WSL diagnostics for the default fresh Hybrid image."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

import toolchains as tc

ROOT = tc.ROOT
DEFAULT_PRIVATE = ROOT/'private/build-inputs'


def arguments(parser):
    parser.add_argument('--toolchains', action='store_true', help='check host and Android tools')
    parser.add_argument('--inputs', action='store_true', help='check prepared inputs')
    parser.add_argument('--private-root', type=Path, default=DEFAULT_PRIVATE)
    parser.add_argument('--android-sdk', type=Path)
    parser.add_argument('--android-ndk', type=Path)
    parser.add_argument('--cross-compile', help='kernel compiler prefix')
    parser.add_argument('--json', action='store_true', help='machine-readable report')
    parser.add_argument('--verbose', action='store_true', help='show selected paths and origins')


def item(name, ok, *, path='', source='', version='', hint='', optional=False):
    return dict(name=name, status='ok' if ok else ('warning' if optional else 'blocked'),
                path=str(path), source=source, version=version, hint='' if ok else hint)


def tools(args):
    rows = []
    search = tc.build_environment(args).get('PATH', os.environ.get('PATH', ''))
    for group in ('host', 'auxiliary'):
        for name, package in tc.CONFIG[group].items():
            path = shutil.which(name, path=search)
            version = tc.version(path) if path else ''
            rows.append(item(name, bool(path), path=path or '', version=version,
                             source='JAVA_HOME' if path and os.environ.get('JAVA_HOME') and
                             Path(path).parent == Path(os.environ['JAVA_HOME'])/'bin' else 'PATH',
                             hint='Install '+package, optional=group == 'auxiliary'))
    try:
        import libfdt
        rows.append(item('libfdt', True, path=libfdt.__file__, source='python'))
    except (ImportError, OSError):
        rows.append(item('libfdt', False, hint='Install python3-libfdt for '+sys.executable))
    prefix = tc.cross_prefix(args.cross_compile)
    if prefix:
        gcc = shutil.which(prefix+'gcc')
        rows.append(item('kernel compiler', bool(gcc), path=gcc or prefix+'gcc',
                         source='cli' if args.cross_compile else ('CROSS_COMPILE' if os.getenv('CROSS_COMPILE') else 'auto'),
                         version=tc.version(gcc) if gcc else '', hint='Check --cross-compile or CROSS_COMPILE'))
    else:
        archive = args.private_root/'kernel-6.18/toolchain.tar.gz'
        rows.append(item('kernel compiler archive', archive.is_file() and archive.stat().st_size > 0,
                         path=archive, source='archive', hint='Install gcc-aarch64-linux-gnu or supply the archive'))
    sdk, origin = tc.find_sdk(args.android_sdk)
    jar, build_tools = tc.sdk_paths(sdk)
    errors = tc.sdk_errors(build_tools)
    rows.append(item('Android SDK', jar.is_file(), path=jar, source=origin, version='API '+str(tc.ANDROID['api']),
                     hint='Set --android-sdk to an SDK with platforms/android-35/android.jar'))
    rows.append(item('Android Build Tools', not errors, path=build_tools, source=origin,
                     version=tc.revision(build_tools) or build_tools.name,
                     hint='Check SDK Build Tools: '+', '.join(errors)))
    llvm, origin = tc.find_llvm(args.android_ndk, sdk)
    version = tc.revision(llvm.parents[3]) if len(llvm.parents) >= 4 else ''
    rows.append(item('Android NDK', version == tc.ANDROID['ndk_revision'] and tc.executable(tc.ndk_compiler(llvm))
                     and tc.executable(tc.android_cc(llvm)),
                     path=llvm, source=origin, version=version,
                     hint='Set --android-ndk to '+tc.ANDROID['ndk']+' with the Linux ARM64 compiler'))
    if os.getenv('SQ2_AIDL_BIN'):
        rows.append(item('AIDL override', tc.executable(tc.aidl()), path=tc.aidl(),
                         source='SQ2_AIDL_BIN', hint='Fix or unset SQ2_AIDL_BIN'))
    for variable, relative in (
        ('SQ2_HARDWARE_INTERFACES', 'sq2-c2-hardware-interfaces'),
        ('SQ2_GUI_AIDL_DIR', 'sq2-c2-native-reference/aidl/gui'),
        ('SQ2_BINDER_HEADERS', 'sq2-c2-native-reference/libs/binder/ndk'),
    ):
        path = tc.platform_path(variable, relative)
        probe = path/'include_cpp' if variable == 'SQ2_BINDER_HEADERS' else path
        rows.append(item(variable, probe.is_dir(), path=path, source='platform', optional=True,
                         hint='Run scripts/build.py prepare-platform --download after prepare-base'))
    binder = tc.binder_lib(args.private_root)
    rows.append(item('SQ2_BINDER_LIB', binder.is_file(), path=binder, source='platform', optional=True,
                     hint='Run scripts/build.py prepare-platform after prepare-base'))
    return rows


def inputs(args):
    spec = importlib.util.spec_from_file_location('hybrid_dependencies', ROOT/'scripts/import-hybrid-dependencies.py')
    deps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(deps)
    return deps.check_build_inputs(args.private_root, check_host=False)


def build_receipt(args, commit):
    """Record local build context, excluding credentials and environment dumps."""
    from kernel_baseline import digest
    hashes = {}
    for name in ('mica/MICA-RECOVERY.json', 'RESOURCE-MANIFEST.json', 'kernel-6.18/source/SOURCE.json',
                 'full-image-runtime/records.json', 'camera/CAMERA.json', 'sensors/sensors-bundle.json'):
        path = args.private_root/name
        if path.is_file():
            hashes[name] = digest(path)
    return dict(schema=1, source_commit=commit, toolchains=tools(args),
                private_manifest_sha256=hashes, python=sys.version.split()[0])


def inventory(private):
    """Informational only. Raw downloads are unnecessary with prepared inputs."""
    base = private.parent
    rows = []
    for name in ('downloads', 'sources', 'dependency-import', 'mica-ota-cache'):
        path = base/name
        rows.append(dict(name=name, path=str(path), status='present' if path.is_dir() else 'absent'))
    for name, filename in [('surface-oem-export', 'SURFACE-EXPORT.json'),
                           ('surface-prepared', 'SURFACE-PREPARATION.json')]:
        path = base/name/filename
        row = dict(name=name, path=str(path), status='absent')
        if path.is_file():
            try:
                manifest = json.loads(path.read_text(encoding='utf-8-sig'))
                files = manifest['files']
                if name == 'surface-prepared':
                    if not isinstance(files, dict):
                        raise ValueError('Invalid prepared inventory')
                    row['sensor_oem_ready'] = manifest.get('sensor_oem_ready') is True
                elif not isinstance(files, list):
                    raise ValueError('Invalid OEM inventory')
                row.update(status='manifest', count=len(files))
            except (OSError, ValueError, TypeError, KeyError):
                row['status'] = 'invalid'
        rows.append(row)
    return rows


def diagnose(args):
    args.private_root = args.private_root.expanduser().resolve()
    report = dict(schema=1, build_verified=False, checks_passed=True)
    if args.toolchains or not args.inputs:
        report['toolchains'] = tools(args)
        report['checks_passed'] = all(row['status'] != 'blocked' for row in report['toolchains'])
    if args.inputs or not args.toolchains:
        report['inputs'] = inputs(args)
        report['inventory'] = inventory(args.private_root)
        report['checks_passed'] &= report['inputs']['input_preflight_passed']
    return report


def display(report, verbose):
    if 'toolchains' in report:
        print('[Toolchains]')
        for row in report['toolchains']:
            detail = ' '.join(filter(None, (row['version'], row['hint'])))
            if verbose:
                detail += '  '+row['source']+' '+row['path']
            print(f"{row['status']:8} {row['name']:26} {detail}")
    if 'inputs' in report:
        data = report['inputs']
        print('[Inputs]', data['private_root'])
        for name in data['missing']:
            print('missing ', name)
        if {'mica/MICA-RECOVERY.json', 'kernel-6.18/bootloader/BOOTAA64.EFI'}.intersection(data['missing']):
            print('Prepare base: python3 scripts/build.py prepare-base --download --private-root', data['private_root'])
        from venus_firmware import ESP_PATH
        if ESP_PATH.as_posix() in data['missing']:
            print('Select a Venus profile with python3 scripts/build.py prepare-venus --help')
        if 'full-image-runtime/records.json' in data['missing']:
            print('prepare-runtime builds a partial base only. A complete full-image-runtime is still required.')
        if 'RESOURCE-MANIFEST.json' in data['missing']:
            print('After prepare-sensors, run python3 scripts/build.py prepare-firmware --private-root', data['private_root'])
        if any(n.startswith('kernel-6.18/EFI/SQ2Nat/') for n in data['missing']):
            print('Prepare router and paired inputs: python3 scripts/build.py prepare-efi --el2-inputs DIR --private-root', data['private_root'])
        if 'sensors/sensors-bundle.json' in data['missing']:
            print('After prepare-platform and prepare-venus, run python3 scripts/build.py prepare-sensors --private-root', data['private_root'])
        if 'camera/CAMERA.json' in data['missing']:
            print('After prepare-platform, run python3 scripts/build.py prepare-camera --private-root', data['private_root'])
            print('Add --download to fetch missing third-party Quest 2 v77 ranges.')
        for error in data['errors']:
            print('invalid ', error)
        if data['missing_runtime_file_count'] > 10:
            print('Missing runtime files:', data['missing_runtime_file_count'], '(first 10 shown)')
        if not data['input_preflight_passed']:
            print('See docs/DEPENDENCIES.md for preparation and import-private.')
        print('[Local inventory — informational, hashes not checked]')
        for row in report['inventory']:
            print(row['status'], row['name'], row.get('count', ''), row['path'] if verbose else '')
    print('Selected checks:', 'PASS' if report['checks_passed'] else 'BLOCKED', '(build unverified)')


def run(args):
    try:
        report = diagnose(args)
    except (ValueError, OSError, RuntimeError) as exc:
        report = dict(schema=1, checks_passed=False, build_verified=False, error=str(exc))
    if args.json:
        print(json.dumps(report, indent=2))
    elif 'error' in report:
        print(report['error'], file=sys.stderr)
    else:
        display(report, args.verbose)
    return 1 if 'error' in report else (0 if report['checks_passed'] else 2)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    sys.exit(run(parser.parse_args()))
