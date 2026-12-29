# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_tenants.py, on in-memory objects for a test tenant example."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_tenants  # noqa: E402

GROUP = 'oidc:russetleaf-example-developer@russetleaf.dev'


def namespace(name):
    return {'kind': 'Namespace', 'metadata': {
        'name': name,
        'labels': {'russetleaf.dev/tenant': 'example', 'russetleaf.dev/own-quota': 'true'},
        'annotations': {'russetleaf.dev/image-repository': 'ghcr.io/russetleaf/example'}}}


def good_docs():
    docs = [namespace('example'), namespace('example-staging')]
    for ns in ('example', 'example-staging'):
        docs.append({'kind': 'ResourceQuota', 'metadata': {'name': 'example', 'namespace': ns}})
        docs.append({'kind': 'LimitRange', 'metadata': {'name': 'example', 'namespace': ns}})
        docs.append({'kind': 'RoleBinding', 'metadata': {'name': 'developer-view', 'namespace': ns},
                     'subjects': [{'kind': 'Group', 'name': GROUP}]})
    docs.append({'kind': 'AppProject', 'metadata': {'name': 'example'}, 'spec': {
        'destinations': [{'namespace': 'example'}, {'namespace': 'example-staging'}],
        'namespaceResourceBlacklist': [{'group': g, 'kind': k} for g, k in check_tenants.BLACKLIST]}})
    return docs


class CheckTenantTest(unittest.TestCase):
    def test_good_tenant_has_no_problems(self):
        self.assertEqual(check_tenants.check_tenant('example', good_docs(), {'example-staging'}), [])

    def test_missing_staging_deny_is_reported(self):
        problems = check_tenants.check_tenant('example', good_docs(), set())
        self.assertEqual(problems, ['example: AppProject staging lacks the destination !example-staging'])

    def test_placeholder_group_is_reported(self):
        docs = good_docs()
        docs[4]['subjects'][0]['name'] = 'oidc:russetleaf-TENANT-developer@russetleaf.dev'
        problems = check_tenants.check_tenant('example', docs, {'example-staging'})
        self.assertTrue(any('TENANT' in p for p in problems))

    def test_cluster_kinds_and_wide_destination_are_reported(self):
        docs = good_docs()
        docs[-1]['spec']['clusterResourceWhitelist'] = [{'group': '*', 'kind': '*'}]
        docs[-1]['spec']['destinations'].append({'namespace': 'wordpress'})
        problems = check_tenants.check_tenant('example', docs, {'example-staging'})
        self.assertEqual(len(problems), 2)

    def test_staging_denies_read_from_projects(self):
        text = ('kind: AppProject\nmetadata:\n  name: staging\nspec:\n  destinations:\n'
                '    - namespace: "*-staging"\n    - namespace: "!example-staging"\n')
        self.assertEqual(check_tenants.staging_denies(text), {'example-staging'})


if __name__ == '__main__':
    unittest.main()
