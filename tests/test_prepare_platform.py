import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import prepare_platform as platform
import toolchains as tc


class PlatformTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.spec = {'repositories': [dict(id=name, commit='pinned') for name in platform.REPOS],
                     'downloads': [dict(id='quest2-v77-donor', third_party=True)]}

    def test_no_third_party_fetch_and_wrong_revision_rejected(self):
        with patch.object(platform, 'run', return_value='pinned') as run:
            pins = platform.acquire(self.root, self.spec, False)
            self.assertEqual(set(pins), set(platform.REPOS))
            self.assertEqual(run.call_count, 2)
        with patch.object(platform, 'run', return_value='wrong'):
            with self.assertRaisesRegex(ValueError, 'Wrong AOSP revision'):
                platform.acquire(self.root, self.spec, False)

    def test_bad_download_not_installed(self):
        self.spec['downloads'].append(dict(id=platform.CAMERA[0], file='camera', algorithm='SHA256',
                                           hash=hashlib.sha256(b'expected').hexdigest(), url='https://invalid'))
        def bad_download(*args):
            args[-2].write_bytes(b'corrupt')
        with patch.object(platform, 'run', side_effect=bad_download):
            with self.assertRaisesRegex(ValueError, 'Pinned input mismatch'):
                platform.acquire(self.root, self.spec, True)
        self.assertEqual(list((self.root/'downloads').iterdir()), [])

    def test_extract_only_named_libraries_and_remove_partition(self):
        class Builder:
            work = self.root
            def run(self, label, command):
                dest = Path(command[2].split('=', 1)[1])/'system/lib64'
                dest.mkdir(parents=True)
                for name in ('libbinder_ndk.so', 'unwanted.so'):
                    (dest/name).write_bytes(b'lib')
        with patch.object(platform, 'LIBS', ('libbinder_ndk',)):
            files = platform.libraries(Builder(), self.root)
        self.assertEqual(list(self.root.iterdir()), [files])
        self.assertEqual(list(files.rglob('*.so')), [files/'system_a/system/lib64/libbinder_ndk.so'])

    def test_discovery_uses_completed_workspace_and_respects_overrides(self):
        with patch.dict(os.environ, {'HOME': str(self.root)}, clear=True):
            root = tc.platform_root()
            root.mkdir(parents=True)
            self.assertNotIn(root, tc.binder_lib().parents)
            (root/'PLATFORM.json').write_text('{}')
            self.assertEqual(tc.binder_lib(), root/'platform/lib64/libbinder_ndk.so')
            self.assertEqual(tc.platform_path('SQ2_GUI_AIDL_DIR', 'native'), root/'platform/toolchains/native')
            os.environ['SQ2_BINDER_LIB'] = str(self.root/'custom.so')
            self.assertEqual(tc.binder_lib(), self.root/'custom.so')

    def test_hidl_current_matches_version_and_is_pinned(self):
        spec = json.loads((tc.ROOT/'configs/hybrid-dependencies.json').read_text())
        items = {item['id']: item for item in spec['downloads']}
        entry = items['hidl-input-current']
        self.assertEqual(entry['materialize']['destination'], 'hal/android/hidl/current.txt')
        self.assertEqual(entry['encoding'], 'base64')
        self.assertEqual(len(entry['hash']), 64)
        self.assertIn('android-12.0.0_r1/transport/', entry['url'])


if __name__ == '__main__':
    unittest.main()
