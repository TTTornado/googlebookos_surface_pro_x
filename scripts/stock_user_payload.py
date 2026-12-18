"""Clean stock-user baseline converter for fresh installs and Hybrid runtime assembly."""
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ANCHOR = b'exec native-handoff /newroot\n'

LEGACY_SINGLE_USER_HOOKS = (
    b'apply-single-user /newroot || fail single-user-policy\n',
    b'timeout 330 user0-home-boot > /logs/user0-home.txt 2>&1 &\n',
    b'timeout 3660 user0-home-boot > /logs/user0-home.txt 2>&1 &\n',
    b'timeout 1800 surface-first-boot > /logs/first-boot.txt 2>&1 &\n',
)
LEGACY_SINGLE_USER_PATHS = (
    'bin/apply-single-user',
    'bin/user0-home-boot',
    'bin/apply-sq2-user0-home',
    'bin/surface-first-boot',
)

LOCKSCREEN_HOOK = b'    lockscreen-framework-boot > /logs/lockscreen-framework-boot.txt 2>&1 &\n'
LOCKSCREEN_PATH = 'bin/lockscreen-framework-boot'

KSU_HOOKS = (
    b'    ksu-framework-boot > /logs/ksu-framework-boot.txt 2>&1 &\n',
    b'    sq2-ksu-modules-boot > /logs/sq2-ksu-modules-boot.txt 2>&1 &\n',
)
KSU_EXACT_PATHS = ('bin/ksu-framework-boot', 'bin/sq2-ksu-modules-boot', 'etc/sq2-ksu', 'etc/sq2-ksu-modules')
KSU_PREFIXES = ('etc/sq2-ksu/', 'etc/sq2-ksu-modules/')

WALLPAPER_PREFIX = b'mount --bind /etc/DefaultWallpaperOverlayMica.apk '
WALLPAPER_PATH = 'etc/DefaultWallpaperOverlayMica.apk'

FBE_OPTION = 'fileencryption=aes-256-xts:aes-256-cts:v2'
FSTAB_PATHS = ('etc/fstab.sq2-native', 'etc/sq2-usb/storage.fstab')

HELPER_SOURCES = {
    'bin/touch-calibration-boot': ROOT / 'probe/test2/touch-calibration-boot',
    'bin/spx-advanced-control-boot': ROOT / 'probe/test2/spx-advanced-control-boot',
    'bin/spx-ota-boot': ROOT / 'probe/ota/spx-ota-boot',
    'bin/spx-ota-stage': ROOT / 'probe/ota/spx-ota-stage',
    'bin/spx-internal-install': ROOT / 'probe/ota/spx-internal-install',
}


