#!/usr/bin/env python3
"""Stage 2A runtime builders: Mica extraction, Cuttlefish payloads, SELinux policy, clean firmware, and ARM64 userspace."""
import configparser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'scripts') not in sys.path:
    sys.path.insert(0, str(ROOT / 'scripts'))

from prepare_runtime import EXTRA_DOWNLOADS, _curl_bin, _network_env, digest, verify_download

MICA_STAGEFRIGHT_SHA256 = '77292e864dc21717d1946778a9df5e2e77db5005ba763bbb84f7e10a4c62992c'
AUDIO_HAL_STOCK_SHA256 = 'fd219b1058eccc701de685cf59d6578e887c11182d877bb4e6c3a78bfd73e279'
TINYALSA_URL = 'https://github.com/tinyalsa/tinyalsa/archive/refs/tags/v2.0.0.tar.gz'
TINYALSA_FILE = 'tinyalsa-v2.0.0.tar.gz'
TINYALSA_SHA256 = '573ae0b2d3480851c1d2a12503ead2beea27f92d44ed47b74b553ba947994ef1'

UBUNTU_LOCK = ROOT / 'configs/runtime-ubuntu-arm64.json'


def ubuntu_packages():
    return json.loads(UBUNTU_LOCK.read_text(encoding='utf-8'))['packages']


AUDIO_XML_NAMES = (
    'audio_effects.xml', 'audio_effects_config.xml', 'audio_policy_configuration.xml',
    'audio_policy_volumes.xml', 'bluetooth_with_le_audio_policy_configuration_7_0.xml',
    'default_volume_tables.xml', 'primary_audio_policy_configuration.xml',
    'r_submix_audio_policy_configuration.xml', 'surround_sound_configuration_5_0.xml',
    'usb_audio_policy_configuration.xml',
)

SEPOL_FIXER_C = r'''
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sepol/policydb/policydb.h>
#include <sepol/policydb/polcaps.h>
#include <sepol/policydb/ebitmap.h>
#include <sepol/policydb/context.h>

static int load_policy(const char *path, policydb_t *p) {
    FILE *fp = fopen(path, "rb");
    if (!fp) { perror("fopen input"); return -1; }
    if (policydb_init(p)) { fclose(fp); return -1; }
    struct policy_file pf;
    policy_file_init(&pf);
    pf.type = PF_USE_STDIO;
    pf.fp = fp;
    int rc = policydb_read(p, &pf, 0);
    fclose(fp);
    return rc;
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: %s IN_POLICY OUT_POLICY\n", argv[0]);
        return 2;
    }
    policydb_t p;
    if (load_policy(argv[1], &p) != 0) {
        fprintf(stderr, "policydb_read failed\n");
        return 1;
    }
    unsigned stripped = 0, deduped = 0;
    for (genfs_t *g = p.genfs; g != NULL; g = g->next) {
        ocontext_t **pp = &g->head;
        while (*pp != NULL) {
            ocontext_t *c = *pp;
            size_t n = c->u.name ? strlen(c->u.name) : 0;
            if (n > 1 && c->u.name[n - 1] == '*') {
                c->u.name[n - 1] = '\0';
                stripped++;
                int dup = 0;
                for (ocontext_t *q = g->head; q != c; q = q->next) {
                    if (q->u.name && strcmp(q->u.name, c->u.name) == 0 && q->v.sclass == c->v.sclass) {
                        dup = 1;
                        break;
                    }
                }
                if (dup) {
                    *pp = c->next;
                    free(c->u.name);
                    context_destroy(&c->context[0]);
                    context_destroy(&c->context[1]);
                    free(c);
                    deduped++;
                    continue;
                }
            }
            pp = &c->next;
        }
    }
    int had_cap = ebitmap_get_bit(&p.policycaps, POLICYDB_CAP_GENFS_SECLABEL_WILDCARD);
    if (ebitmap_set_bit(&p.policycaps, POLICYDB_CAP_GENFS_SECLABEL_WILDCARD, 0) != 0) {
        fprintf(stderr, "ebitmap_set_bit failed\n");
        policydb_destroy(&p);
        return 1;
    }
    FILE *out = fopen(argv[2], "wb");
    if (!out) { perror("fopen output"); policydb_destroy(&p); return 1; }
    struct policy_file opf;
    policy_file_init(&opf);
    opf.type = PF_USE_STDIO;
    opf.fp = out;
    if (policydb_write(&p, &opf) != 0) {
        fprintf(stderr, "policydb_write failed\n");
        fclose(out);
        policydb_destroy(&p);
        return 1;
    }
    fclose(out);
    unsigned vers = p.policyvers;
    policydb_destroy(&p);

    policydb_t check;
    if (load_policy(argv[2], &check) != 0) {
        fprintf(stderr, "reload verification failed\n");
        return 1;
    }
    int cap_after = ebitmap_get_bit(&check.policycaps, POLICYDB_CAP_GENFS_SECLABEL_WILDCARD);
    policydb_destroy(&check);
    if (cap_after != 0) {
        fprintf(stderr, "wildcard policycap still set\n");
        return 1;
    }
    printf("SEPOLICY_CONVERTED vers=%u had_wildcard_cap=%d stripped=%u deduped=%u\n",
           vers, had_cap, stripped, deduped);
    return 0;
}
'''


