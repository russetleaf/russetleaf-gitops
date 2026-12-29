# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/rbac_check.py, on a report in the shape of Kubescape's JSON output.

Kubescape v4.0.23 reports C-0035 and C-0065 on the subject (kind, namespace and name at
the top level of the object), with the binding and the role in relatedObjects, as its run
on the rendered manifests showed on 2026-12-28.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rbac_check as rc  # noqa: E402


def subject(kind, namespace, name, role_kind, role_name, role_namespace=''):
    """A failed resource as Kubescape reports it: the subject, with its binding and role."""
    role_meta = {'name': role_name, **({'namespace': role_namespace} if role_namespace else {})}
    binding_kind = 'RoleBinding' if role_kind == 'Role' else 'ClusterRoleBinding'
    return {
        'kind': kind, 'name': name, **({'namespace': namespace} if namespace else {}),
        'relatedObjects': [
            {'kind': binding_kind, 'metadata': role_meta, 'roleRef': {'kind': role_kind, 'name': role_name},
             'subjects': [{'kind': kind, 'name': name, 'namespace': namespace}]},
            {'kind': role_kind, 'metadata': role_meta, 'rules': [{'apiGroups': ['*'], 'resources': ['*'], 'verbs': ['*']}]},
        ],
    }


REPORT = {
    'resources': [
        {'resourceID': 'r1', 'object': subject('ServiceAccount', 'argocd', 'argocd-application-controller',
                                               'ClusterRole', 'argocd-application-controller')},
        {'resourceID': 'r2', 'object': subject('ServiceAccount', 'wordpress', 'site', 'Role', 'impersonator', 'wordpress')},
        {'resourceID': 'r3', 'object': subject('ServiceAccount', 'wordpress', 'reader', 'Role', 'reader', 'wordpress')},
    ],
    'results': [
        {'resourceID': 'r1', 'controls': [{'controlID': 'C-0035', 'status': {'status': 'failed'}}]},
        {'resourceID': 'r2', 'controls': [{'controlID': 'C-0065', 'status': {'status': 'failed'}}]},
        {'resourceID': 'r3', 'controls': [{'controlID': 'C-0065', 'status': {'status': 'passed'}}]},
    ],
}

ARGOCD_SA = 'ServiceAccount argocd/argocd-application-controller'

ACCEPTED = f"""\
accepted:
  - control: C-0035
    kind: ClusterRole
    name: argocd-application-controller
    subject: {ARGOCD_SA}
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

    def run_check(self, report):
        self.results.write_text(json.dumps(report))
        return rc.main(['--results', str(self.results), '--accepted', str(self.accepted)])

    def test_lists_only_failed_rbac_controls_by_role_and_subject(self):
        self.assertEqual(rc.findings(REPORT), [
            ('C-0035', 'ClusterRole', '', 'argocd-application-controller', ARGOCD_SA),
            ('C-0065', 'Role', 'wordpress', 'impersonator', 'ServiceAccount wordpress/site'),
        ])

    def test_fails_on_a_finding_not_accepted(self):
        self.assertEqual(self.run_check(REPORT), 1)

    def test_passes_when_every_finding_is_accepted(self):
        self.assertEqual(self.run_check({**REPORT, 'results': REPORT['results'][:1]}), 0)

    def test_an_accepted_role_bound_to_another_subject_is_a_new_finding(self):
        other = subject('ServiceAccount', 'wordpress', 'site', 'ClusterRole', 'argocd-application-controller')
        report = {'resources': [{'resourceID': 'r9', 'object': other}],
                  'results': [{'resourceID': 'r9', 'controls': [{'controlID': 'C-0035', 'status': {'status': 'failed'}}]}]}
        self.assertEqual(self.run_check(report), 1)

    def test_a_role_reported_without_a_subject_is_keyed_on_its_metadata(self):
        role = {'kind': 'ClusterRole', 'metadata': {'name': 'wide'}}
        self.assertEqual(rc.resource_key(role), ('ClusterRole', '', 'wide', ''))

    def test_refuses_a_resource_with_no_role_kind_or_name(self):
        with self.assertRaises(ValueError):
            rc.resource_key({'kind': 'ServiceAccount', 'name': 'x', 'namespace': 'y'})

    def test_refuses_an_entry_without_a_reason(self):
        self.accepted.write_text('accepted:\n  - control: C-0035\n    kind: ClusterRole\n    name: x\n')
        with self.assertRaises(ValueError):
            rc.accepted(self.accepted)


if __name__ == '__main__':
    unittest.main()
