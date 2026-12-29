# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_network_policies.py, on small rendered documents."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_network_policies as cnp  # noqa: E402

DNS_RULE = {
    'toEndpoints': [{'matchLabels': {'k8s:io.kubernetes.pod.namespace': 'kube-system', 'k8s:k8s-app': 'kube-dns'}}],
    'toPorts': [{'ports': [{'port': '53', 'protocol': 'ANY'}], 'rules': {'dns': [{'matchPattern': '*'}]}}],
}


def deployment(name, namespace, labels, host=False):
    spec = {'containers': [{'name': name}]}
    if host:
        spec['hostNetwork'] = True
    return {'kind': 'Deployment', 'metadata': {'name': name, 'namespace': namespace},
            'spec': {'template': {'metadata': {'labels': labels}, 'spec': spec}}}


def policy(name, namespace, selector, egress=None):
    spec = {'endpointSelector': {'matchLabels': selector}}
    if egress is not None:
        spec['egress'] = egress
    return {'kind': 'CiliumNetworkPolicy', 'metadata': {'name': name, 'namespace': namespace}, 'spec': spec}


def rendered(*docs):
    return [('app', doc) for doc in docs]


class Coverage(unittest.TestCase):
    def test_a_pod_under_a_policy_passes(self):
        docs = rendered(deployment('web', 'shop', {'app.kubernetes.io/name': 'web'}),
                        policy('web', 'shop', {'app.kubernetes.io/name': 'web'}, [DNS_RULE]))
        self.assertEqual(cnp.check(docs), [])

    def test_a_pod_without_a_policy_fails(self):
        docs = rendered(deployment('web', 'shop', {'app.kubernetes.io/name': 'web'}))
        self.assertEqual(len(cnp.check(docs)), 1)
        self.assertIn('shop/web: no CiliumNetworkPolicy', cnp.check(docs)[0])

    def test_a_policy_in_another_namespace_does_not_cover_the_pod(self):
        docs = rendered(deployment('web', 'shop', {'app.kubernetes.io/name': 'web'}),
                        policy('web', 'other', {'app.kubernetes.io/name': 'web'}))
        problems = cnp.check(docs)
        self.assertTrue(any('shop/web: no CiliumNetworkPolicy' in p for p in problems))
        self.assertTrue(any('other/web: selects no pod' in p for p in problems))

    def test_host_network_pods_need_no_policy(self):
        docs = rendered(deployment('agent', 'shop', {'app': 'agent'}, host=True))
        self.assertEqual(cnp.check(docs), [])

    def test_a_listed_namespace_needs_no_policy(self):
        docs = rendered(deployment('exporter', 'monitoring-host', {'app': 'exporter'}))
        self.assertEqual(cnp.check(docs), [])

    def test_a_namespace_from_the_application_destination(self):
        pod = deployment('web', None, {'app.kubernetes.io/name': 'web'})
        app = {'kind': 'Application', 'metadata': {'name': 'app'}, 'spec': {'destination': {'namespace': 'shop'}}}
        docs = rendered(app, pod, policy('web', 'shop', {'app.kubernetes.io/name': 'web'}))
        self.assertEqual(cnp.check(docs), [])

    def test_helm_test_pods_are_skipped(self):
        pod = {'kind': 'Pod', 'metadata': {'name': 't', 'namespace': 'shop', 'labels': {'a': 'b'},
                                           'annotations': {'helm.sh/hook': 'test'}}, 'spec': {}}
        self.assertEqual(cnp.check(rendered(pod)), [])