def fetch_stage2a(inputs_root):
    inputs_root = Path(inputs_root).resolve()
    dl_dir = inputs_root / 'downloads'
    curl_bin = _curl_bin()
    net_env = _network_env()

    # 1. IPTSd Meson wrap subprojects
    iptsd_tgz = dl_dir / 'iptsd-v3.1.1.tar.gz'
    if not iptsd_tgz.is_file():
        raise FileNotFoundError(f'Missing {iptsd_tgz}; run --fetch-only first')
    wraps_dir = dl_dir / 'iptsd-wraps'
    wraps_dir.mkdir(parents=True, exist_ok=True)
    wrap_records = {}
    verify_download(EXTRA_DOWNLOADS[0], iptsd_tgz)
    with tarfile.open(iptsd_tgz) as tf:
        for name in ('cli11', 'eigen', 'fmt', 'inih', 'microsoft-gsl', 'spdlog'):
            m = next(x for x in tf.getmembers() if x.name.endswith(f'subprojects/{name}.wrap'))
            cp = configparser.ConfigParser()
            cp.read_string(tf.extractfile(m).read().decode('utf-8'))
            w = cp['wrap-file']
            for kind in ('source', 'patch'):
                if kind + '_url' not in w:
                    continue
                url = w[kind + '_url']
                fname = w[kind + '_filename']
                expected = w[kind + '_hash']
                dst = wraps_dir / fname
                if dst.is_file() and digest(dst) == expected:
                    wrap_records[fname] = expected
                    print(f'[wrap ok] {fname}', flush=True)
                    continue
                print(f'[wrap get] {fname}', flush=True)
                with tempfile.TemporaryDirectory(dir=wraps_dir, prefix='.dl-') as tmp:
                    part = Path(tmp) / fname
                    subprocess.run([curl_bin, '--fail', '--location', '--retry', '3',
                                    '--connect-timeout', '30', '--output', str(part), url],
                                   env=net_env, check=True)
                    actual = digest(part)
                    if actual != expected:
                        raise ValueError(f'Wrap checksum mismatch {fname}: {actual} != {expected}')
                    os.replace(part, dst)
                wrap_records[fname] = expected

    # 1b. TinyALSA v2.0.0 source archive
    tiny_dst = dl_dir / TINYALSA_FILE
    if tiny_dst.is_file() and digest(tiny_dst) == TINYALSA_SHA256:
        print(f'[dl ok] {TINYALSA_FILE}', flush=True)
    else:
        print(f'[dl get] {TINYALSA_FILE}', flush=True)
        with tempfile.TemporaryDirectory(dir=dl_dir, prefix='.dl-') as tmp:
            part = Path(tmp) / TINYALSA_FILE
            subprocess.run([curl_bin, '--fail', '--location', '--retry', '3',
                            '--connect-timeout', '30', '--output', str(part), TINYALSA_URL],
                           env=net_env, check=True)
            if digest(part) != TINYALSA_SHA256:
                raise ValueError(f'Checksum mismatch for {TINYALSA_FILE}')
            os.replace(part, tiny_dst)

    # 2. Ubuntu 24.04 (noble) ARM64 .deb packages
    deb_dir = dl_dir / 'ubuntu-arm64'
    deb_dir.mkdir(parents=True, exist_ok=True)
    packages = ubuntu_packages()
    for pkg, info in packages.items():
        dst = deb_dir / info['file']
        if not dst.exists():
            with tempfile.TemporaryDirectory(dir=deb_dir) as tmp:
                part = Path(tmp)/dst.name
                subprocess.run([curl_bin, '--fail', '--location', '--retry', '3',
                                '--connect-timeout', '30', '--output', str(part), info['url']],
                               env=net_env, check=True)
                if digest(part) != info['sha256']:
                    raise ValueError('Ubuntu package checksum mismatch: '+pkg)
                part.rename(dst)
        elif digest(dst) != info['sha256']:
            raise ValueError('Ubuntu package checksum mismatch: '+pkg)
    return {'iptsd_wraps': wrap_records, 'tinyalsa_sha256': TINYALSA_SHA256,
            'ubuntu_arm64_count': len(packages)}


