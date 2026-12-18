import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tools'))

import full_image
import kernel_purity_audit as kpa
import stock_user_payload as stock


def make_synthetic_image(config_text: str, extra_bytes: bytes = b'', linux_ver: str = 'Linux version 6.18.60-sq2-android1') -> bytes:
    ikcfg = b'IKCFG_ST' + gzip.compress(config_text.encode('utf-8'), mtime=0) + b'IKCFG_ED'
    return b'\x00' * 64 + linux_ver.encode('ascii') + b'\x00' + ikcfg + extra_bytes + b'\x00' * 32


def make_cpio_gz(members: list[dict[str, tuple[int, bytes]]]) -> bytes:
    cpio = stock.cpio_module()
    chunks = []
    for files in members:
        raw = b''.join(cpio.entry(name, data, mode) for name, (mode, data) in files.items())
        raw += cpio.entry('TRAILER!!!', b'', 0)
        chunks.append(gzip.compress(raw + b'\x00' * (-len(raw) % 512), mtime=0))
    return b''.join(chunks)


class KernelPurityTests(unittest.TestCase):
    def test_extract_ikcfg_and_audit_clean_vs_ksu_image(self):
        clean_cfg = 'CONFIG_FS_ENCRYPTION=y\n# CONFIG_KSU is not set\n'
        dirty_cfg = 'CONFIG_FS_ENCRYPTION=y\nCONFIG_KSU=y\nCONFIG_KSU_KPROBES_HOOK=y\n'

        clean_bytes = make_synthetic_image(clean_cfg)
        dirty_bytes = make_synthetic_image(dirty_cfg, extra_bytes=b'KernelSU\x00ksu_hook\x00')
        mock_bytes = b'Image-placeholder-no-ikcfg'

        self.assertEqual(kpa.extract_ikcfg(clean_bytes), clean_cfg)
        self.assertIsNone(kpa.extract_ikcfg(mock_bytes))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            clean_img = root / 'Image.clean'
            dirty_img = root / 'Image.dirty'
            mock_img = root / 'Image.mock'
            clean_img.write_bytes(clean_bytes)
            dirty_img.write_bytes(dirty_bytes)
            mock_img.write_bytes(mock_bytes)

            clean_res = kpa.audit_kernel_image(clean_img)
            self.assertTrue(clean_res['ikcfg_present'])
            self.assertTrue(clean_res['kernel_config_ksu_absent'])
            self.assertTrue(clean_res['kernel_ksu_absent'])
            self.assertEqual(clean_res['binary_signature_counts']['KernelSU'], 0)

            dirty_res = kpa.audit_kernel_image(dirty_img)
            self.assertTrue(dirty_res['ikcfg_present'])
            self.assertFalse(dirty_res['kernel_config_ksu_absent'])
            self.assertFalse(dirty_res['kernel_ksu_absent'])
            self.assertEqual(dirty_res['ksu_enabled_options'], ['CONFIG_KSU=y', 'CONFIG_KSU_KPROBES_HOOK=y'])
            self.assertGreaterEqual(dirty_res['binary_signature_counts']['KernelSU'], 1)
            self.assertGreaterEqual(dirty_res['binary_signature_counts']['ksu_'], 1)

            mock_res = kpa.audit_kernel_image(mock_img)
            self.assertFalse(mock_res['ikcfg_present'])
            self.assertIsNone(mock_res['kernel_ksu_absent'])

            # CLI --strict-clean passes for clean image and fails for dirty image.
            ok_proc = subprocess.run(
                [sys.executable, str(ROOT / 'tools/kernel_purity_audit.py'),
                 '--image', str(clean_img), '--strict-clean', '--json'],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            self.assertTrue(json.loads(ok_proc.stdout)['strict_clean'])

            bad_proc = subprocess.run(
                [sys.executable, str(ROOT / 'tools/kernel_purity_audit.py'),
                 '--image', str(dirty_img), '--strict-clean', '--json'],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad_proc.returncode, 1)
            self.assertFalse(json.loads(bad_proc.stdout)['strict_clean'])

    def test_repo_hybrid_config_and_baseline_patch_are_ksu_free(self):
        cfg_path = ROOT / 'configs/kernel-6.18-hybrid.config'
        cfg_text = cfg_path.read_text(encoding='utf-8')
        cfg_audit = kpa.audit_kernel_config_text(cfg_text)
        self.assertTrue(cfg_audit['kernel_config_ksu_absent'])
        self.assertEqual(cfg_audit['ksu_enabled_options'], [])
        self.assertEqual(cfg_audit['susfs_enabled_options'], [])
        self.assertNotIn('CONFIG_KSU', cfg_text)
        self.assertNotIn('KernelSU', cfg_text)
        self.assertEqual(cfg_audit['fbe_options']['CONFIG_FS_ENCRYPTION'], 'y')
        self.assertEqual(cfg_audit['fbe_options']['CONFIG_FS_ENCRYPTION_INLINE_CRYPT'], 'y')

        patch_path = ROOT / 'patches/kernel-6.18-surface-baseline.patch'
        patch_bytes = patch_path.read_bytes()
        patch_lower = patch_bytes.lower()
        self.assertNotIn(b'kernelsu', patch_lower)
        self.assertNotIn(b'config_ksu', patch_lower)
        import hashlib
        src_meta = json.loads((ROOT / 'configs/hybrid-kernel-source.json').read_text(encoding='utf-8'))
        self.assertEqual(hashlib.sha256(patch_bytes).hexdigest(), src_meta['patch_sha256'])

        dirty_text = cfg_text + '\nCONFIG_KSU=y\nCONFIG_KSU_KPROBES_HOOK=y\n'
        sanitized_text, disabled = kpa.sanitize_kernel_config_for_stock(dirty_text)
        self.assertEqual(disabled, ['CONFIG_KSU=y', 'CONFIG_KSU_KPROBES_HOOK=y'])
        self.assertTrue(kpa.audit_kernel_config_text(sanitized_text)['kernel_config_ksu_absent'])

    def test_strip_ksu_from_kernel_source_and_idempotency(self):
        with tempfile.TemporaryDirectory() as td:
            kdir = Path(td) / 'linux'
            (kdir / 'drivers/kernelsu').mkdir(parents=True)
            (kdir / 'drivers/kernelsu/Kconfig').write_text('config KSU\n')
            (kdir / 'drivers/Kconfig').write_text(
                'menu "Device Drivers"\n'
                'source "drivers/base/Kconfig"\n'
                'source "drivers/kernelsu/Kconfig"\n'
                'endmenu\n'
            )
            (kdir / 'drivers/Makefile').write_text(
                'obj-y += base/\n'
                'obj-$(CONFIG_KSU) += kernelsu/\n'
            )

            first = kpa.strip_ksu_from_kernel_source(kdir)
            self.assertEqual(first, {'removed_dir': True, 'patched_kconfig': True, 'patched_makefile': True})
            self.assertFalse((kdir / 'drivers/kernelsu').exists())
            self.assertNotIn('kernelsu', (kdir / 'drivers/Kconfig').read_text())
            self.assertNotIn('kernelsu', (kdir / 'drivers/Makefile').read_text())

            second = kpa.strip_ksu_from_kernel_source(kdir)
            self.assertEqual(second, {'removed_dir': False, 'patched_kconfig': False, 'patched_makefile': False})

    def test_audit_initramfs_clean_and_dirty_and_ko_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            clean_ramfs = root / 'clean.cpio.gz'
            clean_ramfs.write_bytes(make_cpio_gz([
                {'init': (0o100755, b'#!/bin/sh\nexec native-handoff /newroot\n'),
                 'lib/modules/spx_suspend.ko': (0o100644, b'\x7fELFclean-module')},
                {'bin/dropbear': (0o100755, b'dropbear')},
            ]))
            clean_report = kpa.audit_initramfs(clean_ramfs)
            self.assertTrue(clean_report['userspace_ksu_stripped'])
            self.assertEqual(clean_report['gzip_member_count'], 2)
            self.assertEqual(clean_report['ko_count'], 1)
            self.assertEqual(clean_report['ko_ksu_matches'], {})

            dirty_ramfs = root / 'dirty.cpio.gz'
            dirty_ramfs.write_bytes(make_cpio_gz([
                {'init': (0o100755, b'#!/bin/sh\n    ksu-framework-boot &\nexec native-handoff /newroot\n'),
                 'etc/sq2-ksu/ksud': (0o100755, b'ksud'),
                 'lib/modules/bad.ko': (0o100644, b'\x7fELFKernelSU')},
            ]))
            dirty_report = kpa.audit_initramfs(dirty_ramfs)
            self.assertFalse(dirty_report['userspace_ksu_stripped'])
            self.assertIn('etc/sq2-ksu/ksud', dirty_report['found_ksu_entries'])
            self.assertIn('ksu-framework-boot', dirty_report['init_ksu_hooks'])
            self.assertIn('lib/modules/bad.ko', dirty_report['ko_ksu_matches'])

    def test_full_image_always_strips_ksu_and_cli_rejects_with_ksu(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('build_lts', str(ROOT / 'scripts/build-lts.py'))
        build_lts = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(build_lts)
        parser = build_lts.build_parser()
        for subcmd in ('full-image', 'stock-user'):
            with self.assertRaises(SystemExit):
                parser.parse_args([subcmd, '--with-ksu'])
        with self.assertRaises(SystemExit):
            parser.parse_args(['full-image', '--kernel-mode', 'prebuilt'])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ksrc = root / 'kernel'
            (ksrc / 'drivers/kernelsu').mkdir(parents=True)
            (ksrc / 'drivers/kernelsu/Kconfig').write_text('config KSU\n')
            (ksrc / 'drivers/Kconfig').write_text('source "drivers/kernelsu/Kconfig"\n')
            (ksrc / 'drivers/Makefile').write_text('obj-$(CONFIG_KSU) += kernelsu/\n')
            dirty_cfg = root / 'dirty.config'
            dirty_cfg.write_text('CONFIG_FS_ENCRYPTION=y\nCONFIG_KSU=y\nCONFIG_KSU_KPROBES_HOOK=y\n')

            out_stock = root / 'out-stock'
            out_stock.mkdir()
            cfg_stock, strip_stock = full_image.prepare_source_kernel_config(ksrc, out_stock, dirty_cfg)
            self.assertEqual(cfg_stock, out_stock / 'kernel-stock.config')
            self.assertTrue(strip_stock['removed_dir'])
            self.assertIn('CONFIG_KSU=y', strip_stock['disabled_config_options'])
            self.assertFalse((ksrc / 'drivers/kernelsu').exists())
            stock_cfg_audit = kpa.audit_kernel_config_text(cfg_stock.read_text())
            self.assertTrue(stock_cfg_audit['kernel_config_ksu_absent'])
            self.assertEqual(stock_cfg_audit['fbe_options']['CONFIG_FS_ENCRYPTION'], 'y')

            clean_cfg = root / 'clean.config'
            clean_cfg.write_text('CONFIG_FS_ENCRYPTION=y\n')
            cfg_clean, strip_clean = full_image.prepare_source_kernel_config(ksrc, out_stock, clean_cfg)
            self.assertEqual(cfg_clean, clean_cfg)
            self.assertEqual(strip_clean['disabled_config_options'], [])

            prebuilt_ksu_img = root / 'prebuilt.Image'
            prebuilt_ksu_img.write_bytes(make_synthetic_image('CONFIG_KSU=y\n', extra_bytes=b'KernelSU'))
            purity_prebuilt = full_image.build_kernel_purity_report(prebuilt_ksu_img)
            self.assertTrue(purity_prebuilt['userspace_ksu_stripped'])
            self.assertFalse(purity_prebuilt['kernel_ksu_absent'])
            self.assertIn('pure KSU-free kernel source', purity_prebuilt['note'])

            pure_src_img = root / 'pure.Image'
            pure_src_img.write_bytes(make_synthetic_image('# CONFIG_KSU is not set\n'))
            purity_src = full_image.build_kernel_purity_report(
                pure_src_img, source_ksu_stripped=strip_stock
            )
            self.assertTrue(purity_src['userspace_ksu_stripped'])
            self.assertTrue(purity_src['kernel_ksu_absent'])
            self.assertIsNone(purity_src['note'])


if __name__ == '__main__':
    unittest.main()
