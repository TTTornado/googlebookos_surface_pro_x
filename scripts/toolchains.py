"""Shared Linux/WSL tool discovery. Never install tools or create SDK aliases."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
CONFIG = json.loads((ROOT/'configs/toolchains.json').read_text(encoding='utf-8'))
ANDROID = CONFIG['android']
LOCAL = ROOT/'private/toolchains'
LLVM = Path('toolchains/llvm/prebuilt/linux-x86_64')


def advanced_control_key(override=None):
    default = os.environ.get('SPX_ADVANCED_CONTROL_KEYSTORE', ROOT/'private/advanced-control/signing.keystore')
    path = Path(os.environ.get(override, default) if override else default).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError('Existing signing keystore required: '+str(path))
    return path


def revision(root):
    try:
        props = (root/'source.properties').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    match = re.search(r'(?m)^\s*Pkg\.Revision\s*=\s*([^\r\n]+)', props)
    return match.group(1).strip() if match else ''


def executable(path):
    return path.is_file() and os.access(path, os.X_OK)


def sdk_paths(root):
    """Return platform jar and Build Tools, supporting sdkmanager and unpacked ZIPs."""
    root = Path(root)
    platform = Path('android-%s/android.jar' % ANDROID['api'])
    jar = root/'platforms'/platform
    if not jar.is_file():
        jar = root/platform
    major = str(ANDROID['build_tools_major'])
    versions = [p for p in (root/'build-tools').glob(major+'.*')
                if re.fullmatch(r'\d+(\.\d+)+', p.name)]
    versions.sort(key=lambda p: tuple(map(int, p.name.split('.'))), reverse=True)
    versions.append(root/'android-15')
    tools = next((p for p in versions if not sdk_errors(p)), versions[0])
    return jar, tools


def sdk_errors(tools):
    version = revision(tools) or (tools.name if tools.parent.name == 'build-tools' else '')
    errors = [] if version.startswith(str(ANDROID['build_tools_major'])+'.') else ['Build Tools 35.x']
    return errors + [name for name in ANDROID['sdk_tools'] if not executable(tools/name)]


def choose(explicit, variables, candidates, valid):
    if explicit:
        return Path(explicit).expanduser().resolve(), 'cli'
    for key in variables:
        if os.environ.get(key):
            return Path(os.environ[key]).expanduser().resolve(), key
    fallback = None
    for path, source in candidates:
        if valid(path):
            return path.resolve(), source
        if fallback is None and path.is_dir():
            fallback = path, source
    return fallback or (candidates[0][0], 'missing')


def caches():
    if os.environ.get('SPX_CACHE_ROOT'):
        yield Path(os.environ['SPX_CACHE_ROOT']).expanduser()/'sq2-graphics', 'SPX_CACHE_ROOT'
    yield Path.home()/'.cache/sq2-graphics', 'cache'
    yield Path('/mnt/spx-workspace/toolchains/sq2-graphics'), 'legacy'


def find_sdk(explicit=None):
    candidates = [(Path.home()/'Android/Sdk', 'system'), (Path('/opt/android-sdk'), 'system'),
                  (Path('/usr/lib/android-sdk'), 'system')]
    candidates += [(p/'sdk', origin) for p, origin in caches()] + [(LOCAL/'sdk', 'project')]

    def valid(root):
        jar, tools = sdk_paths(root)
        return jar.is_file() and not sdk_errors(tools)
    return choose(explicit, ('SQ2_ANDROID_SDK', 'ANDROID_HOME', 'ANDROID_SDK_ROOT'), candidates, valid)


def ndk_compiler(llvm):
    return llvm/('bin/aarch64-linux-android%s-clang++' % ANDROID['api'])


def android_cc(llvm=None):
    if os.environ.get('SQ2_ANDROID_CC'):
        return Path(os.environ['SQ2_ANDROID_CC']).expanduser()
    llvm = llvm or find_llvm()[0]
    return llvm/('bin/aarch64-linux-android%s-clang' % ANDROID['api'])


def find_llvm(explicit=None, sdk=None):
    if not explicit and os.environ.get('SQ2_NDK_LLVM'):
        return Path(os.environ['SQ2_NDK_LLVM']).expanduser().resolve(), 'SQ2_NDK_LLVM'
    sdk = sdk or find_sdk()[0]
    name = 'android-ndk-'+ANDROID['ndk']
    candidates = [(sdk/'ndk'/ANDROID['ndk_revision'], 'sdk'), (sdk/'ndk-bundle', 'sdk'),
                  (Path('/opt')/name, 'system'), (Path.home()/'.cache/ndk-r28c'/name, 'cache')]
    candidates += [(p/name, origin) for p, origin in caches()] + [(LOCAL/name, 'project')]
    compiler = shutil.which('aarch64-linux-android35-clang++')
    if compiler and len(Path(compiler).absolute().parents) >= 6:
        candidates.insert(0, (Path(compiler).absolute().parents[5], 'PATH'))
    root, source = choose(explicit, ('ANDROID_NDK_HOME', 'ANDROID_NDK_ROOT', 'NDK_HOME'), candidates,
                          lambda p: revision(p) == ANDROID['ndk_revision'] and executable(ndk_compiler(p/LLVM))
                          and executable(android_cc(p/LLVM)))
    return root/LLVM, source


def aidl():
    return Path(os.environ.get('SQ2_AIDL_BIN') or sdk_paths(find_sdk()[0])[1]/'aidl')


def platform_root():
    return Path(os.getenv('SPX_PLATFORM_ROOT', Path.home()/'.cache/spx-platform')).expanduser().resolve()


def platform_path(variable, relative):
    """Resolve AOSP inputs separately from the SDK and NDK."""
    if os.environ.get(variable):
        return Path(os.environ[variable]).expanduser().resolve()
    if (platform_root()/'PLATFORM.json').is_file() or os.getenv('SPX_PLATFORM_ROOT'):
        return platform_root()/'platform/toolchains'/relative
    roots = [ROOT/'private/sources']
    if os.environ.get('SPX_CACHE_ROOT'):
        roots.append(Path(os.environ['SPX_CACHE_ROOT']))
    roots += [Path.home()/'.cache', Path('/mnt/spx-workspace/toolchains')]
    return next((root/relative for root in roots if (root/relative).exists()), roots[0]/relative)


def binder_lib(private=None):
    if os.environ.get('SQ2_BINDER_LIB'):
        return Path(os.environ['SQ2_BINDER_LIB']).expanduser().resolve()
    if (platform_root()/'PLATFORM.json').is_file() or os.getenv('SPX_PLATFORM_ROOT'):
        return platform_root()/'platform/lib64/libbinder_ndk.so'
    lib = (private or ROOT/'private/build-inputs')/'lte/libbinder_ndk.so'
    legacy = Path('/mnt/spx-workspace/chromebookOS/out/hybrid-finish-platform-integrated-20261116-v2/platform/lib64/libbinder_ndk.so')
    return legacy if not lib.exists() and legacy.is_file() else lib


def cross_prefix(explicit=None):
    prefix = explicit or os.environ.get('CROSS_COMPILE')
    if prefix:
        return os.path.abspath(os.path.expanduser(prefix)) if '/' in prefix else prefix
    default = CONFIG['kernel_prefix']
    if shutil.which(default+'gcc'):
        return default
    local = str(LOCAL/'bin'/default)
    return local if shutil.which(local+'gcc') else None


def version(command):
    flag = {'java': '-version', 'javac': '-version', 'keytool': '-version',
            'dtc': '-v'}.get(Path(command).name, '--version')
    try:
        result = subprocess.run([command, flag], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors='replace', timeout=5, stdin=subprocess.DEVNULL)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip().splitlines()[0][:180]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ''


def build_environment(args):
    """Resolve explicit Android overrides before loading build components."""
    env = {}
    lib = binder_lib(getattr(args, 'private_root', None))
    if lib.is_file():
        env['SQ2_BINDER_LIB'] = str(lib.resolve())
    sdk, _ = find_sdk(getattr(args, 'android_sdk', None))
    llvm, _ = find_llvm(getattr(args, 'android_ndk', None), sdk)
    if getattr(args, 'android_sdk', None) or sdk_paths(sdk)[0].is_file():
        env['SQ2_ANDROID_SDK'] = str(sdk)
    if getattr(args, 'android_ndk', None) or ndk_compiler(llvm).is_file():
        env['SQ2_NDK_LLVM'] = str(llvm)
        env['SQ2_ANDROID_CC'] = str(android_cc(llvm))
        if len(llvm.parents) >= 4:
            env['ANDROID_NDK_HOME'] = str(llvm.parents[3])
    if os.environ.get('JAVA_HOME'):
        env['PATH'] = str(Path(os.environ['JAVA_HOME'])/'bin')+os.pathsep+os.environ.get('PATH', '')
    return env
