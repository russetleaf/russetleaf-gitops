# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/talos_handover.py: parsing the dry run and matching the inventory."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import talos_handover as th  # noqa: E402

DRY_RUN = """updating manifests (dry run)
 < unchanged Secret/kube-system/bootstrap-token-abc
 < Pruned Role/argocd/argocd-dex-server
 < Pruned ClusterRole/cilium-operator
 < Pruned RoleBinding/cilium-secrets/cilium-tlsinterception-secrets
--- a/rbac.authorization.k8s.io/v1.Role/argocd/argocd-dex-server
-  - delete
""".splitlines()


class PrunedObjects(unittest.TestCase):
    def test_reads_only_pruned_lines(self):
        self.assertEqual(th.pruned_objects(DRY_RUN), {
            ('argocd', 'argocd-dex-server', 'Role'),
            ('', 'cilium-operator', 'ClusterRole'),
            ('cilium-secrets', 'cilium-tlsinterception-secrets', 'RoleBinding'),
        })


class Plan(unittest.TestCase):
    def test_matches_keys_and_keeps_talos_objects(self):
        keys = [
            'argocd_argocd-dex-server_rbac.authorization.k8s.io_Role',
            '_cilium-operator_rbac.authorization.k8s.io_ClusterRole',
            'kube-system_coredns_apps_Deployment',
        ]
        found, targets, missing = th.plan(th.pruned_objects(DRY_RUN), keys)
        self.assertEqual(sorted(found), sorted(keys[:2]))
        self.assertIn(('', 'cilium-operator', 'rbac.authorization.k8s.io', 'ClusterRole'), targets)
        self.assertEqual(missing, [('cilium-secrets', 'cilium-tlsinterception-secrets', 'RoleBinding')])

    def test_core_group_key(self):
        self.assertEqual(th.parse_key('_argocd__Namespace'), ('', 'argocd', '', 'Namespace'))
        self.assertEqual(th.resource('', 'Namespace', 'argocd'), 'Namespace/argocd')
        self.assertEqual(th.resource('apps', 'Deployment', 'x'), 'Deployment.apps/x')

    def test_rbac_colon_key(self):
        self.assertEqual(
            th.parse_key('_system__coredns_rbac.authorization.k8s.io_ClusterRole'),
            ('', 'system:coredns', 'rbac.authorization.k8s.io', 'ClusterRole'))
        self.assertEqual(
            th.parse_key('_system__coredns_rbac.authorization.k8s.io_ClusterRoleBinding'),
            ('', 'system:coredns', 'rbac.authorization.k8s.io', 'ClusterRoleBinding'))

    def test_namespaced_key(self):
        self.assertEqual(th.parse_key('kube-system_coredns_apps_Deployment'),
                         ('kube-system', 'coredns', 'apps', 'Deployment'))
        self.assertEqual(th.parse_key('kube-system_kube-dns__Service'),
                         ('kube-system', 'kube-dns', '', 'Service'))

    def test_rejects_leftover_underscore(self):
        for key in ('_a_b_rbac.authorization.k8s.io_ClusterRole',
                    '_a___b_rbac.authorization.k8s.io_ClusterRole',
                    'kube-system_a_b_apps_Deployment'):
            with self.assertRaises(ValueError):
                th.parse_key(key)

    def test_rejects_unexpected_keys(self):
        with self.assertRaises(ValueError):
            th.parse_key('not-a-key')


if __name__ == '__main__':
    unittest.main()
