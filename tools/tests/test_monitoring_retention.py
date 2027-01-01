# This program is licensed under the terms of the GNU General Public License v3.0.
"""Prometheus on rl-onprem keeps the WordPress SLO's 28-day window (step 5.2, decision 5A).

The russetleaf-docs spec for step 5.2, decision 5, answered A: Prometheus's retention is
raised from 15 to 30 days in platform/monitoring/overlays/onprem/values.yaml, so the
SLO's 28-day window is computed from raw samples rather than cut short.
"""
import re
import unittest
from pathlib import Path

import yaml

VALUES = Path(__file__).resolve().parents[2] / 'platform/monitoring/overlays/onprem/values.yaml'
SLO_WINDOW_DAYS = 28
UNITS = {'h': 1 / 24, 'd': 1, 'w': 7, 'y': 365}


def days(duration):
    """Prometheus's retention duration (such as 30d or 720h) in days."""
    match = re.fullmatch(r'(\d+)([hdwy])', str(duration))
    if not match:
        raise ValueError(f'not a retention duration: {duration!r}')
    return int(match.group(1)) * UNITS[match.group(2)]


class Days(unittest.TestCase):
    def test_units(self):
        self.assertEqual(days('30d'), 30)
        self.assertEqual(days('720h'), 30)
        self.assertEqual(days('2w'), 14)

    def test_refuses_other_forms(self):
        with self.assertRaises(ValueError):
            days('30 days')


class Retention(unittest.TestCase):
    def setUp(self):
        self.spec = yaml.safe_load(VALUES.read_text())['prometheus']['prometheusSpec']

    def test_retention_is_decision_5a(self):
        self.assertEqual(self.spec['retention'], '30d')

    def test_retention_covers_the_slo_window(self):
        self.assertGreater(days(self.spec['retention']), SLO_WINDOW_DAYS)

    def test_size_cap_is_set(self):
        self.assertRegex(str(self.spec['retentionSize']), r'^\d+(GiB|GB|TiB|TB)$')


if __name__ == '__main__':
    unittest.main()
