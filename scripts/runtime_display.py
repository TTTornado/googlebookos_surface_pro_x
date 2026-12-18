"""Assemble the hybrid graphics payload directly from verified stage outputs."""
from importlib import import_module
import json
import subprocess
import xml.etree.ElementTree as ET

from runtime_components import regular, SUBDIR

pack = import_module('pack-sq2-qti-system-display')
PINS = pack.ROOT/'configs/runtime-display-inputs.json'
QUEST = 'quest2/reference/vendor/lib64'
MICA = 'mica-files/vendor_a'
COMPOSER = 'vendor.qti.hardware.display.composer-service'
DISPLAY = ('libsdmcore.so', 'libsdmutils.so', 'libdisplaydebug.so', 'libdrmutils.so',
           'libsdedrm.so', 'libdrm.so', 'libqservice.so', 'libqdutils.so',
           'libgpu_tonemapper.so', 'libhistogram.so')


def checked(root, name, expected):
    data = regular(root, name).read_bytes()
    if pack.digest(data) != expected:
        raise ValueError('Display input checksum mismatch: '+name)
    return data


def extend_contexts(original, addition):
    seen = set()
    for extra, data in enumerate((original, addition)):
        for line in data.splitlines():
            fields = line.split()
            if not fields or fields[0].startswith(b'#'):
                continue
            if extra and fields[0] in seen:
                raise ValueError('Duplicate vendor context: '+fields[0].decode())
            seen.add(fields[0])
    return original.rstrip()+b'\n\n'+addition


def verify_dependencies(work, files):
    # Static presence check only. Android linker namespace visibility needs a boot test.
    from prepare_runtime_base import _needed_libs
    vendor = files/pack.PREFIX/'root'
    private = vendor/pack.PRIVATE_LIB
    security = files/'etc/googlebook-security/lib64'
    system = work/'mica-files/system_a/system'
    common = set()
    for directory in (vendor/'lib64', security, work/MICA/'lib64', system/'lib64'):
        for lib in directory.glob('*.so'):
            if lib.is_symlink():
                if (str(lib.readlink()) == '/apex/com.android.runtime/lib64/bionic/'+lib.name
                        and (system/'apex/com.android.runtime.apex').is_file()):
                    common.add(lib.name)
            elif lib.is_file():
                common.add(lib.name)
    private_names = {lib.name for lib in private.glob('*.so')}
    services = vendor/'bin/hw'
    required = set()
    for lib in (*security.rglob('*.so'), *vendor.rglob('*.so'), *services.iterdir()):
        with lib.open('rb') as stream:
            header = stream.read(20)
        if header[:6] != b'\x7fELF\x02\x01' or header[18:20] != b'\xb7\x00':
            raise ValueError('Expected ARM64 Android ELF: '+lib.name)
        needed = set(_needed_libs(lib))
        required.update(needed)
        missing = needed-common
        if lib.parent in (private, services):
            missing -= private_names
        if missing:
            raise ValueError('Missing Android libraries for '+lib.name+': '+', '.join(sorted(missing)))
    return required


def verify_providers(components, pins):
    display = components['sm8350-display']
    if display.get('libdrm.so') != components['mesa-stage']['libdrm.so']:
        raise ValueError('Composer and Mesa libdrm differ')
    for name, sha in pins[QUEST].items():
        if display.get(name) != sha:
            raise ValueError('Expected v77 display interface: '+name)


