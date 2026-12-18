"""Read one allowlisted status snapshot from an already authorized Android device."""
import argparse
import json
import re
import subprocess


def snapshot(read):
    def value(command, choices):
        raw = read(*command)
        return raw if raw in choices else None

    def current():
        raw = read('am', 'get-current-user')
        return int(raw) if raw and re.fullmatch('[0-9]{1,6}', raw) else None

    flags = ('0', '1')
    result = {
        'boot_completed': value(('getprop', 'sys.boot_completed'), flags),
        'headless': value(('cmd', 'user', 'is-headless-system-user-mode'), ('true', 'false')),
        'provisioned': value(('settings', 'get', 'global', 'device_provisioned'), flags),
        'crypto_state': value(('getprop', 'ro.crypto.state'), ('encrypted', 'unencrypted', 'unsupported')),
        'crypto_type': value(('getprop', 'ro.crypto.type'), ('file', 'block')),
    }
    for name in ('vendor.keymint-default', 'vendor.gatekeeper_nonsecure', 'gatekeeperd', 'keystore2', 'vold'):
        result[name] = value(('getprop', 'init.svc.' + name), ('running', 'stopped', 'restarting', 'stopping'))
    uid = current()
    result.update(current_user=uid, user_state=None, setup_complete=None)
    if uid is not None:
        state = value(('am', 'get-started-user-state', str(uid)),
                      ('BOOTING', 'RUNNING_LOCKED', 'RUNNING_UNLOCKING', 'RUNNING_UNLOCKED',
                       'STOPPING', 'SHUTDOWN'))
        setup = value(('settings', '--user', str(uid), 'get', 'secure', 'user_setup_complete'), flags)
        if current() != uid:
            raise RuntimeError('Foreground user changed or became unavailable. Retry the snapshot.')
        result.update(user_state=state, setup_complete=setup)
    if all(v is None for v in result.values()):
        raise RuntimeError('No readable status. Check the device and ADB authorization.')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-s', '--serial', required=True)
    args = parser.parse_args()

    def read(*command):
        proc = subprocess.run(['adb', '-s', args.serial, 'shell', *command],
                              capture_output=True, timeout=10)
        if proc.returncode == 0:
            return proc.stdout.decode('utf-8', errors='replace').strip()
        return None

    try:
        print(json.dumps(snapshot(read), indent=2))
    except (OSError, subprocess.TimeoutExpired):
        parser.exit(1, 'ADB unavailable or timed out. Check platform-tools and USB connection.\n')
    except RuntimeError as error:
        parser.exit(1, str(error) + '\n')


if __name__ == '__main__':
    main()
