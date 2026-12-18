#!/usr/bin/env python3
"""Fetch and compile Stage 2B QTI/HIDL/OMX/P010/Vulkan/Wi-Fi runtime components."""
import argparse
import hashlib
import importlib.util
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

from prepare_runtime import DEFAULT_WORK, _curl_bin, _network_env, digest, verify_download

import toolchains

PLATFORM_CACHE = toolchains.platform_root()
ALL_STAGES = ('sysroot', 'wifi-hal', 'quest-vulkan', 'sm8350-display', 'hidl-omx', 'p010-renderer', 'hygiene-radio')

STAGE2B_DOWNLOADS = (
    {
        'id': 'vintf-16-include',
        'file': 'vintf-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/libvintf/+archive/refs/tags/android-16.0.0_r1/include.tar.gz',
        'git_tree': 'ac620107267dc7c34ac2f9ed90f1757f49e4e5d5',
        'dest': 'vintf',
    },
    {
        'id': 'hidl-utils-16-include',
        'file': 'hidl-utils-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/tools/hidl/+archive/refs/tags/android-16.0.0_r1/utils/include.tar.gz',
        'git_tree': 'e6e819d0d3e3ec36f9c8a8c1a68afa0d22724a0e',
        'dest': 'hidl-utils',
    },
    {
        'id': 'hidl-metadata-16-include',
        'file': 'hidl-metadata-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/tools/hidl/+archive/refs/tags/android-16.0.0_r1/metadata/include.tar.gz',
        'git_tree': 'c844cab1b9664b8d76bbedd71b778188eba3141a',
        'dest': 'hidl-metadata',
    },
    {
        'id': 'aidl-metadata-16-include',
        'file': 'aidl-metadata-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/tools/aidl/+archive/refs/tags/android-16.0.0_r1/metadata/include.tar.gz',
        'git_tree': 'a1b915a8863c84370bdd744bcc29770903a2920c',
        'dest': 'aidl-metadata',
    },
    {
        'id': 'selinux-16-include',
        'file': 'selinux-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/external/selinux/+archive/refs/tags/android-16.0.0_r1/libselinux/include.tar.gz',
        'git_tree': '22182e13c49d98ab4f2cb5c56b76ba66dba09549',
        'dest': 'selinux',
    },
    {
        'id': 'boringssl-16-include',
        'file': 'boringssl-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/external/boringssl/+archive/refs/tags/android-16.0.0_r1/src/include.tar.gz',
        'git_tree': 'ea5fd26028dc964e2a13578d51a7e65818352d53',
        'dest': 'boringssl',
    },
    {
        'id': 'fmtlib-16-include',
        'file': 'fmtlib-16-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/external/fmtlib/+archive/refs/tags/android-16.0.0_r1/include.tar.gz',
        'git_tree': '94d983f5563e4168434fa36857bc3ccd65e744c3',
        'dest': 'fmt',
    },
    {
        'id': 'hidl-allocator-12',
        'file': 'hidl-allocator-12.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/libhidl/+archive/refs/tags/android-12.0.0_r1/transport/allocator/1.0.tar.gz',
        'git_tree': 'f907f21754667e4b50a296f91b36c79cd9404611',
        'dest': 'hidl-transport/allocator/1.0',
    },
    {
        'id': 'hidl-memory-12',
        'file': 'hidl-memory-12.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/libhidl/+archive/refs/tags/android-12.0.0_r1/transport/memory/1.0.tar.gz',
        'git_tree': '314beff3ebde5b81b1dee1b9dd8018769fcadf55',
        'dest': 'hidl-transport/memory/1.0',
    },
    {
        'id': 'hidl-token-12',
        'file': 'hidl-token-12.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/libhidl/+archive/refs/tags/android-12.0.0_r1/transport/token/1.0.tar.gz',
        'git_tree': 'b6cc4947dc63f83d28d4f665dc9370d9c3ce2ebc',
        'dest': 'hidl-transport/token/1.0',
    },
    {
        'id': 'libion-12-include',
        'file': 'libion-12-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/memory/libion/+archive/refs/tags/android-12.0.0_r1/include.tar.gz',
        'git_tree': '349a2633ccd0bd66b850213cc9c2434de5f715f6',
        'dest': 'libion/include',
    },
    {
        'id': 'libion-12-orig-linux',
        'file': 'libion-12-orig-linux.tar.gz',
        'url': 'https://android.googlesource.com/platform/system/memory/libion/+archive/refs/tags/android-12.0.0_r1/original-kernel-headers/linux.tar.gz',
        'git_tree': '42bd81a469fd3107d1588e3e7d0e0b39fafa5109',
        'dest': 'libion/orig-linux',
    },
    {
        'id': 'libhardware-legacy-12-include',
        'file': 'libhardware-legacy-12-include.tar.gz',
        'url': 'https://android.googlesource.com/platform/hardware/libhardware_legacy/+archive/refs/tags/android-12.0.0_r1/include.tar.gz',
        'git_tree': '9b7c3c7a81b51021aaa1774a9631c1cb0ca68cfe',
        'dest': 'hardware_legacy',
    },
    {
        'id': 'libyuv-16',
        'file': 'libyuv-16.tar.gz',
        'url': 'https://android.googlesource.com/platform/external/libyuv/+archive/refs/tags/android-16.0.0_r1.tar.gz',
        'git_tree': '1c4c5b9e7e1f989100c58eaa084a7066dbf64547',
        'dest': 'libyuv',
    },
)

STAGE2B_FILES = (
    {
        'id': 'qti-composer-3.0-IQtiComposer',
        'file': 'qcom-hal/vendor/qti/hardware/display/composer/3.0/IQtiComposer.hal',
        'url': 'https://raw.githubusercontent.com/LineageOS/android_vendor_qcom_opensource_interfaces/dd3c9a9a2a136f649fa8ece063aea2ac0e581ec0/display/composer/3.0/IQtiComposer.hal',
        'algorithm': 'SHA256',
        'hash': '7f8c47a47524e1ac21646578c7545fffdc08cec60df37d28ce8796b6461ef0c2',
    },
    {
        'id': 'qti-composer-3.0-IQtiComposerClient',
        'file': 'qcom-hal/vendor/qti/hardware/display/composer/3.0/IQtiComposerClient.hal',
        'url': 'https://raw.githubusercontent.com/LineageOS/android_vendor_qcom_opensource_interfaces/dd3c9a9a2a136f649fa8ece063aea2ac0e581ec0/display/composer/3.0/IQtiComposerClient.hal',
        'algorithm': 'SHA256',
        'hash': 'f724000c84dd66ffaea8b3edc610f13381a62513854e35d89b3f4a4daad620d0',
    },
    {
        'id': 'qti-config-2.0-IDisplayConfig',
        'file': 'qcom-hal/vendor/display/config/2.0/IDisplayConfig.hal',
        'url': 'https://raw.githubusercontent.com/LineageOS/android_vendor_qcom_opensource_interfaces/dd3c9a9a2a136f649fa8ece063aea2ac0e581ec0/display/config/2.0/IDisplayConfig.hal',
        'algorithm': 'SHA256',
        'hash': '5862c0c085c9e0b6d8b8a11e4a9765a6a9250874d7c1a9b0f6b566598da31593',
    },
    {
        'id': 'qti-config-2.0-IDisplayConfigCallback',
        'file': 'qcom-hal/vendor/display/config/2.0/IDisplayConfigCallback.hal',
        'url': 'https://raw.githubusercontent.com/LineageOS/android_vendor_qcom_opensource_interfaces/dd3c9a9a2a136f649fa8ece063aea2ac0e581ec0/display/config/2.0/IDisplayConfigCallback.hal',
        'algorithm': 'SHA256',
        'hash': '14fcf170f04a9878bf085b2aa4d75ef5e3d241926bef18e58d6d254e000ff689',
    },
    {
        'id': 'qti-config-1.0-IDisplayConfig',
        'file': 'qcom-hal/vendor/display/config/1.0/IDisplayConfig.hal',
        'url': 'https://raw.githubusercontent.com/LineageOS/android_vendor_qcom_opensource_interfaces/dd3c9a9a2a136f649fa8ece063aea2ac0e581ec0/display/config/1.0/IDisplayConfig.hal',
        'algorithm': 'SHA256',
        'hash': '0f53273ad37cc730b1fb4ea953fa0697ec0cc529b5b5a0a960aa5b276cea8143',
    },
)


def sm8350_reference_items():
    cfg = json.loads((ROOT / 'configs/sm8350-display-build.json').read_text(encoding='utf-8'))
    items = []
    for dep in cfg['dependency_files']:
        items.append({
            'id': 'sm8350-ref:' + dep['path'],
            'file': 'sm8350-references/' + dep['path'],
            'url': dep['url'],
            'algorithm': 'SHA256',
            'hash': dep['sha256'],
        })
    return items


def fetch_stage2b(inputs_root):
    inputs_root = Path(inputs_root).resolve()
    dl_dir = inputs_root / 'downloads/stage2b'
    dl_dir.mkdir(parents=True, exist_ok=True)
    curl_bin = _curl_bin()
    net_env = _network_env()
    fetched = {}
    all_items = [*STAGE2B_DOWNLOADS, *STAGE2B_FILES, *sm8350_reference_items()]

    def fetch_one(item):
        target = dl_dir / item['file']
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            info = verify_download(item, target)
            return item['id'], info, False
        url = item['url']
        if not url.startswith('https://'):
            raise ValueError('HTTPS required: ' + url)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix='.dl-') as tmp:
            part = Path(tmp) / target.name
            subprocess.run([curl_bin, '--fail', '--location', '--retry', '3', '--connect-timeout', '30',
                            '--output', str(part), url], env=net_env, check=True)
            info = verify_download(item, part)
            os.replace(part, target)
        return item['id'], info, True

    with ThreadPoolExecutor(max_workers=8) as pool:
        for item_id, info, downloaded in pool.map(fetch_one, all_items):
            fetched[item_id] = info
            tag = 'get' if downloaded else 'ok'
            if not item_id.startswith('sm8350-ref:') or downloaded:
                print(f"[stage2b {tag}] {item_id}", flush=True)

    receipt = dl_dir / 'MANIFEST.json'
    receipt.write_text(json.dumps({'schema': 1, 'stage': 'stage2b-fetch', 'files': fetched}, indent=2) + '\n')
    return {'stage2b_downloads': len(fetched), 'manifest': str(receipt)}


