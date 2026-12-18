import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import full_image_sensors as sensors
import prepare_sensors as prep


class SensorInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_source_bundle_and_reuse_boundary(self):
        elf = b'\x7fELF\x02\x01'+bytes(12)+b'\xb7\0'
        apk = io.BytesIO()
        with zipfile.ZipFile(apk, 'w') as z:
            for name in ('AndroidManifest.xml', 'resources.arsc'):
                z.writestr(name, b'test')
        cal = bytes(1476)
        files = {'sensors.spx.so': elf, 'hexagonrpcd': elf, 'spx-sensors-overlay.apk': apk.getvalue(),
                 sensors.FIRMWARE: b'firmware', 'qebspilaa64.efi': b'MZ'+bytes(58)+b'@\0\0\0PE\0\0\x64\xaa',
                 'spx-tcs3430-golden.bin': cal+(zlib.crc32(cal)^0xffffffff).to_bytes(4, 'little')}
        files.update({n: b'{}' for n in sensors.model_configs()})
        for name, data in files.items():
            path = self.root/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        manifest = {'schema': 2, 'modules_require_source_build': True,
                    'sha256': {n: hashlib.sha256(v).hexdigest() for n, v in files.items()}}
        receipt = self.root/'sensors-bundle.json'
        receipt.write_text(json.dumps(manifest))
        self.assertEqual(sensors.load(self.root, source_build=True), files)
        with self.assertRaisesRegex(ValueError, 'source kernel'):
            sensors.load(self.root)
        for extra in ['modules/fastrpc.ko', 'config/personal.json']:
            manifest['sha256'][extra] = 'invalid'
            receipt.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, 'Unexpected'):
                sensors.load(self.root, source_build=True)
            del manifest['sha256'][extra]
        manifest['modules_require_source_build'] = False
        receipt.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError, 'source kernel'):
            sensors.load(self.root, source_build=True)

    def test_oem_receipt_and_calibration(self):
        assets = self.root/'surface-assets'
        report = {'sensor_oem_ready': True, 'files': {}}
        calibration = 'sensors/spx-tcs3430-golden.bin'
        for name in [sensors.FIRMWARE, calibration, *('sensors/'+n for n in sensors.model_configs())]:
            (assets/name).parent.mkdir(parents=True, exist_ok=True)
            (assets/name).write_bytes(b'test')
            report['files'][name] = {'sha256': hashlib.sha256(b'test').hexdigest()}
        (self.root/'SURFACE-PREPARATION.json').write_text(json.dumps(report))
        self.assertEqual(prep.check_oem(self.root), assets)
        (assets/calibration).write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            prep.check_oem(self.root)

    def test_missing_key_never_generated(self):
        key = self.root/'missing.keystore'
        result = subprocess.run([sys.executable, ROOT/'scripts/build-spx-sensor-overlay.py',
                                 self.root/'overlay', '--keystore', key], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Existing overlay signing key required', result.stderr)
        self.assertFalse(key.exists())
        self.assertFalse((self.root/'overlay').exists())
