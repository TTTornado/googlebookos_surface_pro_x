#!/usr/bin/env python3
"""Prepare and verify runtime components. The base tree is not a bootable initramfs."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlparse
from urllib.request import getproxies
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

DEFAULT_WORK = Path(os.environ.get('SPX_RUNTIME_ROOT', Path.home()/'.cache/spx-runtime')).expanduser()
RUNTIME_DOWNLOADS = (
    'camera-libhardware', 'quest2-v77-prefix', 'quest2-v77-vendor-range', 'mesa', 'libdrm', 'expat', 'expat-meson',
    'mesa-mapper5', 'host-python-meson', 'host-python-mako', 'host-python-markupsafe',
    'host-python-pyyaml', 'host-python-packaging', 'host-python-pycparser',
    'libsepol', 'aosp-hwservicemanager', 'cuttlefish',
)
EXTRA_DOWNLOADS = (
    {
        'id': 'iptsd-src',
        'url': 'https://github.com/linux-surface/iptsd/archive/refs/tags/v3.1.1.tar.gz',
        'algorithm': 'SHA256',
        'hash': '914b2618bd1019fd3d64851aa24284d49c76d7cdf9f2db8a7ddb0ab79db95b41',
        'file': 'iptsd-v3.1.1.tar.gz',
    },
)
RUNTIME_REPOS = (
    'qti-display-sm8350', 'qti-omx-sm8250', 'oculus-kernel-headers',
    'aosp-frameworks-av', 'aosp-gralloc-sm8150', 'qti-display-commonsys-intf',
    'cutils_headers', 'surface_firmware_tools',
)
MESA_OUTPUTS = (
    'libEGL_freedreno.so', 'libGLESv1_CM_freedreno.so', 'libGLESv2_freedreno.so',
    'libgallium_dri.so', 'vulkan.turnip.so', 'libdrm.so',
)


def digest(path, algorithm='sha256'):
    h = hashlib.new(algorithm.lower())
    with Path(path).open('rb') as stream:
        while chunk := stream.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def verify_download(item, path):
    if item.get('git_tree'):
        from gitiles_archive import verify_tree
        with Path(path).open('rb') as stream:
            verify_tree(stream, item['git_tree'])
        return digest(path, item.get('algorithm', 'sha256'))
    actual = digest(path, item['algorithm'])
    if actual.lower() != item['hash'].lower():
        raise ValueError(f"Checksum mismatch for {item['id']}: {actual} != {item['hash']}")
    return actual


def _network_env():
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env['GIT_TERMINAL_PROMPT'] = '0'
    has_http = any(k.lower() == 'http_proxy' and v for k, v in env.items())
    has_https = any(k.lower() == 'https_proxy' and v for k, v in env.items())
    if not has_http or not has_https:
        proxies = getproxies()
        if not has_http and proxies.get('http'):
            env['HTTP_PROXY'] = proxies['http']
        if not has_https and (proxies.get('https') or proxies.get('http')):
            env['HTTPS_PROXY'] = proxies.get('https') or proxies['http']
    return env


def resolve_ci_artifact_url(url, curl_bin, env=None):
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / 'artifact.html'
        subprocess.run([curl_bin, '--fail', '--location', '--retry', '3', '--connect-timeout', '30',
                        '--output', str(page), url], env=env, check=True)
        text = page.read_text(encoding='utf-8', errors='replace')
    m = re.search(r'var\s+JSVariables\s*=\s*(\{.*?\});', text, re.S)
    if not m:
        raise ValueError('Android CI artifact metadata missing')
    artifact = urlparse(json.loads(m.group(1))['artifactUrl'])
    if artifact.scheme != 'https' or not (
        artifact.hostname == 'storage.googleapis.com' or (artifact.hostname or '').endswith('.googleusercontent.com')
    ):
        raise ValueError('Unexpected Android CI artifact host: ' + str(artifact.hostname))
    return artifact.geturl()


def _curl_bin():
    return shutil.which('curl.exe') or shutil.which('curl') or 'curl'


def fetch_inputs(inputs_root):
    inputs_root = Path(inputs_root).resolve()
    downloads_dir = inputs_root / 'downloads'
    sources_dir = inputs_root / 'sources'
    downloads_dir.mkdir(parents=True, exist_ok=True)
    sources_dir.mkdir(parents=True, exist_ok=True)
    spec = json.loads((ROOT / 'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
    dl_map = {item['id']: item for item in spec['downloads']}
    dl_items = [dl_map[i] for i in RUNTIME_DOWNLOADS] + list(EXTRA_DOWNLOADS)
    curl_bin = _curl_bin()
    net_env = _network_env()

    dl_report = {}
    for item in dl_items:
        target = downloads_dir / item['file']
        if 'range' in item:
            from prepare_platform import cached_download
            dl_report[item['id']] = digest(cached_download(inputs_root, item, True))
            continue
        if target.is_file():
            dl_report[item['id']] = verify_download(item, target)
            print(f"[dl ok] {item['id']} -> {target.name}", flush=True)
            continue
        url = item['url']
        if not url.startswith('https://'):
            raise ValueError('HTTPS required: ' + url)
        if item.get('resolver') == 'android-ci-artifact':
            url = resolve_ci_artifact_url(url, curl_bin, env=net_env)
        print(f"[dl get] {item['id']} ({item['file']})", flush=True)
        with tempfile.TemporaryDirectory(dir=downloads_dir, prefix='.dl-') as tmp:
            part = Path(tmp) / item['file']
            subprocess.run([curl_bin, '--fail', '--location', '--retry', '3', '--connect-timeout', '30',
                            '--output', str(part), url], env=net_env, check=True)
            dl_report[item['id']] = verify_download(item, part)
            os.replace(part, target)
        print(f"[dl ok] {item['id']} -> {target.name}", flush=True)

    from prepare_platform import acquire_repositories
    repo_report = acquire_repositories(inputs_root, spec, RUNTIME_REPOS, True)
    return {'downloads': dl_report, 'repositories': repo_report}


class _StageContext:
    def __init__(self, inputs_root, work_dir):
        self.imported = Path(inputs_root).resolve()
        self.work = Path(work_dir).resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.spec = json.loads((ROOT / 'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
        self.report = {'schema': 1, 'commands': []}

    def save(self):
        (self.work / 'BOOTSTRAP.json').write_text(json.dumps(self.report, indent=2) + '\n')

    def input(self, item_id):
        item = next(x for x in self.spec['downloads'] if x['id'] == item_id)
        path = self.imported / 'downloads' / item['file']
        verify_download(item, path)
        return path

    def run(self, label, command, env=None):
        log = self.work / (label + '.log')
        with log.open('wb') as stream:
            result = subprocess.run(list(map(str, command)), stdout=stream, stderr=subprocess.STDOUT, env=env)
        self.report['commands'].append({'label': label, 'command': list(map(str, command)),
                                        'exit': result.returncode, 'log': str(log)})
        self.save()
        if result.returncode:
            raise RuntimeError(f'{label} failed (exit {result.returncode}): {log}')


def stage_mesa(inputs_root, work_root, jobs):
    from hybrid_bootstrap_mesa import mesa
    import toolchains as tc
    stage_dir = Path(work_root).resolve() / 'mesa-stage'
    receipt = stage_dir / 'STAGE.json'
    runtime_dir = stage_dir / 'mesa/runtime'
    if receipt.is_file():
        data = json.loads(receipt.read_text())
        if all((runtime_dir / n).is_file() and digest(runtime_dir / n) == data['outputs'][n] for n in MESA_OUTPUTS):
            print('[mesa] already built cleanly, skipping', flush=True)
            return data
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    ctx = _StageContext(inputs_root, stage_dir)
    llvm, _ = tc.find_llvm()
    ndk = llvm.parents[3]
    mesa(ctx, ndk=ndk, jobs=jobs)
    report = {
        'schema': 1,
        'stage': 'mesa',
        'runtime_dir': str(runtime_dir),
        'outputs': ctx.report['mesa_outputs'],
        'hardware_tested': False,
    }
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print('[mesa] built 6 outputs', flush=True)
    return report


def stage_quest(inputs_root, work_root):
    stage_dir = Path(work_root).resolve() / 'quest2'
    receipt = stage_dir / 'STAGE.json'
    cfg = json.loads((ROOT / 'configs/quest2-full-donor-candidate.json').read_text(encoding='utf-8-sig'))
    expected_vendor_sha = cfg['vendor']['manifest_sha256']
    vendor_img = stage_dir / 'vendor.img'
    ref_inv = stage_dir / 'reference/inventory.json'
    if receipt.is_file() and vendor_img.is_file() and ref_inv.is_file():
        if digest(vendor_img) == expected_vendor_sha:
            print('[quest] already rebuilt and extracted, skipping', flush=True)
            return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    dl = Path(inputs_root).resolve() / 'downloads'
    spec = json.loads((ROOT / 'configs/hybrid-dependencies.json').read_text())
    dl_map = {x['id']: x for x in spec['downloads']}
    prefix = dl / dl_map['quest2-v77-prefix']['file']
    vrange = dl / dl_map['quest2-v77-vendor-range']['file']
    verify_download(dl_map['quest2-v77-prefix'], prefix)
    verify_download(dl_map['quest2-v77-vendor-range'], vrange)
    subprocess.run([sys.executable, str(ROOT / 'scripts/rebuild-quest2-v77-vendor.py'),
                    str(prefix), str(vrange), str(vendor_img), '--work-root', str(work_root)], check=True)
    subprocess.run([sys.executable, str(ROOT / 'scripts/extract-quest2-v77-reference.py'),
                    str(vendor_img), str(stage_dir / 'reference'), '--work-root', str(work_root)], check=True)
    report = {
        'schema': 1,
        'stage': 'quest',
        'vendor_img': str(vendor_img),
        'vendor_sha256': digest(vendor_img),
        'reference_dir': str(stage_dir / 'reference/vendor'),
        'inventory': str(ref_inv),
        'oem_signature_verified': False,
    }
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print('[quest] rebuilt and extracted vendor.img', flush=True)
    return report


def stage_cuttlefish(inputs_root, work_root):
    from hybrid_bootstrap import logical_partitions, unsparse
    stage_dir = Path(work_root).resolve() / 'cuttlefish'
    receipt = stage_dir / 'STAGE.json'
    files_dir = stage_dir / 'files'
    if receipt.is_file() and (files_dir / 'vendor_a').is_dir():
        spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
        cf = next(x for x in spec['downloads'] if x['id'] == 'cuttlefish')
        if json.loads(receipt.read_text())['zip_sha256'] != cf['hash']:
            raise ValueError('Cuttlefish input changed. Select a fresh --work directory')
        print('[cuttlefish] already extracted, skipping', flush=True)
        return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    spec = json.loads((ROOT / 'configs/hybrid-dependencies.json').read_text())
    cf_item = next(x for x in spec['downloads'] if x['id'] == 'cuttlefish')
    cf_zip = Path(inputs_root).resolve() / 'downloads' / cf_item['file']
    cf_sha = verify_download(cf_item, cf_zip)
    sparse = stage_dir / 'super.sparse'
    raw = stage_dir / 'super.raw'
    parts_dir = stage_dir / 'partitions'
    with zipfile.ZipFile(cf_zip) as zf, zf.open('super.img') as src, sparse.open('xb') as dst:
        shutil.copyfileobj(src, dst, 8 << 20)
    unsparse(sparse, raw)
    sparse.unlink()
    parts = logical_partitions(raw, parts_dir)
    raw.unlink()
    extracted = {}
    for name, info in sorted(parts.items()):
        img = Path(info['path'])
        stem = img.stem
        dest = files_dir / stem
        dest.mkdir(parents=True, exist_ok=True)
        subprocess.run(['fsck.erofs', '--no-preserve', '--extract=' + str(dest), str(img)], check=True)
        extracted[stem] = {'dir': str(dest), 'bytes': info['bytes'], 'sha256': info['sha256']}
        img.unlink()
    report = {
        'schema': 1,
        'stage': 'cuttlefish',
        'zip_sha256': cf_sha,
        'partitions': extracted,
    }
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print('[cuttlefish] extracted partitions:', ', '.join(sorted(extracted)), flush=True)
    return report


def stage_glue(work_root):
    from build_hybrid_vulkan_router import build_to_path as build_router
    from build_mesa_qti_gralloc import build_to_path as build_gralloc
    from full_image_hygiene_runtime import build_systemui_overlay
    stage_dir = Path(work_root).resolve() / 'glue'
    stage_dir.mkdir(parents=True, exist_ok=True)
    router = stage_dir / 'vulkan.freedreno.so'
    gralloc = stage_dir / 'gralloc.sq2_mesa.so'
    sysui = stage_dir / 'spx-systemui-overlay.apk'
    build_router(router)
    build_gralloc(gralloc)
    build_systemui_overlay(sysui)
    report = {
        'schema': 1,
        'stage': 'glue',
        'outputs': {
            'vulkan.freedreno.so': {'path': str(router), 'sha256': digest(router)},
            'gralloc.sq2_mesa.so': {'path': str(gralloc), 'sha256': digest(gralloc)},
            'spx-systemui-overlay.apk': {'path': str(sysui), 'sha256': digest(sysui)},
        },
    }
    (stage_dir / 'STAGE.json').write_text(json.dumps(report, indent=2) + '\n')
    print('[glue] built router, gralloc adapter, systemui overlay', flush=True)
    return report


def arguments(p):
    p.add_argument('--inputs', type=Path, default=ROOT / 'private', help='parent of downloads/, sources/, surface-prepared/ and build-inputs/')
    p.add_argument('--work', type=Path, default=DEFAULT_WORK, help='Linux build/unpack directory')
    p.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) - 1))
    import prepare_runtime_qti as qti
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--fetch-only', action='store_true', help='cache runtime sources without compiling')
    mode.add_argument('--publish', action='store_true', help='verify and stage prepared components as full-image inputs')
    mode.add_argument('--assemble-only', action='store_true', help='verify existing components and assemble the base tree')
    mode.add_argument('--stage', choices=('mesa', 'quest', 'cuttlefish', 'glue', 'stage1',
                                         'mica', 'cf-payloads', 'sepolicy', 'firmware', 'userspace', 'stage2a',
                                         'stage2b', *qti.ALL_STAGES))


def prepare(args):
    import prepare_runtime_base as s2a
    import prepare_runtime_qti as qti
    from runtime_components import assemble
    from prepare_platform import acquire_repositories
    if args.jobs < 1:
        raise ValueError('--jobs must be positive')
    args.inputs = args.inputs.resolve()
    args.work = args.work.resolve()
    if args.fetch_only:
        return dict(sources=fetch_inputs(args.inputs), base=s2a.fetch_stage2a(args.inputs),
                    graphics=qti.fetch_stage2b(args.inputs))
    if args.assemble_only or args.publish:
        return assemble(args.inputs, args.work, publish=args.publish)
    if args.work in (ROOT, args.inputs, Path.home(), Path(args.work.anchor)) or args.work in args.inputs.parents:
        raise ValueError('Use a dedicated runtime --work directory')
    inputs, work = args.inputs, args.work
    if not args.stage and work.exists() and any(work.iterdir()):
        raise ValueError('Use a fresh --work directory or --assemble-only for prepared components')
    if not args.stage or args.stage in ('stage2a', 'stage2b', 'firmware', *qti.ALL_STAGES):
        spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text(encoding='utf-8'))
        names = RUNTIME_REPOS if args.stage not in ('stage2a', 'firmware') else ('surface_firmware_tools',)
        acquire_repositories(inputs, spec, names, False)

    stages = {
        'stage1': {
            'mesa': lambda: stage_mesa(inputs, work, args.jobs),
            'quest': lambda: stage_quest(inputs, work),
            'cuttlefish': lambda: stage_cuttlefish(inputs, work),
            'glue': lambda: stage_glue(work),
        },
        'stage2a': {
            'mica': lambda: s2a.stage_mica(work, inputs),
            'cf-payloads': lambda: s2a.stage_cuttlefish_payloads(work),
            'sepolicy': lambda: s2a.stage_sepolicy(inputs, work, args.jobs),
            'firmware': lambda: s2a.stage_firmware(inputs, work),
            'userspace': lambda: s2a.stage_userspace(inputs, work, args.jobs),
        },
        'stage2b': {name: lambda fn=fn: fn(inputs, work) for name, fn in qti.STAGE_RUNNERS.items()},
    }
    for group, actions in stages.items():
        if args.stage in actions:
            return actions[args.stage]()
        if args.stage == group:
            return {name: run() for name, run in actions.items()}
        if args.stage is None:
            for name, run in actions.items():
                print('Building '+name, flush=True)
                run()
    return assemble(inputs, work)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    print(json.dumps(prepare(parser.parse_args()), indent=2))


if __name__ == '__main__':
    main()
