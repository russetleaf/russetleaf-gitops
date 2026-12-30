# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/kind_network_policies.py: the plan, the test files and the verdicts,
without a cluster."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kind_network_policies as knp  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

POLICY = """\
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata:
  name: loki
  namespace: logging
spec:
  endpointSelector: {}
"""

GOOD = {
    'pods': {
        'loki': {'namespace': 'logging', 'labels': {'app': 'loki'}, 'ports': [3100]},
        'grafana': {'namespace': 'monitoring', 'labels': {'app': 'grafana'}},
    },
    'cases': [
        {'from': 'grafana', 'to': 'loki', 'port': 3100, 'expect': 'allow'},
        {'from': 'loki', 'host': 'example.com', 'port': 443, 'expect': 'deny'},
    ],
}


class Finding(unittest.TestCase):
    def test_finds_policy_files_but_not_tests_or_other_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'platform/logging/base/tests').mkdir(parents=True)
            (root / 'platform/logging/base/networkpolicy.yaml').write_text(POLICY)
            (root / 'platform/logging/base/tests/networkpolicy.yaml').write_text(POLICY)
            (root / 'platform/logging/base/deployment.yaml').write_text('kind: Deployment\n')
            self.assertEqual(knp.policy_files(root), [Path('platform/logging/base/networkpolicy.yaml')])

    def test_test_file_sits_in_tests_beside_the_policy(self):
        self.assertEqual(knp.test_file('platform/x/base/networkpolicy.yaml'),
                         Path('platform/x/base/tests/networkpolicy.yaml'))


class Selecting(unittest.TestCase):
    POLICIES = [Path('platform/a/base/networkpolicy.yaml'), Path('platform/b/base/networkpolicy.yaml')]

    def test_changed_policy_or_its_test_file_is_chosen(self):
        chosen, _ = knp.select(self.POLICIES, ['platform/a/base/networkpolicy.yaml'])
        self.assertEqual(chosen, [self.POLICIES[0]])
        chosen, _ = knp.select(self.POLICIES, ['platform/b/base/tests/networkpolicy.yaml'])
        self.assertEqual(chosen, [self.POLICIES[1]])

    def test_unrelated_change_chooses_nothing(self):
        chosen, lines = knp.select(self.POLICIES, ['README.md'])
        self.assertEqual(chosen, [])
        self.assertIn('no cluster', lines[0])

    def test_harness_or_cilium_version_change_chooses_every_policy(self):
        for path in ('tools/kind_network_policies.py', 'ci/network-policies/kind.yaml', 'bootstrap/onprem/cilium.yaml'):
            chosen, lines = knp.select(self.POLICIES, [path])
            self.assertEqual(chosen, self.POLICIES, path)
            self.assertTrue(lines[0].startswith('The test itself'))


class TestFiles(unittest.TestCase):
    def test_good_file_has_no_errors(self):
        self.assertEqual(knp.check_cases(GOOD, 't'), [])

    def test_needs_both_an_allow_and_a_deny(self):
        spec = {**GOOD, 'cases': [GOOD['cases'][0]]}
        self.assertTrue(any('one allow case and one deny case' in e for e in knp.check_cases(spec, 't')))

    def test_target_must_serve_the_port(self):
        spec = {**GOOD, 'cases': [*GOOD['cases'], {'from': 'grafana', 'to': 'loki', 'port': 9999, 'expect': 'deny'}]}
        self.assertTrue(any('does not serve tcp port 9999' in e for e in knp.check_cases(spec, 't')))

    def test_to_and_host_are_exclusive(self):
        spec = {**GOOD, 'cases': [*GOOD['cases'],
                                  {'from': 'grafana', 'to': 'loki', 'host': 'x', 'port': 3100, 'expect': 'deny'}]}
        self.assertTrue(any('either to' in e for e in knp.check_cases(spec, 't')))

    def test_unknown_pod_and_bad_expect(self):
        spec = {**GOOD, 'cases': [*GOOD['cases'], {'from': 'nobody', 'to': 'loki', 'port': 3100, 'expect': 'maybe'}]}
        errors = knp.check_cases(spec, 't')
        self.assertTrue(any('from must name' in e for e in errors))
        self.assertTrue(any('expect must be' in e for e in errors))

    def test_the_self_test_file_is_valid(self):
        spec = knp.yaml.safe_load((REPO / 'ci/network-policies/tests/selftest.yaml').read_text())
        self.assertEqual(knp.check_cases(spec, 'selftest'), [])
        self.assertEqual(len(knp.policy_docs(REPO / 'ci/network-policies/selftest.yaml')), 1)