def stage_mica(work_root, inputs_root=ROOT/"private"):
    stage_dir = Path(work_root).resolve() / 'mica-files'
    receipt = stage_dir / 'STAGE.json'
    sf = stage_dir / 'system_a/system/lib64/libstagefright.so'
    if (receipt.is_file() and sf.is_file() and digest(sf) == MICA_STAGEFRIGHT_SHA256
            and (stage_dir/'vendor_a/etc/selinux/precompiled_sepolicy').is_file()):
        print('[mica] already extracted, skipping', flush=True)
        return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    slices_dir = Path(inputs_root) / 'build-inputs/mica/slices'
    out_meta = {}
    for part in ('vendor_a', 'system_a'):
        img = slices_dir / f'{part}.img'
        dest = stage_dir / part
        dest.mkdir(parents=True)
        subprocess.run(['fsck.erofs', '--no-preserve', '--extract=' + str(dest), str(img)], check=True)
        out_meta[part] = str(dest)
    if not sf.is_file() or digest(sf) != MICA_STAGEFRIGHT_SHA256:
        raise ValueError('Mica libstagefright.so checksum mismatch')
    report = {'schema': 1, 'stage': 'mica', 'partitions': out_meta, 'libstagefright_sha256': MICA_STAGEFRIGHT_SHA256}
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print('[mica] extracted vendor_a and system_a cleanly', flush=True)
    return report


def _extract_apex(apex_path, out_root):
    out_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        payload = Path(tmp) / 'apex_payload.img'
        with zipfile.ZipFile(apex_path) as zf, zf.open('apex_payload.img') as src, payload.open('wb') as dst:
            shutil.copyfileobj(src, dst, 8 << 20)
        res = subprocess.run(['fsck.erofs', '--no-preserve', '--extract=' + str(out_root), str(payload)],
                             capture_output=True)
        if res.returncode != 0:
            subprocess.run(['debugfs', '-R', f'rdump / {out_root}', str(payload)],
                           check=True, capture_output=True)


def stage_cuttlefish_payloads(work_root):
    work_root = Path(work_root).resolve()
    cf_vendor = work_root / 'cuttlefish/files/vendor_a'
    stage_dir = work_root / 'cf-payloads'
    receipt = stage_dir / 'STAGE.json'
    if receipt.is_file():
        from runtime_components import verify_stage
        verify_stage(work_root, stage_dir.name)
        return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    files_dir = stage_dir / 'files'
    sec = files_dir / 'etc/googlebook-security'
    sec.mkdir(parents=True, exist_ok=True)

    outputs = {}

    def put_file(src, rel):
        dst = files_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        outputs[rel] = digest(dst)
        return dst

    for apex_name in ('com.android.hardware.audio.apex', 'com.android.hardware.gatekeeper.nonsecure.apex'):
        put_file(cf_vendor / 'apex' / apex_name, f'etc/googlebook-security/apex/{apex_name}')
    put_file(cf_vendor / 'lib64/hw/mapper.minigbm.so', 'etc/googlebook-security/lib64/hw/mapper.minigbm.so')
    for xml_name in AUDIO_XML_NAMES:
        put_file(cf_vendor / 'etc' / xml_name, f'etc/googlebook-security/etc/{xml_name}')

    apex_work = stage_dir / 'apex-unpacked'
    apex_extracts = {
        'com.android.hardware.boot.apex': [
            ('bin/hw/android.hardware.boot-service.default',
             'etc/googlebook-security/bin/hw/android.hardware.boot-service.android-desktop'),
        ],
        'com.android.hardware.graphics.composer.drm_hwcomposer.apex': [
            ('bin/hw/android.hardware.composer.hwc3-service.drm',
             'etc/googlebook-security/bin/hw/android.hardware.composer.hwc3-service.drm'),
            ('lib64/drm_hwcomposer_atom_reporter.so',
             'etc/googlebook-security/lib64/drm_hwcomposer_atom_reporter.so'),
            ('lib64/android.hardware.graphics.common-V7-ndk.so',
             'etc/googlebook-security/lib64/android.hardware.graphics.common-V7-ndk.so'),
        ],
        'com.google.cf.gralloc.apex': [
            ('bin/hw/android.hardware.graphics.allocator-service.minigbm',
             'etc/googlebook-security/bin/hw/android.hardware.graphics.allocator-service.minigbm'),
            ('lib64/android.hardware.graphics.allocator-V3-ndk.so',
             'etc/googlebook-security/lib64/android.hardware.graphics.allocator-V3-ndk.so'),
            ('lib64/libminigbm_gralloc.so',
             'etc/googlebook-security/lib64/libminigbm_gralloc.so'),
            ('lib64/libminigbm_gralloc4_utils.so',
             'etc/googlebook-security/lib64/libminigbm_gralloc4_utils.so'),
        ],
        'com.android.hardware.keymint.rust_nonsecure.apex': [
            ('bin/hw/android.hardware.security.keymint-service.nonsecure',
             'etc/googlebook-security/bin/hw/android.hardware.security.keymint-service'),
            ('lib64/libcrypto.so',
             'etc/googlebook-security/lib64/sq2_keymint/libcrypto.so'),
            ('etc/vintf/android.hardware.security.keymint-service.xml',
             'etc/googlebook-security/etc/vintf/manifest/sq2-android.hardware.security.keymint-service.xml'),
            ('etc/vintf/android.hardware.security.secureclock-service.xml',
             'etc/googlebook-security/etc/vintf/manifest/sq2-android.hardware.security.secureclock-service.xml'),
            ('etc/vintf/android.hardware.security.sharedsecret-service.xml',
             'etc/googlebook-security/etc/vintf/manifest/sq2-android.hardware.security.sharedsecret-service.xml'),
            ('etc/permissions/android.hardware.hardware_keystore.xml',
             'etc/googlebook-security/etc/permissions/android.hardware.hardware_keystore.xml'),
        ],
        'com.google.cf.bt.apex': [
            ('bin/hw/android.hardware.bluetooth-service.cuttlefish',
             'etc/googlebook-security/bin/hw/sq2-bluetooth'),
        ],
    }
    for apex_name, items in apex_extracts.items():
        unpacked = apex_work / apex_name.removesuffix('.apex')
        _extract_apex(cf_vendor / 'apex' / apex_name, unpacked)
        for src_rel, dst_rel in items:
            put_file(unpacked / src_rel, dst_rel)

    # Audio APEX AIDL HAL + targeted microphone address patch
    audio_unpacked = apex_work / 'com.android.hardware.audio'
    _extract_apex(cf_vendor / 'apex/com.android.hardware.audio.apex', audio_unpacked)
    raw_audio = audio_unpacked / 'bin/hw/android.hardware.audio.service-aidl.example'
    if digest(raw_audio) != AUDIO_HAL_STOCK_SHA256:
        raise ValueError('Cuttlefish audio HAL hash mismatch')
    patched_hal = files_dir / 'etc/sq2-audio/audio-hal'
    patched_hal.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, str(ROOT / 'scripts/patch-sq2-microphone-hal.py'),
                    str(raw_audio), str(patched_hal)], check=True)
    outputs['etc/sq2-audio/audio-hal'] = digest(patched_hal)
    outputs['etc/sq2-audio/audio-hal.patch.json'] = digest(patched_hal.with_suffix('.patch.json'))

    shutil.rmtree(apex_work)
    report = {'schema': 1, 'stage': 'cf-payloads', 'files_dir': str(files_dir), 'outputs': outputs}
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print(f'[cf-payloads] staged {len(outputs)} files cleanly', flush=True)
    return report


