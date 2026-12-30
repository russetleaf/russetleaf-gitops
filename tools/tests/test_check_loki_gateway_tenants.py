# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_loki_gateway_tenants.py."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_loki_gateway_tenants as c  # noqa: E402

GOOD = {'gateway': {'enabled': True, 'basicAuth': {'enabled': True}},
        'loki': {'tenants': [{'name': 'apps'}, {'name': 'security'}]}}


class Problems(unittest.TestCase):
    def test_good_values_pass(self):
        self.assertEqual(c.problems(GOOD), [])

    def test_empty_tenants_fail(self):
        values = {**GOOD, 'loki': {'tenants': []}}
        self.assertEqual(len(c.problems(values)), 1)

    def test_missing_tenants_fail(self):
        values = {'gateway': GOOD['gateway'], 'loki': {}}
        self.assertEqual(len(c.problems(values)), 1)

    def test_tenant_without_name_fails(self):
        values = {**GOOD, 'loki': {'tenants': [{'name': 'apps'}, {}]}}
        self.assertEqual(len(c.problems(values)), 1)

    def test_basic_auth_off_fails(self):
        values = {**GOOD, 'gateway': {'enabled': True}}
        self.assertEqual(len(c.problems(values)), 1)

    def test_gateway_off_passes(self):
        self.assertEqual(c.problems({'gateway': {'enabled': False}, 'loki': {}}), [])

    def test_the_repository_values_pass(self):
        import yaml
        self.assertEqual(c.problems(yaml.safe_load(c.DEFAULT.read_text())), [])


if __name__ == '__main__':
    unittest.main()
