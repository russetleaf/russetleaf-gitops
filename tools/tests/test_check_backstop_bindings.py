# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_backstop_bindings.py: the repo's backstop passes, and each way of
narrowing a policy or its binding fails."""
import contextlib
import copy
import io
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_backstop_bindings as cbb  # noqa: E402

SOURCES = sorted(cbb.BACKSTOP.glob('*.yaml'))
NAME = 'backstop-allowed-registries'


def backstop():
    """The repo's backstop objects, as parsed dicts, keyed by (kind, name)."""
    return {(o['kind'], o['metadata']['name']): o for _, o in cbb.objects(SOURCES)}


def run(objs, expected=None):
    """The problems found in the objects, written to one rendered file."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, 'kyverno-policies.yaml')
        path.write_text(yaml.safe_dump_all(objs))
        return cbb.problems([path], expected)


def changed(kind, name, change):
    """The repo's backstop with one object changed by `change(obj)`."""
    objs = copy.deepcopy(backstop())
    change(objs[(kind, name)])
    return list(objs.values())


def binding(change):
    return changed('ValidatingAdmissionPolicyBinding', NAME, change)


def policy(change):
    return changed('ValidatingAdmissionPolicy', NAME, change)


class Repository(unittest.TestCase):
    def test_the_source_files_pass(self):
        # Catches a narrowed base file in CI's "Test the tools" step, before rendering.
        self.assertEqual(cbb.problems(SOURCES), [])

    def test_every_expected_rule_is_in_the_repo(self):
        names = {n for _, n in backstop()}
        self.assertEqual(names, set(cbb.EXPECTED))

    def test_other_files_in_a_rendered_folder_are_ignored(self):
        other = {'apiVersion': 'apps/v1', 'kind': 'Deployment', 'metadata': {'name': 'x'}}
        self.assertEqual(run(list(backstop().values()) + [other]), [])


class Bindings(unittest.TestCase):
    def test_a_namespace_selector_fails(self):
        found = run(binding(lambda b: b['spec'].update(matchResources={'namespaceSelector': {
            'matchExpressions': [{'key': 'kubernetes.io/metadata.name', 'operator': 'NotIn',
                                  'values': ['kube-system']}]}})))
        self.assertEqual(len(found), 1)
        self.assertIn('namespaceSelector is set', found[0])

    def test_an_empty_selector_matches_everything(self):
        self.assertEqual(run(binding(lambda b: b['spec'].update(
            matchResources={'namespaceSelector': {}, 'objectSelector': {}}))), [])

    def test_an_object_selector_fails(self):
        found = run(binding(lambda b: b['spec'].update(
            matchResources={'objectSelector': {'matchLabels': {'app': 'x'}}})))
        self.assertIn('objectSelector is set', found[0])

    def test_exclude_resource_rules_fail(self):
        found = run(binding(lambda b: b['spec'].update(matchResources={'excludeResourceRules': [
            {'apiGroups': [''], 'apiVersions': ['v1'], 'operations': ['CREATE'],
             'resources': ['pods'], 'resourceNames': ['x']}]})))
        self.assertIn('excludeResourceRules is set', found[0])

    def test_resource_rules_missing_a_kind_fail(self):
        found = run(binding(lambda b: b['spec'].update(matchResources={'resourceRules': [
            {'apiGroups': [''], 'apiVersions': ['v1'], 'operations': ['CREATE', 'UPDATE'],
             'resources': ['pods']}]})))
        self.assertEqual(found, [
            f'{NAME} (kyverno-policies.yaml) binding matchResources: does not match '
            'CREATE pods/ephemeralcontainers (v1)',
            f'{NAME} (kyverno-policies.yaml) binding matchResources: does not match '
            'UPDATE pods/ephemeralcontainers (v1)'])

    def test_wildcard_resource_rules_pass(self):
        self.assertEqual(run(binding(lambda b: b['spec'].update(matchResources={'resourceRules': [
            {'apiGroups': ['*'], 'apiVersions': ['*'], 'operations': ['*'],
             'resources': ['pods', 'pods/*']}]}))), [])

    def test_resource_names_and_scope_fail(self):
        found = run(binding(lambda b: b['spec'].update(matchResources={'resourceRules': [
            {'apiGroups': [''], 'apiVersions': ['v1'], 'operations': ['*'],
             'resources': ['*/*'], 'resourceNames': ['x'], 'scope': 'Namespaced'}]})))
        self.assertEqual(len(found), 2)
        self.assertIn('resourceNames', found[0])
        self.assertIn('scope is Namespaced', found[1])

    def test_match_policy_exact_fails(self):
        found = run(binding(lambda b: b['spec'].update(matchResources={'matchPolicy': 'Exact'})))
        self.assertIn('matchPolicy is Exact', found[0])

    def test_warn_alone_fails(self):
        found = run(binding(lambda b: b['spec'].update(validationActions=['Warn'])))
        self.assertIn('hold neither Audit nor Deny', found[0])

    def test_deny_passes(self):
        self.assertEqual(run(binding(lambda b: b['spec'].update(validationActions=['Deny']))), [])

    def test_a_missing_binding_fails(self):
        objs = [o for (k, n), o in backstop().items()
                if not (k == 'ValidatingAdmissionPolicyBinding' and n == NAME)]
        self.assertEqual(run(objs), [f'{NAME}: needs exactly one binding named {NAME}; found: none'])

    def test_a_second_binding_fails(self):
        extra = copy.deepcopy(backstop()[('ValidatingAdmissionPolicyBinding', NAME)])
        extra['metadata']['name'] = 'narrow'
        found = run(list(backstop().values()) + [extra])
        self.assertEqual(found[0], f'{NAME}: needs exactly one binding named {NAME}; '
                                   'found: backstop-allowed-registries, narrow')

    def test_a_binding_to_another_policy_fails(self):
        found = run(binding(lambda b: b['spec'].update(policyName='other')))
        self.assertEqual(found, [f'{NAME}: needs exactly one binding named {NAME}; found: none'])


