import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import mica_recovery
import prepare_camera as camera
import prepare_platform as platform


class CameraPreparationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.parser = argparse.ArgumentParser()
        camera.arguments(self.parser, self.root/'build-inputs')
        self.spec = json.loads((camera.tc.ROOT/'configs/hybrid-dependencies.json').read_text())
        self.items = {i['id']: i for i in self.spec['downloads']}

    def args(self, *options):
        return self.parser.parse_args(['--inputs', str(self.root), *options])

    def test_fetch_only_selects_pinned_ranges_without_platform_or_full_archive(self):
        with patch.object(camera, 'cached_download') as fetch:
            result = camera.prepare(self.args('--fetch-only'))
        self.assertEqual(list(result['verified']), ['quest2-v77-prefix', 'quest2-v77-vendor-range'])
        self.assertEqual([call.args[1]['id'] for call in fetch.call_args_list], list(camera.RANGES))
        for call in fetch.call_args_list:
            root, item, enabled = call.args
            self.assertEqual(root, self.root.resolve())
            self.assertTrue(enabled and item['third_party'])
            first, last = map(int, item['range'].split('-'))
            self.assertEqual(last-first+1, item['bytes'])
        self.assertFalse((self.root/'build-inputs').exists())

    def test_offline_never_fetches_or_accepts_a_full_zip_as_a_range(self):
        downloads = self.root/'downloads'
        downloads.mkdir()
        (downloads/self.items['quest2-v77-donor']['file']).write_bytes(b'zip')
        with patch.object(platform, 'run') as run:
            with self.assertRaises(FileNotFoundError):
                camera.prepare(self.args())
            (downloads/self.items[camera.RANGES[0]]['file']).write_bytes(b'wrong')
            with self.assertRaisesRegex(ValueError, 'Pinned input mismatch'):
                camera.prepare(self.args('--download'))
            run.assert_not_called()

    def test_range_download_is_bounded_and_corruption_is_never_published(self):
        item = self.items[camera.RANGES[0]]
        def download(*cmd):
            self.assertEqual(cmd[cmd.index('--range')+1], item['range'])
            self.assertEqual(cmd[cmd.index('--max-filesize')+1], str(item['bytes']))
            cmd[cmd.index('--output')+1].write_bytes(b'wrong')
        with patch.object(platform, 'run', side_effect=download):
            with self.assertRaisesRegex(ValueError, 'Pinned input mismatch'):
                platform.cached_download(self.root, item, True)
        self.assertEqual(list((self.root/'downloads').iterdir()), [])

    def test_refuses_existing_output_before_download(self):
        target = self.root/'build-inputs/camera'
        target.mkdir(parents=True)
        with patch.object(camera, 'cached_download') as fetch:
            with self.assertRaisesRegex(ValueError, 'already exists'):
                camera.prepare(self.args('--download'))
            fetch.assert_not_called()

    def test_stale_platform_or_changed_provider_is_rejected(self):
        receipt = self.root/'PLATFORM.json'
        provider = self.root/'platform/camera-provider'
        provider.parent.mkdir()
        provider.write_bytes(b'provider')
        data = dict(schema=1, mica=mica_recovery.recipe()[0]['build'], inputs=platform.platform_pins(self.spec),
                    outputs={'camera-provider': hashlib.sha256(provider.read_bytes()).hexdigest()})
        receipt.write_text(json.dumps(data))
        self.assertEqual(camera.check_platform(self.root, self.spec), hashlib.sha256(receipt.read_bytes()).hexdigest())
        provider.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            camera.check_platform(self.root, self.spec)
        data['inputs'].pop(platform.REPOS[0])
        receipt.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'pins changed'):
            camera.check_platform(self.root, self.spec)

    def test_wrong_vendor_is_rejected_before_extraction(self):
        image = self.root/'vendor.img'
        image.write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, 'display reference'):
            camera.extract_libraries(None, image, self.root/'vendor')


if __name__ == '__main__':
    unittest.main()
