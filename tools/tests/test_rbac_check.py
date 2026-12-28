# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/rbac_check.py, on a report in the shape of Kubescape's JSON output."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rbac_check as rc  # noqa: E402

REPORT = {
    'resources': [
        {'resourceID': 'r1', 'object': {'kind': 'ClusterRole', 'metadata': {'name': 'argocd-application-controller'}}},
        {'resourceID': 'r2', 'object': {'kind': 'Role', 'metadata': {'name': 'impersonator', 'namespace': 'wordpress'}}},
        {'resourceID': 'r3', 'object': {'kind': 'Role', 'metadata': {'name': 'reader', 'namespace': 'wordpress'}}},
    ],
    'results': [
        {'resourceID': 'r1', 'controls': [{'controlID': 'C-0035', 'status': {'status': 'failed'}}]},
        {'resourceID': 'r2', 'controls': [{'controlID': 'C-0065', 'status': {'status': 'failed'}}]},
        {'resourceID': 'r3', 'controls': [{'controlID': 'C-0065', 'status': {'status': 'passed'}}]},
    ],
}

ACCEPTED = """\
accepted:
  - control: C-0035
    kind: ClusterRole
    name: argocd-application-controller
    reason: Argo CD manages every kind of object.
"""


class Check(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.results = Path(self.dir.name, 'results.json')
        self.accepted = Path(self.dir.name, 'accepted.yaml')
        self.accepted.write_text(ACCEPTED)

    def tearDown(self):
        self.dir.cleanup()

    def test_lists_only_failed_rbac_controls(self):
        self.assertEqual(rc.findings(REPORT), [
            ('C-0035', 'ClusterRole', '', 'argocd-application-controller'),
            ('C-0065', 'Role', 'wordpress', 'impersonator'),
        ])

    def test_fails_on_a_finding_not_accepted(self):
        self.results.write_text(json.dumps(REPORT))
        self.assertEqual(rc.main(['--results', str(self.results), '--accepted', str(self.accepted)]), 1)

    def test_passes_when_every_finding_is_accepted(self):
        report = {**REPORT, 'results': REPORT['results'][:1]}
        self.results.write_text(json.dumps(report))
        self.assertEqual(rc.main(['--results', str(self.results), '--accepted', str(self.accepted)]), 0)

    def test_refuses_an_entry_without_a_reason(self):
        self.accepted.write_text('accepted:\n  - control: C-0035\n    kind: ClusterRole\n    name: x\n')
        with self.assertRaises(ValueError):
            rc.accepted(self.accepted)


if __name__ == '__main__':
    unittest.main()
