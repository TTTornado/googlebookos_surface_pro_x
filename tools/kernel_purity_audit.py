#!/usr/bin/env python3
"""Audit and sanitize KernelSU/SUSFS state across kernel configs, Images, sources, and initramfs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import zlib

FBE_CONFIG_KEYS = (
    'CONFIG_FS_ENCRYPTION',
    'CONFIG_FS_ENCRYPTION_INLINE_CRYPT',
    'CONFIG_CRYPTO_AES',
    'CONFIG_CRYPTO_XTS',
    'CONFIG_CRYPTO_CTS',
)

TPM_CONFIG_KEYS = (
    'CONFIG_TCG_TPM',
    'CONFIG_TCG_FTPM_TEE',
    'CONFIG_QCOM_QSEECOM',
    'CONFIG_QCOM_TZMEM',
    'CONFIG_QCOM_TZMEM_MODE_GENERIC',
    'CONFIG_QCOM_TZMEM_MODE_SHMBRIDGE',
)

BINARY_SIGNATURES = (
    'KernelSU',
    'ksu_',
    'hook_manager',
    'susfs',
)

KO_SIGNATURES = (
    b'KernelSU',
    b'ksu_',
    b'susfs',
)

USERSPACE_KSU_EXACT = (
    'bin/ksu-framework-boot',
    'bin/sq2-ksu-modules-boot',
    'etc/sq2-ksu',
    'etc/sq2-ksu-modules',
)
USERSPACE_KSU_PREFIXES = (
    'etc/sq2-ksu/',
    'etc/sq2-ksu-modules/',
)
INIT_KSU_HOOK_TOKENS = (
    'ksu-framework-boot',
    'sq2-ksu-modules-boot',
)

_KSU_LINE_RE = re.compile(r'^(CONFIG_KSU(?:_[A-Z0-9_]+)?)=([ym]|"[^"]*"|\S+)\s*$')
_SUSFS_LINE_RE = re.compile(r'^(CONFIG_SUSFS(?:_[A-Z0-9_]+)?)=([ym]|"[^"]*"|\S+)\s*$')
_ANY_CONFIG_RE = re.compile(r'^(CONFIG_[A-Z0-9_]+)=(.+?)\s*$')
_NOT_SET_RE = re.compile(r'^#\s*(CONFIG_[A-Z0-9_]+)\s+is not set\s*$')
_LINUX_VER_RE = re.compile(rb'Linux version [^\x00\r\n]+')


def extract_ikcfg(image_bytes: bytes) -> str | None:
    """Extract and decompress embedded IKCFG_ST..IKCFG_ED kernel configuration if present."""
    start = image_bytes.find(b'IKCFG_ST')
    if start < 0:
        return None
    payload_start = start + len(b'IKCFG_ST')
    end = image_bytes.find(b'IKCFG_ED', payload_start)
    chunk = image_bytes[payload_start:end] if end >= 0 else image_bytes[payload_start:]
    dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        raw = dec.decompress(chunk) + dec.flush()
    except zlib.error:
        return None
    return raw.decode('utf-8', errors='replace')


def audit_kernel_config_text(config_text: str) -> dict:
    """Inspect kernel .config text for KSU/SUSFS options, FBE options, and TPM/QSEE options."""
    ksu_enabled: list[str] = []
    susfs_enabled: list[str] = []
    tracked: dict[str, str] = {}

    for raw_line in config_text.splitlines():
        line = raw_line.strip()
        m_not = _NOT_SET_RE.match(line)
        if m_not:
            name = m_not.group(1)
            if name in FBE_CONFIG_KEYS or name in TPM_CONFIG_KEYS:
                tracked[name] = 'n'
            continue
        m_cfg = _ANY_CONFIG_RE.match(line)
        if not m_cfg:
            continue
        name, val = m_cfg.group(1), m_cfg.group(2).strip()
        if name in FBE_CONFIG_KEYS or name in TPM_CONFIG_KEYS:
            tracked[name] = val
        if _KSU_LINE_RE.match(line) and val in ('y', 'm'):
            ksu_enabled.append(f'{name}={val}')
        elif _SUSFS_LINE_RE.match(line) and val in ('y', 'm'):
            susfs_enabled.append(f'{name}={val}')

    return {
        'ksu_enabled_options': ksu_enabled,
        'susfs_enabled_options': susfs_enabled,
        'kernel_config_ksu_absent': not ksu_enabled and not susfs_enabled,
        'fbe_options': {k: tracked.get(k) for k in FBE_CONFIG_KEYS},
        'tpm_options': {k: tracked.get(k) for k in TPM_CONFIG_KEYS},
    }


def audit_kernel_image(image_path: Path) -> dict:
    """Audit an ARM64 kernel Image via embedded IKCFG and binary signature counts."""
    image_path = Path(image_path)
    data = image_path.read_bytes()
    m_ver = _LINUX_VER_RE.search(data)
    linux_version = m_ver.group(0).decode('utf-8', errors='replace') if m_ver else None

    sig_counts = {sig: data.count(sig.encode('ascii')) for sig in BINARY_SIGNATURES}
    ikcfg_text = extract_ikcfg(data)
    ikcfg_present = ikcfg_text is not None
    cfg_audit = audit_kernel_config_text(ikcfg_text) if ikcfg_present else None

    has_ksu_sigs = (
        sig_counts['KernelSU'] > 0
        or sig_counts['ksu_'] > 0
        or sig_counts['susfs'] > 0
    )
    if (cfg_audit is not None and not cfg_audit['kernel_config_ksu_absent']) or has_ksu_sigs:
        kernel_ksu_absent: bool | None = False
    elif ikcfg_present and cfg_audit is not None and cfg_audit['kernel_config_ksu_absent'] and not has_ksu_sigs:
        kernel_ksu_absent = True
    else:
        kernel_ksu_absent = None

    return {
        'path': str(image_path),
        'size_bytes': len(data),
        'linux_version': linux_version,
        'ikcfg_present': ikcfg_present,
        'kernel_config_ksu_absent': (cfg_audit['kernel_config_ksu_absent'] if cfg_audit else None),
        'ksu_enabled_options': (cfg_audit['ksu_enabled_options'] if cfg_audit else []),
        'susfs_enabled_options': (cfg_audit['susfs_enabled_options'] if cfg_audit else []),
        'fbe_options': (cfg_audit['fbe_options'] if cfg_audit else {}),
        'tpm_options': (cfg_audit['tpm_options'] if cfg_audit else {}),
        'binary_signature_counts': sig_counts,
        'kernel_ksu_absent': kernel_ksu_absent,
    }


def _iter_gzip_members(blob: bytes):
    """Decompress one or more concatenated gzip streams sequentially."""
    pos = 0
    size = len(blob)
    while pos < size:
        # Skip optional zero padding between concatenated initramfs members.
        while pos < size and blob[pos] == 0:
            pos += 1
        if pos >= size:
            break
        dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
        raw = dec.decompress(blob[pos:]) + dec.flush()
        yield raw
        consumed = len(blob[pos:]) - len(dec.unused_data)
        if consumed <= 0:
            raise ValueError(f'Failed to advance through gzip stream at offset {pos}')
        pos += consumed


def _parse_newc_entries(cpio_bytes: bytes) -> dict[str, bytes]:
    """Parse one SVR4 newc cpio archive into {name: body}."""
    entries: dict[str, bytes] = {}
    pos = 0
    total = len(cpio_bytes)
    while pos + 110 <= total:
        magic = cpio_bytes[pos:pos + 6]
        if magic not in (b'070701', b'070702'):
            raise ValueError(f'Invalid cpio magic at offset {pos}: {magic!r}')
        namesize = int(cpio_bytes[pos + 94:pos + 102], 16)
        filesize = int(cpio_bytes[pos + 54:pos + 62], 16)
        name_start = pos + 110
        name_end = name_start + namesize
        name = cpio_bytes[name_start:name_end - 1].decode('utf-8', errors='replace').lstrip('./')
        body_start = (name_end + 3) & ~3
        body_end = body_start + filesize
        body = cpio_bytes[body_start:body_end]
        pos = (body_end + 3) & ~3
        if name == 'TRAILER!!!':
            break
        entries[name] = body
    return entries


def audit_initramfs(initramfs_path: Path) -> dict:
    """Audit initramfs.cpio.gz (multi-member) for KSU userspace files, init hooks, and .ko matches."""
    initramfs_path = Path(initramfs_path)
    blob = initramfs_path.read_bytes()
    all_entries: dict[str, bytes] = {}
    member_count = 0
    for raw in _iter_gzip_members(blob):
        member_count += 1
        all_entries.update(_parse_newc_entries(raw))

    found_ksu_entries = sorted(
        name for name in all_entries
        if name in USERSPACE_KSU_EXACT or name.startswith(USERSPACE_KSU_PREFIXES)
    )

    init_text = all_entries.get('init', b'').decode('utf-8', errors='replace')
    init_ksu_hooks = [tok for tok in INIT_KSU_HOOK_TOKENS if tok in init_text]

    ko_entries = sorted(name for name in all_entries if name.endswith('.ko'))
    ko_ksu_matches: dict[str, list[str]] = {}
    for name in ko_entries:
        body = all_entries[name]
        hits = [sig.decode('ascii') for sig in KO_SIGNATURES if sig in body]
        if hits:
            ko_ksu_matches[name] = hits

    userspace_ksu_stripped = not found_ksu_entries and not init_ksu_hooks and not ko_ksu_matches
    return {
        'path': str(initramfs_path),
        'gzip_member_count': member_count,
        'entry_count': len(all_entries),
        'found_ksu_entries': found_ksu_entries,
        'init_ksu_hooks': init_ksu_hooks,
        'ko_count': len(ko_entries),
        'ko_ksu_matches': ko_ksu_matches,
        'userspace_ksu_stripped': userspace_ksu_stripped,
    }


def strip_ksu_from_kernel_source(kernel_dir: Path) -> dict:
    """Remove KernelSU driver directory and Kconfig/Makefile wiring from a copied kernel tree."""
    kernel_dir = Path(kernel_dir)
    ksu_dir = kernel_dir / 'drivers/kernelsu'
    removed_dir = False
    if ksu_dir.is_symlink() or ksu_dir.is_file():
        ksu_dir.unlink()
        removed_dir = True
    elif ksu_dir.is_dir():
        shutil.rmtree(ksu_dir)
        removed_dir = True

    kconfig_path = kernel_dir / 'drivers/Kconfig'
    patched_kconfig = False
    if kconfig_path.is_file():
        lines = kconfig_path.read_text(encoding='utf-8').splitlines(keepends=True)
        filtered = [ln for ln in lines if ln.strip() != 'source "drivers/kernelsu/Kconfig"']
        if len(filtered) != len(lines):
            kconfig_path.write_text(''.join(filtered), encoding='utf-8')
            patched_kconfig = True
        remaining = kconfig_path.read_text(encoding='utf-8')
        if 'kernelsu' in remaining.lower():
            raise ValueError(f'Unexpected kernelsu reference left in {kconfig_path}')

    makefile_path = kernel_dir / 'drivers/Makefile'
    patched_makefile = False
    if makefile_path.is_file():
        lines = makefile_path.read_text(encoding='utf-8').splitlines(keepends=True)
        filtered = [ln for ln in lines if ln.strip() != 'obj-$(CONFIG_KSU) += kernelsu/']
        if len(filtered) != len(lines):
            makefile_path.write_text(''.join(filtered), encoding='utf-8')
            patched_makefile = True
        remaining = makefile_path.read_text(encoding='utf-8')
        if 'kernelsu' in remaining.lower():
            raise ValueError(f'Unexpected kernelsu reference left in {makefile_path}')

    return {
        'removed_dir': removed_dir,
        'patched_kconfig': patched_kconfig,
        'patched_makefile': patched_makefile,
    }


def sanitize_kernel_config_for_stock(config_text: str) -> tuple[str, list[str]]:
    """Disable CONFIG_KSU* and CONFIG_SUSFS* options in a kernel .config string."""
    out_lines: list[str] = []
    disabled: list[str] = []
    for raw_line in config_text.splitlines(keepends=True):
        stripped = raw_line.strip()
        m_ksu = _KSU_LINE_RE.match(stripped)
        m_susfs = _SUSFS_LINE_RE.match(stripped)
        m_hit = m_ksu or m_susfs
        if m_hit:
            opt = m_hit.group(1)
            eol = '\n' if raw_line.endswith('\n') else ''
            out_lines.append(f'# {opt} is not set{eol}')
            disabled.append(f'{opt}={m_hit.group(2)}')
        else:
            out_lines.append(raw_line)
    return ''.join(out_lines), disabled


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', type=Path, help='Path to ARM64 kernel Image to audit')
    parser.add_argument('--config', type=Path, help='Path to kernel .config file to audit')
    parser.add_argument('--initramfs', type=Path, help='Path to initramfs.cpio.gz to audit')
    parser.add_argument('--json', action='store_true', help='Print structured JSON report')
    parser.add_argument(
        '--strict-clean',
        action='store_true',
        help='Exit non-zero unless every provided artifact is proven KSU-free',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (args.image or args.config or args.initramfs):
        parser.error('Provide at least one of --image, --config, or --initramfs')

    report: dict = {}
    clean_ok = True

    if args.config is not None:
        cfg_report = audit_kernel_config_text(args.config.read_text(encoding='utf-8'))
        cfg_report['path'] = str(args.config)
        report['config'] = cfg_report
        if not cfg_report['kernel_config_ksu_absent']:
            clean_ok = False

    if args.image is not None:
        img_report = audit_kernel_image(args.image)
        report['image'] = img_report
        if img_report['kernel_ksu_absent'] is not True:
            clean_ok = False

    if args.initramfs is not None:
        ramfs_report = audit_initramfs(args.initramfs)
        report['initramfs'] = ramfs_report
        if not ramfs_report['userspace_ksu_stripped']:
            clean_ok = False

    report['strict_clean'] = clean_ok

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for section, data in report.items():
            if isinstance(data, dict):
                print(f'[{section}]')
                for key, val in data.items():
                    print(f'  {key}: {val}')
        print(f'strict_clean: {clean_ok}')

    return 0 if (not args.strict_clean or clean_ok) else 1


if __name__ == '__main__':
    sys.exit(main())