def stage_sepolicy(inputs_root, work_root, jobs):
    work_root = Path(work_root).resolve()
    stage_dir = work_root / 'sepolicy'
    receipt = stage_dir / 'STAGE.json'
    out_policy = stage_dir / 'android-native-test-policy'
    if receipt.is_file():
        from runtime_components import verify_stage
        verify_stage(work_root, stage_dir.name)
        return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    spec = json.loads((ROOT / 'configs/hybrid-dependencies.json').read_text())
    sepol_item = next(x for x in spec['downloads'] if x['id'] == 'libsepol')
    tar_path = Path(inputs_root).resolve() / 'downloads' / sepol_item['file']
    verify_download(sepol_item, tar_path)

    src_work = stage_dir / 'src'
    src_work.mkdir()
    with tarfile.open(tar_path) as tf:
        tf.extractall(src_work, filter='data')
    lib_dir = src_work / 'libsepol-3.11'
    subprocess.run(['make', '-C', str(lib_dir / 'src'), f'-j{jobs}', 'libsepol.a'], check=True)
    fixer_src = stage_dir / 'fix_genfs.c'
    fixer_bin = stage_dir / 'fix_genfs'
    fixer_src.write_text(SEPOL_FIXER_C)
    subprocess.run([
        'gcc', '-O2', '-Wall', '-Wextra', '-Werror',
        '-I' + str(lib_dir / 'include'),
        str(fixer_src), str(lib_dir / 'src/libsepol.a'), '-o', str(fixer_bin),
    ], check=True)

    mica_policy = work_root / 'mica-files/vendor_a/etc/selinux/precompiled_sepolicy'
    res = subprocess.run([str(fixer_bin), str(mica_policy), str(out_policy)],
                         check=True, capture_output=True, text=True)
    data = out_policy.read_bytes()
    if b'/net_shared*' in data or b'/net_shared' not in data:
        raise ValueError('SELinux genfs wildcard conversion check failed')
    shutil.rmtree(src_work)
    report = {
        'schema': 1,
        'stage': 'sepolicy',
        'source_policy_sha256': digest(mica_policy),
        'output_policy': str(out_policy),
        'output_sha256': digest(out_policy),
        'converter_log': res.stdout.strip(),
    }
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print(f'[sepolicy] {res.stdout.strip()}', flush=True)
    return report


