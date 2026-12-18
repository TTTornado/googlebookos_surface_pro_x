"""Pin one matching Venus image for PAS9, kernel authentication and ESP staging."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT/'configs/venus-firmware.json').read_text())
PROFILES = CONFIG['profiles']
BASELINE = PROFILES[CONFIG['baseline']]
ESP_PATH = Path('kernel-6.18/firmware/qcom/venus-5.2/venus.mbn')


def identify(data):
    sha = hashlib.sha256(data).hexdigest()
    for profile in PROFILES.values():
        if (len(data) == profile['bytes'] and sha == profile['sha256'] and
                b'QC_IMAGE_VERSION_STRING='+profile['version'].encode() in data):
            return profile
    raise ValueError('Venus firmware does not match any pinned image')


def metadata(data):
    """Match qebspil's concatenation of nonempty PT_NULL segments."""
    identify(data)
    hdr = struct.unpack_from('<16sHHIIIIIHHHHHH', data)
    if hdr[0][:7] != b'\x7fELF\x01\x01\x01' or (hdr[2], hdr[5], hdr[9], hdr[10]) != (40, 52, 32, 5):
        raise ValueError('Unexpected Venus ELF layout')
    result = bytearray()
    for i in range(hdr[10]):
        kind, pos, _, _, size, _, _, _ = struct.unpack_from('<8I', data, hdr[5]+i*hdr[9])
        if pos+size > len(data):
            raise ValueError('Truncated Venus segment')
        if kind == 0:
            result.extend(data[pos:pos+size])
    if not 0 < len(result) <= 16384:
        raise ValueError('Invalid PAS9 metadata size')
    return bytes(result)


def configure_driver(directory, profile):
    """Bind only the copied module source to one hash, including the frozen 6.18 archive."""
    path = directory/'sq2-venus-fw.c'
    source = path.read_text()
    # The preserved archive has the original inline size and digest.
    if '#include "sq2-venus-version.h"' not in source:
        original = PROFILES['00042']
        old = bytes.fromhex(original['sha256'])
        literal = ',\n  '.join(','.join(f'0x{x:02x}' for x in row) for row in (old[:16], old[16:]))
        anchor = ' static const u8 expected[32] = {\n  '+literal+'\n };'
        size = f"fw->size != {original['bytes']} ||"
        if source.count(anchor) != 1 or source.count(size) != 1:
            raise ValueError('Unknown Venus firmware guard in '+str(path))
        source = '#include "sq2-venus-version.h"\n'+source.replace(anchor, ' static const u8 expected[32] = SQ2_VENUS_SHA256;')
        source = source.replace(size, 'fw->size != SQ2_VENUS_BYTES ||')
        path.write_text(source)
    if ('fw->size != SQ2_VENUS_BYTES ||' not in source
            or 'expected[32] = SQ2_VENUS_SHA256;' not in source):
        raise ValueError('Incomplete Venus firmware guard')
    octets = ','.join(f'0x{x:02x}' for x in bytes.fromhex(profile['sha256']))
    (directory/'sq2-venus-version.h').write_text(
        f"#define SQ2_VENUS_BYTES {profile['bytes']}U\n#define SQ2_VENUS_SHA256 {{{octets}}}\n")


def verify_efi(data, efi):
    profile = identify(data)
    if metadata(data) not in efi:
        raise ValueError('PAS9 EFI metadata does not match '+profile['version'])
    return profile


def verify_pair(data, efi, module):
    profile = verify_efi(data, efi)
    matches = [p for p in PROFILES.values() if bytes.fromhex(p['sha256']) in module]
    if matches != [profile]:
        raise ValueError('Venus kernel module does not match '+profile['version'])


def bind_runtime(bodies, data):
    # Some runtime inventories supply a second copy before the ESP is available.
    profile = identify(data)
    name = 'lib/firmware/qcom/venus-5.2/venus.mbn'
    if name in bodies:
        identify(bodies[name])
        bodies[name] = data
    helper = 'bin/video-decoder-lab-start'
    if helper in bodies:
        suffix = b'  /'+name.encode()
        for pin in PROFILES.values():
            bodies[helper] = bodies[helper].replace(pin['sha256'].encode()+suffix,
                                                    profile['sha256'].encode()+suffix)


def stage(inputs, private, name, download=False):
    profile = PROFILES[name]
    source = inputs/profile['source']
    if download and not source.exists():
        if 'url' not in profile:
            raise ValueError('Prepare the Microsoft recovery export first: '+str(source))
        from prepare_mica_ota_base import download_verified
        download_verified(profile['url'], source, profile['bytes'], profile['sha256'])
    data = source.read_bytes()
    if identify(data) != profile:
        raise ValueError('Unexpected Venus version for '+name)
    metadata(data)
    target = private/ESP_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() != data:
            raise ValueError('Existing Venus firmware differs. Select a fresh --private-root')
    else:
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            staged = Path(tmp)/target.name
            staged.write_bytes(data)
            staged.rename(target)
    return dict(version=profile['version'], sha256=profile['sha256'], firmware=str(target),
                baseline=profile == BASELINE)

