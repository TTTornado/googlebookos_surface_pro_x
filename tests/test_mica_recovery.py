import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import mica_recovery as mica
import hybrid_bootstrap


def record(path):
    return {'bytes': path.stat().st_size, 'sha256': mica.sha256_file(path), 'path': str(path)}


class MicaRecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root/'recovery.zip'
        self.archive.write_bytes(b'fixture')
        self.out = self.root/'mica'
        source = dict(build='fixture', zip_bytes=7, zip_sha256=mica.sha256_file(self.archive),
                      raw_sha256='raw', url='https://example.invalid/')
        self.parts = {n: dict(bytes=len(n), sha256=hashlib.sha256(n.encode()).hexdigest())
                      for n in ('system', 'vendor')}
        for mock in (patch.object(mica, 'recipe', return_value=(source, self.parts)),
                     patch.object(hybrid_bootstrap, 'extract_mica_recovery', self.extract),
                     patch.object(mica, 'extract_android_inputs', self.framework)):
            mock.start()
            self.addCleanup(mock.stop)

    def extract(self, archive, raw, slices):
        slices.mkdir(parents=True)
        results = {}
        for n in self.parts:
            path = slices/(n+'_a.img')
            path.write_bytes(n.encode())
            results[n+'_a'] = record(path)
        return results

    def framework(self, system, vendor, dest):
        self.assertEqual(system.read_bytes(), b'system')
        self.assertEqual(vendor.read_bytes(), b'vendor')
        dest.mkdir()
        for n in mica.ANDROID_FILES:
            (dest/n).write_bytes(n.encode())
        return {n: record(dest/n) for n in mica.ANDROID_FILES}

    def test_relocatable_and_fresh(self):
        mica.prepare(self.archive, self.out)
        with self.assertRaisesRegex(ValueError, 'fresh'):
            mica.prepare(self.archive, self.out)
        moved = self.root/'another'
        self.out.rename(moved)
        self.assertEqual(mica.validate(moved, verify_slices=True)['build'], 'fixture')
        for manifest in moved.rglob('*.json'):
            self.assertNotIn(str(self.root), manifest.read_text())

    def test_prepare_base_offline_repeat_and_conflicting_bootloader(self):
        downloads = self.root/'downloads'
        downloads.mkdir()
        self.archive.rename(downloads/'mica-recovery.zip')
        spec = json.loads((ROOT/'configs/hybrid-dependencies.json').read_text())
        for item in spec['downloads']:
            if item['id'].startswith('grub-'):
                p = downloads/item['file']
                p.write_bytes(item['id'].encode())
                item['hash'] = mica.sha256_file(p)
        (self.root/'configs').mkdir()
        (self.root/'configs/hybrid-dependencies.json').write_text(json.dumps(spec))
        private = self.root/'inputs'
        with patch.object(mica, 'ROOT', self.root), patch('full_image_boot_source.build_grub', return_value=b'efi'):
            result = mica.prepare_base(downloads, private)
            self.assertFalse(result['image_built'])
            self.assertEqual(result, mica.prepare_base(downloads, private))
            path = Path(result['bootloader'])
            path.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'replace'):
                mica.prepare_base(downloads, private)
            self.assertEqual(path.read_bytes(), b'other')

    def test_default_efi_sources_are_not_duplicated(self):
        from full_image_boot_source import efi_inputs
        public = efi_inputs(self.root/'inputs')
        self.assertNotIn('qebspilaa64.efi', public)
        self.assertEqual(public['tcblaunch.exe'], self.root/'surface-prepared/surface-assets/EFI/SQ2Nat/tcblaunch.exe')
        legacy = efi_inputs(self.root/'inputs', legacy=True, sensors=False)
        self.assertEqual(legacy['qebspilaa64.efi'].parent, legacy['tcblaunch.exe'].parent)

    def test_reject_modified_archive_without_replacing_it(self):
        self.archive.write_bytes(b'changed')
        with patch.object(mica, 'download_verified') as download:
            with self.assertRaisesRegex(ValueError, 'ZIP'):
                mica.prepare(self.archive, self.out, download=True)
            download.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_partition_mismatch_rolls_back_staging(self):
        self.parts['vendor']['sha256'] = 'bad'
        with self.assertRaisesRegex(ValueError, 'partition mismatch'):
            mica.prepare(self.archive, self.out)
        self.assertEqual(list(self.root.iterdir()), [self.archive])

    def test_corrupt_jar_rejected(self):
        mica.prepare(self.archive, self.out)
        (self.out/'android/services.jar').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'services.jar'):
            mica.validate(self.out)

    def test_corrupt_slice_rejected_even_if_size_matches(self):
        mica.prepare(self.archive, self.out)
        (self.out/'slices/system_a.img').write_bytes(b'xxxxxx')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            mica.validate(self.out, verify_slices=True)


class PublicMicaIntegrationTests(unittest.TestCase):
    def test_real_recovery_when_prepared(self):
        root = ROOT/'private/build-inputs/mica'
        if not (root/mica.MANIFEST).exists():
            self.skipTest('Prepare public Mica recovery first')
        from disk_image import compact_super_slices_from_dir, plan_minimal_layout
        metadata = mica.validate(root, verify_slices=True)
        chain = json.loads(mica.DEFAULT_CHAIN.read_text())
        self.assertEqual(metadata['build'], chain['base']['build'])
        size, plan, entries = compact_super_slices_from_dir(root/'slices')
        self.assertEqual([item[0] for item in plan], [n+'_a' for n in chain['dynamic_partitions']])
        self.assertEqual(len(entries.splitlines()), 6)
        self.assertEqual(len(plan_minimal_layout(max(size, 4096 << 20))), 5)