def _split_venus_segments(mbn_path, out_dir):
    from venus_firmware import identify, metadata
    data = mbn_path.read_bytes()
    identify(data)
    mdt = metadata(data)
    (out_dir / 'venus.mbn').write_bytes(data)
    (out_dir / 'venus.mdt').write_bytes(mdt)
    # Extract standard ELF32 phdr segments into venus.b00..bNN matching Linux pil loader
    import struct
    e_phoff, _, _, _, e_phentsize, e_phnum, _ = struct.unpack_from('<IIIHHHH', data, 28)
    for i in range(e_phnum):
        _, offset, _, _, filesz, _, _, _ = struct.unpack_from('<8I', data, e_phoff + i * e_phentsize)
        (out_dir / f'venus.b{i:02d}').write_bytes(data[offset:offset + filesz])


def stage_firmware(inputs_root, work_root):
    inputs_root = Path(inputs_root).resolve()
    work_root = Path(work_root).resolve()
    stage_dir = work_root / 'firmware'
    receipt = stage_dir / 'STAGE.json'
    if receipt.is_file():
        from runtime_components import verify_stage
        hashes = verify_stage(work_root, stage_dir.name)
        from runtime_components import verify_firmware
        verify_firmware(inputs_root, work_root, hashes)
        return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    fw_root = stage_dir / 'lib/firmware'
    fw_root.mkdir(parents=True)

    # 1. Clean Surface Pro X subset from surface_firmware_tools.git (no sc8280xp / ath11k / hp* / a690)
    sft_git = inputs_root / 'sources/surface_firmware_tools.git'
    allow_prefixes = (
        'firmware/ath10k/WCN3990/hw1.0/board-2.bin',
        'firmware/ath10k/WCN3990/hw1.0/firmware-5.bin',
        'firmware/qca/crbtfw',
        'firmware/qca/crnv',
        'firmware/qcom/a680_',
        'firmware/qcom/msft/surface/pro-x-sq2/',
    )
    entries = subprocess.check_output(
        ['git', '-C', str(sft_git), 'ls-tree', '-r', 'refs/heads/pinned'], text=True
    ).splitlines()
    symlinks = {}
    for line in entries:
        meta, rel = line.split('\t', 1)
        mode_str, obj_type, _ = meta.split()
        if obj_type != 'blob' or not any(rel.startswith(p) for p in allow_prefixes):
            continue
        blob = subprocess.check_output(['git', '-C', str(sft_git), 'cat-file', 'blob', f'refs/heads/pinned:{rel}'])
        dst = stage_dir / 'lib' / rel  # strip leading nothing -> lib/firmware/...
        if mode_str == '120000':
            symlinks[dst.relative_to(stage_dir).as_posix()] = blob.decode('utf-8')
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)

    # 2. Use the prepared Microsoft export and keep the selected Venus profile.
    msft_src = inputs_root / 'surface-prepared/surface-assets/firmware/qcom/msft/surface/pro-x'
    msft_dst = fw_root / 'qcom/msft/surface/pro-x-sq2'
    from venus_firmware import ESP_PATH
    venus_mbn = inputs_root / 'build-inputs' / ESP_PATH
    for mbn in ('qcadsp8180.mbn', 'qccdsp8180.mbn', 'qcdxkmsuc8180.mbn',
                'qcmpss8180.mbn', 'qcmpss8180_nm.mbn', 'qcvss8180.mbn', 'wlanmdsp.mbn'):
        src = msft_src / mbn
        if mbn == 'qcvss8180.mbn':
            src = venus_mbn
        if not src.is_file():
            raise FileNotFoundError('Missing prepared Microsoft firmware: ' + str(src))
        shutil.copyfile(src, msft_dst / mbn)

    # IPA shares the firmware tree retained for the Android mount namespace.
    ipa = 'firmware/qcom/sc8180x/sq2/ipa_fws.elf'
    target = stage_dir/'lib'/ipa
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(inputs_root/'surface-prepared/surface-assets'/ipa, target)

    # 3. Venus 5.2 firmware
    venus_dir = fw_root / 'qcom/venus-5.2'
    venus_dir.mkdir(parents=True, exist_ok=True)
    _split_venus_segments(venus_mbn, venus_dir)

    # 4. wireless-regdb regulatory.db + regulatory.db.p7s
    reg = ubuntu_packages()['wireless-regdb']
    reg_deb = inputs_root / 'downloads/ubuntu-arm64' / reg['file']
    if digest(reg_deb) != reg['sha256']:
        raise ValueError('wireless-regdb checksum mismatch')
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(['dpkg-deb', '--extract', str(reg_deb), td], check=True)
        for name in ('regulatory.db', 'regulatory.db.p7s'):
            p = Path(td) / 'lib/firmware' / name
            if not p.exists():
                p = Path(td) / 'usr/lib/firmware' / name
            shutil.copyfile(p.resolve(), fw_root / name)

    file_hashes = {
        p.relative_to(stage_dir).as_posix(): digest(p)
        for p in sorted(stage_dir.rglob('*')) if p.is_file() and not p.is_symlink()
    }
    report = {
        'schema': 1,
        'stage': 'firmware',
        'root': str(stage_dir),
        'file_count': len(file_hashes),
        'symlinks': symlinks,
        'venus_sha256': digest(venus_dir / 'venus.mbn'),
        'files': file_hashes,
    }
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print(f'[firmware] staged {len(file_hashes)} clean firmware files + {len(symlinks)} symlinks', flush=True)
    return report


