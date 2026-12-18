"""Synthetic boot files and DE directories for host OTA tests."""
import gzip

from stock_user_payload import ANCHOR, FBE_OPTION, OTA_DATA_POLICY, cpio_module


def initrd(tag, option=FBE_OPTION, init=ANCHOR):
    cpio = cpio_module()
    files = {
        'init': init,
        'etc/fstab.sq2-native': f'dev /data ext4 rw wait,{option}\n'.encode(),
        'etc/spx-ota-info': f'SPX_DATA_POLICY={OTA_DATA_POLICY}\n'.encode(),
        'etc/tag': tag,
        'TRAILER!!!': b'',
    }
    return gzip.compress(b''.join(cpio.entry(k, v, 0o100755) for k, v in files.items()), mtime=0)


def compatible_data(root):
    user = root / 'user_de/17'
    user.mkdir(parents=True, exist_ok=True)
    (user / 'v2').touch()
    (root / 'spx-ota-info').write_text(f'SPX_DATA_POLICY={OTA_DATA_POLICY}\n')
    return str(root)
