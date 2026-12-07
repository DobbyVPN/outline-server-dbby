import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from caddy_dbby_sdk import CORE, TRANSPORTS, verify_modules


class SDKPolicyTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads((Path(__file__).resolve().parents[1] / 'caddy-dbby.lock.json').read_text())
        sdk = self.lock['sdk']; replacement = sdk['core_replacement']
        self.modules = [{'path': CORE, 'version': sdk['core'],
                         'replace_path': replacement['module'], 'replace_version': replacement['version']},
                        *[{'path': path, 'version': sdk[field]} for field, path in TRANSPORTS.items()]]

    def test_published_core_fork_and_stock_transports_pass(self):
        result = verify_modules(self.modules, self.lock)
        self.assertEqual(result['core']['effective_replacement'], self.lock['sdk']['core_replacement'])

    def test_same_version_without_gost_fork_is_rejected(self):
        self.modules[0].pop('replace_path'); self.modules[0].pop('replace_version')
        with self.assertRaisesRegex(ValueError, 'replacement'): verify_modules(self.modules, self.lock)

    def test_old_fork_release_is_rejected(self):
        self.modules[0]['replace_version'] = 'v0.0.24-dobby.1'
        with self.assertRaisesRegex(ValueError, 'replacement'): verify_modules(self.modules, self.lock)

    def test_x_fork_cannot_silently_change_the_quic_policy(self):
        self.modules[1]['replace_path'] = 'github.com/DobbyVPN/outline-sdk-dbby/x'
        with self.assertRaisesRegex(ValueError, 'Unexpected transport replacement'): verify_modules(self.modules, self.lock)

    def test_changed_quic_version_requires_a_new_lock(self):
        self.modules[2]['version'] = 'v0.66.0'
        with self.assertRaisesRegex(ValueError, 'transport version differs'): verify_modules(self.modules, self.lock)

    def test_missing_transport_is_a_failed_gate(self):
        self.modules.pop()
        with self.assertRaisesRegex(ValueError, 'transport version differs'): verify_modules(self.modules, self.lock)


if __name__ == '__main__': unittest.main()
