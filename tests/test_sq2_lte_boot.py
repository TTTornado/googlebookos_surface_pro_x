"""Exercise the startup's zygote selection against multiple live process shapes."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BootSelection(unittest.TestCase):
    def test_selects_init_child_not_app_zygote(self):
        text = (ROOT/'probe/lte/lte-framework-boot').read_text()
        block = text[text.index(' zygote=\n'):text.index(' test -n "$zygote"')]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for pid, parent in [(3120, 1), (6190, 3120)]:
                (base/str(pid)).mkdir()
                (base/str(pid)/'status').write_text(f'Name:\tzygote64\nPPid:\t{parent}\n')
            block = block.replace('/proc/', tmp+'/')
            for order in ['6190 3120', '3120 6190']:
                script = 'android(){ echo "'+order+'"; }\n'+block+'\nprintf "%s" "$zygote"\n'
                self.assertEqual(subprocess.check_output(['sh','-c',script], text=True), '3120')
            script = 'android(){ echo 6190; }\n'+block+'\ntest -n "$zygote"\n'
            self.assertNotEqual(subprocess.run(['sh','-c',script]).returncode, 0)


    def test_uses_retained_firmware_and_kernel_modules(self):
        boot = (ROOT/'probe/lte/lte-framework-boot').read_text()
        gpu = (ROOT/'probe/test2/prepare-native-gpu').read_text()
        self.assertIn('cp -a /lib/firmware/. "$dest/"', gpu)
        self.assertIn('/debug_ramdisk/sq2-firmware/qcom/sc8180x/sq2/ipa_fws.elf', boot)
        self.assertNotIn('/sys/module/firmware_class/parameters/path', boot)
        self.assertLess(boot.index('test -f /run/lte-unit-seeded'), boot.index('modprobe ipa_sq2_lab'))
        self.assertLess(boot.index('modprobe ipa_sq2_lab'), boot.index('modprobe rmnet'))
        self.assertNotIn('insmod ', boot)

    def test_seed_precedes_modem_and_skips_wifi_only(self):
        source = (ROOT/'probe/test2/wifi-services').read_text()
        block = source[source.index('if lte-unit-guard;'):source.index('qrtr-ns -f')]
        self.assertLess(source.index('lte-unit-seed'), source.index('el2-rmtfs-start'))
        for allowed, expected in ((0, 'seed'), (1, '')):
            script = 'lte-unit-guard() { return %s; }\nlte-unit-seed() { echo seed; }\n' % allowed
            output = subprocess.check_output(['bash', '-c', script+block], text=True)
            self.assertEqual(output.strip(), expected)


if __name__ == '__main__':
    unittest.main()