def _run(argv, cwd=None, env=None):
    return subprocess.run([str(x) for x in argv], cwd=cwd, env=env, check=True)


def _compile(argv):
    # Keep parallel Clang diagnostics together, even on WSL-mounted log files.
    result = subprocess.run(list(map(str, argv)), stderr=subprocess.PIPE)
    if result.stderr:
        sys.stderr.buffer.write(result.stderr)
        sys.stderr.buffer.flush()
    result.check_returncode()


def _out(argv, cwd=None):
    return subprocess.check_output([str(x) for x in argv], cwd=cwd, text=True).strip()


def _ndk_bin(tool='aarch64-linux-android35-clang++'):
    p = toolchains.find_llvm()[0] / 'bin' / tool
    if not p.is_file():
        raise FileNotFoundError(f'Missing NDK binary: {p}')
    return p


def _symlink(dst, src):
    dst = Path(dst)
    src = Path(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink():
        if dst.resolve() == src.resolve():
            return
        dst.unlink()
    elif dst.exists():
        shutil.rmtree(dst) if dst.is_dir() else dst.unlink()
    os.symlink(src, dst)


def _ensure_dir_empty(path):
    path = Path(path)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write_stage_receipt(stage_dir, stage_name, files, extra=None):
    outputs = {}
    for rel in sorted(files):
        p = stage_dir / rel
        if not p.is_file() or p.is_symlink():
            raise ValueError(f'Expected regular output file in {stage_name}: {p}')
        outputs[rel] = digest(p)
    report = {
        'schema': 1,
        'stage': stage_name,
        'root': str(stage_dir),
        'hardware_tested': False,
        'outputs': outputs,
    }
    if extra:
        report.update(extra)
    (stage_dir / 'STAGE.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return report


def _load_script_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _safe_extract_tar(archive, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tf:
        members = []
        for member in tf.getmembers():
            rel = Path(member.name)
            if rel.is_absolute() or '..' in rel.parts:
                raise ValueError(f'Unsafe tar member {member.name} in {archive}')
            if member.issym() or member.islnk():
                target_rel = Path(os.path.normpath((rel.parent / member.linkname).as_posix()))
                if target_rel.is_absolute() or '..' in target_rel.parts:
                    continue
            members.append(member)
        tf.extractall(dest, members=members, filter='data')


def _export_bare_git(git_dir, ref, dest, paths=None):
    dest = Path(dest)
    revision = _out(['git', '--git-dir', git_dir, 'rev-parse', ref+'^{commit}']).strip()
    marker = revision + ('|' + ','.join(paths) if paths else '')
    if (dest / '.EXPORT_DONE').is_file() and (dest / '.EXPORT_DONE').read_text().strip() == marker:
        return
    _ensure_dir_empty(dest)
    cmd = ['git', '--git-dir', str(git_dir), 'archive', '--format=tar', ref]
    if paths:
        cmd.extend(paths)
    with tempfile.NamedTemporaryFile(suffix='.tar') as tmp:
        subprocess.run(cmd, check=True, stdout=tmp)
        tmp.flush()
        _safe_extract_tar(tmp.name, dest)
    (dest / '.EXPORT_DONE').write_text(marker + '\n')


def stage_sysroot(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    dl_dir = inputs_root / 'downloads/stage2b'
    mica_files = work / 'mica-files'
    q2_lib64 = work / 'quest2/reference/vendor/lib64'

    # 1. Mica platform link stubs
    mica_libs = _ensure_dir_empty(work / 'mica-platform-libs')
    sources = [
        mica_files / 'system_a/system/lib64',
        mica_files / 'vendor_a/lib64',
        PLATFORM_CACHE / 'platform/lib64',
        q2_lib64,
    ]
    for src_dir in sources:
        if not src_dir.is_dir():
            continue
        for p in src_dir.iterdir():
            if (p.suffix == '.so' or '.so.' in p.name) and p.is_file() and not p.is_symlink():
                dst = mica_libs / p.name
                if not dst.exists():
                    shutil.copy2(p, dst)

    # Keep the radio ABI paired with Mica.
    lte_dir = inputs_root / 'build-inputs/lte'
    lte_dir.mkdir(parents=True, exist_ok=True)
    lte_binder = lte_dir / 'libbinder_ndk.so'
    if lte_binder.exists() and digest(lte_binder) != digest(mica_libs / 'libbinder_ndk.so'):
        raise ValueError('LTE Binder library differs from the selected Mica platform')
    if not lte_binder.is_file():
        shutil.copy2(mica_libs / 'libbinder_ndk.so', lte_binder)

    # 2. Stage2b headers
    hdrs = work / 'stage2b-headers'
    marker = hdrs / '.UNPACKED_SHA'
    manifest_path = dl_dir / 'MANIFEST.json'
    for item in (*STAGE2B_DOWNLOADS, *STAGE2B_FILES, *sm8350_reference_items()):
        verify_download(item, dl_dir/item['file'])
    spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
    hardware = next(item for item in spec['downloads'] if item['id'] == 'camera-libhardware')
    libhw_dl = inputs_root/'downloads'/hardware['file']
    verify_download(hardware, libhw_dl)
    manifest_sha = digest(manifest_path)+digest(libhw_dl)
    if not marker.is_file() or marker.read_text().strip() != manifest_sha:
        _ensure_dir_empty(hdrs)
        for item in STAGE2B_DOWNLOADS:
            _safe_extract_tar(dl_dir / item['file'], hdrs / item['dest'])
        if (dl_dir / 'qcom-hal').is_dir():
            shutil.copytree(dl_dir / 'qcom-hal', hdrs / 'qcom-hal', dirs_exist_ok=True)
        _safe_extract_tar(libhw_dl, hdrs / 'libhardware')
        marker.write_text(manifest_sha + '\n')

    # Export aosp-frameworks-av, cutils_headers, qti-display-commonsys-intf and symlink native + fmq
    _export_bare_git(inputs_root / 'sources/aosp-frameworks-av.git', 'refs/heads/pinned', hdrs / 'av')
    _export_bare_git(inputs_root / 'sources/cutils_headers.git', 'refs/heads/pinned', hdrs / 'cutils-headers')
    _export_bare_git(inputs_root / 'sources/qti-display-commonsys-intf.git', 'refs/heads/pinned', hdrs / 'qti-commonsys-intf')
    _symlink(hdrs / 'native', PLATFORM_CACHE / 'sources/aosp-frameworks-native')
    hidl_inc = PLATFORM_CACHE / 'platform/toolchains/sq2-quest2-hidl/include'
    _symlink(hdrs / 'fmq/include/fmq', hidl_inc / 'fmq')
    _symlink(hdrs / 'fmq/base', hidl_inc / 'fmq')

    # 3. Unified OMX/P010 toolchain hub matching build-sm8250-omx.py & build-sq2-p010-renderer.py
    tc = work / 'omx-toolchains'
    tc.mkdir(parents=True, exist_ok=True)
    graphics = tc / 'sq2-graphics'
    if graphics.is_symlink():
        graphics.unlink()
    graphics.mkdir(exist_ok=True)
    _symlink(graphics / ('android-ndk-'+toolchains.ANDROID['ndk']), toolchains.find_llvm()[0].parents[3])
    _symlink(graphics / 'sdk', toolchains.find_sdk()[0])
    _symlink(tc / 'sq2-c2-native-reference', PLATFORM_CACHE / 'platform/toolchains/sq2-c2-native-reference')
    _symlink(tc / 'sq2-c2-hardware-interfaces', PLATFORM_CACHE / 'platform/toolchains/sq2-c2-hardware-interfaces')
    _symlink(tc / 'sq2-c2-aidl-generated', PLATFORM_CACHE / 'platform/toolchains/sq2-c2-aidl-generated')
    _symlink(tc / 'sq2-c2-core-reference/libcutils/include/cutils', hidl_inc / 'cutils')
    _symlink(tc / 'sq2-c2-core-reference/libutils/include/utils', hidl_inc / 'utils')
    _symlink(tc / 'sq2-c2-core-reference/libsystem/include/system', hidl_inc / 'system')
    _symlink(tc / 'sq2-c2-logging-reference/liblog/include/log', hidl_inc / 'log')
    _symlink(tc / 'sq2-c2-base-reference/include/android-base', hidl_inc / 'android-base')
    _symlink(tc / 'sq2-c2-libhidl-reference/base/include/hidl', hidl_inc / 'hidl')
    _symlink(tc / 'sq2-c2-libhidl-reference/transport/include/hidl', hidl_inc / 'hidl')
    _symlink(tc / 'sq2-c2-libhidl-reference/transport/allocator/1.0', hdrs / 'hidl-transport/allocator/1.0')
    _symlink(tc / 'sq2-c2-libhidl-reference/transport/memory/1.0', hdrs / 'hidl-transport/memory/1.0')
    _symlink(tc / 'sq2-c2-libhidl-reference/transport/token/1.0', hdrs / 'hidl-transport/token/1.0')
    _symlink(tc / 'sq2-c2-libhwbinder-reference/include/hwbinder', hidl_inc / 'hwbinder')

    # Platform libc++ (__1 ABI namespace override for NDK r28c -nostdinc++)
    ndk_cxx = toolchains.find_llvm()[0] / 'sysroot/usr/include/c++/v1'
    libcxx_hdr = _ensure_dir_empty(tc / 'sq2-c2-platform-libcxx-headers')
    for entry in ndk_cxx.iterdir():
        if entry.name == '__config_site':
            cfg = entry.read_text(encoding='utf-8').replace(
                '#define _LIBCPP_ABI_NAMESPACE __ndk1',
                '#define _LIBCPP_ABI_NAMESPACE __1',
            )
            (libcxx_hdr / '__config_site').write_text(cfg, encoding='utf-8')
        else:
            _symlink(libcxx_hdr / entry.name, entry)

    # 4. Generate HIDL C++ headers via hidl-gen
    hal_hub = _ensure_dir_empty(hdrs / 'hal-hub')
    for src_hal in (
        PLATFORM_CACHE / 'platform/toolchains/sq2-quest2-hidl/hal',
        hdrs / 'qcom-hal',
    ):
        if src_hal.is_dir():
            shutil.copytree(src_hal, hal_hub, dirs_exist_ok=True)
    # Also include media/omx & graphics HAL trees from sq2-c2-hardware-interfaces and hidl-transport .hal
    c2_hw = PLATFORM_CACHE / 'platform/toolchains/sq2-c2-hardware-interfaces'
    for sub in ('media', 'graphics'):
        for hal in (c2_hw / sub).rglob('*.hal'):
            rel = Path('android/hardware') / sub / hal.relative_to(c2_hw / sub)
            dst = hal_hub / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(hal, dst)
    for sub in ('allocator/1.0', 'memory/1.0', 'token/1.0'):
        src_dir = hdrs / 'hidl-transport' / sub
        for hal in src_dir.glob('*.hal'):
            dst = hal_hub / 'android/hidl' / sub / hal.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(hal, dst)

    gen = hdrs / 'generated'
    _ensure_dir_empty(gen)
    existing_gen = PLATFORM_CACHE / 'platform/toolchains/sq2-quest2-hidl/generated'
    if existing_gen.is_dir():
        shutil.copytree(existing_gen, gen, dirs_exist_ok=True)

    hidl_gen = PLATFORM_CACHE / 'platform/toolchains/sq2-quest2-hidl/hidl-gen'
    hidl_env = {**os.environ, 'LD_LIBRARY_PATH': str(hidl_gen.parent)}
    roots = [
        '-r', f'android.hidl:{hal_hub}/android/hidl',
        '-r', f'android.hardware:{hal_hub}/android/hardware',
        '-r', f'vendor.display:{hal_hub}/vendor/display',
        '-r', f'vendor.qti.hardware.display:{hal_hub}/vendor/qti/hardware/display',
    ]
    packages = (
        'android.hidl.base@1.0',
        'android.hidl.manager@1.0',
        'android.hidl.manager@1.1',
        'android.hidl.manager@1.2',
        'android.hidl.allocator@1.0',
        'android.hidl.memory@1.0',
        'android.hidl.token@1.0',
        'android.hardware.media@1.0',
        'android.hardware.media.omx@1.0',
        'android.hardware.graphics.common@1.0',
        'android.hardware.graphics.common@1.1',
        'android.hardware.graphics.common@1.2',
        'android.hardware.graphics.allocator@2.0',
        'android.hardware.graphics.allocator@3.0',
        'android.hardware.graphics.mapper@2.0',
        'android.hardware.graphics.mapper@2.1',
        'android.hardware.graphics.mapper@3.0',
        'android.hardware.graphics.mapper@4.0',
        'android.hardware.graphics.composer@2.1',
        'android.hardware.graphics.composer@2.2',
        'android.hardware.graphics.composer@2.3',
        'android.hardware.graphics.composer@2.4',
        'android.hardware.graphics.bufferqueue@1.0',
        'android.hardware.graphics.bufferqueue@2.0',
        'vendor.display.config@1.0',
        'vendor.display.config@2.0',
        'vendor.qti.hardware.display.composer@3.0',
    )
    for pkg in packages:
        _run([hidl_gen, '-o', gen, '-L', 'c++-headers', *roots, pkg], env=hidl_env)
    return {'mica_libs': len(list(mica_libs.glob('*.so*'))), 'generated_headers': len(list(gen.rglob('*.h')))}


def build_wifi_hal(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    stage = _ensure_dir_empty(work / 'wifi-hal')
    hw_leg = PLATFORM_CACHE / 'sources/aosp-camera-sensor-interfaces/wifi/legacy_headers/include/hardware_legacy'
    if not (hw_leg / 'wifi_hal.h').is_file():
        raise FileNotFoundError(f'Missing Android wifi_hal.h: {hw_leg}')
    clang = _ndk_bin('aarch64-linux-android35-clang')
    clangxx = _ndk_bin('aarch64-linux-android35-clang++')
    drv_o = stage / 'wifi-driver.o'
    _run([clang, '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
          ROOT / 'probe/test2/sq2-wifi-driver.c', '-llog', '-o', stage / 'libsq2-wifi-driver.so'])
    _run([clang, '-c', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
          ROOT / 'probe/test2/sq2-wifi-driver.c', '-o', drv_o])
    _run([clangxx, '-std=c++17', '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
          '-static-libstdc++', '-I', hw_leg, '-I', hw_leg.parent, ROOT / 'probe/test2/sq2-wifi-hal.cpp', drv_o,
          '-llog', '-o', stage / 'libsq2-wifi-hal.so'])
    drv_o.unlink()
    # Also stage to out/connectivity/libsq2-wifi-hal.so if full_image looks there
    conn = ROOT / 'out/connectivity'
    conn.mkdir(parents=True, exist_ok=True)
    shutil.copy2(stage / 'libsq2-wifi-hal.so', conn / 'libsq2-wifi-hal.so')
    return _write_stage_receipt(stage, 'wifi-hal', ('libsq2-wifi-driver.so', 'libsq2-wifi-hal.so'))


def _patch_code_unchanged(before, after):
    phoff = struct.unpack_from('<Q', before, 32)[0]
    phsize, phcount = struct.unpack_from('<HH', before, 54)
    for i in range(phcount):
        kind, flags, off, _, _, filesz, _, _ = struct.unpack_from('<IIQQQQQQ', before, phoff + i * phsize)
        if kind == 1 and (flags & 1):
            if before[off:off + filesz] != after[off:off + filesz]:
                raise ValueError('Executable PT_LOAD segment changed unexpectedly')


def build_quest_vulkan(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    if not (work / 'mica-platform-libs/libc++.so').is_file():
        stage_sysroot(inputs_root, work)
    stage = _ensure_dir_empty(work / 'quest-vulkan')
    q2_vendor = work / 'quest2/reference/vendor'
    q2_lib64 = q2_vendor / 'lib64'
    mica_vnd = work / 'mica-files/vendor_a/lib64'
    mica_libs = work / 'mica-platform-libs'
    hdrs = work / 'stage2b-headers'
    refs = PLATFORM_CACHE / 'platform/mapper-references'
    alloc = PLATFORM_CACHE / 'platform/allocator'
    ndk_c = _ndk_bin('aarch64-linux-android35-clang')
    ndk_cxx = _ndk_bin('aarch64-linux-android35-clang++')

    # 1. Gralloc probe -> gralloc.kona.so, libgralloccore.so, libgrallocutils.so,
    #    libqdMetaData.so, libadreno_utils.so, libgsl.so (ONLY libion.so->libquest2-system-ion.so), libquest2-system-ion.so
    hidl_inc = PLATFORM_CACHE / 'platform/toolchains/sq2-quest2-hidl/include'
    gralloc_out = stage / 'gralloc-probe'
    cc_wrap = stage / 'cc-wrap'
    cc_wrap.write_text(
        f'#!/bin/sh\nexec "{ndk_c}" -I "{hdrs / "libhardware"}" -I "{hidl_inc}" "$@" -Wno-unused-function\n',
        encoding='utf-8',
    )
    cc_wrap.chmod(0o755)
    _run([
        sys.executable, ROOT / 'scripts/build-quest2-gralloc-probe.py',
        '--vendor-root', q2_vendor, '--cc', cc_wrap,
        '--headers', hdrs / 'libhardware', '--output', gralloc_out,
    ])
    for n in ('gralloc.kona.so', 'libgralloccore.so', 'libgrallocutils.so', 'libqdMetaData.so',
              'libadreno_utils.so', 'libgsl.so', 'libquest2-system-ion.so'):
        shutil.copy2(gralloc_out / n, stage / n)

    # 2. qgl_config.txt, libq2v77glnext.so, libq2v77qgl.so from Quest 2 v77 donors
    direct_cfg = b'0x0=0x08675309\nRenderMode=Direct\n'
    (stage / 'qgl_config.txt').write_bytes(direct_cfg)

    def _patch_qgl_cfg_slot(data, replace_qgl_name=False):
        buf = bytearray(data)
        for old, new in ((b'/data/vendor/gpu/\0', b'/vendor/lib64/\0\0\0\0'),):
            idx = buf.find(old)
            while idx != -1:
                buf[idx:idx + len(old)] = new
                idx = buf.find(old, idx + len(new))
        if replace_qgl_name:
            old, new = b'libllvm-qgl.so\0', b'libq2v77qgl.so\0'
            idx = buf.find(old)
            while idx != -1:
                buf[idx:idx + len(old)] = new
                idx = buf.find(old, idx + len(new))
        out_b = bytes(buf)
        _patch_code_unchanged(data, out_b)
        return out_b

    (stage / 'libq2v77qgl.so').write_bytes(_patch_qgl_cfg_slot((q2_lib64 / 'libllvm-qgl.so').read_bytes()))
    _run(['patchelf', '--set-soname', 'libq2v77qgl.so', '--set-rpath', '/vendor/lib64', stage / 'libq2v77qgl.so'])

    (stage / 'libq2v77glnext.so').write_bytes(_patch_qgl_cfg_slot((q2_lib64 / 'libllvm-glnext.so').read_bytes(), True))
    _run(['patchelf', '--set-soname', 'libq2v77glnext.so', '--set-rpath', '/vendor/lib64', stage / 'libq2v77glnext.so'])

    # 3. Mapper5 + Allocator5 + mapper.qti.so companion
    mapper_pins = json.loads((ROOT / 'configs/quest2-mapper5-reference.json').read_text())['sources']
    for entry in mapper_pins:
        p = refs / entry['path']
        if digest(p) != entry['sha256']:
            raise ValueError('Mapper reference mismatch: ' + str(p))
    ext_cfg = json.loads((ROOT / 'configs/quest2-qti-mapper-extension-reference.json').read_text())
    ext_pins = ext_cfg['sources']
    for entry in ext_pins:
        p = ROOT / entry['path']
        if digest(p) != entry['sha256']:
            raise ValueError('QTI extension header mismatch: ' + str(p))

    native_ref = PLATFORM_CACHE / 'platform/toolchains/sq2-c2-native-reference'
    inc_flags = [
        '-I', refs / 'include',
        '-I', alloc / 'include',
        '-I', PLATFORM_CACHE / 'platform/camera-aidl/include',
        '-I', PLATFORM_CACHE / 'platform/toolchains/sq2-c2-aidl-generated',
        '-I', native_ref / 'libs/binder/ndk/include_ndk',
        '-I', native_ref / 'libs/binder/ndk/include_cpp',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_ndk',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_cpp',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_platform',
        '-I', native_ref / 'libs/nativewindow/include',
        '-I', hdrs / 'libhardware',
        '-I', PLATFORM_CACHE / 'platform/headers',
    ]
    libcxx_hdr = work / 'omx-toolchains/sq2-c2-platform-libcxx-headers'
    cxx_flags = [
        ndk_cxx, '--target=aarch64-linux-android35', '-std=c++20', '-O2', '-fPIC', '-shared',
        '-fno-rtti', '-nostdinc++', '-nostdlib++', '-isystem', libcxx_hdr,
        '-include', ROOT / 'probe/graphics/quest2-platform-cxx.h',
        '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
        '-I', refs, *inc_flags, '-isystem', hidl_inc, '-I', ROOT / 'probe/graphics',
    ]
    link_flags = [
        '-L', stage, '-L', mica_libs, '-L', PLATFORM_CACHE / 'platform/lib64',
        '-lgrallocutils', '-lqdMetaData', '-lcutils', '-lc++', '-llog', '-ldl',
        '-Wl,--allow-shlib-undefined',
    ]
    _run([*cxx_flags, ROOT / 'probe/graphics/quest2-native-mapper5.cpp', *link_flags,
          '-Wl,-soname,mapper.quest2.so', '-o', stage / 'mapper.quest2.so'])
    _run([*cxx_flags, '-I', ROOT / 'probe/graphics/qti-mapper-abi',
          ROOT / 'probe/graphics/quest2-qti-mapper-extension.cpp', *link_flags,
          '-Wl,-soname,mapper.qti.so', '-o', stage / 'mapper.qti.so'])
    alloc_flags = [
        ndk_cxx, '--target=aarch64-linux-android35', '-std=c++20', '-O2', '-fPIE', '-pie',
        '-fno-rtti', '-nostdinc++', '-nostdlib++', '-isystem', libcxx_hdr,
        '-include', ROOT / 'probe/graphics/quest2-platform-cxx.h',
        '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
        '-I', refs, *inc_flags,
        '-isystem', alloc / 'include', '-isystem', native_ref / 'libs/binder/ndk/include_cpp',
        '-isystem', hidl_inc, '-I', ROOT / 'probe/graphics',
        ROOT / 'probe/graphics/quest2-allocator5-service.cpp',
        '-L', stage, '-L', PLATFORM_CACHE / 'platform/lib64', '-L', mica_libs,
        '-l:android.hardware.graphics.allocator-V2-ndk.so', '-lbinder_ndk',
        '-lgrallocutils', '-lqdMetaData', '-lcutils', '-lc++', '-llog', '-ldl',
        '-Wl,--allow-shlib-undefined', '-o', stage / 'quest2-allocator5-service',
    ]
    _run(alloc_flags)
    shutil.copy2(ROOT / 'configs/quest2-native-mapper5.xml', stage / 'mapper.quest2.xml')
    _run([ndk_c, '--target=aarch64-linux-android35', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
          ROOT / 'probe/graphics/quest2-mapper-hal-namespace.c', '-ldl', '-o', stage / 'quest2-mapper-hal-namespace'])

    # 4. Vulkan native + memory + policy
    vk_helper = _load_script_module('prep_v77_vk', 'prepare-quest2-v77-vulkan.py')
    vk_src = q2_lib64 / 'hw/vulkan.adreno.so'
    if digest(vk_src) != vk_helper.DONORS['hw/vulkan.adreno.so']:
        raise ValueError('Unexpected Quest 2 vulkan.adreno.so hash')
    vk_orig = vk_src.read_bytes()
    if vk_orig[vk_helper.CONFIG_OFFSET:vk_helper.CONFIG_OFFSET + len(vk_helper.OLD_DIRECTORY)] != vk_helper.OLD_DIRECTORY:
        raise ValueError('Unexpected vulkan CONFIG_OFFSET slot')
    if vk_orig[vk_helper.PROFILE_OFFSET:vk_helper.PROFILE_OFFSET + len(vk_helper.OLD_PROFILE)] != vk_helper.OLD_PROFILE:
        raise ValueError('Unexpected vulkan PROFILE_OFFSET slot')
    vk_buf = bytearray(vk_orig)
    vk_buf[vk_helper.CONFIG_OFFSET:vk_helper.CONFIG_OFFSET + len(vk_helper.OLD_DIRECTORY)] = b'/vendor/lib64/\0\0\0\0'
    vk_buf[vk_helper.PROFILE_OFFSET:vk_helper.PROFILE_OFFSET + len(vk_helper.OLD_PROFILE)] = vk_helper.NEW_PROFILE
    vk_patched = bytes(vk_buf)
    _patch_code_unchanged(vk_orig, vk_patched)

    vk_native = stage / 'vulkan.qti-native.so'
    vk_native.write_bytes(vk_patched)
    runpath = '/vendor/lib64:/system/lib64:/apex/com.android.vndk.v35/lib64'
    mem_helper = 'libquest2-native-vulkan-memory.so'
    _run([
        ndk_c, '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
        ROOT / 'probe/graphics/quest2-native-vulkan-memory.c', '-ldl', '-llog',
        '-Wl,-soname,' + mem_helper, '-Wl,-rpath,' + runpath, '-o', stage / mem_helper,
    ])
    _run([
        ndk_c, '-shared', '-fPIC', '-O2', '-Wall', '-Wextra', '-Werror',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/vulkan/include',
        '-I', hdrs / 'libhardware', '-I', hidl_inc,
        '-DSQ2_NATIVE_VULKAN_DONOR="/vendor/lib64/vulkan.qti-native.so"',
        ROOT / 'probe/graphics/quest2-native-vulkan-policy.c',
        '-L', stage, '-lquest2-native-vulkan-memory', '-ldl',
        '-Wl,--no-undefined,-Bsymbolic', '-Wl,-soname,vulkan.qti-policy.so',
        '-Wl,-rpath,' + runpath, '-o', stage / 'vulkan.qti-policy.so',
    ])
    _run([
        'patchelf', '--replace-needed', 'libllvm-glnext.so', 'libq2v77glnext.so',
        '--add-needed', mem_helper,
        '--set-soname', 'vulkan.qti-native.so',
        '--set-rpath', runpath, vk_native,
    ])
    # Remove HIDL mapper deps from vulkan.qti-native if mapper5/native path replaces them cleanly?
    # Note pack-sq2-qti-system-display uses vulkan.qti-native.so + vulkan.qti-policy.so; keep donor code unchanged.
    _patch_code_unchanged(vk_orig, vk_native.read_bytes())

    # 5. Patch Mica libqcodec2_utils.so
    pack_disp = _load_script_module('pack_sq2_disp', 'pack-sq2-qti-system-display.py')
    c2_patched = pack_disp.patch_codec2_mapper_dependency(
        mica_vnd / 'libqcodec2_utils.so', ext_cfg['codec2_compatibility']['input_sha256'])
    (stage / 'libqcodec2_utils.so').write_bytes(c2_patched)

    shutil.rmtree(gralloc_out)
    cc_wrap.unlink(missing_ok=True)
    outputs = (
        'gralloc.kona.so', 'libgralloccore.so', 'libgrallocutils.so', 'libqdMetaData.so',
        'libadreno_utils.so', 'libgsl.so', 'libquest2-system-ion.so',
        'libq2v77glnext.so', 'libq2v77qgl.so', 'qgl_config.txt',
        'mapper.quest2.so', 'mapper.quest2.xml', 'mapper.qti.so',
        'quest2-allocator5-service', 'quest2-mapper-hal-namespace',
        'vulkan.qti-native.so', mem_helper, 'vulkan.qti-policy.so', 'libqcodec2_utils.so',
    )
    return _write_stage_receipt(stage, 'quest-vulkan', outputs)


COMPOSER_PATCHES = (
    'patches/sm8350-composer-mapper5-import.patch',
    'patches/sm8350-hwc-allocator-phases.patch',
    'patches/sm8350-hwc-session-init.patch',
    'patches/sm8350-hwc-primary-cleanup.patch',
    'patches/sm8350-composer-system-binder.patch',
    'patches/sm8350-hwc-client-target-property.patch',
    'patches/sm8350-hwc-empty-layer-output.patch',
    'patches/sm8350-hwc-empty-layer-flush.patch',
    'patches/sm8350-hwc-color-matrix.patch',
    'patches/sm8350-composer-command-errors.patch',
    'patches/sm8350-composer-acquire-fence.patch',
    'patches/spx-hwc-multidisplay.patch',
)


def build_sm8350_display(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    if not (work / 'mica-platform-libs/libc++.so').is_file():
        stage_sysroot(inputs_root, work)
    stage = _ensure_dir_empty(work / 'sm8350-display')
    mica_libs = work / 'mica-platform-libs'
    q2_lib64 = work / 'quest2/reference/vendor/lib64'
    hdrs = work / 'stage2b-headers'
    refs = inputs_root / 'downloads/stage2b/sm8350-references'
    drm_headers = work / 'mesa-stage/mesa/mesa-26.2.4/subprojects/libdrm-2.4.133'
    ndk_cxx = _ndk_bin('aarch64-linux-android35-clang++')

    sm8350_raw = work / 'sm8350-raw'
    _export_bare_git(inputs_root / 'sources/qti-display-sm8350.git', 'refs/heads/pinned', sm8350_raw)

    cfg = json.loads((ROOT / 'configs/sm8350-display-build.json').read_text(encoding='utf-8'))
    for dep in cfg['dependency_files']:
        p = refs / dep['path']
        if digest(p) != dep['sha256']:
            raise ValueError('SM8350 reference header mismatch: ' + dep['path'])

    src = _ensure_dir_empty(stage / 'src')
    shutil.copytree(sm8350_raw, src, dirs_exist_ok=True)
    dpu_keys = (
        'dpu_plane_properties', 'dpu_capabilities', 'dpu_output_fence',
        'hwc_allocator_mapper5', 'dpu_sdm_contract', 'drm_device_lifecycle',
        'dpu_display_topology', 'dpu_events', 'dpu_optional_panel',
        'dpu_validation_target', 'dpu_validation_phases',
        'dpu_histogram_capability', 'dpu_flush_fence', 'dpu_native_overlay',
        'dpu_overlay_composition', 'dpu_inherited_planes', 'dpu_sdr_color',
        'dpu_busy_commit',
    )
    for k in dpu_keys:
        if 'patch' in cfg[k]:
            _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / cfg[k]['patch'])], cwd=src)
    for inc_patch in ('patches/sm8350-dpu-rgb-overlay.patch', 'patches/sm8350-dpu-vsync-dedup.patch'):
        _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / inc_patch)], cwd=src)

    # Resolve display interfaces before the merged Android sysroot. Link and ship
    # the same v77 libraries, with Mesa's libdrm matching the headers above.
    pins = json.loads((ROOT/'configs/runtime-display-inputs.json').read_text())
    interfaces = pins['quest2/reference/vendor/lib64']
    for name, expected in interfaces.items():
        shutil.copyfile(q2_lib64/name, stage/name)
        if digest(stage/name) != expected:
            raise ValueError('Unexpected Quest display interface: '+name)
    shutil.copyfile(work/'mesa-stage/mesa/runtime/libdrm.so', stage/'libdrm.so')

    common_flags = [
        ndk_cxx, '--target=aarch64-linux-android35', '-std=c++17', '-O2',
        f'-ffile-prefix-map={work}=/build/runtime', f'-ffile-prefix-map={ROOT}=/src',
        f'-ffile-prefix-map={PLATFORM_CACHE}=/build/platform',
        '-fPIC', '-fno-rtti', '-nostdinc++', '-nostdlib++', '-fno-operator-names',
        '-Wall', '-Wno-unused-parameter', '-Wno-missing-field-initializers',
        '-Wno-c99-designator', '-Wno-unqualified-std-cast-call',
        '-Wno-sign-conversion', '-Wno-unused-result',
        '-DPP_DRM_ENABLE', '-DDO_NOT_CHECK_MANUAL_BINDER_INTERFACES',
        '-D_LIBCPP_ENABLE_CXX17_REMOVED_UNARY_BINARY_FUNCTION',
        '-include', ROOT / 'probe/graphics/quest2-platform-cxx.h',
        '-isystem', work / 'omx-toolchains/sq2-c2-platform-libcxx-headers',
        '-I', hdrs / 'generated',
        '-I', src / 'include',
        '-I', src / 'libdebug',
        '-I', src / 'libdrmutils',
        '-I', src / 'sde-drm',
        '-I', src / 'sdm/include',
        '-I', src / 'sdm/libs/core',
        '-I', src / 'sdm/libs/core/drm',
        '-I', src / 'libqdutils',
        '-I', src / 'libqservice',
        '-I', src / 'gpu_tonemapper',
        '-I', src / 'libhistogram',
        '-I', src / 'gralloc',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/include',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/gralloc',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/libqdmetadata',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/services',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/services/config',
        '-I', hdrs / 'qti-commonsys-intf/services',
        '-I', hdrs / 'qti-commonsys-intf/include',
        '-I', hdrs / 'cutils-headers/libsync/include',
        '-I', refs / 'kernel-uapi',
        '-I', refs / 'kernel-uapi/drm',
        '-I', drm_headers,
        '-I', drm_headers / 'include',
        '-I', drm_headers / 'include/drm',
        '-I', ROOT / 'probe/graphics',
        '-I', PLATFORM_CACHE / 'platform/headers',
        '-I', PLATFORM_CACHE / 'platform/mapper-references/include',
        '-I', work / 'omx-toolchains/sq2-c2-core-reference/libutils/include',
        '-I', work / 'omx-toolchains/sq2-c2-core-reference/libcutils/include',
        '-I', work / 'omx-toolchains/sq2-c2-core-reference/libsystem/include',
        '-I', work / 'omx-toolchains/sq2-c2-base-reference/include',
        '-I', PLATFORM_CACHE / 'platform/toolchains/sq2-quest2-hidl/include',
        '-I', work / 'omx-toolchains/sq2-c2-logging-reference/liblog/include',
        '-I', work / 'omx-toolchains/sq2-c2-libhidl-reference/base/include',
        '-I', work / 'omx-toolchains/sq2-c2-libhidl-reference/transport/include',
        '-I', work / 'omx-toolchains/sq2-c2-libhwbinder-reference/include',
        '-I', work / 'omx-toolchains/sq2-c2-native-reference/libs/ui/include',
        '-I', work / 'omx-toolchains/sq2-c2-native-reference/libs/nativewindow/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_ndk',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_cpp',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_platform',
        '-I', PLATFORM_CACHE / 'platform/camera-aidl/include',
        '-I', PLATFORM_CACHE / 'platform/toolchains/sq2-c2-aidl-generated',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/ui/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/ui/include_types',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/nativebase/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/nativewindow/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/arect/include',
        '-I', PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/math/include',
        '-I', hdrs / 'fmq/include',
        '-I', hdrs / 'libhardware',
        '-I', hdrs / 'libhardware/include',
        '-I', hdrs / 'hardware_legacy',
    ]
    lib_dirs = ['-L', stage, '-L', work / 'quest-vulkan', '-L', mica_libs, '-L', q2_lib64]

    def _compile_shared(soname, srcs, extra_cflags, libs):
        jobs = []
        objs = []
        obj_dir = stage / 'objs' / soname
        _ensure_dir_empty(obj_dir)
        for idx, rel in enumerate(srcs):
            obj = obj_dir / f'{idx}.o'
            cmd = [*common_flags, *extra_cflags, '-c', src / rel, '-o', obj]
            if Path(rel).name == 'drm_master.cpp':
                cmd[1:1] = ['-I', drm_headers / 'include/drm']
            jobs.append(cmd)
            objs.append(obj)
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_compile, jobs))
        _run([
            ndk_cxx, '--target=aarch64-linux-android35', '-nostdlib++', '-shared',
            f'-Wl,-soname,{soname}', *objs, *lib_dirs, *libs,
            '-lc++', '-ldl', '-Wl,--allow-shlib-undefined', '-o', stage / soname,
        ])

    # Compile all 5 SDM/DRM modules cleanly from patched source
    for mod_name in ('displaydebug', 'drmutils', 'sdedrm', 'sdmutils', 'sdmcore'):
        mod_cfg = cfg['modules'][mod_name]
        mod_srcs = [
            p.relative_to(src).as_posix()
            for p in sorted((src / mod_cfg['directory']).rglob('*.cpp'))
            if '/fb/' not in p.as_posix()
        ]
        mod_libs = [f'-l{lib}' for lib in mod_cfg['libraries']] + ['-llog', '-lcutils', '-lutils']
        _compile_shared(f'lib{mod_name}.so', mod_srcs, [], mod_libs)

    _compile_shared(
        'libqservice.so',
        ['libqservice/QService.cpp', 'libqservice/IQService.cpp',
         'libqservice/IQClient.cpp', 'libqservice/IQHDMIClient.cpp'],
        ['-DLOG_TAG="qdqservice"'],
        ['-lbinder', '-llog', '-lcutils', '-lutils'],
    )
    _compile_shared(
        'libqdutils.so',
        ['libqdutils/qd_utils.cpp', 'libqdutils/display_config.cpp'],
        ['-DLOG_TAG="qdutils"'],
        ['-lbinder', '-lqservice', '-llog', '-lcutils', '-lutils'],
    )
    _compile_shared(
        'libgpu_tonemapper.so',
        ['gpu_tonemapper/TonemapFactory.cpp', 'gpu_tonemapper/glengine.cpp',
         'gpu_tonemapper/EGLImageBuffer.cpp', 'gpu_tonemapper/EGLImageWrapper.cpp',
         'gpu_tonemapper/Tonemapper.cpp'],
        ['-DLOG_TAG="GPU_TONEMAPPER"', '-DTARGET_ION_ABI_VERSION=2'],
        ['-lEGL', '-lGLESv2', '-lGLESv3', '-lgrallocutils', '-lqdMetaData', '-lui', '-lutils', '-llog'],
    )
    _compile_shared(
        'libhistogram.so',
        ['libhistogram/histogram_collector.cpp', 'libhistogram/ringbuffer.cpp'],
        ['-DLOG_TAG="SDM-histogram"'],
        ['-ldrm', '-llog', '-lcutils', '-lutils', '-lbase'],
    )

    # Composer service
    for patch_rel in COMPOSER_PATCHES:
        _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / patch_rel)], cwd=src)

    marker_c = stage / 'composer-marker.c'
    marker_c.write_text(
        '__attribute__((used)) const char sq2_spx_hwc_multidisplay_marker[] = '
        '"SQ2_SPX_HWC_MULTIDISPLAY_SOURCE_V1";\n',
        encoding='utf-8',
    )
    comp_srcs = sorted((src / 'composer').glob('*.cpp'))
    comp_obj_dir = _ensure_dir_empty(stage / 'objs/composer')
    comp_jobs = []
    comp_objs = []
    for idx, s in enumerate(comp_srcs):
        obj = comp_obj_dir / f'{idx}.o'
        comp_jobs.append([*common_flags, '-I', src / 'composer', '-DPAGE_SIZE=4096', '-DLOG_TAG="SDM"', '-DTARGET_USES_GRALLOC4', '-c', s, '-o', obj])
        comp_objs.append(obj)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_compile, comp_jobs))
    marker_o = comp_obj_dir / 'marker.o'
    _run([_ndk_bin('aarch64-linux-android35-clang'), '-c', marker_c, '-o', marker_o])
    comp_objs.append(marker_o)

    composer_bin = stage / 'vendor.qti.hardware.display.composer-service'
    _run([
        ndk_cxx, '--target=aarch64-linux-android35', '-nostdlib++', '-fPIE', '-pie',
        *comp_objs, *lib_dirs,
        '-lbinder', '-lhardware', '-lhistogram', '-lutils', '-lcutils', '-lsync',
        '-llog', '-lhidlbase', '-lfmq', '-lhardware_legacy', '-lsdmcore',
        '-lqservice', '-lqdutils', '-lqdMetaData', '-ldisplaydebug', '-lsdmutils',
        '-lui', '-lnativewindow', '-lgrallocutils', '-lgpu_tonemapper', '-lEGL', '-lGLESv2', '-lGLESv3',
        '-l:vendor.qti.hardware.display.composer@3.0.so',
        '-l:android.hardware.graphics.composer@2.1.so',
        '-l:android.hardware.graphics.composer@2.2.so',
        '-l:android.hardware.graphics.composer@2.3.so',
        '-l:android.hardware.graphics.composer@2.4.so',
        '-l:android.hardware.graphics.mapper@2.0.so',
        '-l:android.hardware.graphics.mapper@2.1.so',
        '-l:android.hardware.graphics.mapper@3.0.so',
        '-l:android.hardware.graphics.allocator@2.0.so',
        '-l:android.hardware.graphics.allocator@3.0.so',
        '-ldisplayconfig.qti', '-ldrm', '-lc++', '-ldl',
        '-Wl,--allow-shlib-undefined', '-o', composer_bin,
    ])
    comp_bytes = composer_bin.read_bytes()
    if b'SQ2_SPX_HWC_MULTIDISPLAY_SOURCE_V1\0' not in comp_bytes or b'/drm/card\0' not in comp_bytes:
        raise ValueError('Composer binary missing multidisplay marker or /drm/card string')

    shutil.rmtree(stage / 'objs')
    shutil.rmtree(src)
    marker_c.unlink()
    outputs = (
        'libsdmcore.so', 'libsdmutils.so', 'libdisplaydebug.so', 'libdrmutils.so',
        *interfaces, 'libsdedrm.so', 'libdrm.so', 'libqservice.so', 'libqdutils.so',
        'libgpu_tonemapper.so', 'libhistogram.so',
        'vendor.qti.hardware.display.composer-service',
    )
    return _write_stage_receipt(stage, 'sm8350-display', outputs)


