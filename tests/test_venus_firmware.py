import hashlib
import importlib
from pathlib import Path
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import venus_firmware as vf


class VenusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.profiles = {}
        self.files = {}
        for key, pin in vf.PROFILES.items():
            path = self.root/pin['source']
            path.parent.mkdir(parents=True, exist_ok=True)
            blob = bytearray(512)
            struct.pack_into('<16sHHIIIIIHHHHHH', blob, 0, b'\x7fELF\x01\x01\x01', 2,
                             40, 1, 0, 52, 0, 0, 52, 32, 5, 0, 0, 0)
            struct.pack_into('<8I', blob, 52, 0, 0, 0, 0, 212, 0, 0, 0)
            struct.pack_into('<8I', blob, 84, 0, 256, 0, 0, 5, 0, 0, 0)
            blob[256:261] = key.encode()
            blob.extend(b'QC_IMAGE_VERSION_STRING='+pin['version'].encode())
            self.files[key] = bytes(blob)
            path.write_bytes(blob)
            self.profiles[key] = dict(pin, bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest())

    def test_matches_only_one_image_and_rejects_cross_pairing(self):
        with patch.object(vf, 'PROFILES', self.profiles):
            for name, data in self.files.items():
                other = self.files['00079' if name == '00042' else '00042']
                metadata = vf.metadata(data)
                self.assertEqual(metadata, data[:212]+name.encode())
                sha = hashlib.sha256(data).digest()
                vf.verify_pair(data, metadata, sha)
                with self.assertRaisesRegex(ValueError, 'EFI metadata'):
                    vf.verify_pair(data, vf.metadata(other), sha)
                with self.assertRaisesRegex(ValueError, 'kernel module'):
                    vf.verify_pair(data, metadata, hashlib.sha256(other).digest())
                for wrong in (data[:-1], data[:-1]+b'!'):
                    with self.assertRaises(ValueError):
                        vf.identify(wrong)

    def test_staging_is_explicit_idempotent_and_does_not_overwrite(self):
        private = self.root/'staged'
        with patch.object(vf, 'PROFILES', self.profiles):
            vf.stage(self.root, private, '00079')
            vf.stage(self.root, private, '00079')
            with self.assertRaisesRegex(ValueError, 'differs'):
                vf.stage(self.root, private, '00042')
            self.assertEqual((private/vf.ESP_PATH).read_bytes(), self.files['00079'])
            (self.root/self.profiles['00079']['source']).write_bytes(self.files['00042'])
            with self.assertRaisesRegex(ValueError, 'Unexpected Venus'):
                vf.stage(self.root, private, '00079')

    def test_runtime_firmware_and_helper_must_agree(self):
        path = 'lib/firmware/qcom/venus-5.2/venus.mbn'
        helper = 'bin/video-decoder-lab-start'
        with patch.object(vf, 'PROFILES', self.profiles):
            bodies = {path:self.files['00042'], helper:self.profiles['00042']['sha256'].encode()+b'  /'+path.encode()}
            vf.bind_runtime(bodies, self.files['00079'])
            self.assertEqual(bodies[path], self.files['00079'])
            self.assertIn(self.profiles['00079']['sha256'].encode(), bodies[helper])
            bodies[path] = b'unknown'
            with self.assertRaises(ValueError):
                vf.bind_runtime(bodies, self.files['00079'])

    def test_current_and_archived_driver_select_exactly_one_pin(self):
        source = self.root/'sq2-venus-fw.c'
        for archived in (False, True):
            if archived:
                with tarfile.open(ROOT/'source-dependencies/kernel-6.18/external-sources.tar.gz') as tar:
                    source.write_bytes(tar.extractfile('external/venus/sq2-venus-fw.c').read())
            else:
                shutil.copyfile(ROOT/'probe/video'/source.name, source)
            for profile in vf.PROFILES.values():
                vf.configure_driver(self.root, profile)
                text = (self.root/'sq2-venus-version.h').read_text()
                self.assertIn(str(profile['bytes'])+'U', text)
                expected = ','.join(f'0x{x:02x}' for x in bytes.fromhex(profile['sha256']))
                self.assertIn('{'+expected+'}', text)
                self.assertEqual(source.read_text().count('SQ2_VENUS_SHA256'), 1)
        source.write_text('/* unrecognized */')
        with self.assertRaisesRegex(ValueError, 'Unknown Venus'):
            vf.configure_driver(self.root, vf.BASELINE)

    def test_local_protocol_evidence(self):
        inspect = importlib.import_module('inspect-sq2-video-firmware-protocol').inspect
        paths = [ROOT/'private'/pin['source'] for pin in vf.PROFILES.values()]
        if not all(p.is_file() for p in paths):
            self.skipTest('Both original firmware files are needed for the comparison')
        reports = [inspect(p) for p in paths]
        self.assertEqual(len(reports[0]['findings']), 6)
        self.assertNotEqual(reports[0]['firmware_sha256'], reports[1]['firmware_sha256'])
        for key, finding in reports[0]['findings'].items():
            self.assertEqual([e['words'] for e in finding['evidence']],
                             [e['words'] for e in reports[1]['findings'][key]['evidence']])


if __name__ == '__main__':
    unittest.main()
