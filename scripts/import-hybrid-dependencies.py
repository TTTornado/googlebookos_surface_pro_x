#!/usr/bin/env python3
"""Verify/import a Windows dependency package on Linux; never write a device.

Raw downloads and OEM assets are NOT an already prepared full-image input tree.
The report lists the distinction; --build checks the real builder inputs first.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def digest(path, algorithm='sha256'):
    h = hashlib.new(algorithm)
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(8 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def safe_name(name):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name or '\x00' in name:
        raise ValueError('Unsafe member name: ' + repr(name))
    p = PurePosixPath(name)
    if p.is_absolute() or '..' in p.parts:
        raise ValueError('Unsafe member name: ' + repr(name))
    return str(p)


def import_bundle(archive, output, expected_sha256):
    if output.exists():
        raise ValueError('Import output must be fresh')
    if digest(archive) != expected_sha256.lower():
        raise ValueError('Package SHA256 mismatch')
    with tarfile.open(archive, 'r:*') as tar:
        files = {}
        names = set()
        for member in tar.getmembers():
            name = safe_name(member.name)
            if member.isdir():
                continue
            if not member.isfile():
                raise ValueError('Only regular files/directories allowed: ' + name)
            if name.casefold() in names:
                raise ValueError('Duplicate member: ' + name)
            names.add(name.casefold())
            files[name] = member
        manifest_member = files.get('MANIFEST.json')
        if not manifest_member or manifest_member.size > 16 << 20:
            raise ValueError('Missing or oversized MANIFEST.json')
        report = json.load(tar.extractfile(manifest_member))
        if report.get('schema') != 1 or report.get('product') != 'hybrid-sq1-sq2-6.18':
            raise ValueError('Unsupported dependency package')
        expected = {}
        for row in report['files']:
            name = safe_name(row['path'])
            if name in expected or name == 'MANIFEST.json':
                raise ValueError('Duplicate/self-referencing manifest entry')
            expected[name] = row
        if set(files) != set(expected) | {'MANIFEST.json'}:
            raise ValueError('Manifest inventory mismatch (extra or missing files)')
        # No extractall: ignore archive ownership, modes, links and devices.
        # Verify all members before creating the destination.
        for name, row in expected.items():
            member = files[name]
            if member.size != row['bytes']:
                raise ValueError('Size mismatch: ' + name)
            h = hashlib.sha256()
            with tar.extractfile(member) as stream:
                for block in iter(lambda: stream.read(8 << 20), b''):
                    h.update(block)
            if h.hexdigest() != row['sha256'].lower():
                raise ValueError('File hash mismatch: ' + name)
        # Also compare downloaded inputs with this checkout's pinned values,
        # not just a self-consistent manifest supplied with the archive.
        spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text())
        for item in spec['downloads']:
            name = 'downloads/' + item['file']
            if name in files:
                if item.get('git_tree'):
                    from gitiles_archive import verify_tree
                    with tar.extractfile(files[name]) as stream:
                        verify_tree(stream, item['git_tree'])
                    continue
                h = hashlib.new(item['algorithm'].lower())
                with tar.extractfile(files[name]) as stream:
                    for block in iter(lambda: stream.read(8 << 20), b''):
                        h.update(block)
                if h.hexdigest() != item['hash']:
                    raise ValueError('Pinned download hash mismatch: ' + name)
        output.mkdir(parents=True)
        for name, member in files.items():
            target = output/name
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as source, target.open('xb') as dest:
                shutil.copyfileobj(source, dest, 8 << 20)
            target.chmod(0o600)
    return report


def import_surface_export(source, output):
    """Verify a standalone Export-SurfaceHybridDependencies.ps1 tree before staging."""
    source, output = source.resolve(), output.resolve()
    if output.exists() or source in output.parents:
        raise ValueError('Select a fresh output outside the Surface export')
    manifest = source/'SURFACE-EXPORT.json'
    if manifest.is_symlink():
        raise ValueError('Surface export manifest must be a regular file')
    report = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if (not isinstance(report, dict) or not isinstance(report.get('files'), list)
            or report.get('schema') != 1 or report.get('personal_state_collected') is not False
            or report.get('source_mode') not in ('offline-windows-tree', 'surface-pro-x-windows')):
        raise ValueError('Expected a shared OEM Surface export without personal state')
    expected = {}
    seen = set()
    for row in report['files']:
        if (not isinstance(row, dict) or not isinstance(row.get('sha256'), str)
                or type(row.get('bytes')) is not int or row['bytes'] < 0):
            raise ValueError('Invalid Surface export file metadata')
        name = safe_name(row['path'])
        if (name != row['path'] or name.casefold() in seen or
                not (name.startswith('windows/System32/DriverStore/FileRepository/')
                     or name == 'windows/System32/tcblaunch.exe')):
            raise ValueError('Invalid or duplicate OEM path: ' + name)
        expected[name] = row
        seen.add(name.casefold())
    actual = set()
    for path in source.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError('Unexpected link or special file: ' + str(path))
        if path.is_file() and path != manifest:
            actual.add(path.relative_to(source).as_posix())
    if not expected or actual != expected.keys():
        raise ValueError('Surface export inventory mismatch')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.surface-') as tmp:
        work = Path(tmp)/'import'
        for name, row in expected.items():
            dst = work/'surface'/name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source/name, dst)
            if dst.stat().st_size != row['bytes'] or digest(dst) != row['sha256'].lower():
                raise ValueError('Surface export size or SHA256 mismatch: ' + name)
        shutil.copyfile(manifest, work/'surface/SURFACE-EXPORT.json')
        result = prepare_surface(work)
        work.rename(output)
    return result


def prepare_surface(output):
    """Normalize unique OEM firmware; conflicting installed versions need selection."""
    source = output/'surface/windows/System32/DriverStore/FileRepository'
    dest = output/'surface-assets'
    result = {'files': {}, 'missing': [], 'conflicts': [], 'build_ready': False}
    # Same hardware firmware used for SQ1/SQ2, not a device-specific identity.
    mapping = {n: 'firmware/qcom/msft/surface/pro-x/'+n for n in (
        'qcadsp8180.mbn', 'qccdsp8180.mbn', 'qcslpi8180.mbn', 'qcmpss8180.mbn',
        'qcmpss8180_nm.mbn', 'qcdxkmsuc8180.mbn', 'qcvss8180.mbn', 'wlanmdsp.mbn')}
    mapping['ipa_fws.elf'] = 'firmware/qcom/sc8180x/sq2/ipa_fws.elf'
    mapping.update({'SurfaceLightSensor.sys': 'sensors/SurfaceLightSensor.sys'})
    candidates = list(source.rglob('*')) if source.exists() else []
    def choose(name):
        found = [p for p in candidates if p.is_file() and p.name.lower() == name.lower()]
        if not found:
            result['missing'].append(name)
            return None
        if len({digest(p) for p in found}) != 1:
            result['conflicts'].append(name)
            return None
        return found[0]
    def copy(src, relative):
        target = dest/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        result['files'][relative] = {'source': str(src.relative_to(output)), 'sha256': digest(target)}
    for name, relative in mapping.items():
        src = choose(name)
        if src:
            copy(src, relative)
    launcher = output/'surface/windows/System32/tcblaunch.exe'
    if launcher.is_file():
        copy(launcher, 'EFI/SQ2Nat/tcblaunch.exe')
    else:
        result['missing'].append('tcblaunch.exe')
    # Keep the raw MPSS export separate from the validated no-modem build input.
    nm = dest/'firmware/qcom/msft/surface/pro-x/qcmpss8180_nm.mbn'
    if nm.is_file():
        from disk_image import module
        wifi = module('wifi_mpss', 'prepare-spx-wifi-mpss-fw.py')
        result['wifi_mpss'] = wifi.validate_wifi_mpss_bytes(nm.read_bytes())
        copy(nm, 'wifi-mpss/qcmpss8180_nm.mbn')
    # Configs are read only from the factory sensorsconfig package, never persist.
    configs = [p for p in candidates if p.is_file() and
               any(part.lower().startswith('surfaceprox_sensorsconfig.inf_') for part in p.parts)
               and (p.suffix.lower() == '.json' or p.name == 'config_list.txt')]
    for name in sorted({p.name for p in configs}):
        matches = [p for p in configs if p.name == name]
        if len({digest(p) for p in matches}) != 1:
            result['conflicts'].append('config/'+name)
        else:
            copy(matches[0], 'sensors/config/'+name)
    expected_configs = {Path(n).name for n in json.loads((ROOT/'configs/sensors-baseline.json').read_text())['files'] if n.startswith('config/')}
    result['missing'].extend('config/'+n for n in sorted(expected_configs - {p.name for p in configs}))
    driver = dest/'sensors/SurfaceLightSensor.sys'
    if driver.exists():
        cmd = [sys.executable, str(ROOT/'scripts/extract-spx-light-calibration.py'),
               str(driver), str(dest/'sensors/spx-tcs3430-golden.bin')]
        run = subprocess.run(cmd, capture_output=True, text=True)
        result['calibration'] = {'extractor': Path(cmd[1]).name, 'exit': run.returncode,
                                 'stdout': run.stdout, 'stderr': run.stderr}
        if run.returncode:
            result['missing'].append('valid model-default calibration')
        else:
            result['files']['sensors/spx-tcs3430-golden.bin'] = {
                'sha256': digest(dest/'sensors/spx-tcs3430-golden.bin')}
    required_sensor = {'firmware/qcom/msft/surface/pro-x/qcslpi8180.mbn', 'sensors/spx-tcs3430-golden.bin'}
    required_sensor.update('sensors/config/'+n for n in expected_configs)
    result['sensor_oem_ready'] = required_sensor <= result['files'].keys() and not any(
        n.startswith('config/') or n in ('qcslpi8180.mbn','SurfaceLightSensor.sys') for n in result['conflicts'])
    # Vendor WLAN/BT blobs remain raw: board-2.bin/TLV patching must follow the
    # pinned aarch64-firmware recipe, not rename an arbitrary board file.
    result['remaining'] = ['WLAN board/TLV conversion for the runtime',
                           'prepare-venus, prepare-sensors, prepare-firmware and prepare-efi',
                           'prepared Android/QTI runtime, kernel source and camera bundle']
    (output/'SURFACE-PREPARATION.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def check_build_inputs(private, cross_compile=None, *, check_host=True):
    """Check the default fresh hybrid build, without reuse or a Mica OTA base."""
    from full_image_boot_source import check_inputs, efi_inputs
    from mica_recovery import MANIFEST, validate
    from venus_firmware import ESP_PATH, identify, verify_efi
    required = ('mica/'+MANIFEST, 'RESOURCE-MANIFEST.json', 'kernel-6.18/source/SOURCE.json',
                'kernel-6.18/gnu-efi/inc/efi.h',
                'kernel-6.18/bootloader/BOOTAA64.EFI', 'full-image-runtime/records.json',
                'camera/CAMERA.json', 'sensors/sensors-bundle.json', ESP_PATH.as_posix())
    required += tuple(Path(os.path.relpath(path, private)).as_posix() for path in efi_inputs(private).values())
    from toolchains import cross_prefix
    cross_compile = cross_prefix(cross_compile)
    if not cross_compile and check_host:
        required += ('kernel-6.18/toolchain.tar.gz',)
    missing = [n for n in required if not (private/n).is_file() or not (private/n).stat().st_size]
    errors = []
    routes = efi_inputs(private)
    if routes['start.efi'].is_file():
        import prepare_efi
        try:
            if all(path.is_file() for path in routes.values()):
                prepare_efi.check_inputs(private)
            else:
                prepare_efi.validate_router(routes['start.efi'].read_bytes())
        except (OSError, ValueError) as exc:
            errors.append('EFI: '+str(exc))
    resources = None
    venus_data = None
    if ESP_PATH.as_posix() not in missing:
        try:
            data = (private/ESP_PATH).read_bytes()
            identify(data)
            venus_data = data
        except (OSError, ValueError) as exc:
            errors.append('venus: '+str(exc))
    if 'mica/'+MANIFEST not in missing:
        try:
            validate(private/'mica')
        except (OSError, ValueError) as exc:
            errors.append('mica: '+str(exc))
    tools = ['dtc', 'git'] if check_host else []
    if check_host and cross_compile:
        tools.append(cross_compile+'gcc')
    for tool in tools:
        if not shutil.which(tool):
            errors.append('Missing build tool: '+tool)
    if check_host and importlib.util.find_spec('libfdt') is None:
        errors.append('Missing Python module: libfdt')
    if check_host and 'kernel-6.18/gnu-efi/inc/efi.h' not in missing:
        try:
            check_inputs(private/'kernel-6.18/gnu-efi')
        except ValueError as exc:
            errors.append(str(exc))
    missing_bodies = 0
    for filename in ('kernel-6.18/source/SOURCE.json', 'RESOURCE-MANIFEST.json', 'full-image-runtime/records.json'):
        if filename in missing:
            continue
        try:
            data = json.loads((private/filename).read_text())
            if not isinstance(data, dict) or not data:
                raise ValueError('Expected a nonempty object')
            if filename.endswith('SOURCE.json'):
                if data.get('current_release_patches') is not True:
                    errors.append('Kernel source lacks current release patches')
                files = ['kernel-6.18/source/'+safe_name(data['archive'])]
            elif filename == 'RESOURCE-MANIFEST.json':
                if data.get('schema') == 2:
                    import prepare_firmware
                    prepare_firmware.verify(private, data)
                    resources = data
                if not isinstance(data['efi_external_firmware'], list):
                    raise ValueError('Expected an EFI firmware list')
                files = ['kernel-6.18/firmware/'+safe_name(n) for n in data['efi_external_firmware']]
            else:
                if (private/'full-image-runtime/BASE.json').exists():
                    errors.append('Partial runtime-base cannot be used for full-image.')
                if (private/'full-image-runtime/RUNTIME.json').is_file():
                    from runtime_boot import verify_services
                    verify_services(data, lambda name: (private/'full-image-runtime/files'/name).read_bytes())
                if 'init' not in data:
                    errors.append('Runtime lacks init. The component base is incomplete.')
                for n, rec in data.items():
                    name = 'full-image-runtime/files/'+safe_name(n)
                    if rec[1][1] & 0o170000 != 0o040000 and not (private/name).is_file():
                        missing_bodies += 1
                        if missing_bodies <= 10:
                            missing.append(name)
                continue
            for name in files:
                path = private/name
                if not path.is_file() or not path.stat().st_size:
                    missing.append(name)
        except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
            errors.append(filename+': '+str(exc))
    for name in ('camera', 'sensors'):
        filename = 'CAMERA.json' if name == 'camera' else 'sensors-bundle.json'
        if (private/name/filename).is_file():
            try:
                spec = importlib.util.spec_from_file_location(name, ROOT/'scripts'/('full_image_'+name+'.py'))
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if name == 'camera':
                    module.load(private/name, source_build=True)
                else:
                    sensors = module.load(private/name, source_build=True)
                    if resources is not None:
                        prepare_firmware.check_sensors(resources, sensors)
                    if venus_data is not None:
                        verify_efi(venus_data, sensors['qebspilaa64.efi'])
            except Exception as exc:
                errors.append(name+': '+str(exc))
    # This is input presence/component validation, not a dry run of compilation.
    return {'private_root': str(private), 'missing': missing, 'errors': errors,
            'missing_runtime_file_count': missing_bodies,
            'input_preflight_passed': not missing and not errors, 'build_verified': False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    inputs = p.add_mutually_exclusive_group()
    inputs.add_argument('--archive', type=Path)
    inputs.add_argument('--surface-export', type=Path, help='standalone verified OEM export from Windows')
    p.add_argument('--sha256')
    p.add_argument('--output', type=Path)
    p.add_argument('--private-root', type=Path)
    p.add_argument('--cross-compile', help='use a host kernel compiler prefix instead of toolchain.tar.gz')
    p.add_argument('--build', action='store_true')
    p.add_argument('--build-output', type=Path)
    p.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) - 1))
    p.add_argument('--bootstrap-work', type=Path, help='fresh Linux work directory for offline source/extraction/build stages')
    p.add_argument('--bootstrap-stage', choices=('sources','toolchains','kernel','quest','android','platform','all'), default='all')
    a = p.parse_args()
    if a.surface_export:
        if not a.output or a.sha256 or a.bootstrap_work:
            p.error('--surface-export requires fresh --output and no archive options')
        surface = import_surface_export(a.surface_export, a.output)
        print(json.dumps({'surface_assets': str(a.output.resolve()/'surface-assets'),
                          'normalized_files': len(surface['files']), 'build_ready': False,
                          'sensor_oem_ready': surface['sensor_oem_ready'],
                          'missing': surface['missing'], 'conflicts': surface['conflicts'],
                          'remaining': surface['remaining']}, indent=2))
        if surface['missing'] or surface['conflicts'] or not surface['sensor_oem_ready']:
            return 2
    if a.archive:
        if not a.sha256 or not a.output:
            p.error('--archive requires --sha256 and fresh --output')
        result = import_bundle(a.archive, a.output.resolve(), a.sha256)
        surface = prepare_surface(a.output.resolve())
        print(json.dumps({'imported': str(a.output.resolve()), 'verified_files': len(result['files']),
                          'build_ready': False, 'unresolved': result['unresolved'],
                          'surface_missing': surface['missing'], 'surface_conflicts': surface['conflicts']}, indent=2))
    if a.private_root:
        result = check_build_inputs(a.private_root.resolve(), a.cross_compile)
        print(json.dumps(result, indent=2))
        if not result['input_preflight_passed']:
            return 2
    if a.bootstrap_work:
        if not a.archive or not a.output:
            p.error('--bootstrap-work requires an archive imported in this invocation')
        result = subprocess.run([sys.executable, str(ROOT/'scripts/hybrid_bootstrap.py'),
                                 '--imported', str(a.output.resolve()), '--work', str(a.bootstrap_work.resolve()),
                                 '--stage', a.bootstrap_stage])
        if result.returncode:
            return result.returncode
    if a.build:
        if not a.private_root or not a.build_output or a.jobs < 1:
            p.error('--build requires --private-root, fresh --build-output and positive --jobs')
        return subprocess.run([sys.executable, str(ROOT/'scripts/build.py'), 'full-image',
                               '--private-root', str(a.private_root.resolve()), '--graphics', 'hybrid',
                               '--output', str(a.build_output.resolve()), '--jobs', str(a.jobs)]
                              + (['--cross-compile', a.cross_compile] if a.cross_compile else [])).returncode
    if not a.archive and not a.private_root and not a.surface_export:
        p.error('Specify --archive, --surface-export or --private-root')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, tarfile.TarError) as exc:
        print('ERROR: '+str(exc), file=sys.stderr)
        sys.exit(1)