def build_hidl_omx(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    if not (work / 'mica-platform-libs/libc++.so').is_file():
        stage_sysroot(inputs_root, work)
    stage = _ensure_dir_empty(work / 'hidl-omx')
    hdrs = work / 'stage2b-headers'
    tc = work / 'omx-toolchains'
    mica_libs = work / 'mica-platform-libs'
    q2_ref = work / 'quest2/reference'
    q2_lib64 = q2_ref / 'vendor/lib64'
    ndk_c = _ndk_bin('aarch64-linux-android35-clang')
    ndk_cxx = _ndk_bin('aarch64-linux-android35-clang++')

    # 1. hwservicemanager + android.hidl.memory@1.0-impl.so + quest2-omx-service
    hwsm_src = _ensure_dir_empty(stage / 'hwsm-src')
    spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
    item = next(item for item in spec['downloads'] if item['id'] == 'aosp-hwservicemanager')
    archive = inputs_root/'downloads'/item['file']
    verify_download(item, archive)
    _safe_extract_tar(archive, hwsm_src)
    _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / 'patches/quest2-hwservicemanager-enabled.patch')], cwd=hwsm_src)

    omx_headers = hdrs / 'native/headers/media_plugin/media/openmax'
    hidl_cfg = json.loads((ROOT / 'configs/quest2-hidl-build.json').read_text(encoding='utf-8'))
    subs = {
        'cache': str(tc),
        'headers': str(hdrs),
        'source': str(hwsm_src),
        'platform': str(mica_libs),
        'root': str(ROOT),
        'output': str(stage),
        'omx_headers': str(omx_headers),
    }
    prefix_maps = [f'-ffile-prefix-map={work}=/build/runtime', f'-ffile-prefix-map={ROOT}=/src',
                   f'-ffile-prefix-map={PLATFORM_CACHE}=/build/platform']
    for target_name in ('hwservicemanager', 'android.hidl.memory@1.0-impl.so', 'quest2-omx-service'):
        cmd = [tok.format(**subs) for tok in hidl_cfg['commands'][target_name]]
        if target_name == 'quest2-omx-service':
            cmd[1:1] = [
                '-DQUEST2_NATIVE_SURFACE_TEST',
                '-I', str(PLATFORM_CACHE / 'platform/mapper-references/include'),
                '-I', str(PLATFORM_CACHE / 'platform/mapper-references'),
                '-I', str(PLATFORM_CACHE / 'platform/headers'),
                '-I', str(hdrs / 'libhardware'),
                '-I', str(ROOT / 'probe/graphics'),
                '-I', str(ROOT / 'probe/video'),
                '-include', str(ROOT / 'probe/graphics/quest2-platform-cxx.h'),
                str(ROOT / 'probe/video/quest2-omx-native-layout.cpp'),
            ]
            cmd += [
                str(work / 'quest-vulkan/libgrallocutils.so'),
                str(work / 'quest-vulkan/libqdMetaData.so'),
                '-Wl,--export-dynamic',
            ]
        # Add hidl-gen generated headers + stage2b headers root if needed cleanly
        cmd[1:1] = [*prefix_maps, '-I', str(hdrs / 'generated')]
        _run(cmd)

    from full_image_video import OMX_SERVICE, verify_native_omx
    verify_native_omx({OMX_SERVICE: (stage/'quest2-omx-service').read_bytes()})

    # 2. libquest2-vidc-bridge.so via build-quest2-video-probe.py
    probe_out = stage / 'video-probe'
    _run([
        sys.executable, ROOT / 'scripts/build-quest2-video-probe.py',
        '--cc', ndk_c, '--headers', omx_headers, '--output', probe_out,
        '--with-vidc-bridge', '--native-extra-default',
    ])

    # 3. libOmxVdec.so (SM8250 OMX + HDR sequence reset + HEVC CSD prefix)
    omx_cfg = json.loads((ROOT / 'configs/sm8250-omx-source.json').read_text(encoding='utf-8'))
    omx_prep = _ensure_dir_empty(stage / 'omx-prep')
    qti_omx_src = stage / 'qti-omx-src'
    _export_bare_git(inputs_root / 'sources/qti-omx-sm8250.git', 'refs/heads/pinned', qti_omx_src)
    shutil.copytree(qti_omx_src, omx_prep / 'media', dirs_exist_ok=True)
    # Stage OMX UAPI/ion/c2d2 headers into omx_prep/headers
    (omx_prep / 'headers/linux').mkdir(parents=True, exist_ok=True)
    (omx_prep / 'headers/media').mkdir(parents=True, exist_ok=True)
    (omx_prep / 'headers/ion').mkdir(parents=True, exist_ok=True)
    shutil.copy2(hdrs / 'libion/include/ion/ion.h', omx_prep / 'headers/ion/ion.h')
    k_git = inputs_root / 'sources/oculus-kernel-headers.git'
    linux_uapi_map = {
        'msm_ion.h': 'drivers/staging/android/uapi/msm_ion.h',
        'msm_kgsl.h': 'include/uapi/linux/msm_kgsl.h',
        'v4l2-controls.h': 'include/uapi/linux/v4l2-controls.h',
        'videodev2.h': 'include/uapi/linux/videodev2.h',
    }
    for kname, kpath in linux_uapi_map.items():
        data = subprocess.check_output(['git', '--git-dir', str(k_git), 'show', f'refs/heads/pinned:{kpath}'])
        (omx_prep / 'headers/linux' / kname).write_bytes(data)
    shutil.copytree(hdrs / 'libion/orig-linux', omx_prep / 'headers/linux', dirs_exist_ok=True)
    for mname in ('msm_media_info.h', 'msm_vidc_utils.h'):
        data = subprocess.check_output(
            ['git', '--git-dir', str(k_git), 'show', f'refs/heads/pinned:include/uapi/media/{mname}'],
        )
        (omx_prep / 'headers/media' / mname).write_bytes(data)
    c2d2_data = subprocess.check_output(
        ['git', '--git-dir', str(inputs_root / 'sources/aosp-gralloc-sm8150.git'),
         'show', 'refs/heads/pinned:libcopybit/c2d2.h'],
    )
    (omx_prep / 'headers/c2d2.h').write_bytes(c2d2_data)
    (omx_prep / 'headers/ion-compat.h').write_text(
        '#pragma once\n'
        '#include <linux/types.h>\n'
        '#include <linux/msm_ion.h>\n'
        '#ifndef ION_HEAP\n'
        '#define ION_HEAP(bit) (bit)\n'
        '#endif\n'
        '#ifndef ION_FLAG_CACHED\n'
        '#define ION_FLAG_CACHED 1\n'
        '#endif\n',
        encoding='utf-8',
    )

    sm8250_media = omx_prep / 'media'
    _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / 'patches/sm8250-omx-hdr-sequence.patch')], cwd=sm8250_media)
    _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / 'patches/sm8250-omx-hevc-csd-prefix.patch')], cwd=sm8250_media)
    shutil.copy2(ROOT / 'probe/video/sq2-hevc-csd-prefix.h',
                 sm8250_media / 'mm-video-v4l2/vidc/vdec/inc/sq2-hevc-csd-prefix.h')

    omx_priv = _ensure_dir_empty(stage / 'omx-priv')
    for pname in omx_cfg['private_dependencies']:
        shutil.copy2(q2_lib64 / pname, omx_priv / pname)

    omx_srcs = [
        'mm-video-v4l2/vidc/vdec/src/omx_vdec_v4l2.cpp',
        'mm-video-v4l2/vidc/vdec/src/omx_vdec_v4l2_params.cpp',
        'mm-video-v4l2/vidc/vdec/src/ts_parser.cpp',
        'mm-video-v4l2/vidc/common/src/vidc_common.cpp',
        'mm-video-v4l2/vidc/common/src/vidc_debug.cpp',
        'mm-video-v4l2/vidc/common/src/vidc_vendor_extensions.cpp',
    ]
    refs = inputs_root / 'downloads/stage2b/sm8350-references'
    omx_inc = [
        '-I', omx_prep / 'headers',
        '-I', sm8250_media / 'mm-video-v4l2/vidc/vdec/inc',
        '-I', sm8250_media / 'mm-video-v4l2/vidc/common/inc',
        '-I', sm8250_media / 'mm-core/inc',
        '-I', sm8250_media / 'libplatformconfig',
        '-I', sm8250_media / 'libc2dcolorconvert',
        '-I', PLATFORM_CACHE / 'platform/mapper-references/include',
        '-I', PLATFORM_CACHE / 'platform/mapper-references',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/gralloc',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/include',
        '-I', refs / 'android_vendor_qcom_opensource_display-commonsys-intf/libqdmetadata',
        '-I', hdrs / 'libhardware/include',
        '-I', hdrs / 'native/libs/nativebase/include',
        '-I', hdrs / 'native/libs/nativewindow/include',
        '-I', hdrs / 'native/headers/media_plugin',
        '-I', tc / 'sq2-c2-core-reference/libutils/include',
        '-I', tc / 'sq2-c2-core-reference/libcutils/include',
        '-I', tc / 'sq2-c2-core-reference/libsystem/include',
        '-I', tc / 'sq2-c2-logging-reference/liblog/include',
        '-I', tc / 'sq2-c2-base-reference/include',
        '-I', tc / 'sq2-c2-native-reference/libs/nativewindow/include',
        '-I', ROOT / 'probe/video',
    ]
    omx_cflags = [
        ndk_cxx, *prefix_maps, '--target=aarch64-linux-android35', '-std=c++17', '-O2', '-g', '-fPIC',
        '-fno-rtti', '-fno-exceptions', '-nostdinc++', '-nostdlib++',
        '-isystem', tc / 'sq2-c2-platform-libcxx-headers',
        '-include', omx_prep / 'headers/ion-compat.h',
        '-include', ROOT / 'probe/graphics/quest2-platform-cxx.h',
        '-D__alignx(x)=__attribute__((__aligned__(x)))', '-D__align=__alignx', '-Dinline=__inline',
        '-DIMAGE_APPS_PROC', '-D_ANDROID_', '-DCDECL', '-DT_ARM', '-DNO_ARM_CLZ',
        '-DENABLE_DEBUG_ERROR', '-D_ANDROID_ICS_', '-DPROCESS_EXTRADATA_IN_OUTPUT_PORT',
        '-D_UBWC_', '-DUSE_ION', '-D_ANDROID_O_MR1_DIVX_CHANGES', '-DADAPTIVE_PLAYBACK_SUPPORTED',
        '-DFLEXYUV_SUPPORTED', '-DALLOCATE_OUTPUT_NATIVEHANDLE',
        '-DSQ2_OMX_HDR_SEQUENCE_RESET', '-DSQ2_HEVC_CSD_PREFIX',
        '-Wno-enum-compare', '-Wno-deprecated-declarations', '-Wno-unused-parameter',
        '-Wno-parentheses', '-Wno-c99-designator', '-Wno-vla-cxx-extension',
        '-Wno-writable-strings', '-Wno-format', '-Wno-reorder-init-list',
        *omx_inc,
    ]
    omx_objs = []
    omx_obj_dir = _ensure_dir_empty(stage / 'omx-objs')
    for idx, rel in enumerate(omx_srcs):
        obj = omx_obj_dir / f'{idx}.o'
        _run([*omx_cflags, '-c', sm8250_media / rel, '-o', obj])
        omx_objs.append(obj)
    _run([
        ndk_cxx, '--target=aarch64-linux-android35', '-nostdlib++', '-shared',
        '-Wl,-soname,libOmxVdec.so', *omx_objs,
        '-L', omx_priv, '-L', mica_libs,
        '-lc2dcolorconvert', '-lplatformconfig', '-lqdMetaData',
        '-lutils', '-lcutils', '-llog', '-lc++', '-ldl',
        '-Wl,--allow-shlib-undefined', '-o', stage / 'libOmxVdec.so',
    ])

    # 4. Collect Quest 2 v77 OMX runtime libs into lib64/, replace libOmxVdec.so + add bridge
    q2_rt = stage / 'q2-video-rt'
    _run([
        sys.executable, ROOT / 'scripts/prepare-quest2-video-runtime.py',
        '--reference', q2_ref, '--probe', stage / 'quest2-omx-service', '--output', q2_rt,
    ])
    lib64_out = _ensure_dir_empty(stage / 'lib64')
    shutil.copytree(q2_rt / 'lib64', lib64_out, dirs_exist_ok=True)
    shutil.copy2(stage / 'libOmxVdec.so', lib64_out / 'libOmxVdec.so')
    shutil.copy2(probe_out / 'libquest2-vidc-bridge.so', lib64_out / 'libquest2-vidc-bridge.so')

    # 5. Prepare XML manifests and service.rc
    xml_out = stage / 'xml-out'
    mica_variant = work / 'mica-files/vendor_a/etc/media_codecs_hamoa.xml'
    mica_fw = work / 'mica-files/system_ext_a/etc/vintf/manifest.xml'
    if not mica_fw.is_file():
        sys_ext_img = inputs_root / 'build-inputs/mica/slices/system_ext_a.img'
        with tempfile.TemporaryDirectory(prefix='spx-ext-') as extracted:
            _run(['fsck.erofs', '--no-preserve', '--extract='+extracted, sys_ext_img])
            mica_fw.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(extracted) / 'etc/vintf/manifest.xml', mica_fw)
    _run([
        sys.executable, ROOT / 'scripts/prepare-quest2-hidl-xml.py',
        '--variant', mica_variant, '--framework', mica_fw, '--output', xml_out,
    ])
    shutil.copy2(xml_out / 'media_codecs_hamoa.xml', stage / 'media_codecs_hamoa.xml')
    shutil.copy2(xml_out / 'framework-manifest.xml', stage / 'framework-manifest.xml')
    shutil.copy2(xml_out / 'media_codecs_quest2_omx.xml', stage / 'media_codecs_quest2_omx.xml')
    shutil.copy2(ROOT / 'configs/quest2-omx-manifest.xml', stage / 'manifest.xml')
    shutil.copy2(ROOT / 'configs/quest2-hidl.rc', stage / 'service.rc')

    for tmp_dir in (hwsm_src, probe_out, omx_prep, qti_omx_src, omx_priv, omx_obj_dir, q2_rt, xml_out):
        shutil.rmtree(tmp_dir, ignore_errors=True)
    (stage / 'libOmxVdec.so').unlink(missing_ok=True)

    rel_files = []
    for p in sorted(stage.rglob('*')):
        if p.is_file() and p.name not in ('SHA256SUMS', 'STAGE.json'):
            rel_files.append(p.relative_to(stage).as_posix())
    (stage / 'SHA256SUMS').write_text(
        ''.join(f'{digest(stage / rel)}  {rel}\n' for rel in rel_files),
        encoding='utf-8',
    )
    rel_files.append('SHA256SUMS')
    return _write_stage_receipt(stage, 'hidl-omx', rel_files)