def cpio_module():
    spec = importlib.util.spec_from_file_location('spx_cpio', ROOT / 'scripts/pack-sq2-vulkan.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def strip_legacy_single_user(init_bytes):
    """Remove single-user, forced user0 HOME, setup-skip, and lockscreen-override hooks."""
    lines = init_bytes.splitlines(keepends=True)
    if lines.count(ANCHOR) != 1:
        raise ValueError('Ambiguous native handoff')
    stripped = [
        line for line in lines
        if line not in LEGACY_SINGLE_USER_HOOKS and line != LOCKSCREEN_HOOK
    ]
    result = b''.join(stripped)
    if re.search(
        rb'apply-single-user|user0-home|surface-first-boot|skip-google-setup|'
        rb'switch-user|el2-terminal-autostart[ \t]+\d|user_setup_complete|'
        rb'device_provisioned|headless_system_user|SetupWizard|LoginLauncher|'
        rb'lockscreen-framework-boot',
        result,
        re.I,
    ):
        raise ValueError('Additional user or lockscreen policy in init, review the parent')
    return result


def strip_ksu_from_init(init_bytes):
    """Remove optional KernelSU initramfs hooks without disturbing hardware startup."""
    lines = init_bytes.splitlines(keepends=True)
    return b''.join(line for line in lines if line not in KSU_HOOKS)


def strip_wallpaper_from_init(init_bytes):
    """Remove optional custom wallpaper bind-mount so stock Mica wallpaper remains active."""
    lines = init_bytes.splitlines(keepends=True)
    return b''.join(line for line in lines if not line.lstrip().startswith(WALLPAPER_PREFIX))


OTA_DATA_POLICY = 'stock-hsum-ext4-fbe-v2'


def ota_data_policy(bodies):
    """Only attest the stock profile when the actual boot files agree."""
    init = bodies.get('init', b'')
    try:
        if strip_legacy_single_user(init) != init or any(p in bodies for p in LEGACY_SINGLE_USER_PATHS):
            return 'unknown'
    except ValueError:
        return 'unknown'
    found = False
    for path in FSTAB_PATHS:
        if path not in bodies:
            continue
        rows = [line.partition(b'#')[0].split() for line in bodies[path].splitlines()]
        data = [row for row in rows if row[1:2] == [b'/data']]
        if len(data) != 1 or len(data[0]) < 5 or data[0][2] != b'ext4':
            return 'unknown'
        opts = [v for v in data[0][4].split(b',') if v.startswith(b'fileencryption=')]
        if opts != [FBE_OPTION.encode()]:
            return 'unknown'
        found = True
    return OTA_DATA_POLICY if found else 'unknown'


def enable_fstab_fbe(fstab_bytes):
    """Enable ext4 FBE v2 on /data entries cleanly and idempotently."""
    text = fstab_bytes.decode('utf-8').replace('\r\n', '\n')
    out_lines = []
    updated = False
    for raw in text.splitlines(keepends=True):
        stripped = raw.strip()
        if not stripped or stripped.startswith('#'):
            out_lines.append(raw)
            continue
        fields = stripped.split()
        if len(fields) >= 5 and fields[1] == '/data':
            if not any(part.startswith('fileencryption=') for part in fields[4].split(',')):
                fields[4] = fields[4] + ',' + FBE_OPTION
            out_lines.append(' '.join(fields) + '\n')
            updated = True
        else:
            out_lines.append(raw)
    if not updated:
        raise ValueError('No /data entry found in fstab for FBE enablement')
    return ''.join(out_lines).encode('utf-8')


def integrate(
    base,
    expected,
    *,
    with_wallpaper=False,
    enable_fbe=True,
    sync_multiuser_helpers=True,
):
    if hashlib.sha256(base).hexdigest() != expected.lower():
        raise ValueError('Parent SHA256 mismatch')
    cpio = cpio_module()
    before = cpio.entries(gzip.decompress(base))
    if any(
        n.startswith(('root/.ssh/', 'etc/dropbear/'))
        or n in ('etc/sq2-android-wifi.conf', 'bin/lab-local-setup', 'bin/skip-google-setup')
        for n in before
    ):
        raise ValueError('Use the public release initramfs, not a lab image')
    if 'init' not in before or before['init'][0] & 0o170000 != 0o100000:
        raise ValueError('Missing regular file: init')

    strip_ksu = True
    strip_wallpaper = not with_wallpaper
    after = dict(before)
    changed = set()
    removed = []

    init_mode, init_bytes = before['init']
    init_new = strip_legacy_single_user(init_bytes)
    if strip_ksu:
        init_new = strip_ksu_from_init(init_new)
    if strip_wallpaper:
        init_new = strip_wallpaper_from_init(init_new)
    subprocess.run(['sh', '-n'], input=init_new, check=True)
    if init_new != init_bytes:
        after['init'] = (init_mode, init_new)
        changed.add('init')

    if sync_multiuser_helpers:
        for rel, src in HELPER_SOURCES.items():
            if rel in before:
                if before[rel][0] & 0o170000 != 0o100000:
                    raise ValueError('Missing regular file: ' + rel)
                helper_bytes = src.read_bytes().replace(b'\r\n', b'\n')
                subprocess.run(['sh', '-n'], input=helper_bytes, check=True)
                if helper_bytes != before[rel][1]:
                    after[rel] = (before[rel][0], helper_bytes)
                    changed.add(rel)

    if enable_fbe:
        updated_fstab = False
        for rel in FSTAB_PATHS:
            if rel in before:
                mode, raw_fstab = before[rel]
                new_fstab = enable_fstab_fbe(raw_fstab)
                if new_fstab != raw_fstab:
                    after[rel] = (mode, new_fstab)
                    changed.add(rel)
                updated_fstab = True
        if not updated_fstab:
            raise ValueError('No supported fstab entry found to enable FBE')

    for rel in (*LEGACY_SINGLE_USER_PATHS, LOCKSCREEN_PATH):
        if rel in after:
            after.pop(rel)
            removed.append(rel)
    if strip_ksu:
        for rel in list(after):
            if rel in KSU_EXACT_PATHS or rel.startswith(KSU_PREFIXES):
                after.pop(rel)
                removed.append(rel)
    if strip_wallpaper and WALLPAPER_PATH in after:
        after.pop(WALLPAPER_PATH)
        removed.append(WALLPAPER_PATH)

    archive = b''.join(
        cpio.entry(n, b, m)
        for n, (m, b) in sorted(after.items(), key=lambda x: (x[0].count('/'), x[0]))
    )
    archive += cpio.entry('TRAILER!!!', b'', 0)
    archive += b'\0' * (-len(archive) % 512)
    result = gzip.compress(archive, compresslevel=3, mtime=0)

    if cpio.entries(gzip.decompress(result)) != after:
        raise ValueError('Unexpected effective initramfs changes')
    return result, {
        'operation': 'stock-user',
        'parent_sha256': expected.lower(),
        'sha256': hashlib.sha256(result).hexdigest(),
        'changed': sorted(changed),
        'removed_entries': sorted(removed),
        'effective_entries': len(after),
        'user_policy': 'stock-hsum',
        'calibration': 'manual',
        'lockscreen_override_stripped': True,
        'ksu_stripped': strip_ksu,
        'wallpaper_stripped': strip_wallpaper,
        'fbe_enabled': bool(enable_fbe),
        'multiuser_helpers_synced': bool(sync_multiuser_helpers),
        'fresh_userdata_only': True,
        'hardware_boot_tested': False,
        'scope': 'Clean stock Googlebook OS initramfs candidate for fresh userdata only. Not an OTA.',
    }


def build(
    base,
    output,
    expected,
    *,
    with_wallpaper=False,
    enable_fbe=True,
    sync_multiuser_helpers=True,
):
    audit = output.with_suffix('.audit.json')
    if any(p.exists() or p.is_symlink() for p in (output, audit)):
        raise ValueError('Choose unused output and audit paths')
    result, report = integrate(
        base.read_bytes(),
        expected,
        with_wallpaper=with_wallpaper,
        enable_fbe=enable_fbe,
        sync_multiuser_helpers=sync_multiuser_helpers,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream:
        stream.write(result)
    with output.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != report['sha256']:
            raise ValueError('Candidate readback mismatch')
    with audit.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(report, indent=2) + '\n')
    return report
