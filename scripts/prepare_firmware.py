"""Prepare the Surface DSP firmware tree for the ESP. SLPI stays in the sensor bundle."""
import hashlib
import json
from pathlib import Path
import tempfile

from disk_image import module
import venus_firmware as venus

BASE = Path('kernel-6.18/firmware')
VENUS = venus.ESP_PATH.relative_to(BASE).as_posix()
OEM = 'firmware/qcom/msft/surface/pro-x/'
SQ2 = 'qcom/msft/surface/pro-x-sq2/'
WIFI = 'qcom/msft/surface/pro-x-cas/qcmpss8180.mbn'
# Source filename, load base and reserved bytes for the SC8180X DSPs.
IMAGES = {
    SQ2+'qcadsp8180.mbn': ('qcadsp8180.mbn', 0x8be00000, 0x1c00000),
    SQ2+'qccdsp8180.mbn': ('qccdsp8180.mbn', 0x96c00000, 0x800000),
    SQ2+'qcmpss8180.mbn': ('qcmpss8180.mbn', 0x8d800000, 0x9600000),
    WIFI: ('qcmpss8180_nm.mbn', 0x8d800000, 0x3000000),
}
NAMES = sorted([*IMAGES, VENUS])


def verify(private, manifest):
    if manifest.get('efi_external_firmware') != NAMES:
        raise ValueError('Incomplete or unexpected Surface ESP firmware list')
    for name in NAMES:
        data = (private/BASE/name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest['surface_dsp'][name]['sha256']:
            raise ValueError('Firmware checksum mismatch: '+name)
    venus.identify((private/venus.ESP_PATH).read_bytes())


def check_sensors(manifest, sensors):
    from full_image_sensors import FIRMWARE
    if hashlib.sha256(sensors[FIRMWARE]).hexdigest() != manifest['sensor_slpi_sha256']:
        raise ValueError('SLPI differs from the selected Surface export')
    if WIFI.encode() not in sensors['qebspilaa64.efi']:
        raise ValueError('Sensor EFI lacks the Wi-Fi MPSS path')


def prepare(private, inputs):
    root = private/BASE
    receipt = private/'RESOURCE-MANIFEST.json'
    prepared = inputs/'surface-prepared'
    export = json.loads((prepared/'SURFACE-PREPARATION.json').read_text(encoding='utf-8'))
    from full_image_sensors import FIRMWARE, load
    sensors = load(private/'sensors', source_build=True)
    video = (private/venus.ESP_PATH).read_bytes()
    profile = venus.identify(video)
    venus.verify_efi(video, sensors['qebspilaa64.efi'])
    dsp = module('surface_dsp', 'prepare-spx-wifi-mpss-fw.py')
    entries = {VENUS: {'source': profile['source'], 'sha256': profile['sha256']}}
    manifest = dict(schema=2, efi_external_firmware=NAMES, surface_dsp=entries,
                    sensor_slpi_sha256=export['files'][FIRMWARE]['sha256'])
    check_sensors(manifest, sensors)
    with tempfile.TemporaryDirectory(dir=private) as tmp:
        stage = Path(tmp)
        for name, (filename, base, size) in IMAGES.items():
            source = OEM+filename
            data = (prepared/'surface-assets'/source).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != export['files'].get(source, {}).get('sha256'):
                raise ValueError('Surface export checksum mismatch: '+source)
            addr, span = dsp.inspect_mpss_elf(data)
            if addr != base or not 0 < span <= size:
                raise ValueError('DSP outside reserved memory: '+source)
            entries[name] = dict(source='surface-prepared/surface-assets/'+source,
                                 sha256=digest, load_base=addr, span=span)
            path = stage/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if receipt.exists() or receipt.is_symlink():
            if receipt.is_symlink() or json.loads(receipt.read_text()) != manifest:
                raise ValueError('Existing firmware manifest differs. Use a fresh --private-root')
            verify(private, manifest)
        else:
            dest = root/'qcom/msft'
            if dest.exists() or dest.is_symlink():
                raise ValueError('Refusing to overwrite '+str(dest))
            staged = stage/receipt.name
            staged.write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
            (stage/'qcom/msft').rename(dest)
            staged.rename(receipt)
    return {'manifest': str(receipt), 'firmware': NAMES, 'slpi': 'sensors', 'venus': profile['version']}
