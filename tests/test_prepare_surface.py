"""Host-only checks. Synthetic PE fixtures do not emulate firmware."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import full_image_sensors as sensors
import prepare_efi as efi
import prepare_firmware as fw
from tests.test_sq2_618_debug_entry import pe, OPTIONS


def signed_tcb(subsys=16, machine=0xaa64, signed=True):
    raw = bytearray(512)
    raw[:2] = b'MZ'
    struct.pack_into('<I', raw, 60, 128)
    raw[128:132] = b'PE\0\0'
    struct.pack_into('<H', raw, 132, machine)
    opt = 152
    struct.pack_into('<H', raw, opt, 0x20b)
    struct.pack_into('<H', raw, opt + 68, subsys)
    if signed:
        raw.extend(b'\x00' * 16)
        struct.pack_into('<II', raw, opt + 112 + 32, 512, 16)
    return bytes(raw)


class SurfaceInputs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.inputs = Path(d.name)
        self.private = self.inputs/'build-inputs'
        self.src = self.inputs/'el2'
        self.src.mkdir()
        self.files = efi.efi_inputs(self.private)
        self.files['tcblaunch.exe'].parent.mkdir(parents=True)
        self.files['tcblaunch.exe'].write_bytes(b'prepared')
        self.start = pe([efi.TARGET, r'\EFI\SQ1Default\el2launch.efi'])
        self.options = OPTIONS.replace('SQ2L618C', 'SQ2Nat').replace('mesa', 'qcom sq2.video.c2=experimental')
        self.launcher = pe(['\\EFI\\SQ2Nat\\'+n for n in
                            ('Image', 'android-el2.dtb', 'qebspilaa64.efi', 'tcblaunch.exe')]+[self.options])

    def pair(self):
        (self.src/efi.PAIR[0]).write_bytes(self.launcher)
        (self.src/efi.PAIR[1]).write_text(self.options+'\n')

    def test_pair_and_rescue(self):
        self.pair()
        with patch.object(efi, 'router', return_value=self.start):
            efi.prepare(self.private)
            efi.check_inputs(self.private)
            self.files['kernel-options.txt'].write_text('modified')
            with self.assertRaisesRegex(ValueError, 'replace'):
                efi.prepare(self.private)
        with self.assertRaises(ValueError):
            efi.check_inputs(self.private)

    def test_missing_pair_and_mismatches(self):
        with self.assertRaisesRegex(ValueError, 'Missing paired'):
            efi.prepare(self.private)
        self.pair()
        with patch.object(efi, 'router', return_value=self.start):
            (self.src/'tcblaunch.exe').write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'TCB differs'):
                efi.prepare(self.private)
            self.assertFalse(self.files['start.efi'].exists())
        with self.assertRaisesRegex(ValueError, 'Effective UTF-16'):
            efi.validate_pair(self.start, self.launcher, (self.options+' extra').encode())

    def test_paired_tcb_explicit_opt_in(self):
        self.pair()
        tcb = signed_tcb()
        (self.src/'tcblaunch.exe').write_bytes(tcb)
        with patch.object(efi, 'router', return_value=self.start):
            report = efi.prepare(self.private, use_paired_tcb=True)
            self.assertEqual(report['tcb_source'], 'paired-el2')
            self.assertFalse(report['tcb_matches_prepared'])
            self.assertEqual(report['tcb_sha256'], hashlib.sha256(tcb).hexdigest())
            self.assertEqual(efi.efi_inputs(self.private)['tcblaunch.exe'],
                             self.private/'kernel-6.18/EFI/SQ2Nat/tcblaunch.exe')
            efi.check_inputs(self.private)
            efi.prepare(self.private, use_paired_tcb=True)
            with self.assertRaisesRegex(ValueError, 'differing paired TCB'):
                efi.prepare(self.private)

    def test_paired_tcb_rejects_invalid_and_router_only(self):
        self.pair()
        with self.assertRaisesRegex(ValueError, 'router-only'):
            efi.prepare(self.private, router_only=True, use_paired_tcb=True)
        with self.assertRaisesRegex(ValueError, 'Missing paired TCB'):
            efi.prepare(self.private, use_paired_tcb=True)
        with patch.object(efi, 'router', return_value=self.start):
            (self.src/'tcblaunch.exe').write_bytes(signed_tcb(signed=False))
            with self.assertRaisesRegex(ValueError, 'signed AArch64'):
                efi.prepare(self.private, use_paired_tcb=True)
            (self.src/'tcblaunch.exe').write_bytes(signed_tcb(machine=0x8664))
            with self.assertRaisesRegex(ValueError, 'signed AArch64'):
                efi.prepare(self.private, use_paired_tcb=True)

    def test_surface_firmware_ownership(self):
        export = self.inputs/'surface-prepared'
        video = self.private/fw.venus.ESP_PATH
        video.parent.mkdir(parents=True)
        video.write_bytes(b'venus')
        hashes = {}
        payload = {sensors.FIRMWARE: b'slpi', 'qebspilaa64.efi': fw.WIFI.encode()}
        hashes[sensors.FIRMWARE] = {'sha256': hashlib.sha256(b'slpi').hexdigest()}
        bounds = {}
        for source, base, size in fw.IMAGES.values():
            name = fw.OEM+source
            path = export/'surface-assets'/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source.encode())
            hashes[name] = {'sha256': hashlib.sha256(source.encode()).hexdigest()}
            bounds[source.encode()] = (base, size)
        (export/'SURFACE-PREPARATION.json').write_text(json.dumps({'files': hashes}))
        profile = {'source': 'test', 'version': 'test', 'sha256': hashlib.sha256(b'venus').hexdigest()}
        with patch.object(fw.venus, 'identify', return_value=profile), patch.object(fw.venus, 'verify_efi'), \
                patch.object(sensors, 'load', return_value=payload), patch.object(fw, 'module') as dsp:
            dsp.return_value.inspect_mpss_elf.side_effect = bounds.__getitem__
            bounds[b'qcadsp8180.mbn'] = (0, 1)
            with self.assertRaisesRegex(ValueError, 'reserved memory'):
                fw.prepare(self.private, self.inputs)
            self.assertFalse((self.private/fw.BASE/'qcom/msft').exists())
            bounds[b'qcadsp8180.mbn'] = fw.IMAGES[fw.SQ2+'qcadsp8180.mbn'][1:]
            fw.prepare(self.private, self.inputs)
            fw.prepare(self.private, self.inputs)
            manifest = json.loads((self.private/'RESOURCE-MANIFEST.json').read_text())
            self.assertEqual(len(manifest['efi_external_firmware']), 5)
            wifi = self.private/fw.BASE/fw.WIFI
            self.assertEqual(wifi.read_bytes(), b'qcmpss8180_nm.mbn')
            wifi.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                fw.verify(self.private, manifest)
            with self.assertRaisesRegex(ValueError, 'SLPI'):
                fw.check_sensors(manifest, {sensors.FIRMWARE: b'other'})
