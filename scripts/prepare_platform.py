"""Build native Surface HALs from pinned AOSP sources and stock Mica libraries."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import toolchains as tc

REPOS = ('aosp-frameworks-native', 'aosp-camera-sensor-interfaces')
CAMERA = ('camera-system-media', 'camera-jpeg', 'camera-core', 'camera-libhardware')
LIBS = ('libbinder_ndk', 'libcamera_metadata', 'libnativewindow', 'libjpeg', 'libcutils',
        'android.hardware.sensors@2.1', 'android.hardware.sensors@2.0', 'android.hardware.sensors@1.0',
        'android.hardware.sensors@2.0-ScopedWakelock', 'libhidlbase', 'libutils', 'libc++', 'liblog',
        'android.hardware.common-V2-ndk', 'android.hardware.graphics.allocator-V2-ndk')


def arguments(parser, private):
    parser.add_argument('--private-root', type=Path, default=private)
    parser.add_argument('--inputs', type=Path, default=tc.ROOT/'private', help='parent of downloads/ and sources/')
    parser.add_argument('--android-sdk', type=Path)
    parser.add_argument('--android-ndk', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--download', action='store_true', help='fetch missing files before building')
    mode.add_argument('--fetch-only', action='store_true', help='populate and verify input cache without compiling')


def run(*command):
    try:
        return subprocess.check_output(command, text=True).strip()
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f'{command[0]} failed (exit {exc.returncode})') from exc


def cached_download(root, item, fetch):
    from hybrid_bootstrap import verify_input
    path = root/'downloads'/item['file']
    if fetch and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            part = Path(tmp)/path.name
            flags = ['--range', item['range'], '--max-filesize', str(item['bytes'])] if 'range' in item else []
            run('curl', '--fail', '--silent', '--show-error', '--location', '--retry', '3',
                *flags, '--output', part, item['url'])
            if item.get('encoding') == 'base64':
                part.write_bytes(base64.b64decode(part.read_bytes()))
            verify_input(item, part)
            part.rename(path)
    else:
        verify_input(item, path)
    return path


def platform_download(item):
    return item['id'] in CAMERA or item.get('materialize', {}).get('group') in ('hidl', 'mapper')


def platform_pins(spec):
    pins = {item['id']: item.get('git_tree') or item['hash']
            for item in spec['downloads'] if platform_download(item)}
    pins.update({item['id']: item['commit'] for item in spec['repositories'] if item['id'] in REPOS})
    return pins


def acquire(root, spec, fetch):
    for item in spec['downloads']:
        if platform_download(item):
            cached_download(root, item, fetch)
    acquire_repositories(root, spec, REPOS, fetch)
    return platform_pins(spec)


def check_platform(root, spec, artifact='camera-provider'):
    from hybrid_bootstrap import digest
    from mica_recovery import recipe
    receipt = root/'PLATFORM.json'
    if not receipt.is_file():
        raise ValueError('Run prepare-platform first. Missing '+str(receipt))
    report = json.loads(receipt.read_text())
    if (report.get('schema') != 1 or report.get('mica') != recipe()[0]['build'] or
            report.get('inputs') != platform_pins(spec)):
        raise ValueError('Platform pins changed. Run prepare-platform in a fresh SPX_PLATFORM_ROOT')
    if report.get('outputs', {}).get(artifact) != digest(root/'platform'/artifact):
        raise ValueError(f'Platform {artifact} checksum mismatch')
    return digest(receipt)


def acquire_repositories(root, spec, names, fetch):
    repos = {r['id']: r for r in spec['repositories']}
    for name in names:
        item = repos[name]
        repo = root/'sources'/(name+'.git')
        if fetch and not repo.exists():
            repo.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=repo.parent) as tmp:
                stage = Path(tmp)/repo.name
                run('git', 'init', '--bare', '-q', stage)
                run('git', '-C', stage, 'fetch', '--depth=1', '--no-tags', item['url'],
                    item['commit']+':refs/heads/pinned')
                stage.rename(repo)
        if run('git', '-C', repo, 'rev-parse', 'refs/heads/pinned^{commit}') != item['commit']:
            raise ValueError(('Wrong AOSP revision: ' if name in REPOS else 'Wrong source revision: ')+name)
    return {name: repos[name]['commit'] for name in names}


def checkout_repositories(b, names, pins, root=None):
    root, inputs = root or b.work, b.imported
    for name in names:
        dest = root/'sources'/name
        # Keep Git's per-object reads on the Linux filesystem on WSL.
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            repo = Path(tmp)/(name+'.git')
            shutil.copytree(inputs/'sources'/repo.name, repo, symlinks=True)
            b.run('checkout-'+name, ['git', '-c', 'core.autocrlf=false', 'clone', '--no-hardlinks',
                                     '--branch', 'pinned', repo, dest])
        run('git', '-C', dest, 'remote', 'remove', 'origin')
        if run('git', '-C', dest, 'rev-parse', 'HEAD') != pins[name]:
            raise ValueError('Checkout mismatch: '+name)


def libraries(b, mica):
    files = b.work/'files'
    target = files/'system_a/system/lib64'
    target.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=b.work) as tmp:
        dest = Path(tmp)/'system_a'
        b.run('extract-system_a', ['fsck.erofs', '--no-preserve', '--extract='+str(dest),
                                   mica/'slices/system_a.img'])
        for lib in LIBS:
            path = dest/'system/lib64'/(lib+'.so')
            if path.is_symlink() or not path.is_file():
                raise ValueError('Missing Mica library: '+path.name)
            path.rename(target/path.name)
    return files


def prepare(args):
    from hybrid_bootstrap import Bootstrap, digest
    from hybrid_bootstrap_platform import platform, mapper_headers
    import mica_recovery
    inputs = args.inputs.resolve()
    spec = json.loads((tc.ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
    pins = acquire(inputs, spec, args.download or args.fetch_only)
    if args.fetch_only:
        return {'verified': pins}
    sdk = tc.find_sdk(args.android_sdk)[0]
    aidl = tc.sdk_paths(sdk)[1]/'aidl' if args.android_sdk else tc.aidl()
    llvm = tc.find_llvm(args.android_ndk, sdk)[0]
    if (not tc.executable(aidl) or not tc.executable(tc.ndk_compiler(llvm)) or
            len(llvm.parents) < 4 or tc.revision(llvm.parents[3]) != tc.ANDROID['ndk_revision']):
        raise ValueError('Check AIDL and the pinned NDK with scripts/build.py doctor')
    root = tc.platform_root()
    if root.exists():
        raise ValueError(f'Workspace already exists: {root}. Select a fresh SPX_PLATFORM_ROOT')
    mica = args.private_root.resolve()/'mica'
    base = mica_recovery.validate(mica, verify_slices=True)
    b = Bootstrap(inputs, root)
    checkout_repositories(b, REPOS, pins)
    files = libraries(b, mica)
    platform(b, files=files, native_tools=(aidl, llvm))
    out = root/'platform'
    native = root/'sources'/REPOS[0]
    mapper_headers(b, out, root/'sources'/REPOS[1], aidl)
    outputs = b.report['platform_outputs']
    for name, binaries in [('gnss', ['android.hardware.gnss-service.example']),
                           ('face', ['android.hardware.biometrics.face-service.default', 'spx-face-cli'])]:
        cmd = [sys.executable, tc.ROOT/f'scripts/build-spx-{name}-hal.py', '--output', out/name,
               '--interfaces', root/'sources'/REPOS[1], '--aidl', aidl, '--ndk-llvm', llvm,
               '--binder-headers', native/'libs/binder/ndk', '--binder-lib', out/'lib64/libbinder_ndk.so']
        if name == 'face':
            cmd.extend(['--gui-aidl', native/'aidl/gui'])
        b.run(name, cmd)
        for binary in binaries:
            outputs[name+'/'+binary] = digest(out/name/binary)
    b.save()
    report = dict(schema=1, mica=base['build'], inputs=pins, aidl=str(aidl), llvm=str(llvm),
                  outputs=outputs, hardware_tested=False)
    receipt = root/'PLATFORM.json.tmp'
    receipt.write_text(json.dumps(report, indent=2)+'\n')
    receipt.rename(root/'PLATFORM.json')
    return {'workspace': str(root), 'outputs': outputs}
