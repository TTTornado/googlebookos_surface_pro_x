import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import stock_user_payload as stock


def parent(
    extra=b'',
    touch=None,
    with_legacy_single_user=True,
    with_ksu_and_wallpaper=True,
    with_fstab=True,
):
    cpio = stock.cpio_module()
    hooks = b''.join(stock.LEGACY_SINGLE_USER_HOOKS) + stock.LOCKSCREEN_HOOK if with_legacy_single_user else b''
    init_extra = extra
    if with_ksu_and_wallpaper:
        init_extra += (
            b'    ksu-framework-boot > /logs/ksu-framework-boot.txt 2>&1 &\n'
            b'    sq2-ksu-modules-boot > /logs/sq2-ksu-modules-boot.txt 2>&1 &\n'
            b'mount --bind /etc/DefaultWallpaperOverlayMica.apk /newroot/system_ext/overlay/DefaultWallpaperOverlayMica.apk || fail default-wallpaper\n'
        )
    init = b'#!/bin/sh\n' + hooks + init_extra + stock.ANCHOR
    if touch is None:
        touch = (ROOT / 'probe/test2/touch-calibration-boot').read_bytes().replace(b'\r\n', b'\n')
    data = cpio.entry('init', init, 0o100755)
    data += cpio.entry('bin/touch-calibration-boot', touch, 0o100755)
    data += cpio.entry('lib/firmware/test', b'untouched', 0o100644)
    if with_legacy_single_user:
        for rel in (*stock.LEGACY_SINGLE_USER_PATHS, stock.LOCKSCREEN_PATH):
            data += cpio.entry(rel, b'#!/bin/sh\nexit 0\n', 0o100755)
    if with_ksu_and_wallpaper:
        data += cpio.entry('bin/ksu-framework-boot', b'#!/bin/sh\nexit 0\n', 0o100755)
        data += cpio.entry('bin/sq2-ksu-modules-boot', b'#!/bin/sh\nexit 0\n', 0o100755)
        data += cpio.entry('etc/sq2-ksu', b'', 0o040755)
        data += cpio.entry('etc/sq2-ksu/ksud', b'ksu-bin', 0o100755)
        data += cpio.entry('etc/sq2-ksu-modules', b'', 0o040755)
        data += cpio.entry('etc/sq2-ksu-modules/20-sq2-game-opt.zip', b'gameopt', 0o100644)
        data += cpio.entry('etc/DefaultWallpaperOverlayMica.apk', b'wallpaper-apk', 0o100644)
    if with_fstab:
        data += cpio.entry(
            'etc/fstab.sq2-native',
            b'/dev/block/by-name/userdata /data ext4 rw,nodev,noatime,nosuid wait,latemount\n'
            b'/dev/block/by-name/misc /misc emmc defaults defaults\n',
            0o100644,
        )
        data += cpio.entry(
            'etc/sq2-usb/storage.fstab',
            b'/dev/block/by-name/userdata /data ext4 rw,nodev,noatime,nosuid wait,latemount\n',
            0o100644,
        )
    return gzip.compress(data + cpio.entry('TRAILER!!!', b'', 0), mtime=0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class StockUserTests(unittest.TestCase):
    def test_default_stock_user_strips_legacy_ksu_wallpaper_enables_fbe_and_syncs_helpers(self):
        base = parent(extra=b'echo keep-hardware\n', touch=b'#!/bin/sh\nold-touch\n')
        result, report = stock.integrate(base, digest(base))
        self.assertEqual(report['user_policy'], 'stock-hsum')
        self.assertTrue(report['lockscreen_override_stripped'])
        self.assertTrue(report['ksu_stripped'])
        self.assertTrue(report['wallpaper_stripped'])
        self.assertTrue(report['fbe_enabled'])
        self.assertTrue(report['multiuser_helpers_synced'])
        files = stock.cpio_module().entries(gzip.decompress(result))
        for gone in (
            *stock.LEGACY_SINGLE_USER_PATHS,
            stock.LOCKSCREEN_PATH,
            'bin/ksu-framework-boot',
            'bin/sq2-ksu-modules-boot',
            'etc/sq2-ksu/ksud',
            'etc/sq2-ksu-modules/20-sq2-game-opt.zip',
            'etc/DefaultWallpaperOverlayMica.apk',
        ):
            self.assertNotIn(gone, files)
            self.assertIn(gone, report['removed_entries'])
        self.assertEqual(files['init'], (0o100755, b'#!/bin/sh\necho keep-hardware\n' + stock.ANCHOR))
        self.assertEqual(files['lib/firmware/test'], (0o100644, b'untouched'))
        for rel in ('etc/fstab.sq2-native', 'etc/sq2-usb/storage.fstab'):
            self.assertIn('wait,latemount,fileencryption=aes-256-xts:aes-256-cts:v2', files[rel][1].decode())
        self.assertIn(b'pm install-existing --user "$user"', files['bin/touch-calibration-boot'][1])
        self.assertIn(b'sq2\\.calibration_autolaunch=1', files['bin/touch-calibration-boot'][1])
        self.assertNotIn(b'if false &&', files['bin/touch-calibration-boot'][1])

    def test_opt_in_wallpaper_still_strips_ksu_and_legacy_user_policy(self):
        base = parent()
        result, report = stock.integrate(base, digest(base), with_wallpaper=True)
        self.assertTrue(report['ksu_stripped'])
        self.assertFalse(report['wallpaper_stripped'])
        files = stock.cpio_module().entries(gzip.decompress(result))
        self.assertNotIn('etc/sq2-ksu/ksud', files)
        self.assertNotIn('bin/ksu-framework-boot', files)
        self.assertNotIn(b'ksu-framework-boot', files['init'][1])
        self.assertIn('etc/DefaultWallpaperOverlayMica.apk', files)
        self.assertNotIn('bin/apply-single-user', files)
        self.assertNotIn(stock.LOCKSCREEN_PATH, files)

    def test_reject_wrong_digest_and_missing_fstab(self):
        base = parent()
        with self.assertRaises(ValueError):
            stock.integrate(base, '0' * 64)
        no_fstab = parent(with_fstab=False)
        with self.assertRaisesRegex(ValueError, 'fstab'):
            stock.integrate(no_fstab, digest(no_fstab))
        # --disable-fbe skips the fstab requirement
        _, report = stock.integrate(no_fstab, digest(no_fstab), enable_fbe=False)
        self.assertFalse(report['fbe_enabled'])

    def test_enable_fstab_fbe_is_idempotent(self):
        fstab = b'/dev/block/by-name/userdata /data ext4 rw,nodev wait,latemount\n'
        once = stock.enable_fstab_fbe(fstab)
        self.assertEqual(once, stock.enable_fstab_fbe(once))
        self.assertIn(b'fileencryption=aes-256-xts:aes-256-cts:v2', once)

    def test_fresh_output_digest_and_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'parent.gz'
            output = Path(tmp) / 'clean.gz'
            data = parent()
            source.write_bytes(data)
            proc = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/build.py'), 'stock-user',
                 '--base', str(source), '--expected-base-sha256', digest(data),
                 '--output', str(output)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report, json.loads(output.with_suffix('.audit.json').read_text()))
            self.assertEqual(report['sha256'], digest(output.read_bytes()))
            self.assertTrue(report['ksu_stripped'])
            self.assertTrue(report['wallpaper_stripped'])
            self.assertTrue(report['fbe_enabled'])
            self.assertFalse(report['hardware_boot_tested'])
            with self.assertRaises(ValueError):
                stock.build(source, output, digest(data))


if __name__ == '__main__':
    unittest.main()