def install_display(work, components, add):
    pins = json.loads(PINS.read_text())
    verify_providers(components, pins)
    prefix = pack.PREFIX+'/'
    installed, sums, links = {}, {}, {}

    def component(group, name):
        expected = components[group].get(name)
        if not expected:
            raise ValueError('Missing display component: '+name)
        return checked(work/group/SUBDIR.get(group, ''), name, expected)

    def put(name, data, mode=0o100644):
        add(prefix+'root/'+name, mode, data)
        installed[name] = sums['root/'+name] = pack.digest(data)

    mesa = 'etc/googlebook-security/lib64/'
    for name in ('libEGL_freedreno.so', 'libGLESv1_CM_freedreno.so',
                 'libGLESv2_freedreno.so', 'libdrm.so', 'libgallium_dri.so', 'vulkan.turnip.so'):
        folder = 'egl/' if name.endswith('_freedreno.so') else 'hw/' if name.startswith('vulkan.') else ''
        add(mesa+folder+name, 0o100644, component('mesa-stage', name))
    add(mesa+'hw/vulkan.freedreno.so', 0o100644, component('glue', 'vulkan.freedreno.so'))
    put('overlay/spx-systemui-overlay.apk', component('glue', 'spx-systemui-overlay.apk'))
    put('lib64/hw/gralloc.sq2_mesa.so', component('glue', 'gralloc.sq2_mesa.so'))

    for name in (*DISPLAY, *pins[QUEST]):
        put(pack.PRIVATE_LIB+name, component('sm8350-display', name))
    put('bin/hw/'+COMPOSER, component('sm8350-display', COMPOSER), 0o100755)

    for name in pack.MAPPER_LIBS:
        if name in pack.EGL:
            continue
        data = component('quest-vulkan', name)
        if name not in ('libq2v77glnext.so', 'libq2v77qgl.so'):
            put(pack.PRIVATE_LIB+name, data)
        if name in ('mapper.quest2.so', 'gralloc.kona.so'):
            put('lib64/hw/'+name, data)
        else:
            put('lib64/'+name, data)
            links['lib64/egl/'+name] = '../'+name
    links['lib64/gralloc.kona.so'] = 'hw/gralloc.kona.so'
    links['lib64/hw/gralloc.default.so'] = 'gralloc.sq2_mesa.so'
    for name in ('mapper.qti.so', 'libqcodec2_utils.so', 'vulkan.qti-native.so',
                 'libquest2-native-vulkan-memory.so', 'qgl_config.txt'):
        put('lib64/'+name, component('quest-vulkan', name))
    put('lib64/hw/vulkan.qti.so', component('quest-vulkan', 'vulkan.qti-policy.so'))
    put('bin/hw/vendor.qti.hardware.display.allocator-service',
        component('quest-vulkan', 'quest2-allocator5-service'), 0o100755)

    originals = pins[MICA]
    if set(originals) != {*pack.REPLACEMENTS, *pack.CONTEXT_ADDITIONS, 'lib64/libqcodec2_utils.so'}:
        raise ValueError('Incomplete Mica display contract')
    for name, sha in originals.items():
        original = checked(work/MICA, name, sha)
        if name in pack.REPLACEMENTS:
            data = (pack.ROOT/pack.REPLACEMENTS[name]).read_bytes()
            if name.endswith('.xml'):
                ET.fromstring(data)
            put(name, data)
        elif name in pack.CONTEXT_ADDITIONS:
            put(name, extend_contexts(original, (pack.ROOT/pack.CONTEXT_ADDITIONS[name]).read_bytes()))

    manager, support = pack.split_hidl({'etc/sq2-hidl/'+name: component('hidl-omx', name)
                                       for name in ('service.rc', 'framework-manifest.xml', 'hwservicemanager')})
    put('etc/init/sq2-qti-hwservicemanager.rc', manager+b'\n')
    for name, (mode, data) in support.items():
        add(prefix+'hidl-support/'+name, mode, data)
        sums['hidl-support/'+name] = pack.digest(data)

    def checksums(entries):
        return ''.join(f'{sha}  {name}\n' for name, sha in sorted(entries.items())).encode()

    add(prefix+'ORIGINAL_SHA256SUMS', 0o100644, checksums(originals))
    add(prefix+'INSTALLED_SHA256SUMS', 0o100644, checksums(installed))
    add(prefix+'SHA256SUMS', 0o100644, checksums(sums))
    add(prefix+'INSTALL_FILES', 0o100644, ''.join(n+'\n' for n in sorted(installed)).encode())
    add(prefix+'SYMLINKS', 0o100644, ''.join(f'{k} {v}\n' for k, v in sorted(links.items())).encode())
    helper = pack.stage_script().encode()
    subprocess.run(['sh', '-n'], input=helper, check=True)
    add('bin/qti-system-display-stage', 0o100755, helper)
