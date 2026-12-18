from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from stock_user_status import snapshot


class StatusTests(unittest.TestCase):
    def test_setup_and_unlock_are_independent_of_encryption(self):
        values = {
            'am get-current-user': '10',
            'am get-started-user-state 10': 'RUNNING_UNLOCKED',
            'settings --user 10 get secure user_setup_complete': '1',
            'settings get global device_provisioned': '1',
            'getprop ro.crypto.state': 'unencrypted',
            'getprop init.svc.vendor.gatekeeper_nonsecure': 'running',
            'getprop init.svc.vendor.keymint-default': 'stopped',
        }
        result = snapshot(lambda *args: values.get(' '.join(args)))
        self.assertEqual(result['current_user'], 10)
        self.assertEqual(result['setup_complete'], '1')
        self.assertEqual(result['user_state'], 'RUNNING_UNLOCKED')
        self.assertEqual(result['crypto_state'], 'unencrypted')
        self.assertEqual(result['vendor.gatekeeper_nonsecure'], 'running')
        self.assertEqual(result['vendor.keymint-default'], 'stopped')
        self.assertIsNone(result['crypto_type'])

    def test_user_switch_discards_snapshot(self):
        users = iter(['0', '11'])
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            snapshot(lambda *args: next(users) if args == ('am', 'get-current-user') else None)

    def test_unknown_output_is_not_echoed_or_used_as_user_id(self):
        def read(*args):
            self.assertNotIn('--user', args)
            self.assertNotIn('get-started-user-state', args)
            return '1' if args == ('getprop', 'sys.boot_completed') else '10 private text'
        result = snapshot(read)
        self.assertIsNone(result['current_user'])
        self.assertNotIn('private', str(result))

    def test_no_access(self):
        with self.assertRaisesRegex(RuntimeError, 'No readable'):
            snapshot(lambda *args: None)
