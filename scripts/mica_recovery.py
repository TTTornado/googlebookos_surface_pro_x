"""Prepare the stock Mica Android base independently of any Surface disk image."""
import json
from pathlib import Path
import subprocess
import tempfile

from prepare_mica_ota_base import DEFAULT_CHAIN, ROOT, download_verified, extract_android_inputs, sha256_file

MANIFEST = 'MICA-RECOVERY.json'
ANDROID_FILES = ('desktop-services.jar', 'services.jar', 'vendor_build.prop')


def prepare_base(downloads, private, download=False):
    """Materialize independent public inputs. Never replace existing components."""
    from full_image_boot_source import build_grub
    spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text())
    items = {item['id']: item for item in spec['downloads']}
    packages = []
    for name in ('grub-common-amd64', 'grub-efi-arm64-bin'):
        item = items[name]
        path = downloads/item['file']
        if download and not path.exists():
            download_verified(item['url'], path, item['bytes'], item['hash'])
        elif not path.is_file() or sha256_file(path) != item['hash']:
            raise ValueError('Missing or mismatched GRUB package: '+str(path))
        packages.append(path)
    try:
        loader = build_grub(*packages)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError('GRUB preparation failed: '+str(exc)) from exc
    target = private/'kernel-6.18/bootloader/BOOTAA64.EFI'
    if target.exists() and target.read_bytes() != loader:
        raise ValueError('Refusing to replace another bootloader: '+str(target))
    root = private/'mica'
    if root.exists():
        validate(root, verify_slices=True)
    else:
        prepare(downloads/items['googlebook']['file'], root, download)
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as stream:
            stream.write(loader)
    source, partitions = recipe()
    return dict(build=source['build'], partitions=len(partitions), mica=str(root),
                bootloader=str(target), bootloader_sha256=sha256_file(target), image_built=False)


def recipe():
    source = json.loads((ROOT/'configs/sources.lock.json').read_text())['googlebook']
    chain = json.loads(DEFAULT_CHAIN.read_text())
    if str(chain['base']['build']) != str(source['build']):
        raise ValueError('The Mica recovery and base partition recipes target different builds')
    return source, chain['base']['partitions']


def prepare(archive, output, download=False):
    from hybrid_bootstrap import extract_mica_recovery
    source, partitions = recipe()
    if output.exists() or output.is_symlink():
        raise ValueError('Use a fresh Mica output directory: '+str(output))
    if download and not archive.exists():
        download_verified(source['url'], archive, source['zip_bytes'], source['zip_sha256'])
    elif not archive.is_file():
        raise ValueError('Missing recovery ZIP: '+str(archive)+' (use --download to fetch it)')
    elif archive.stat().st_size != source['zip_bytes'] or sha256_file(archive) != source['zip_sha256']:
        raise ValueError('Mica recovery ZIP does not match the pinned release')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix='.mica-') as stage:
        root = Path(stage)/'base'
        slices = root/'slices'
        with tempfile.TemporaryDirectory(prefix='spx-mica-') as tmp:
            records = extract_mica_recovery(archive, Path(tmp)/'recovery.raw', slices)
        if set(records) != {name+'_a' for name in partitions}:
            raise ValueError('Unexpected set of active Mica partitions: '+str(sorted(records)))
        for name, expected in partitions.items():
            rec = records[name+'_a']
            if any(rec[k] != expected[k] for k in ('bytes', 'sha256')):
                raise ValueError('Mica base partition mismatch: '+name)
            rec['path'] = 'slices/'+name+'_a.img'
        # Replace temporary absolute paths from LP extraction with relocatable paths.
        (slices/'PARTITIONS.json').write_text(json.dumps(records, indent=2)+'\n')
        files = extract_android_inputs(slices/'system_a.img', slices/'vendor_a.img', root/'android')
        for name, rec in files.items():
            rec['path'] = 'android/'+name
        report = dict(schema=1, build=source['build'], zip_sha256=source['zip_sha256'],
                      raw_sha256=source['raw_sha256'], android=files)
        (root/MANIFEST).write_text(json.dumps(report, indent=2)+'\n')
        validate(root)
        root.rename(output)
    return dict(output=str(output), build=source['build'], partitions=len(records),
                android_files=sorted(files), image_built=False)


def validate(root, *, verify_slices=False):
    """Validate recipe identity and sizes. Rehash the small derived framework files."""
    source, partitions = recipe()
    report = json.loads((root/MANIFEST).read_text())
    if not isinstance(report, dict) or report.get('schema') != 1 or any(
            report.get(k) != source[k] for k in ('build', 'zip_sha256', 'raw_sha256')):
        raise ValueError('Mica preparation does not match the pinned recovery')
    for name, spec in partitions.items():
        path = root/'slices'/(name+'_a.img')
        if not path.is_file() or path.stat().st_size != spec['bytes']:
            raise ValueError('Missing or incomplete Mica slice: '+str(path))
        if verify_slices and sha256_file(path) != spec['sha256']:
            raise ValueError('Mica slice SHA-256 mismatch: '+name)
    for name in ANDROID_FILES:
        path = root/'android'/name
        entry = report.get('android', {})
        rec = entry.get(name) if isinstance(entry, dict) else None
        if not isinstance(rec, dict) or not path.is_file() or sha256_file(path) != rec.get('sha256'):
            raise ValueError('Missing or changed Mica framework input: '+str(path))
    return report