class Selectors(unittest.TestCase):
    def test_a_mistyped_label_selects_nothing(self):
        docs = rendered(deployment('web', 'shop', {'app.kubernetes.io/name': 'web'}),
                        policy('web', 'shop', {'app.kubernetes.io/name': 'web'}),
                        policy('wbe', 'shop', {'app.kubernetes.io/name': 'wbe'}))
        self.assertEqual(len(cnp.check(docs)), 1)
        self.assertIn('shop/wbe: selects no pod', cnp.check(docs)[0])

    def test_a_runtime_policy_may_select_nothing(self):
        docs = rendered(policy('mariadb', 'wordpress', {'app.kubernetes.io/name': 'mariadb'}))
        self.assertEqual(cnp.check(docs), [])

    def test_a_named_namespace_overrides_the_policy_namespace(self):
        selector = {'matchLabels': {'k8s:io.kubernetes.pod.namespace': 'monitoring', 'app': 'p'}}
        self.assertTrue(cnp.selects(selector, 'monitoring', {'app': 'p'}, 'shop'))
        self.assertFalse(cnp.selects(selector, 'shop', {'app': 'p'}, 'shop'))

    def test_a_cluster_wide_selector_without_a_namespace_matches_anywhere(self):
        self.assertTrue(cnp.selects({'matchLabels': {'app': 'p'}}, 'any', {'app': 'p'}, None))

    def test_source_prefixes_and_expressions(self):
        selector = {'matchLabels': {'k8s:app': 'web'},
                    'matchExpressions': [{'key': 'tier', 'operator': 'In', 'values': ['front']}]}
        self.assertTrue(cnp.selects(selector, 'shop', {'app': 'web', 'tier': 'front'}, 'shop'))
        self.assertFalse(cnp.selects(selector, 'shop', {'app': 'web', 'tier': 'back'}, 'shop'))

    def test_the_specs_list_is_read(self):
        pol = {'kind': 'CiliumNetworkPolicy', 'metadata': {'name': 'p', 'namespace': 'shop'},
               'specs': [{'endpointSelector': {'matchLabels': {'app': 'web'}}}]}
        docs = rendered(deployment('web', 'shop', {'app': 'web'}), pol)
        self.assertEqual(cnp.check(docs), [])


class Peers(unittest.TestCase):
    WEB = {'app.kubernetes.io/name': 'web'}
    DB = {'app.kubernetes.io/name': 'db'}

    def with_ingress(self, peers, namespace='shop'):
        pol = policy('web', namespace, self.WEB, [DNS_RULE])
        pol['spec']['ingress'] = [{'fromEndpoints': peers}]
        return pol

    def test_a_peer_in_the_same_namespace_passes(self):
        docs = rendered(deployment('web', 'shop', self.WEB), deployment('db', 'shop', self.DB),
                        policy('db', 'shop', self.DB), self.with_ingress([{'matchLabels': self.DB}]))
        self.assertEqual(cnp.check(docs), [])

    def test_a_mistyped_peer_fails(self):
        docs = rendered(deployment('web', 'shop', self.WEB),
                        self.with_ingress([{'matchLabels': {'app.kubernetes.io/name': 'dbb'}}]))
        problems = cnp.check(docs)
        self.assertEqual(len(problems), 1)
        self.assertIn('fromEndpoints', problems[0])

    def test_a_peer_without_a_namespace_is_looked_for_in_the_policy_namespace(self):
        docs = rendered(deployment('web', 'shop', self.WEB), deployment('db', 'other', self.DB),
                        policy('db', 'other', self.DB), self.with_ingress([{'matchLabels': self.DB}]))
        self.assertEqual(len(cnp.check(docs)), 1)

    def test_a_peer_in_a_named_namespace_passes(self):
        peer = {'matchLabels': {'k8s:io.kubernetes.pod.namespace': 'other', **self.DB}}
        docs = rendered(deployment('web', 'shop', self.WEB), deployment('db', 'other', self.DB),
                        policy('db', 'other', self.DB), self.with_ingress([peer]))
        self.assertEqual(cnp.check(docs), [])

    def test_a_host_network_peer_fails(self):
        docs = rendered(deployment('web', 'shop', self.WEB), deployment('db', 'shop', self.DB, host=True),
                        self.with_ingress([{'matchLabels': self.DB}]))
        self.assertEqual(len(cnp.check(docs)), 1)

    def test_a_listed_runtime_peer_passes(self):
        peer = {'matchLabels': {'k8s:io.kubernetes.pod.namespace': 'monitoring', 'app.kubernetes.io/name': 'prometheus'}}
        docs = rendered(deployment('web', 'shop', self.WEB), self.with_ingress([peer]))
        self.assertEqual(cnp.check(docs), [])

    def test_to_endpoints_are_checked(self):
        pol = policy('web', 'shop', self.WEB, [DNS_RULE, {'toEndpoints': [{'matchLabels': {'app': 'nothing'}}]}])
        problems = cnp.check(rendered(deployment('web', 'shop', self.WEB), pol))
        self.assertEqual(len(problems), 1)
        self.assertIn('toEndpoints', problems[0])


