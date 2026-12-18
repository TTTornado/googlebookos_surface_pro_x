import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import doctor
import toolchains as tc


class DoctorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {'PATH': os.environ.get('PATH', ''), 'HOME': str(self.root)}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.parser = argparse.ArgumentParser()
        doctor.arguments(self.parser)

    def executable(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\necho fixture\n')
        path.chmod(0o755)

    def sdk(self, legacy=False):
        sdk = self.root/('legacy' if legacy else 'standard')
        platform = (sdk if legacy else sdk/'platforms')/'android-35'
        platform.mkdir(parents=True)
        (platform/'android.jar').touch()
        tools = sdk/('android-15' if legacy else 'build-tools/35.0.1')
        for name in tc.ANDROID['sdk_tools']:
            self.executable(tools/name)
        (tools/'source.properties').write_text('Pkg.Revision=35.0.1\n')
        return sdk, tools

    def test_sdk_layout_precedence_and_invalid_override(self):
        sdk, tools = self.sdk()
        old, old_tools = self.sdk(True)
        os.environ.update(ANDROID_HOME=str(sdk), SQ2_ANDROID_SDK=str(old))
        self.assertEqual(tc.find_sdk(), (old, 'SQ2_ANDROID_SDK'))
        self.assertEqual(tc.aidl(), old_tools/'aidl')
        self.assertEqual(tc.find_sdk(sdk), (sdk, 'cli'))
        self.assertEqual(tc.sdk_paths(sdk), (sdk/'platforms/android-35/android.jar', tools))
        self.assertEqual(tc.find_sdk(self.root/'missing')[0], self.root/'missing')
        args = self.parser.parse_args(['--android-sdk', str(sdk)])
        self.assertEqual(tc.build_environment(args)['SQ2_ANDROID_SDK'], str(sdk))

    def test_wrong_sdk_and_incomplete_newer_version(self):
        sdk, tools = self.sdk()
        (tools.parent/'35.0.2').mkdir()
        self.assertEqual(tc.sdk_paths(sdk)[1], tools)
        (tools/'source.properties').write_text('Pkg.Revision=34.0.0\n')
        (tools/'zipalign').unlink()
        self.assertIn('zipalign', tc.sdk_errors(tools))
        self.assertIn('Build Tools 35.x', tc.sdk_errors(tools))

    def test_side_by_side_ndk_is_pinned(self):
        sdk, _ = self.sdk()
        ndk = sdk/'ndk'/tc.ANDROID['ndk_revision']
        self.executable(tc.android_cc(ndk/tc.LLVM))
        self.executable(tc.ndk_compiler(ndk/tc.LLVM))
        (ndk/'source.properties').write_text('Pkg.Revision='+tc.ANDROID['ndk_revision'])
        self.assertEqual(tc.find_llvm(sdk=sdk), (ndk/tc.LLVM, 'sdk'))
        os.environ['ANDROID_NDK_HOME'] = str(self.root/'bad')
        self.assertEqual(tc.find_llvm(sdk=sdk)[1], 'ANDROID_NDK_HOME')
        self.assertEqual(tc.find_llvm(ndk, sdk=sdk), (ndk/tc.LLVM, 'cli'))
        args = self.parser.parse_args(['--android-ndk', str(ndk)])
        self.assertEqual(tc.build_environment(args)['ANDROID_NDK_HOME'], str(ndk))

    def test_compiler_order(self):
        os.environ['PATH'] = str(self.root/'bin')
        with patch.object(tc, 'LOCAL', self.root/'local'):
            self.assertIsNone(tc.cross_prefix())
            self.executable(tc.LOCAL/'bin/aarch64-linux-gnu-gcc')
            self.assertTrue(tc.cross_prefix().startswith(str(tc.LOCAL)))
            self.executable(self.root/'bin/aarch64-linux-gnu-gcc')
            self.assertEqual(tc.cross_prefix(), 'aarch64-linux-gnu-')
            os.environ['CROSS_COMPILE'] = 'custom-'
            self.assertEqual(tc.cross_prefix(), 'custom-')
            self.assertEqual(tc.cross_prefix('explicit-'), 'explicit-')

    def test_both_entries_read_only_and_json(self):
        reports = []
        for entry in (['doctor.py'], ['build.py', 'doctor']):
            result = subprocess.run([sys.executable, str(ROOT/'scripts'/entry[0]), *entry[1:],
                                     '--private-root', str(self.root/'inputs'), '--inputs', '--json'],
                                    cwd=self.root, text=True, capture_output=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            report = json.loads(result.stdout)
            self.assertNotIn('toolchains', report)
            self.assertFalse(report['build_verified'])
            self.assertIn('mica/MICA-RECOVERY.json', report['inputs']['missing'])
            self.assertNotIn('kernel-6.18/toolchain.tar.gz', report['inputs']['missing'])
            self.assertEqual(list(self.root.iterdir()), [])
            reports.append(report)
        self.assertEqual(*reports)

    def test_toolchains_only_wrong_ndk_and_missing_prefix(self):
        sdk, _ = self.sdk()
        ndk = self.root/'ndk'
        self.executable(tc.ndk_compiler(ndk/tc.LLVM))
        (ndk/'source.properties').write_text('Pkg.Revision=27.0.0')
        args = self.parser.parse_args(['--toolchains', '--android-sdk', str(sdk), '--android-ndk', str(ndk),
                                       '--cross-compile', 'missing-test-'])
        with patch.object(tc, 'version', return_value='fixture'):
            report = doctor.diagnose(args)
        self.assertNotIn('inputs', report)
        rows = {r['name']: r for r in report['toolchains']}
        self.assertEqual(rows['Android SDK']['status'], 'ok')
        self.assertEqual(rows['Android NDK']['status'], 'blocked')
        self.assertEqual(rows['kernel compiler']['status'], 'blocked')
        self.assertFalse(report['checks_passed'])

    def test_warnings_do_not_block(self):
        args = self.parser.parse_args(['--toolchains'])
        with patch.object(doctor, 'tools', return_value=[doctor.item('aux', False, optional=True)]):
            self.assertTrue(doctor.diagnose(args)['checks_passed'])

    def test_invalid_optional_manifest_is_reported(self):
        path = self.root/'surface-prepared/SURFACE-PREPARATION.json'
        path.parent.mkdir()
        path.write_text('{')
        rows = doctor.inventory(self.root/'build-inputs')
        self.assertEqual(next(r for r in rows if r['name'] == 'surface-prepared')['status'], 'invalid')

    def test_receipt_only_hashes_manifests(self):
        args = self.parser.parse_args(['--private-root', str(self.root)])
        (self.root/'RESOURCE-MANIFEST.json').write_bytes(b'{}')
        (self.root/'signing.keystore').write_bytes(b'fixture-secret')
        with patch.object(doctor, 'tools', return_value=[]):
            report = doctor.build_receipt(args, 'test-commit')
        self.assertEqual(list(report['private_manifest_sha256']), ['RESOURCE-MANIFEST.json'])
        self.assertEqual(report['source_commit'], 'test-commit')
        self.assertNotIn('fixture-secret', json.dumps(report))

    def test_platform_override_and_custom_input_root(self):
        args = self.parser.parse_args(['--private-root', str(self.root)])
        lib = self.root/'lte/libbinder_ndk.so'
        lib.parent.mkdir()
        lib.touch()
        self.assertEqual(tc.build_environment(args)['SQ2_BINDER_LIB'], str(lib))
        os.environ['SQ2_BINDER_LIB'] = str(self.root/'explicit.so')
        self.assertEqual(tc.binder_lib(self.root), self.root/'explicit.so')
