"""Build the Surface model router and import an explicitly supplied EL2 pair."""
import hashlib
from pathlib import Path
import os
import struct
import subprocess
import tempfile

from disk_image import module
from full_image_boot_source import ROOT, build_application, efi_inputs, prepared_tcb

PAIR = ('el2launch.efi', 'kernel-options.txt')
TARGET = r'\EFI\SQ2Nat\el2launch.efi'


def router(work, source, run):
    lte = ROOT/'probe/lte/fsg-efi'
    sources = [ROOT/'probe/virtualization/spx-model-select.c',
               *(lte/name for name in ('auto.c', 'transport.c', 'compat.c', 'external/cache.c'))]
    app = build_application(work, source, run, 'start.efi', sources,
                            ['-U_FORTIFY_SOURCE', '-DSPX_LTE_AUTO=1', r'-DSPX_SQ2_TARGET=L"\\EFI\\SQ2Nat\\el2launch.efi"'])
    # Our unsigned router is relinked into normal and rescue routes by disk_image.
    # Do not retain objcopy's checksum for the intermediate, unrouted PE.
    raw = bytearray(app.read_bytes())
    pe = int.from_bytes(raw[60:64], 'little')
    raw[pe+88:pe+92] = bytes(4)
    data = bytes(raw)
    validate_router(data)
    return data


def validate_router(data):
    tool = module('router_check', 'prepare-sq2-618-debug-entry.py')
    tool.unsigned_arm64_pe(data)
    routes = [s for _, _, s in tool.utf16_strings(data)]
    if any(routes.count(path) != 1 for path in (r'\EFI\SQ1Default\el2launch.efi', TARGET)):
        raise ValueError('Expected both SQ1 and SQ2 router targets')


def validate_pair(start, launcher, options):
    tool = module('launcher_check', 'prepare-sq2-618-debug-entry.py')
    validate_router(start)
    line = options.decode('ascii').strip()
    if tool.graphics_option(line) != 'sq2.vulkan=qcom':
        raise ValueError('Expected the original sq2.vulkan=qcom launcher input')
    if '\n' in line or '\r' in line or line.split().count('sq2.video.c2=experimental') != 1:
        raise ValueError('Expected one command line with the rescue substitution token')
    tool.inspect_efi(start, launcher, line, 'SQ2Nat', 'sq2.vulkan=qcom')
    tool.rewrite_efi(launcher, 'SQ2Nat', 'SQ2Res', 5, 'sq2.vulkan=qcom')


def validate_tcb(data):
    """Verify signed AArch64 PE32+ EFI/Windows boot executable."""
    if len(data) < 64 or data[:2] != b'MZ':
        raise ValueError('Expected signed AArch64 PE32+ tcblaunch.exe')
    pe = struct.unpack_from('<I', data, 60)[0]
    opt = pe + 24
    if opt + 152 > len(data) or data[pe:pe+4] != b'PE\0\0':
        raise ValueError('Expected signed AArch64 PE32+ tcblaunch.exe')
    if (struct.unpack_from('<H', data, pe+4)[0] != 0xaa64
            or struct.unpack_from('<H', data, opt)[0] != 0x20b
            or struct.unpack_from('<H', data, opt+68)[0] not in (10, 16)):
        raise ValueError('Expected signed AArch64 PE32+ tcblaunch.exe')
    sig_rva, sig_size = struct.unpack_from('<II', data, opt+112+32)
    if sig_rva == 0 or sig_size == 0 or sig_rva + sig_size > len(data):
        raise ValueError('Expected signed AArch64 PE32+ tcblaunch.exe')


def check_inputs(private):
    files = efi_inputs(private)
    for name in ('start.efi', *PAIR, 'tcblaunch.exe'):
        if not files[name].is_file():
            raise ValueError(f'Missing EFI input: {files[name]}. Run prepare-efi with a paired EL2 directory')
    validate_pair(*(files[n].read_bytes() for n in ('start.efi', *PAIR)))
    if files['tcblaunch.exe'] == private/'kernel-6.18/EFI/SQ2Nat/tcblaunch.exe':
        validate_tcb(files['tcblaunch.exe'].read_bytes())


def prepare(private, inputs=None, router_only=False, use_paired_tcb=False):
    if use_paired_tcb and router_only:
        raise ValueError('--use-paired-tcb cannot be combined with --router-only')
    private = private.resolve()
    dest = private/'kernel-6.18/EFI/SQ2Nat'
    prepared = prepared_tcb(private)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = inputs or private.parent/'el2'
    tcb_used = None
    if not router_only:
        if use_paired_tcb:
            tcb_path = src/'tcblaunch.exe'
            if not tcb_path.is_file():
                raise ValueError(f'Missing paired TCB input: {tcb_path}. Supply tcblaunch.exe in --el2-inputs DIR')
        else:
            if not prepared.is_file():
                raise ValueError('Missing prepared Microsoft TCB: '+str(prepared))
            if (dest/'tcblaunch.exe').exists() and (dest/'tcblaunch.exe').read_bytes() != prepared.read_bytes():
                raise ValueError('Refusing to keep differing paired TCB without --use-paired-tcb')
        for name in PAIR:
            if not (src/name).is_file():
                raise ValueError(f'Missing paired EL2 input: {src/name}. Supply --el2-inputs DIR')
    logs = ROOT/'out'
    logs.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='spx-router-') as tmp, \
            tempfile.NamedTemporaryFile(dir=logs, prefix='router-', suffix='.log', delete=False) as log:
        def run(cmd):
            if subprocess.run(cmd, env=dict(os.environ, SOURCE_DATE_EPOCH="0"), stdout=log, stderr=subprocess.STDOUT).returncode:
                raise RuntimeError('Router compilation failed. See '+log.name)
        start = router(Path(tmp), private/'kernel-6.18/gnu-efi', run)
    payload = {'start.efi': start}
    if not router_only:
        for name in PAIR:
            payload[name] = (src/name).read_bytes()
        validate_pair(start, *(payload[n] for n in PAIR))
        if use_paired_tcb:
            tcb_used = (src/'tcblaunch.exe').read_bytes()
            validate_tcb(tcb_used)
            payload['tcblaunch.exe'] = tcb_used
        else:
            tcb_used = prepared.read_bytes()
            if (src/'tcblaunch.exe').exists() and (src/'tcblaunch.exe').read_bytes() != tcb_used:
                raise ValueError('EL2 input TCB differs from the prepared Microsoft TCB; pass --use-paired-tcb to stage it explicitly')
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)
        for name, data in payload.items():
            path = dest/name
            if path.is_symlink() or (path.exists() and path.read_bytes() != data):
                raise ValueError('Refusing to replace '+str(path))
            (stage/name).write_bytes(data)
        dest.mkdir(exist_ok=True)
        for name in payload:
            if not (dest/name).exists():
                (stage/name).rename(dest/name)
    return {'directory': str(dest), 'prepared': list(payload), 'log': log.name,
            'tcb_compared': not router_only and (src/'tcblaunch.exe').is_file(),
            'tcb_source': 'none' if router_only else ('paired-el2' if use_paired_tcb else 'surface-prepared'),
            'tcb_sha256': None if router_only else hashlib.sha256(tcb_used).hexdigest(),
            'tcb_matches_prepared': None if router_only else (prepared.is_file() and prepared.read_bytes() == tcb_used),
            'hardware_tested': False}