def build_p010_renderer(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    if not (work / 'mica-platform-libs/libc++.so').is_file():
        stage_sysroot(inputs_root, work)
    stage = _ensure_dir_empty(work / 'p010-renderer')
    hdrs = work / 'stage2b-headers'
    tc = work / 'omx-toolchains'
    mica_sys = work / 'mica-files/system_a/system/lib64'
    ndk_cxx = _ndk_bin('aarch64-linux-android35-clang++')

    # 1. Patch libstagefright.so via patch-sq2-p010-stagefright.py
    orig_sf = mica_sys / 'libstagefright.so'
    patched_sf = stage / 'libstagefright.so'
    _run([sys.executable, ROOT / 'scripts/patch-sq2-p010-stagefright.py', orig_sf, patched_sf])

    # 2. Build static libyuv.a from stage2b-headers/libyuv into work/stage2b-headers/libyuv/build
    libyuv_dir = hdrs / 'libyuv'
    yuv_objs_dir = _ensure_dir_empty(stage / 'libyuv-objs')
    yuv_a = libyuv_dir / 'libyuv.a'
    yuv_srcs = sorted((libyuv_dir / 'source').glob('*.cc'))
    yuv_jobs = []
    yuv_objs = []
    for idx, src_cc in enumerate(yuv_srcs):
        obj = yuv_objs_dir / f'{idx}.o'
        yuv_jobs.append([
            ndk_cxx, '--target=aarch64-linux-android35', '-std=c++17', '-O2', '-fPIC',
            '-nostdinc++', '-isystem', tc / 'sq2-c2-platform-libcxx-headers',
            '-I', libyuv_dir / 'include', '-c', src_cc, '-o', obj,
        ])
        yuv_objs.append(obj)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(_compile, yuv_jobs))
    ar = _ndk_bin('llvm-ar')
    yuv_a.unlink(missing_ok=True)
    _run([ar, 'rcs', yuv_a, *yuv_objs])

    # 3. Stage prepared layout matching build-sq2-p010-renderer.py
    p10_prep = _ensure_dir_empty(stage / 'p10-prepared')
    (p10_prep / 'media/libstagefright').mkdir(parents=True, exist_ok=True)
    for item in (hdrs / 'av/media').iterdir():
        if item.name == 'libstagefright':
            for sub in item.iterdir():
                if sub.name == 'colorconversion':
                    shutil.copytree(sub, p10_prep / 'media/libstagefright/colorconversion')
                else:
                    _symlink(p10_prep / 'media/libstagefright' / sub.name, sub)
        else:
            _symlink(p10_prep / 'media' / item.name, item)
    _run(['patch', '--batch', '--forward', '--fuzz=0', '-p1', '-i', str(ROOT / 'patches/stagefright-p010-renderer.patch')],
         cwd=p10_prep)
    _symlink(p10_prep / 'native', hdrs / 'native')
    _symlink(p10_prep / 'libhardware', hdrs / 'libhardware')
    p10_gen = _ensure_dir_empty(p10_prep / 'generated')
    for entry in (hdrs / 'generated').iterdir():
        _symlink(p10_gen / entry.name, entry)
    _symlink(p10_gen / 'aidl', PLATFORM_CACHE / 'platform/camera-aidl/include/aidl')
    android_gen = p10_gen / 'android'
    if android_gen.is_symlink():
        real_android = android_gen.resolve()
        android_gen.unlink()
        android_gen.mkdir()
        for entry in real_android.iterdir():
            _symlink(android_gen / entry.name, entry)
    for bdir in (
        PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_ndk/android',
        PLATFORM_CACHE / 'sources/aosp-frameworks-native/libs/binder/ndk/include_cpp/android',
    ):
        for bf in bdir.iterdir():
            if not (android_gen / bf.name).exists():
                _symlink(android_gen / bf.name, bf)
    _symlink(p10_prep / 'libyuv', libyuv_dir)
    _symlink(p10_prep / 'platform', work / 'mica-platform-libs')
    _symlink(p10_prep / 'SurfaceUtils-reference.cpp', hdrs / 'av/media/libstagefright/SurfaceUtils.cpp')
    (p10_prep / 'libyuv-build').mkdir(parents=True, exist_ok=True)
    _symlink(p10_prep / 'libyuv-build/libyuv.a', yuv_a)

    p10_omx = _ensure_dir_empty(stage / 'p10-omx')
    _symlink(p10_omx / 'headers', hdrs)
    _symlink(p10_omx / 'platform', work / 'mica-platform-libs')

    omx_dir = work / 'hidl-omx'
    if not (omx_dir / 'STAGE.json').is_file():
        build_hidl_omx(inputs_root, work)
    omx_headers = hdrs / 'native/headers/media_plugin/media/openmax'
    renderer_out = stage / 'renderer-build'
    _run([
        sys.executable, ROOT / 'scripts/build-sq2-p010-renderer.py',
        '--prepared', p10_prep,
        '--toolchains', tc,
        '--omx-dir', p10_omx,
        '--omx-headers', omx_headers,
        '--stagefright', patched_sf,
        '--output', renderer_out,
        '--with-system-adapter',
        '--clear-absent-hdr',
    ])
    shutil.copy2(renderer_out / 'libsq2-p010-renderer.so', stage / 'libsq2-p010-renderer.so')
    sf_recipe = json.loads((ROOT / 'configs/stagefright-p010-elf.json').read_text(encoding='utf-8'))
    (stage / 'BASELINE.sha256').write_text(f"{sf_recipe['target_sha256']}  libstagefright.so\n", encoding='utf-8')
    sf_sha = digest(patched_sf)
    ren_sha = digest(stage / 'libsq2-p010-renderer.so')
    (stage / 'LIBRARIES.sha256').write_text(
        f'{ren_sha}  libsq2-p010-renderer.so\n{sf_sha}  libstagefright.so\n',
        encoding='utf-8',
    )
    shutil.copy2(ROOT / 'configs/sq2-p010-renderer.rc', stage / 'service.rc')
    shutil.rmtree(yuv_objs_dir)
    shutil.rmtree(renderer_out)
    shutil.rmtree(p10_prep)
    shutil.rmtree(p10_omx)

    files = ('libstagefright.so', 'libsq2-p010-renderer.so', 'BASELINE.sha256', 'LIBRARIES.sha256', 'service.rc')
    (stage / 'SHA256SUMS').write_text(
        ''.join(f'{digest(stage / n)}  {n}\n' for n in sorted(files)),
        encoding='utf-8',
    )
    return _write_stage_receipt(stage, 'p010-renderer', (*files, 'SHA256SUMS'))


