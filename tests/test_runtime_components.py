"""Runtime preparation must reject stale outputs and never create a signing identity."""
import hashlib
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import full_image_hygiene_runtime as hygiene
import full_image_radio as radio
import runtime_components as components
import runtime_display as display
import runtime_boot as boot
import prepare_runtime_base as base
import prepare_runtime_qti as qti
import toolchains


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()

    def test_missing_signer_never_generated(self):
        key = self.work/'absent'/'signing.keystore'
        with patch.dict(os.environ, {'SPX_ADVANCED_CONTROL_KEYSTORE': str(key)}, clear=True):
            for build in (hygiene.build_systemui_overlay, radio.build_radio_overlay):
                with self.assertRaisesRegex(FileNotFoundError, 'Existing signing'):
                    build(self.work/'result.apk')
            self.assertFalse(key.parent.exists())

    def test_pinned_ubuntu(self):
        packages = base.ubuntu_packages()
        self.assertIn('wireless-regdb', packages)
        for entry in packages.values():
            self.assertTrue(entry['url'].startswith('https://ports.ubuntu.com/ubuntu-ports/pool/'))
            self.assertEqual(Path(entry['url']).name, entry['file'])
            self.assertRegex(entry['sha256'], '^[a-f0-9]{64}$')

    def test_compiler_from_selected_llvm(self):
        compiler = self.work/'bin/aarch64-linux-android35-clang++'
        compiler.parent.mkdir()
        compiler.touch()
        with patch.object(toolchains, 'find_llvm', return_value=(self.work, 'explicit')):
            self.assertEqual(qti._ndk_bin(), compiler)

    def test_stale_or_incomplete_userspace(self):
        stage = self.work/'userspace'
        (stage/'bin').mkdir(parents=True)
        files = {'bin/busybox': b'busybox', 'bin/iptsd': b'iptsd'}
        for name, data in files.items():
            (stage/name).write_bytes(data)
        outputs = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
        receipt = stage/'STAGE.json'
        receipt.write_text(json.dumps(dict(stage='userspace', schema=1, outputs=outputs)))
        self.assertEqual(base.stage_userspace(self.work, self.work, 1)['outputs'], outputs)
        (stage/'bin/iptsd').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            base.stage_userspace(self.work, self.work, 1)
        (stage/'bin/iptsd').unlink()
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            components.verify_stage(self.work, 'userspace')

    def test_linux_dependencies(self):
        (self.work/'test').write_bytes(b'\x7fELF\x02\x01'+bytes(12)+b'\xb7\x00')
        with patch.object(base, '_needed_libs', return_value=['libmissing.so']), \
                patch.object(base, '_program_interp', return_value=''):
            with self.assertRaisesRegex(ValueError, 'libmissing.so'):
                components.verify_userspace(self.work, ['test'])
        with patch.object(base, '_program_interp', return_value='/lib/loader.so'):
            with self.assertRaisesRegex(ValueError, 'interpreter'):
                components.verify_userspace(self.work, ['test'])

    def test_escape_and_link(self):
        (self.work/'target').touch()
        folder = self.work/'stage'
        folder.mkdir()
        for name in ('../target', str(self.work/'target')):
            with self.assertRaises(ValueError):
                components.regular(folder, name)
        if os.name == 'posix':
            (folder/'link').symlink_to(self.work/'target')
            with self.assertRaises(ValueError):
                components.regular(folder, 'link')

    def test_source_omx_renderer_mode(self):
        import full_image_video as video
        header = b'\x7fELF\x02\x01'+bytes(12)+b'\xb7\x00'+bytes(44)
        def verify(mode):
            return video.verify_native_omx({video.OMX_SERVICE: header+mode})
        native = video.OMX_RENDERER_NATIVE
        self.assertEqual(verify(native)['requires_sw_renderer'], 0)
        for bad in (native[:-4]+b'\x01\0\0\0', native+native, native[:-1],
                    video.OMX_RENDERER_TAG+bytes(8)):
            with self.assertRaisesRegex(ValueError, 'renderer mode'):
                verify(bad)

    def test_boot_sources_and_handoff(self):
        files = boot.boot_files()
        mode, init = files['init']
        self.assertEqual(mode, 0o100755)
        self.assertIn(b'modprobe qcom_tsens ', init)
        self.assertNotIn(b'6.3.8-', init)
        self.assertNotIn(b'USB-serial', init)
        self.assertNotIn(b'lockscreen-framework-boot', init)
        self.assertNotIn('etc/shadow', files)
        for name, (mode, _, _) in boot.DEVICES.items():
            self.assertEqual(files[name], (mode, b''))
        self.assertIn(b'service vendor.keymint-default /vendor/bin/hw/android.hardware.security.keymint-service',
                      files['etc/googlebook-security/etc/init/sq2-software-keymint.rc'][1])
        self.assertIn('etc/googlebook-security/etc/vintf/manifest/android.hardware.gatekeeper-service.trusty.xml', files)
        steps = (b'apply-security-overlay >', b'quest2-hidl-stage >',
                 b'qti-system-display-stage >', b'usb-functions-stage >',
                 b'cp /etc/fstab.sq2-native ', b'exec native-handoff /newroot')
        self.assertTrue(all(init.count(step) == 1 for step in steps))
        offsets = [init.index(step) for step in steps]
        self.assertEqual(offsets, sorted(offsets))

    def test_service_order_and_missing_dhcp(self):
        files = boot.boot_files()
        for name in ('bin/busybox', 'bin/native-handoff', 'bin/rmtfs', 'bin/sq2-fsg-cache',
                     'etc/sq2-lte/sq2-rmnet-create', 'etc/sq2-hidl/quest2-omx-service',
                     'lib/firmware/qcom/sc8180x/sq2/ipa_fws.elf', 'lib/firmware/qcom/venus-5.2/venus.mbn'):
            files[name] = (0o100755, b'data')
        records = {name: ['070701', [0, mode]] for name, (mode, _) in files.items()}
        def check():
            boot.verify_services(records, lambda n: files[n][1])
        check()
        hook = records.pop('bin/dhcp-hook')
        with self.assertRaisesRegex(ValueError, 'dhcp-hook'):
            check()
        records['bin/dhcp-hook'] = hook
        files['init'] = (0o100755, files['init'][1].replace(b'lte-framework-boot >', b''))
        with self.assertRaisesRegex(ValueError, 'lte-framework-boot'):
            check()

    def test_rescue_dhcp_lease_events(self):
        hook = boot.boot_files()['bin/dhcp-hook'][1].decode()
        self.assertIn('/bin/dhcp-hook', (ROOT/'probe/rescue/spx-rescue-net').read_text())
        # Isolate all network commands and resolver writes.
        script = """ip() { echo ip "$@"; }
ifconfig() { echo ifconfig "$@"; }
interface=eth0
ip=192.0.2.8
subnet=255.255.255.0
router="192.0.2.1 192.0.2.2"
dns="192.0.2.53 192.0.2.54"
""" + hook.replace('/etc/resolv.conf', './resolv.conf')
        for event in ('bound', 'renew', 'deconfig'):
            calls = subprocess.check_output(['/bin/sh', '-c', script, 'hook', event], text=True,
                                            cwd=self.work, env={'PATH': '/nonexistent'})
            if event == 'deconfig':
                self.assertEqual(calls, 'ip addr flush dev eth0\n')
            else:
                self.assertEqual(calls, 'ifconfig eth0 192.0.2.8 netmask 255.255.255.0\n'
                                        'ip route replace default via 192.0.2.1 dev eth0\n')
                self.assertEqual((self.work/'resolv.conf').read_text(),
                                 'nameserver 192.0.2.53\nnameserver 192.0.2.54\n')

    def test_video_uses_kernel_index_and_omx(self):
        files = boot.boot_files()
        driver = files['bin/video-decoder-lab-start'][1]
        framework = files['bin/video-runtime-framework-boot'][1]
        self.assertNotIn(b'/etc/sq2-video-native', files['bin/el2-terminal-stage'][1])
        self.assertNotIn(b'sq2-c2-experimental', framework)
        for script, steps in (
            (driver, (b'modprobe videocc-sm8150', b'modprobe venus-core ', b'modprobe venus-dec',
                      b'modprobe sq2_hfi_overlay ', b'sys_error=0 core_state=1')),
            (framework, (b'sys.boot_completed', b'/bin/video-decoder-lab-start',
                         b'--print-capabilities-xml', b'ctl.start sq2-omx',
                         b'init.svc.sq2-omx', b'ctl.restart media'))):
            offsets = [script.index(step) for step in steps]
            self.assertEqual(offsets, sorted(offsets))
            self.assertIn(b'sq2.rescue=1', script)
            self.assertIn(b'sq2.video=0', script)

    def test_module_index_rejects_stale_dependencies_and_abi(self):
        elf = b'\x7fELF\x02\x01'+bytes(12)+b'\xb7\x00\0vermagic=6.18-test SMP\0'
        for name in ('a.ko', 'b.ko'):
            (self.work/name).write_bytes(elf)
        dep = self.work/'modules.dep'
        dep.write_text('a.ko: b.ko\nb.ko:\n')
        self.assertEqual(set(boot.module_index(self.work, '6.18-test')), {'a.ko', 'b.ko'})
        with self.assertRaisesRegex(ValueError, 'ABI mismatch'):
            boot.module_index(self.work, '6.18-old')
        for bad in ('a.ko:\n', 'a.ko: absent.ko\nb.ko:\n', 'a.ko:\nb.ko:\nb.ko:\n'):
            dep.write_text(bad)
            with self.assertRaisesRegex(ValueError, 'modules.dep'):
                boot.module_index(self.work, '6.18-test')

    def test_partial_base_is_not_a_full_image(self):
        from full_image import assemble_runtime
        runtime = self.work/'full-image-runtime'
        runtime.mkdir()
        (runtime/'BASE.json').write_text('{"complete_runtime": false}')
        with self.assertRaisesRegex(ValueError, 'Partial runtime-base'):
            assemble_runtime(self.work, self.work/'image')

    def test_display_contract(self):
        pack = display.pack
        pins = json.loads(display.PINS.read_text())
        self.assertEqual(set(pins[display.MICA]),
                         {*pack.REPLACEMENTS, *pack.CONTEXT_ADDITIONS, 'lib64/libqcodec2_utils.so'})
        self.assertEqual(len(pins[display.QUEST]), 7)
        data = b'service hwservicemanager /system_ext/bin/hwservicemanager\n    class core\n\nservice sq2-omx /vendor/bin/hw/omx\n'
        manager, support = pack.split_hidl({'etc/sq2-hidl/service.rc': data,
                                          'etc/sq2-hidl/framework-manifest.xml': b'xml',
                                          'etc/sq2-hidl/hwservicemanager': b'elf'})
        self.assertEqual(manager+b'\n\n'+support['video-services.rc'][1], data)
        self.assertEqual(support['original-video.rc'][1], data)
        with self.assertRaisesRegex(ValueError, 'Duplicate vendor'):
            display.extend_contexts(b'  key old\n', b'# comment\nkey new\n')

    def test_wrong_display_provider(self):
        groups = {'mesa-stage': {'libdrm.so': 'sha'}, 'sm8350-display': {}}
        pins = json.loads(display.PINS.read_text())
        with self.assertRaisesRegex(ValueError, 'libdrm differ'):
            display.verify_providers(groups, pins)
        groups['sm8350-display']['libdrm.so'] = 'sha'
        with self.assertRaisesRegex(ValueError, 'v77 display interface'):
            display.verify_providers(groups, pins)
        groups['sm8350-display'].update(pins[display.QUEST])
        display.verify_providers(groups, pins)

    def test_android_private_library_not_global(self):
        root = self.work/display.pack.PREFIX/'root'
        (root/'bin/hw').mkdir(parents=True)
        private = root/display.pack.PRIVATE_LIB
        private.mkdir(parents=True)
        hal = self.work/'etc/googlebook-security/lib64/wifi.so'
        hal.parent.mkdir(parents=True)
        elf = b'\x7fELF\x02\x01'+bytes(12)+b'\xb7\x00'
        hal.write_bytes(elf)
        (private/'libc++_shared.so').write_bytes(elf)
        with patch.object(base, '_needed_libs', return_value=['libc++_shared.so']):
            with self.assertRaisesRegex(ValueError, 'Missing Android libraries for wifi'):
                display.verify_dependencies(self.work, self.work)
            (hal.parent/'libc++_shared.so').write_bytes(elf)
            self.assertEqual(display.verify_dependencies(self.work, self.work), {'libc++_shared.so'})

    def test_assembly_and_tamper(self):
        stage = self.work/'userspace'
        (stage/'bin').mkdir(parents=True)
        (stage/'bin/busybox').write_bytes(b'test')
        outputs = {'bin/busybox': hashlib.sha256(b'test').hexdigest()}
        (stage/'STAGE.json').write_text(json.dumps(dict(stage='userspace', schema=1, outputs=outputs)))
        fw = self.work/'firmware'
        fw.mkdir()
        (fw/'test.bin').write_bytes(b'test')
        (fw/'STAGE.json').write_text(json.dumps(dict(stage='firmware', schema=1,
                                                       files={'test.bin': outputs['bin/busybox']})))
        stages = {'userspace': 'bin/busybox', 'firmware': 'test.bin'}
        with patch.object(components, 'STAGES', stages), \
                patch.object(components, 'verify_firmware', return_value={}), \
                patch.object(components, 'verify_userspace', return_value=[]), \
                patch.object(components, 'verify_overlays', return_value='test'):
            report = components.assemble(self.work, self.work)
            self.assertFalse(report['complete_runtime'])
            root = Path(report['base'])
            records = json.loads((root/'records.json').read_text())
            self.assertEqual(records['bin/busybox'][1][1], 0o100755)
            self.assertEqual(records['bin'][1][1], 0o040755)
            self.assertNotIn('init', records)
            self.assertEqual(report, components.assemble(self.work, self.work))
            (root/'files/bin/busybox').write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'Modified'):
                components.assemble(self.work, self.work)
