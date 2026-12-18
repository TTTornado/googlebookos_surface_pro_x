"""Source-owned initramfs entries and checks for the matching kernel export."""
from importlib import import_module
from pathlib import Path
import re
import subprocess

from kernel_baseline import ROOT

DEVICES = {'dev/console': (0o020600, 5, 1), 'dev/null': (0o020666, 1, 3)}
HELPERS = {
    'test2': (
        'prepare-native-ssd', 'cpu-frequency-start', 'prepare-native-gpu',
        'apply-security-overlay', 'apply-device-info', 'resource-monitor-start',
        'quest2-hidl-stage', 'sq2-p010-renderer-stage', 'video-runtime-framework-boot',
        'video-decoder-lab-start', 'create-test-misc', 'create-test-bootmeta',
        'wifi-services', 'network-up', 'dhcp-hook', 'start-ssh', 'keep-debug-route', 'touch-services',
        'touch-calibration-boot', 'lab-keep-awake', 'lab-input-posture', 'power-input-boot',
        'audio-framework-boot', 'wifi-framework-boot', 'ssh-framework-boot',
        'page-mode-notification-setup',
    ),
    'virtualization': ('el2-terminal-stage', 'el2-terminal-autostart', 'el2-rmtfs-start'),
    'lte': ('radio-stage', 'lte-unit-guard', 'lte-unit-seed', 'lte-framework-boot'),
}


CONFIGS = {
    'etc/sq2-audio/primary_audio_policy_configuration.xml': 'primary_audio_policy_sq2.xml',
    'etc/googlebook-security/etc/init/android.hardware.bluetooth@aidl-service-qti.rc': 'sq2-bluetooth.rc',
    'etc/googlebook-security/etc/init/sq2-software-keymint.rc': 'sq2-software-keymint.rc',
    'etc/googlebook-security/etc/init/android.hardware.gatekeeper-service.trusty.rc': 'android.hardware.gatekeeper-service.trusty.rc',
    'etc/googlebook-security/etc/init/android.hardware.weaver-service.android-desktop.rc': 'android.hardware.weaver-service.android-desktop.rc',
    'etc/googlebook-security/etc/vintf/manifest/android.hardware.gatekeeper-service.trusty.xml': 'android.hardware.gatekeeper-service.trusty.xml',
    'etc/googlebook-security/etc/vintf/manifest/android.hardware.weaver-service.android-desktop.xml': 'android.hardware.weaver-service.android-desktop.xml',
    'etc/googlebook-security/etc/powerhint.json': 'powerhint.sq2.json',
    **{'etc/sq2-radio/'+n: n for n in ('sq2-radio.rc', 'sq2-radio-manifest.xml', 'sq2-radio-features.xml')},
}


def boot_files():
    files = {}
    def put(name, body, mode):
        if name in files:
            raise ValueError('Duplicate boot entry: '+name)
        if mode == 0o100755:
            subprocess.run(['sh', '-n'], input=body, check=True)
        files[name] = (mode, body)

    def read(name):
        return (ROOT/'probe'/name).read_bytes().replace(b'\r\n', b'\n')

    for folder, names in HELPERS.items():
        for name in names:
            put('bin/'+name, read(folder+'/'+name), 0o100755)
    put('etc/fstab.sq2-native', read('test2/fstab.sq2-native'), 0o100644)
    for name, source in CONFIGS.items():
        put(name, (ROOT/'configs'/source).read_bytes().replace(b'\r\n', b'\n'), 0o100644)
    usb = import_module('sq2-usb-boot-payload')
    init = usb.integrate(ROOT, put, read('test2/init-googlebook-native'))
    put('init', init, 0o100755)
    usb.verify(files, ROOT)
    for name, (mode, _, _) in DEVICES.items():
        # newc stores rdev in the header. Never create a host device node.
        put(name, b'', mode)
    return files


def verify_services(records, read):
    """Check the paths consumed by normal and rescue boot before publishing."""
    required = ('wifi-services', 'lte-unit-guard', 'lte-unit-seed', 'el2-rmtfs-start',
                'rmtfs', 'sq2-fsg-cache', 'radio-stage', 'lte-framework-boot',
                'video-runtime-framework-boot', 'video-decoder-lab-start',
                'quest2-hidl-stage', 'dhcp-hook', 'busybox', 'native-handoff')
    for name in ['init', 'etc/sq2-lte/sq2-rmnet-create', 'etc/sq2-hidl/quest2-omx-service',
                 *('bin/'+helper for helper in required)]:
        if name not in records or records[name][1][1] & 0o170100 != 0o100100:
            raise ValueError('Missing or non-executable boot dependency: '+name)
    for name in ('lib/firmware/qcom/sc8180x/sq2/ipa_fws.elf', 'lib/firmware/qcom/venus-5.2/venus.mbn',
                 'etc/googlebook-security/etc/init/sq2-software-keymint.rc'):
        if name not in records or not read(name):
            raise ValueError('Missing boot input: '+name)
    for name, steps in (
        ('init', (b'quest2-hidl-stage >', b'qti-system-display-stage >', b'radio-stage >',
                  b'lte-framework-boot >', b'video-runtime-framework-boot >', b'exec native-handoff ')),
        ('bin/wifi-services', (b'lte-unit-guard', b'lte-unit-seed', b'qrtr-ns -f', b'el2-rmtfs-start')),
    ):
        script = read(name)
        cursor = 0
        for step in steps:
            if script.count(step) != 1 or script.find(step, cursor) < 0:
                raise ValueError(f'Expected one ordered call in {name}: {step.decode()}')
            cursor = script.index(step, cursor)+len(step)


def module_index(modules, release):
    """Require an exact depmod index for the installed, uncompressed ARM64 modules."""
    modules = Path(modules)
    by_name = {}
    paths = set()
    for path in sorted(modules.rglob('*.ko')):
        if path.is_symlink() or not path.is_file() or path.name in by_name:
            raise ValueError('Unsafe or ambiguous kernel module: '+path.name)
        body = path.read_bytes()
        magic = re.search(rb'(?:^|\x00)vermagic=([^ \x00]+)', body)
        if (body[:6] != b'\x7fELF\x02\x01' or body[18:20] != b'\xb7\x00'
                or not magic or magic[1] != release.encode()):
            raise ValueError('Kernel module ABI mismatch: '+path.name)
        paths.add(path.relative_to(modules).as_posix())
        by_name[path.name] = path
    dep = modules/'modules.dep'
    if dep.is_symlink() or not dep.is_file() or not paths:
        raise ValueError('Missing installed kernel modules or modules.dep')
    indexed = set()
    for line in dep.read_text().splitlines():
        name, sep, deps = line.partition(':')
        if not sep or name in indexed or name not in paths or not set(deps.split()) <= paths:
            raise ValueError('Invalid modules.dep entry: '+line)
        indexed.add(name)
    if indexed != paths:
        raise ValueError('Missing modules.dep entry: '+min(paths-indexed))
    return by_name