def build_hygiene_radio(inputs_root, work):
    inputs_root, work = Path(inputs_root).resolve(), Path(work).resolve()
    if not (work / 'mica-platform-libs/libc++.so').is_file():
        stage_sysroot(inputs_root, work)
    stage = _ensure_dir_empty(work / 'hygiene-radio')

    prev_cache = os.environ.get('SPX_CACHE_ROOT')
    os.environ['SPX_CACHE_ROOT'] = str(work / 'omx-toolchains')
    try:
        hygiene_mod = _load_script_module('fi_hygiene', 'full_image_hygiene_runtime.py')
        radio_mod = _load_script_module('fi_radio', 'full_image_radio.py')
        private_inputs = inputs_root / 'build-inputs'

        hygiene_mod.build_ec_executor_stub(stage / 'spx-ec-executor-stub', private=private_inputs)
        radio_mod.build_radio_overlay(stage / 'sq2-radio-overlay.apk')
        radio_bytes = radio_mod.build_radio_binary(private=private_inputs, out=work/'radio-build')
        (stage / 'sq2-radio').write_bytes(radio_bytes)
    finally:
        if prev_cache is None:
            os.environ.pop('SPX_CACHE_ROOT', None)
        else:
            os.environ['SPX_CACHE_ROOT'] = prev_cache

    for name in ('qmi-data', 'qmi-mode'):
        _run([
            'aarch64-linux-gnu-gcc', '-O2', '-static', '-Wall', '-Wextra', '-Werror',
            '-Wno-misleading-indentation', ROOT / f'probe/lte/sq2-{name}.c',
            '-o', stage / f'sq2-{name}',
        ])

    outputs = (
        'spx-ec-executor-stub', 'sq2-radio-overlay.apk', 'sq2-radio',
        'sq2-qmi-data', 'sq2-qmi-mode',
    )
    return _write_stage_receipt(stage, 'hygiene-radio', outputs)