class Verdicts(unittest.TestCase):
    def test_allow_needs_a_connection(self):
        self.assertTrue(knp.judge({'expect': 'allow', 'to': 'x'}, 0, ''))
        self.assertFalse(knp.judge({'expect': 'allow', 'to': 'x'}, 1, 'TIMEOUT'))

    def test_deny_in_the_cluster_needs_a_drop(self):
        self.assertTrue(knp.judge({'expect': 'deny', 'to': 'x'}, 1, 'TIMEOUT\n'))
        self.assertFalse(knp.judge({'expect': 'deny', 'to': 'x'}, 1, 'REFUSED\n'))
        self.assertFalse(knp.judge({'expect': 'deny', 'to': 'x'}, 1, 'OTHER: no route to host'))
        self.assertFalse(knp.judge({'expect': 'deny', 'to': 'x'}, 1, 'UNKNOWN: bad'))
        self.assertFalse(knp.judge({'expect': 'deny', 'to': 'x'}, 0, ''))

    def test_deny_of_a_host_needs_a_drop_or_the_dns_proxy_refusal(self):
        refused = 'DNS: lookup x on 10.96.0.10:53: server misbehaving'
        self.assertTrue(knp.judge({'expect': 'deny', 'host': 'x'}, 1, 'TIMEOUT'))
        self.assertTrue(knp.judge({'expect': 'deny', 'host': 'x'}, 1, refused))
        self.assertFalse(knp.judge({'expect': 'deny', 'host': 'x'}, 1, 'DNS: lookup x on 10.96.0.10:53: no such host'))
        self.assertFalse(knp.judge({'expect': 'deny', 'host': 'x'}, 1, 'OTHER: connection reset'))
        self.assertFalse(knp.judge({'expect': 'deny', 'host': 'x'}, 1, 'REFUSED'))
        self.assertFalse(knp.judge({'expect': 'deny', 'to': 'x'}, 1, refused))


class Manifests(unittest.TestCase):
    def test_server_runs_porter_on_its_ports(self):
        pod = knp.pod_manifest('loki', {'namespace': 'logging', 'labels': {'app': 'loki'},
                                        'ports': [3100], 'udp_ports': [53]})
        container = pod['spec']['containers'][0]
        self.assertEqual(container['args'], ['porter'])
        self.assertEqual({e['name'] for e in container['env']}, {'SERVE_PORT_3100', 'SERVE_UDP_PORT_53'})
        self.assertIn('@sha256:', container['image'])

    def test_client_only_pauses(self):
        pod = knp.pod_manifest('c', {'namespace': 'n', 'labels': {'app': 'c'}})
        self.assertEqual(pod['spec']['containers'][0]['args'], ['pause'])

    def test_connect_command(self):
        self.assertEqual(knp.connect_command({'port': 53, 'protocol': 'udp'}, '10.0.0.1'),
                         ['/agnhost', 'connect', '10.0.0.1:53', '--timeout=3s', '--protocol=udp'])

    def test_cilium_chart_comes_from_its_application(self):
        repo, chart, version = knp.cilium_chart(REPO / 'bootstrap/onprem/cilium.yaml')
        self.assertEqual((repo, chart), ('https://helm.cilium.io', 'cilium'))
        self.assertRegex(version, r'^\d+\.\d+\.\d+$')


if __name__ == '__main__':
    unittest.main()