def _needed_libs(elf_path):
    out = subprocess.check_output(['readelf', '-d', str(elf_path)], text=True, stderr=subprocess.DEVNULL)
    return re.findall(r'\(NEEDED\).*Shared library:\s*\[([^\]]+)\]', out)


def _program_interp(elf_path):
    out = subprocess.check_output(['readelf', '-l', str(elf_path)], text=True, stderr=subprocess.DEVNULL)
    m = re.search(r'Requesting program interpreter:\s*([^\]]+)\]', out)
    return m.group(1) if m else ''


def stage_userspace(inputs_root, work_root, jobs):
    inputs_root = Path(inputs_root).resolve()
    work_root = Path(work_root).resolve()
    stage_dir = work_root / 'userspace'
    receipt = stage_dir / 'STAGE.json'
    if receipt.is_file():
        from runtime_components import verify_stage
        verify_stage(work_root, stage_dir.name)
        return json.loads(receipt.read_text())
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True)
    (stage_dir / 'bin').mkdir()
    (stage_dir / 'lib').mkdir()
    (stage_dir / 'etc').mkdir()
    (stage_dir / 'usr/libexec').mkdir(parents=True)
    (stage_dir / 'usr/share/iptsd').mkdir(parents=True)
    (stage_dir / 'etc/sq2-lte').mkdir(parents=True)

    # 1. Extract Ubuntu ARM64 .deb binaries + recursive shared library closure
    for pkg, info in ubuntu_packages().items():
        deb_path = inputs_root / 'downloads/ubuntu-arm64' / info['file']
        if digest(deb_path) != info['sha256']:
            raise ValueError('Deb checksum mismatch: ' + str(deb_path))
        subprocess.run(['dpkg-deb', '--extract', str(deb_path), str(sysroot)], check=True)

    ubuntu_bins = {
        'busybox': ('bin/busybox', 'usr/bin/busybox'),
        'dropbear': ('usr/sbin/dropbear', 'sbin/dropbear'),
        'dropbearkey': ('usr/bin/dropbearkey', 'bin/dropbearkey'),
        'scp': ('usr/bin/scp', 'bin/scp', 'usr/bin/dbclient', 'bin/dbclient'),
        'iw': ('usr/sbin/iw', 'sbin/iw'),
        'wpa_supplicant': ('usr/sbin/wpa_supplicant', 'sbin/wpa_supplicant'),
        'wpa_cli': ('usr/sbin/wpa_cli', 'sbin/wpa_cli'),
        'qrtr-ns': ('usr/bin/qrtr-ns', 'bin/qrtr-ns'),
        'rmtfs': ('usr/bin/rmtfs', 'bin/rmtfs'),
        'pd-mapper': ('usr/bin/pd-mapper', 'bin/pd-mapper', 'usr/sbin/pd-mapper', 'sbin/pd-mapper'),
        'tqftpserv': ('usr/bin/tqftpserv', 'bin/tqftpserv', 'usr/sbin/tqftpserv', 'sbin/tqftpserv'),
    }
    lib_search_dirs = [
        sysroot / 'lib/aarch64-linux-gnu',
        sysroot / 'usr/lib/aarch64-linux-gnu',
        sysroot / 'lib',
        sysroot / 'usr/lib',
    ]
    copied_libs = set()
    needed_queue = []

    def resolve_lib(name):
        for d in lib_search_dirs:
            cand = d / name
            if cand.exists():
                return cand.resolve()
        raise FileNotFoundError(f'Shared library {name} not found in extracted Ubuntu ARM64 sysroot')

    for out_name, cands in ubuntu_bins.items():
        src = next((sysroot / c for c in cands if (sysroot / c).exists()), None)
        if src is None:
            raise FileNotFoundError(f'Missing {out_name} in Ubuntu ARM64 sysroot')
        dst = stage_dir / 'bin' / out_name
        shutil.copyfile(src.resolve(), dst)
        dst.chmod(0o755)
        interp = _program_interp(dst)
        if interp:
            needed_queue.append(Path(interp).name)
        needed_queue.extend(_needed_libs(dst))

    while needed_queue:
        lib_name = needed_queue.pop(0)
        if lib_name in copied_libs:
            continue
        src = resolve_lib(lib_name)
        dst = stage_dir / 'lib' / lib_name
        shutil.copyfile(src, dst)
        dst.chmod(0o755 if 'ld-linux' in lib_name else 0o644)
        copied_libs.add(lib_name)
        needed_queue.extend(_needed_libs(dst))

    # Smoke check binaries under qemu-aarch64
    for test_bin, flag in (('busybox', '--help'), ('rmtfs', '-h'), ('iw', '--version'),
                           ('wpa_supplicant', '-v'), ('pd-mapper', '-h')):
        res = subprocess.run(['qemu-aarch64', '-L', str(stage_dir), str(stage_dir / 'bin' / test_bin), flag],
                             capture_output=True, text=True)
        if 'error while loading shared libraries' in res.stderr or res.returncode == 127:
            raise RuntimeError(f'qemu-aarch64 check failed for {test_bin}: {res.stderr}')

    shutil.rmtree(sysroot)

    # 1b. Cross-compile static ARM64 tinyalsa (tinymix, tinypcminfo, tinyplay)
    tiny_tgz = inputs_root / 'downloads' / TINYALSA_FILE
    if digest(tiny_tgz) != TINYALSA_SHA256:
        raise ValueError('TinyALSA checksum mismatch')
    tiny_work = stage_dir / 'tinyalsa-work'
    tiny_work.mkdir()
    with tarfile.open(tiny_tgz) as tf:
        tf.extractall(tiny_work, filter='data')
    tiny_src = tiny_work / 'tinyalsa-2.0.0'
    tiny_lib_srcs = [
        str(tiny_src / 'src' / f)
        for f in ('limits.c', 'mixer.c', 'pcm.c', 'pcm_plugin.c', 'pcm_hw.c',
                  'snd_card_plugin.c', 'mixer_plugin.c', 'mixer_hw.c')
    ]
    for tool in ('tinymix', 'tinypcminfo', 'tinyplay'):
        out_bin = stage_dir / 'bin' / tool
        subprocess.run([
            'aarch64-linux-gnu-gcc', '-static', '-O2', '-Wall', '-Wextra',
            '-I' + str(tiny_src / 'include'),
            *tiny_lib_srcs, str(tiny_src / 'utils' / (tool + '.c')),
            '-ldl', '-o', str(out_bin),
        ], check=True)
        subprocess.run(['aarch64-linux-gnu-strip', str(out_bin)], check=True)
    res_tm = subprocess.run(['qemu-aarch64', str(stage_dir / 'bin/tinymix'), '-h'],
                            capture_output=True, text=True)
    if res_tm.returncode == 127:
        raise RuntimeError('qemu-aarch64 check failed for tinymix')
    shutil.rmtree(tiny_work)

    # 2. Build static ARM64 iptsd 3.1.1
    meson_py = work_root / 'mesa-stage/mesa/host-env/bin/python'
    if not meson_py.is_file():
        raise FileNotFoundError(f'Missing Meson host venv python at {meson_py}; run stage mesa first')
    iptsd_src_tgz = inputs_root / 'downloads/iptsd-v3.1.1.tar.gz'
    iptsd_work = stage_dir / 'iptsd-work'
    iptsd_work.mkdir()
    verify_download(EXTRA_DOWNLOADS[0], iptsd_src_tgz)
    with tarfile.open(iptsd_src_tgz) as tf:
        tf.extractall(iptsd_work, filter='data')
    iptsd_src = iptsd_work / 'iptsd-3.1.1'
    for patch in ('patch-iptsd-sq2-touch.py', 'patch-iptsd-sq2-heatmap.py', 'patch-iptsd-sq2-calibration.py'):
        subprocess.run([sys.executable, str(ROOT / 'scripts' / patch), str(iptsd_src)], check=True)
    pkgcache = iptsd_src / 'subprojects/packagecache'
    pkgcache.mkdir(parents=True, exist_ok=True)
    for wf in (inputs_root / 'downloads/iptsd-wraps').iterdir():
        if wf.is_file():
            shutil.copyfile(wf, pkgcache / wf.name)
    cross_ini = iptsd_work / 'iptsd-cross.ini'
    cross_ini.write_text("""[binaries]
c = 'aarch64-linux-gnu-gcc'
cpp = 'aarch64-linux-gnu-g++'
ar = 'aarch64-linux-gnu-ar'
strip = 'aarch64-linux-gnu-strip'
pkgconfig = '/usr/bin/pkg-config'
[host_machine]
system = 'linux'
cpu_family = 'aarch64'
cpu = 'aarch64'
endian = 'little'
[built-in options]
cpp_link_args = ['-static']
""")
    iptsd_build = iptsd_work / 'build'
    subprocess.run([
        str(meson_py), '-m', 'mesonbuild.mesonmain', 'setup', str(iptsd_build), str(iptsd_src),
        '--cross-file', str(cross_ini), '--prefix=/usr', '--wrap-mode=nodownload',
        '-Ddebug_tools=dump', '-Dservice_manager=[]', '-Db_lto=false',
    ], check=True)
    subprocess.run(['ninja', '-C', str(iptsd_build), f'-j{jobs}'], check=True)
    for name in ('iptsd', 'iptsd-check-device'):
        out_bin = stage_dir / 'bin' / name
        subprocess.run(['aarch64-linux-gnu-strip', '-o', str(out_bin), str(iptsd_build / 'src' / name)], check=True)
    subprocess.run(['qemu-aarch64', str(stage_dir / 'bin/iptsd'), '--help'], check=True, stdout=subprocess.DEVNULL)
    presets_dir = iptsd_src / 'etc/presets'
    if presets_dir.is_dir():
        for conf in presets_dir.glob('*.conf'):
            shutil.copyfile(conf, stage_dir / 'usr/share/iptsd' / conf.name)
    (stage_dir / 'etc/iptsd.conf').write_text(
        (ROOT / 'configs/iptsd-sq2.conf').read_text() + '\n' +
        (ROOT / 'configs/iptsd-sq2-calibration.conf').read_text()
    )
    shutil.rmtree(iptsd_work)

    # 3. Compile repo static ARM64 C/C++ helpers
    c_helpers = [
        ('probe/test2/binder-setup.c', 'bin/binder-setup', []),
        ('probe/test2/memfd-compat.c', 'bin/memfd-compat', []),
        ('probe/test2/native-handoff.c', 'bin/native-handoff', []),
        ('probe/test2/sparse-restore.c', 'bin/sparse-restore', []),
        ('probe/test2/sq2-hci-bridge.c', 'bin/sq2-hci-bridge', []),
        ('probe/test2/sq2-loop-slice.c', 'bin/sq2-loop-slice', []),
        ('probe/test2/spx-avf-vpn-watch.c', 'bin/spx-avf-vpn-watch', []),
        ('probe/test2/spx-event-wait.c', 'bin/spx-event-wait', []),
        ('probe/test2/spx-lower-usb-watch.c', 'bin/spx-lower-usb-watch', []),
        ('probe/storage/resize-userdata-partition.c', 'bin/resize-userdata-partition', []),
        ('probe/lte/sq2-fsg-cache.c', 'bin/sq2-fsg-cache', ['-Wno-misleading-indentation']),
        ('probe/lte/sq2-rmnet-create.c', 'etc/sq2-lte/sq2-rmnet-create', ['-Wno-misleading-indentation']),
        ('probe/ota/spx-ota-tool.c', 'bin/spx-ota-tool', []),
        ('probe/rescue/spx-wifi-tui.c', 'bin/spx-wifi-tui', []),
        ('probe/rescue/spx-sftp-server.c', 'usr/libexec/sftp-server', []),
    ]
    for src_rel, dst_rel, extra_flags in c_helpers:
        dst = stage_dir / dst_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            'aarch64-linux-gnu-gcc', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
            *extra_flags, str(ROOT / src_rel), '-o', str(dst),
        ], check=True)
        subprocess.run(['aarch64-linux-gnu-strip', str(dst)], check=True)

    cpp_helpers = [
        ('probe/touch-calibration/profile-tool.cpp', 'bin/touch-calibration-profile'),
        ('probe/touch-calibration/noise-tool.cpp', 'bin/touch-noise-profile'),
        ('probe/touch-calibration/tap-tool.cpp', 'bin/touch-tap-profile'),
    ]
    for src_rel, dst_rel in cpp_helpers:
        dst = stage_dir / dst_rel
        subprocess.run([
            'aarch64-linux-gnu-g++', '-std=c++17', '-static', '-O2', '-Wall', '-Wextra', '-Werror',
            str(ROOT / src_rel), '-o', str(dst),
        ], check=True)
        subprocess.run(['aarch64-linux-gnu-strip', str(dst)], check=True)

    outputs = {}
    for p in sorted(stage_dir.rglob('*')):
        if p.is_file():
            outputs[p.relative_to(stage_dir).as_posix()] = digest(p)
    from runtime_components import verify_userspace
    verify_userspace(stage_dir, outputs)
    report = {'schema': 1, 'stage': 'userspace', 'root': str(stage_dir), 'outputs': outputs}
    receipt.write_text(json.dumps(report, indent=2) + '\n')
    print(f'[userspace] staged {len(outputs)} files (Ubuntu ARM64 + IPTSd + C/C++ helpers)', flush=True)
    return report
