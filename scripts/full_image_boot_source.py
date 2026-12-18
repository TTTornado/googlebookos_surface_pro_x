"""Build the small boot-origin EFI application from prepared GNU-EFI source."""
from pathlib import Path
import os
import shutil
import struct
import tempfile
import subprocess

ROOT = Path(__file__).resolve().parents[1]
GNU_EFI_REVISION = 'aeee48d838d40e8ef787748d5dc066ea2fb99dbe'
CROSS = 'aarch64-linux-gnu-'


def prepared_tcb(private):
    return private.parent/'surface-prepared/surface-assets/EFI/SQ2Nat/tcblaunch.exe'


def efi_inputs(private, *, legacy=False, sensors=True):
    """One owner per input. Sensor bundles already include their paired EFI."""
    directory = private/'kernel-6.18/EFI/SQ2Nat'
    files = {name: directory/name for name in ('start.efi', 'el2launch.efi', 'kernel-options.txt')}
    paired = directory/'tcblaunch.exe'
    files['tcblaunch.exe'] = paired if (legacy or paired.is_file()) else prepared_tcb(private)
    if not sensors:
        files['qebspilaa64.efi'] = directory/'qebspilaa64.efi'
    return files


def build_grub(host_package, arm_package):
    """Build the removable-media loader in isolation, without installing GRUB."""
    with tempfile.TemporaryDirectory(prefix='spx-grub-') as tmp:
        work = Path(tmp)
        for package in (host_package, arm_package):
            subprocess.run(['dpkg-deb', '--extract', package, work], check=True)
        target = work/'BOOTAA64.EFI'
        subprocess.run([work/'usr/bin/grub-mkimage', '-O', 'arm64-efi',
                        '-d', work/'usr/lib/grub/arm64-efi', '-p', '/EFI/BOOT',
                        '-o', target, 'part_gpt', 'fat', 'normal', 'configfile', 'chain', 'halt'],
                       env=dict(os.environ, SOURCE_DATE_EPOCH='0'), check=True)
        data = target.read_bytes()
    pe = int.from_bytes(data[60:64], 'little')
    if (data[:2] != b'MZ' or data[pe:pe+4] != b'PE\0\0' or len(data) < pe+94
            or struct.unpack_from('<H', data, pe+4)[0] != 0xaa64
            or struct.unpack_from('<H', data, pe+24)[0] != 0x20b
            or struct.unpack_from('<H', data, pe+92)[0] != 10):
        raise ValueError('GRUB did not produce an ARM64 EFI application')
    return data


def check_inputs(source):
    source = Path(source).resolve()
    if not (source/'inc/efi.h').is_file():
        raise ValueError(f'Prepare GNU-EFI {GNU_EFI_REVISION} at {source} or pass --boot-gnu-efi')
    for tool in ('patchelf', CROSS+'gcc', CROSS+'objcopy', 'make'):
        if not shutil.which(tool):
            raise ValueError(f'Missing portable boot build tool: {tool}')
    return source


def build(output, source, run):
    return build_application(output, source, run, 'Boot', [ROOT/'probe/virtualization/spx-boot-source.c'])


def build_application(output, source, run, name, sources, flags=()):
    source = check_inputs(source)
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    g = output/'gnu-efi'
    # Keep dependency inputs pristine; compile in this image's work directory.
    shutil.copytree(source, g, dirs_exist_ok=True,
                    ignore=lambda path, names: set(names) & {'.git', 'aarch64'}
                    if Path(path) == source else set())
    run(['make', '-C', g, 'ARCH=aarch64', 'CROSS_COMPILE='+CROSS, 'lib', 'gnuefi',
         '-j' + str(max(1, (os.cpu_count() or 2) - 1))])
    elf, app = output/(name+'.so'), output/name
    objects = []
    for src in sources:
        obj = output/(src.stem+'.o')
        run([CROSS+'gcc', '-O2','-fpic','-fshort-wchar','-fno-stack-protector',
             '-ffreestanding','-mstrict-align','-DCONFIG_aarch64','-D__MAKEWITH_GNUEFI',
             '-DGNU_EFI_USE_MS_ABI','-I'+str(g/'inc'),'-I'+str(g/'inc/aarch64'),
             *flags, '-c',src,'-o',obj])
        objects.append(obj)
    run([CROSS+'gcc','-nostdlib','-shared','-Wl,-Bsymbolic','-Wl,--no-undefined',
         '-Wl,--no-wchar-size-warning','-Wl,--defsym=EFI_SUBSYSTEM=10',
         '-T',g/'gnuefi/elf_aarch64_efi.lds',g/'aarch64/gnuefi/crt0-efi-aarch64.o',
         *objects,'-L'+str(g/'aarch64/lib'),'-L'+str(g/'aarch64/gnuefi'),'-lefi','-lgnuefi','-o',elf])
    sections = ('.text','.sdata','.data','.rodata','.dynamic','.dynsym','.rel*','.rela*','.reloc','.eh_frame')
    run([CROSS+'objcopy',*[part for sec in sections for part in ('-j',sec)],'-O','efi-app-aarch64',elf,app])
    return app