class Policies(unittest.TestCase):
    def test_a_policy_missing_a_resource_fails(self):
        def drop(p):
            p['spec']['matchConstraints']['resourceRules'][0]['resources'] = ['pods']
        found = run(policy(drop))
        self.assertEqual(len(found), 2)
        self.assertIn('matchConstraints: does not match CREATE pods/ephemeralcontainers', found[0])

    def test_a_policy_missing_an_operation_fails(self):
        def drop(p):
            p['spec']['matchConstraints']['resourceRules'][0]['operations'] = ['CREATE']
        found = run(policy(drop))
        self.assertEqual(len(found), 2)
        self.assertTrue(all('does not match UPDATE' in line for line in found))

    def test_a_policy_namespace_selector_fails(self):
        def narrow(p):
            p['spec']['matchConstraints']['namespaceSelector'] = {'matchLabels': {'a': 'b'}}
        self.assertIn('namespaceSelector is set', run(policy(narrow))[0])

    def test_a_policy_with_no_rules_fails(self):
        found = run(policy(lambda p: p['spec']['matchConstraints'].pop('resourceRules')))
        self.assertEqual(found, [f'{NAME} (kyverno-policies.yaml) matchConstraints: no resourceRules'])

    def test_a_missing_policy_fails(self):
        objs = [o for (k, n), o in backstop().items()
                if not (k == 'ValidatingAdmissionPolicy' and n == NAME)]
        self.assertEqual(run(objs), [f'{NAME}: 0 ValidatingAdmissionPolicy objects, not 1'])

    def test_an_unlisted_backstop_fails(self):
        extra = copy.deepcopy(backstop()[('ValidatingAdmissionPolicy', NAME)])
        extra['metadata']['name'] = 'backstop-new-rule'
        self.assertEqual(run(list(backstop().values()) + [extra]), [
            'backstop-new-rule: a backstop policy the check does not list (add it to EXPECTED)'])


class Resources(unittest.TestCase):
    def test_wildcards(self):
        self.assertTrue(cbb.matches_resource('*', 'pods'))
        self.assertFalse(cbb.matches_resource('*', 'pods/ephemeralcontainers'))
        self.assertTrue(cbb.matches_resource('*/*', 'pods/ephemeralcontainers'))
        self.assertTrue(cbb.matches_resource('pods/*', 'pods/ephemeralcontainers'))
        self.assertFalse(cbb.matches_resource('pods/*', 'pods'))
        self.assertTrue(cbb.matches_resource('*/ephemeralcontainers', 'pods/ephemeralcontainers'))
        self.assertFalse(cbb.matches_resource('secrets/*', 'pods/ephemeralcontainers'))


class Main(unittest.TestCase):
    def test_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'kyverno-policies.yaml').write_text(yaml.safe_dump_all(list(backstop().values())))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cbb.main(['--rendered', tmp]), 0)
                Path(tmp, 'kyverno-policies.yaml').write_text('')
                self.assertEqual(cbb.main(['--rendered', tmp]), 1)
        self.assertIn('check_backstop_bindings: 6 problem(s)', out.getvalue())


if __name__ == '__main__':
    unittest.main()