class Rules(unittest.TestCase):
    def test_kube_dns_needs_kube_system(self):
        elsewhere = {'toEndpoints': [{'matchLabels': {'k8s:io.kubernetes.pod.namespace': 'shop', 'k8s:k8s-app': 'kube-dns'}}]}
        no_namespace = {'toEndpoints': [{'matchLabels': {'k8s:k8s-app': 'kube-dns'}}]}
        self.assertTrue(cnp.is_kube_dns(DNS_RULE))
        self.assertFalse(cnp.is_kube_dns(elsewhere))
        self.assertFalse(cnp.is_kube_dns(no_namespace))

    def test_fqdn_with_dns_to_a_lookalike_fails(self):
        lookalike = {**DNS_RULE, 'toEndpoints': [{'matchLabels': {'k8s:k8s-app': 'kube-dns'}}]}
        rule = {'toFQDNs': [{'matchName': 'example.com'}]}
        self.assertIn('never learns', cnp.check_rules('p', {'egress': [lookalike, rule]})[0])

    def test_fqdn_mixed_with_endpoints_fails(self):
        rule = {'toFQDNs': [{'matchName': 'example.com'}], 'toEntities': ['world']}
        problems = cnp.check_rules('p', {'egress': [DNS_RULE, rule]})
        self.assertEqual(len(problems), 1)
        self.assertIn('toEntities', problems[0])

    def test_fqdn_without_a_dns_rule_fails(self):
        rule = {'toFQDNs': [{'matchName': 'example.com'}]}
        self.assertIn('never learns', cnp.check_rules('p', {'egress': [rule]})[0])

    def test_dns_without_the_proxy_rule_fails(self):
        plain = {**DNS_RULE, 'toPorts': [{'ports': [{'port': '53', 'protocol': 'ANY'}]}]}
        self.assertIn('no DNS rule', cnp.check_rules('p', {'egress': [plain]})[0])

    def test_fqdn_with_a_dns_rule_passes(self):
        rule = {'toFQDNs': [{'matchName': 'example.com'}], 'toPorts': [{'ports': [{'port': '443'}]}]}
        self.assertEqual(cnp.check_rules('p', {'egress': [DNS_RULE, rule]}), [])

    def test_cluster_wide_names(self):
        good = {'kind': 'CiliumClusterwideNetworkPolicy', 'metadata': {'name': 'network-policies-gateway'},
                'spec': {'endpointSelector': {}}}
        bad = {'kind': 'CiliumClusterwideNetworkPolicy', 'metadata': {'name': 'gateway'},
               'spec': {'endpointSelector': {}}}
        self.assertEqual(cnp.check(rendered(good)), [])
        self.assertEqual(len(cnp.check(rendered(bad))), 1)


class Files(unittest.TestCase):
    def test_reads_rendered_files_with_value_tags(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'crds.yaml').write_text('kind: CustomResourceDefinition\nenum:\n  - =\n')
            Path(folder, 'web.yaml').write_text('kind: ConfigMap\nmetadata:\n  name: a\n---\n')
            docs = list(cnp.documents(folder))
        self.assertEqual([app for app, _ in docs], ['crds', 'web'])
        self.assertEqual(docs[0][1]['enum'], ['='])


if __name__ == '__main__':
    unittest.main()
