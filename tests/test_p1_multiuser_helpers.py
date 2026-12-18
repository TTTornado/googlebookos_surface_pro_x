from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import full_image as fi
import full_image_anonymous as fia
import importlib.util

_SPEC = importlib.util.spec_from_file_location('build_lts', str(ROOT / 'scripts/build-lts.py'))
build_lts = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build_lts)


class P1MultiuserHelpersTests(unittest.TestCase):
    def test_touch_calibration_guards_oobe_cmdline_and_installs_for_switched_user(self):
        src = (ROOT / 'probe/test2/touch-calibration-boot').read_text(encoding='utf-8')
        self.assertIn('pm path --user "$user" "$pkg"', src)
        self.assertIn('pm install-existing --user "$user" "$pkg"', src)
        self.assertIn("grep -qw 'sq2\\.calibration_autolaunch=1' /proc/cmdline", src)
        self.assertIn('if [ "$_prov" = 1 ] && [ "$_setup" = 1 ]; then', src)
        self.assertIn('if [ "$_oobe_ready" = 1 ] && is_admin_user "$user" && is_foreground_user "$user"; then', src)
        self.assertIn('is_admin_user "$user"', src)

    def test_is_admin_user_enforces_flag_admin_across_helpers(self):
        for rel in (
            'probe/test2/touch-calibration-boot',
            'probe/test2/spx-advanced-control-boot',
            'probe/ota/spx-ota-boot',
        ):
            src = (ROOT / rel).read_text(encoding='utf-8')
            m_fn = re.search(r'is_admin_user\(\) \{.*?\n\}', src, re.S)
            self.assertIsNotNone(m_fn, f'Missing is_admin_user in {rel}')
            script = """
android() {
    [ "$*" = "cmd user list" ] || return 1
    echo "$users"
    return "$status"
}
users=$2
status=$3
""" + m_fn.group(0) + '\nis_admin_user "$1"\n'
            for user, rows, status, allowed in (
                ('0', 'UserInfo{0:System:11} running', 0, False),
                ('10', 'UserInfo{10:Owner:400} running', 0, False),
                ('12', 'Users:\n\tUserInfo{12:A:B:41A} running', 0, True),
                ('10', 'UserInfo{10:Owner:402}', 1, False),
                ('10', '', 0, False),
                ('10', 'UserInfo{10:Owner:zz2}', 0, False),
                ('10', 'UserInfo{10:Owner:123456782}', 0, False),
                ('10', 'UserInfo{10:A:402}\nUserInfo{10:B:402}', 0, False),
                ('1', 'UserInfo{10:Owner:402}', 0, False),
                ('x', 'UserInfo{x:Owner:402}', 0, False),
            ):
                with self.subTest(helper=rel, user=user, rows=rows, status=status):
                    res = subprocess.run(['sh', '-c', script, 'test', user, rows, str(status)],
                                         text=True, capture_output=True)
                    self.assertEqual(res.returncode, 0 if allowed else 1, res.stderr)

    def test_personal_vulkan_is_scoped_to_the_foreground_user(self):
        src = (ROOT / 'probe/test2/spx-advanced-control-boot').read_text()
        functions = ('validate_nonce', 'validate_user', 'validate_pkg', 'validate_driver',
                     'validate_bool', 'is_foreground_user', 'is_admin_user', 'handle_request')
        script = '\n'.join(re.search(r'^' + name + r'\(\) \{.*?^\}', src, re.M | re.S).group()
                           for name in functions)
        script += """
TMP_REQ=$PWD/tmp
current=$1
flags=$2
android() {
    case "$*" in
        'cmd activity get-current-user') echo "$current" ;;
        'cmd user list') echo "UserInfo{12:Test:$flags}" ;;
        setprop*|am*) echo "$*" >> writes ;;
        getprop*) echo turnip ;;
        *) return 1 ;;
    esac
}
publish_state() { :; }
send_reply() { echo "$3 $4"; }
handle_request "$PWD" 12
"""
        for cmd, arg, current, flags, expected in (
            ('refresh', '', '12', '400', 'OK'),
            ('set-app-vulkan', '12', '12', '400', 'OK'),
            ('set-app-vulkan', '10', '12', '400', 'ERROR invalid_arguments'),
            ('set-app-vulkan', '12', '10', '400', 'ERROR user_changed'),
            ('set-default-vulkan', 'turnip', '12', '400', 'ERROR admin_only'),
            ('set-default-vulkan', 'turnip', '10', '402', 'ERROR user_changed'),
        ):
            with self.subTest(cmd=cmd, arg=arg, current=current), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                (root / 'request').write_text(f'{cmd}\nnonce\n{arg}\ncom.example.player\nturnip\n1\n')
                res = subprocess.run(['sh', '-c', script, 'test', current, flags], cwd=root,
                                     text=True, capture_output=True, check=True)
                self.assertEqual(res.stdout.strip(), expected, res.stderr)
                if expected == 'OK' and cmd == 'set-app-vulkan':
                    self.assertEqual((root / 'writes').read_text().splitlines(), [
                        'setprop persist.sq2.vulkan.app.12.com.example.player turnip',
                        'am force-stop --user 12 com.example.player',
                    ])
                else:
                    self.assertFalse((root / 'writes').exists())

    def test_ota_boot_uses_active_user_and_preserves_googlebook_grub(self):
        src = (ROOT / 'probe/ota/spx-ota-boot').read_text(encoding='utf-8')
        self.assertIn('cmd package query-activities --user "$_u" --brief -a android.settings.SYSTEM_UPDATE_SETTINGS', src)
        self.assertIn('spx-googlebook', src)
        stage_src = (ROOT / 'probe/ota/spx-ota-stage').read_text(encoding='utf-8')
        self.assertIn('spx-googlebook', stage_src)

        with tempfile.TemporaryDirectory() as td:
            esp = Path(td) / 'esp'
            (esp / 'EFI/BOOT').mkdir(parents=True)
            cfg = esp / 'EFI/BOOT/grub.cfg'
            original = (
                "set timeout=5\n"
                "set default=spx-googlebook\n\n"
                "menuentry 'Surface Pro X Linux 6.18 - Googlebook OS' --id spx-googlebook {\n"
                " chainloader /EFI/SQ2Nat/start.efi\n"
                "}\n"
            )
            cfg.write_text(original, encoding='utf-8')
            m_boot = re.search(r'ensure_grub_boots_sq2nat\(\) \{.*?\n\}', src, re.S)
            m_claim = re.search(r'claim_system_update_intent\(\) \{.*?\n\}', src, re.S)
            self.assertIsNotNone(m_boot)
            self.assertIsNotNone(m_claim)
            calls_log = Path(td) / 'calls.log'
            script = (
                "set -eu\n"
                "PKG='org.surface.advancedcontrol'\n"
                "UPDATE_COMPONENT=\"$PKG/.SystemUpdateActivity\"\n"
                "write_standard_grub_cfg() { echo REPLACED > \"$1\"; }\n"
                f"LOG='{calls_log.as_posix()}'\n"
                'android() {\n'
                '  printf "%s\\n" "$*" >> "$LOG"\n'
                '  if [ "$1" = "cmd" ] && [ "$2" = "package" ] && [ "$3" = "query-activities" ]; then\n'
                '    printf "org.surface.advancedcontrol/.SystemUpdateActivity\\n"\n'
                '    printf "com.google.android.gms/.update.SystemUpdateActivity\\n"\n'
                '  fi\n'
                '  return 0\n'
                '}\n'
                + m_boot.group(0) + "\n"
                + m_claim.group(0) + "\n"
                f'ensure_grub_boots_sq2nat "{esp.as_posix()}"\n'
                'claim_system_update_intent 11\n'
            )
            res = subprocess.run(['sh'], input=script, text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(cfg.read_text(encoding='utf-8'), original)
            calls = calls_log.read_text(encoding='utf-8').splitlines()
            self.assertIn('pm enable --user 11 org.surface.advancedcontrol/.SystemUpdateActivity', calls)
            self.assertIn('cmd package query-activities --user 11 --brief -a android.settings.SYSTEM_UPDATE_SETTINGS', calls)
            self.assertIn('pm disable --user 11 com.google.android.gms/.update.SystemUpdateActivity', calls)

    def test_full_image_and_stock_user_cli_default_to_clean_stock_and_reject_with_ksu(self):
        parser = build_lts.build_parser()
        default_args = parser.parse_args(['full-image', '--output', 'out/tmp-test'])
        self.assertEqual(default_args.operation, 'full-image')
        self.assertFalse(default_args.with_custom_wallpaper)
        self.assertFalse(default_args.disable_fbe)

        with self.assertRaises(SystemExit):
            parser.parse_args(['full-image', '--with-ksu', '--output', 'out/tmp-test'])

        opt_args = parser.parse_args([
            'full-image',
            '--with-custom-wallpaper',
            '--disable-fbe',
            '--output', 'out/tmp-test',
        ])
        self.assertTrue(opt_args.with_custom_wallpaper)
        self.assertTrue(opt_args.disable_fbe)

        with self.assertRaises(SystemExit):
            parser.parse_args([
                'stock-user',
                '--with-ksu',
                '--base', 'base.cpio.gz',
                '--expected-base-sha256', '0' * 64,
                '--output', 'out.cpio.gz',
            ])

        stock_args = parser.parse_args([
            'stock-user',
            '--base', 'base.cpio.gz',
            '--expected-base-sha256', '0' * 64,
            '--output', 'out.cpio.gz',
        ])
        self.assertFalse(stock_args.with_wallpaper)
        self.assertFalse(stock_args.disable_fbe)
        self.assertFalse(stock_args.no_sync_helpers)

    def test_anonymous_clears_identity_and_preserves_setup(self):
        bodies = {
            'init': b'#!/bin/sh\nexec native-handoff /newroot\n',
            'etc/shadow': b'root:hash:0::::::\n',
            'etc/wpa_supplicant.conf': b'network={psk="secret"}\n',
            'bin/skip-google-setup': b'old',
        }
        records = {n: fi.new_record(0o100644) for n in bodies}
        report = fia.apply(records, bodies, fi.new_record)
        self.assertTrue(report['first_setup_preserved'])
        self.assertFalse(report['first_setup_skipped'])
        self.assertNotIn('bin/surface-first-boot', bodies)
        self.assertNotIn('bin/skip-google-setup', bodies)
        self.assertNotIn(b'secret', b''.join(bodies.values()))

    def test_assemble_runtime_defaults_to_clean_stock_hsum_and_fbe(self):
        import gzip
        import json
        from unittest import mock
        import stock_user_payload as su

        cpio = su.cpio_module()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            private = root / 'private'
            files = private / 'full-image-runtime/files'
            files.mkdir(parents=True)
            init_bytes = (
                b'#!/bin/busybox sh\n'
                b'apply-single-user /newroot || fail single-user-policy\n'
                b'timeout 330 user0-home-boot > /logs/user0-home.txt 2>&1 &\n'
                b'    lockscreen-framework-boot > /logs/lockscreen-framework-boot.txt 2>&1 &\n'
                b'    ksu-framework-boot > /logs/ksu-framework-boot.txt 2>&1 &\n'
                b'mount --bind /etc/DefaultWallpaperOverlayMica.apk /newroot/system_ext/overlay/DefaultWallpaperOverlayMica.apk || fail default-wallpaper\n'
                + fi.ANCHOR
            )
            fixture = {
                'init': (0o100755, init_bytes),
                'bin/apply-single-user': (0o100755, b'#!/bin/sh\n'),
                'bin/lockscreen-framework-boot': (0o100755, b'#!/bin/sh\n'),
                'bin/ksu-framework-boot': (0o100755, b'#!/bin/sh\n'),
                'etc/DefaultWallpaperOverlayMica.apk': (0o100644, b'wall'),
                'etc/fstab.sq2-native': (0o100644, b'/dev/block/by-name/userdata /data ext4 rw wait,latemount\n'),
                'bin/dropbear': (0o100755, b'ELF'),
                'bin/start-ssh': (0o100755, b'#!/bin/sh\n'),
                'etc/shadow': (0o100600, b'root:!:0:0:99999:7:::\n'),
            }
            records = {}
            for rel, (mode, body) in fixture.items():
                p = files / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(body)
                records[rel] = fi.new_record(mode)
            (private / 'full-image-runtime/records.json').write_text(json.dumps(records))
            out_cpio = root / 'out.cpio.gz'

            touch_stub = type('T', (), {'build': staticmethod(lambda *_: ({'etc/sq2-touch-calibration/wizard.apk': (0o100644, b'apk')}, {}))})()
            primary_stub = type('P', (), {'install': staticmethod(lambda *_: None)})()

            def mod_selector(orig):
                def _sel(tag, fname):
                    if tag == 'full_image_touch':
                        return touch_stub
                    if tag == 'primary_audio':
                        return primary_stub
                    return orig(tag, fname)
                return _sel

            with (
                mock.patch.object(fi, 'module', side_effect=mod_selector(fi.module)),
                mock.patch.object(fi, 'install_irq_balance'),
                mock.patch.object(fi, 'install_power_tune'),
                mock.patch.object(fi, 'install_display_compat'),
                mock.patch.object(fi, 'install_powerhint'),
                mock.patch.object(fi, 'install_event_watchers'),
                mock.patch.object(fi, 'install_userdata_growth'),
                mock.patch('full_image_rescue.install'),
                mock.patch('full_image_ota.install'),
                mock.patch('full_image_video.install_p010_stage'),
                mock.patch('runtime_boot_policy.apply'),
                mock.patch('full_image_advanced_control.install'),
            ):
                fi.assemble_runtime(private, out_cpio, graphics=None, anonymous=True)
            entries = cpio.entries(gzip.decompress(out_cpio.read_bytes()))
            for gone in ('bin/apply-single-user', 'bin/lockscreen-framework-boot', 'bin/ksu-framework-boot', 'etc/DefaultWallpaperOverlayMica.apk'):
                self.assertNotIn(gone, entries)
            self.assertIn('fileencryption=aes-256-xts:aes-256-cts:v2', entries['etc/fstab.sq2-native'][1].decode())
            init_txt = entries['init'][1].decode()
            for forbidden in ('apply-single-user', 'user0-home-boot', 'lockscreen-framework-boot', 'ksu-framework-boot', 'DefaultWallpaperOverlayMica'):
                self.assertNotIn(forbidden, init_txt)


if __name__ == '__main__':
    unittest.main()
