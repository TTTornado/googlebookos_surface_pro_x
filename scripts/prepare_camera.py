"""Prepare source-kernel camera inputs from the public platform and pinned Quest 2 ranges."""
import json
from pathlib import Path
import shutil
import tempfile

from prepare_platform import cached_download, check_platform
import toolchains as tc

RANGES = ('quest2-v77-prefix', 'quest2-v77-vendor-range')
LIBRARIES = ('libgrallocutils.so', 'libqdMetaData.so')


def arguments(parser, private):
    parser.add_argument('--private-root', type=Path, default=private)
    parser.add_argument('--inputs', type=Path, default=tc.ROOT/'private', help='parent of downloads/')
    parser.add_argument('--android-ndk', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--download', action='store_true', help='fetch missing third-party Quest 2 v77 ranges')
    mode.add_argument('--fetch-only', action='store_true', help='only cache and verify the two third-party ranges')


def extract_libraries(b, image, vendor):
    from hybrid_bootstrap import digest
    pins = json.loads((tc.ROOT/'configs/quest2-v77-display-reference.json').read_text())
    if digest(image) != pins['image_sha256']:
        raise ValueError('Quest vendor does not match the display reference')
    (vendor/'lib64').mkdir(parents=True)
    hashes = {}
    for name in LIBRARIES:
        target = vendor/'lib64'/name
        if any(c in str(target) for c in '\n\r"\\'):
            raise ValueError('Unsupported debugfs output path')
        b.run('extract-'+name, ['debugfs', '-R', f'dump /lib64/{name} "{target}"', image])
        if not target.is_file() or digest(target) != pins['files']['/lib64/'+name]:
            raise ValueError('Quest library missing or checksum mismatch: '+name)
        hashes[name] = pins['files']['/lib64/'+name]
    return dict(build=pins['build'], vendor_sha256=pins['image_sha256'], libraries=hashes,
                oem_signature_verified=False)


def prepare(args):
    from hybrid_bootstrap import Bootstrap
    from hybrid_bootstrap_platform import build_camera_bundle
    from full_image_camera import load
    inputs = args.inputs.resolve()
    spec = json.loads((tc.ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
    items = {item['id']: item for item in spec['downloads']}
    target = args.private_root.resolve()/'camera'
    if not args.fetch_only and (target.exists() or target.is_symlink()):
        raise ValueError('Camera directory already exists. Use a fresh --private-root: '+str(target))
    paths = []
    for name in RANGES:
        item = items[name]
        if not item.get('range') or not item.get('third_party'):
            raise ValueError('Expected a pinned third-party byte range: '+name)
        paths.append(cached_download(inputs, item, args.fetch_only or args.download))
    pins = {name: items[name]['hash'] for name in RANGES}
    if args.fetch_only:
        return {'verified': pins}
    root = tc.platform_root()
    receipt = check_platform(root, spec)
    llvm = tc.find_llvm(args.android_ndk)[0]
    if (len(llvm.parents) < 4 or tc.revision(llvm.parents[3]) != tc.ANDROID['ndk_revision']
            or not tc.executable(llvm/'bin/clang++')):
        raise ValueError('Check the NDK with scripts/build.py doctor')
    logs = tc.ROOT/'out'
    logs.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='camera-', dir=logs))/'build'
    b = Bootstrap(inputs, work)
    b.report.update(platform_sha256=receipt, ranges=pins, hardware_tested=False)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        image = Path(tmp)/'vendor.img'
        vendor = Path(tmp)/'vendor'
        b.rebuild_vendor(*paths, image)
        b.report['quest'] = extract_libraries(b, image, vendor)
        build_camera_bundle(b, root/'platform', vendor, work, llvm)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp)/'camera'
        shutil.copytree(work/'build-inputs/camera', staged)
        load(staged, source_build=True)
        staged.rename(target)
    return dict(camera=str(target/'CAMERA.json'), receipt=str(work/'BOOTSTRAP.json'),
                manifest_sha256=b.report['camera_source_bundle']['manifest_sha256'],
                modules_require_source_build=True)