STAGE_RUNNERS = {
    'sysroot': stage_sysroot,
    'wifi-hal': build_wifi_hal,
    'quest-vulkan': build_quest_vulkan,
    'sm8350-display': build_sm8350_display,
    'hidl-omx': build_hidl_omx,
    'p010-renderer': build_p010_renderer,
    'hygiene-radio': build_hygiene_radio,
}


def prepare_qti(inputs_root, work, stages=None):
    selected = tuple(stages) if stages else ALL_STAGES
    results = {}
    for name in selected:
        if name not in STAGE_RUNNERS:
            raise ValueError(f'Unknown Stage 2B target: {name}')
        print(f'[stage2b] running {name}...', flush=True)
        results[name] = STAGE_RUNNERS[name](inputs_root, work)
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--inputs', type=Path, default=ROOT / 'private')
    p.add_argument('--work', type=Path, default=DEFAULT_WORK)
    p.add_argument('--fetch', action='store_true')
    p.add_argument('--stage', choices=(*ALL_STAGES, 'all'))
    args = p.parse_args()
    if args.fetch:
        report = fetch_stage2b(args.inputs)
        print(json.dumps(report, indent=2))
        if not args.stage:
            return 0
    if args.stage:
        stages = ALL_STAGES if args.stage == 'all' else (args.stage,)
        report = prepare_qti(args.inputs, args.work, stages)
        print(json.dumps({'stage2b': list(report)}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
