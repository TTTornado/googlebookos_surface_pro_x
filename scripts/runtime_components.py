"""Verify source-built components and stage the partial initramfs before disk integration."""
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from prepare_runtime import digest
import toolchains

# Intermediate sysroots, partition images and headers are not runtime payloads.
STAGES = {
    'userspace': 'bin/busybox', 'cf-payloads': 'etc/sq2-audio/audio-hal',
    'firmware': 'lib/firmware/qcom/venus-5.2/venus.mbn', 'sepolicy': 'android-native-test-policy',
    'mesa-stage': 'vulkan.turnip.so', 'wifi-hal': 'libsq2-wifi-hal.so',
    'glue': 'spx-systemui-overlay.apk', 'hygiene-radio': 'sq2-radio-overlay.apk',
    'sm8350-display': 'vendor.qti.hardware.display.composer-service',
    'quest-vulkan': 'vulkan.qti-native.so', 'hidl-omx': 'quest2-omx-service',
    'p010-renderer': 'libsq2-p010-renderer.so',
}
SUBDIR = {'cf-payloads': 'files', 'mesa-stage': 'mesa/runtime'}


def regular(root, name):
    path = root/name
    if (not name or not path.is_file() or path.is_symlink() or
            path.resolve() != path or not path.is_relative_to(root) or
            path.relative_to(root).as_posix() != name):
        raise ValueError('Missing or unsafe component: '+name)
    return path


def verify_stage(work, stage):
    base = work/stage
    root = base/SUBDIR.get(stage, '')
    data = json.loads(regular(base, 'STAGE.json').read_text())
    if data.get('schema') != 1 or data.get('stage') != ('mesa' if stage == 'mesa-stage' else stage):
        raise ValueError('Unexpected component receipt: '+stage)
    outputs = data.get('outputs', {})
    if stage == 'sepolicy':
        outputs = {STAGES[stage]: data['output_sha256']}
        policy = work/'mica-files/vendor_a/etc/selinux/precompiled_sepolicy'
        if digest(policy) != data['source_policy_sha256']:
            raise ValueError('SELinux policy source changed')
    if stage == 'firmware':
        outputs = data['files']
    if not isinstance(outputs, dict) or STAGES[stage] not in outputs:
        raise ValueError('Incomplete component receipt: '+stage)
    # A missing manifest entry must not silently drop an output from the runtime.
    if stage in ('userspace', 'cf-payloads', 'firmware'):
        actual = {p.relative_to(root).as_posix() for p in root.rglob('*')
                  if p.is_file() and p != base/'STAGE.json'}
        if set(outputs) != actual:
            raise ValueError('Incomplete component file list: '+stage)
    hashes = {}
    for name, entry in outputs.items():
        expected = entry['sha256'] if stage == 'glue' else entry
        path = regular(root, name)
        if digest(path) != expected:
            raise ValueError('Runtime checksum mismatch: '+str(path))
        hashes[name] = expected
    return hashes


def verify_userspace(root, entries):
    from prepare_runtime_base import _needed_libs, _program_interp
    needed = set()
    for name in entries:
        if name.endswith('.conf'):
            continue
        path = root/name
        with path.open('rb') as stream:
            head = stream.read(20)
        if head[:6] != b'\x7fELF\x02\x01' or int.from_bytes(head[18:20], 'little') != 183:
            raise ValueError('Expected ARM64 userspace ELF: '+name)
        interp = _program_interp(path)
        if interp and interp.lstrip('/') not in entries:
            raise ValueError('Missing ELF interpreter: '+interp)
        needed.update(_needed_libs(path))
    missing = sorted(name for name in needed if 'lib/'+name not in entries)
    if missing:
        raise ValueError('Missing userspace libraries: '+', '.join(missing))
    return sorted(needed)


def verify_firmware(inputs, work, hashes):
    import prepare_firmware as fw
    private = inputs/'build-inputs'
    manifest = json.loads((private/'RESOURCE-MANIFEST.json').read_text())
    fw.verify(private, manifest)
    export = json.loads((inputs/'surface-prepared/SURFACE-PREPARATION.json').read_text())
    prefix = 'lib/firmware/'
    for dest, (source, _, _) in fw.IMAGES.items():
        if hashes.get(prefix+fw.SQ2+source) != manifest['surface_dsp'][dest]['sha256']:
            raise ValueError('Runtime DSP differs from ESP: '+source)
    for name in ('qcdxkmsuc8180.mbn', 'wlanmdsp.mbn'):
        if hashes.get(prefix+fw.SQ2+name) != export['files'][fw.OEM+name]['sha256']:
            raise ValueError('Runtime differs from Microsoft export: '+name)
    ipa = 'firmware/qcom/sc8180x/sq2/ipa_fws.elf'
    if hashes.get('lib/'+ipa) != export['files'][ipa]['sha256']:
        raise ValueError('IPA firmware differs from Microsoft export')
    video = manifest['surface_dsp'][fw.VENUS]['sha256']
    if hashes.get(prefix+fw.VENUS) != video or hashes.get(prefix+fw.SQ2+'qcvss8180.mbn') != video:
        raise ValueError('Runtime Venus differs from the selected ESP firmware')
    data = json.loads((work/'firmware/STAGE.json').read_text())
    links = data['symlinks']
    if 'lib/firmware/qca/crnv01.bin' not in links:
        raise ValueError('Incomplete Bluetooth firmware aliases')
    for name, target in links.items():
        if (not name.startswith('lib/firmware/qca/') or Path(name).parent.as_posix() != 'lib/firmware/qca'
                or Path(target).name != target or 'lib/firmware/qca/'+target not in hashes or name in hashes):
            raise ValueError('Unexpected firmware link: '+name)
    return links


def signer(apk):
    tools = toolchains.sdk_paths(toolchains.find_sdk()[0])[1]
    output = subprocess.check_output([tools/'apksigner', 'verify', '--print-certs', apk], text=True)
    certs = re.findall(r'^Signer #\d+ certificate SHA-256 digest: ([a-fA-F0-9]{64})$', output, re.M)
    if len(certs) != 1:
        raise ValueError('Expected one APK signer: '+str(apk))
    return certs[0].lower()


def verify_overlays(work):
    key = toolchains.advanced_control_key()
    pem = subprocess.check_output(['keytool', '-list', '-rfc', '-keystore', key, '-storepass', 'android'],
                                  stderr=subprocess.PIPE)
    certs = re.findall(rb'-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----', pem, re.S)
    if len(certs) != 1:
        raise ValueError('Expected a single Advanced Control certificate')
    expected = hashlib.sha256(base64.b64decode(certs[0])).hexdigest()
    for stage in ('glue', 'hygiene-radio'):
        apk = work/stage/STAGES[stage]
        if signer(apk) != expected:
            raise ValueError(f'{apk.name} signing certificate differs. Rebuild --stage {stage}')
    return expected


def destinations(stage, name):
    if stage in ('userspace', 'firmware', 'cf-payloads'):
        return [name]
    if stage in ('hidl-omx', 'p010-renderer'):
        return [{'hidl-omx': 'etc/sq2-hidl/', 'p010-renderer': 'etc/sq2-p010-renderer/'}[stage]+name]
    if stage == 'sepolicy':
        return ['etc/'+name]
    if stage == 'wifi-hal' and name == 'libsq2-wifi-hal.so':
        return ['etc/googlebook-security/lib64/'+name]
    if stage == 'hygiene-radio':
        if name.startswith(('sq2-radio', 'sq2-qmi-')):
            return ['etc/sq2-radio/'+name]
        if name == 'spx-ec-executor-stub':
            return ['etc/spx-hygiene/'+name]
    return []


def assemble(inputs, work, *, publish=False):
    from full_image import new_record
    components = {name: verify_stage(work, name) for name in STAGES}
    links = verify_firmware(inputs, work, components['firmware'])
    cert = verify_overlays(work)
    libraries = verify_userspace(work/'userspace', components['userspace'])
    target = inputs/'build-inputs/full-image-runtime' if publish else work/'runtime-base'
    receipt = 'RUNTIME.json' if publish else 'BASE.json'
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/'base'
        files = stage/'files'
        records, hashes = {}, {}
        def add(name, mode, data, *, boot=False):
            if name in records or name == 'etc/shadow' or (name == 'init' and not boot) or '..' in Path(name).parts:
                raise ValueError('Unexpected or duplicate base entry: '+name)
            path = files/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if mode & 0o170000 == 0o100000:
                path.chmod(mode & 0o777)
            hashes[name] = hashlib.sha256(data).hexdigest()
            records[name] = new_record(mode)
            for parent in path.relative_to(files).parents:
                if parent != Path('.'):
                    records.setdefault(parent.as_posix(), new_record(0o040755))
        for group, entries in components.items():
            for name, sha in entries.items():
                for rel in destinations(group, name):
                    src = work/group/SUBDIR.get(group, '')/name
                    executable = (rel.startswith(('bin/', 'usr/libexec/', 'etc/googlebook-security/bin/'))
                                  or Path(rel).name in ('ld-linux-aarch64.so.1', 'audio-hal', 'hwservicemanager',
                                     'quest2-omx-service', 'sq2-radio', 'sq2-rmnet-create', 'spx-ec-executor-stub'))
                    mode = 0o100755 if executable else 0o100644
                    if rel.startswith(('etc/sq2-radio/sq2-qmi-', 'etc/sq2-lte/')):
                        mode = 0o100700
                    add(rel, mode, src.read_bytes())
                    if hashes[rel] != sha:
                        raise ValueError('Component changed during assembly: '+rel)
        android_libraries = set()
        if 'sm8350-display' in components:
            from full_image_video import OMX_SERVICE, verify_native_omx
            from runtime_display import install_display, verify_dependencies
            verify_native_omx({OMX_SERVICE: (files/OMX_SERVICE).read_bytes()})
            install_display(work, components, add)
            android_libraries = verify_dependencies(work, files)
            from runtime_boot import DEVICES, boot_files
            for name, (mode, data) in boot_files().items():
                add(name, mode, data, boot=True)
                if name in DEVICES:
                    records[name][1][9:11] = DEVICES[name][1:]
        for name, link in links.items():
            add(name, 0o120777, link.encode())
        if publish:
            from runtime_boot import verify_services
            verify_services(records, lambda name: regular(files, name).read_bytes())
        report = dict(schema=1, complete_runtime=publish, components=components, files=hashes,
                      overlay_certificate_sha256=cert)
        for name, data in [(receipt, report), ('records.json', records)]:
            (stage/name).write_text(json.dumps(data, sort_keys=True, indent=2)+'\n')
        if target.exists():
            if publish and not (target/receipt).is_file():
                raise ValueError('Existing runtime has no publication receipt. Preserve it before publishing.')
            for name in (receipt, 'records.json'):
                if regular(target, name).read_bytes() != (stage/name).read_bytes():
                    raise ValueError('Existing runtime differs. Preserve it before replacing: '+str(target))
            for name, sha in hashes.items():
                if digest(regular(target/'files', name)) != sha:
                    raise ValueError('Modified runtime base: '+name)
        else:
            stage.rename(target)
    return dict(base=str(target), groups=len(components), verified=sum(map(len, components.values())),
                staged=len(hashes), links=len(links), linux_libraries=len(libraries),
                android_graphics_wifi_needed=len(android_libraries), complete_runtime=publish)
