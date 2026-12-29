#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check the rendered Cilium network policies against the rules a schema cannot express.

Step 6.3's decision 1A puts no Cilium cluster in CI: the policies are checked against
the CRD schemas (kubeconform) and then rolled out in a non-enforcing stage. This tool
adds the checks kubeconform cannot make, on the output of tools/render_manifests.py:

  - every pod that Argo CD would create outside the host network is selected by a
    CiliumNetworkPolicy in its namespace, unless its namespace or workload is listed in
    UNCOVERED with the reason it has none (spec 6.3: every namespace gets a policy set
    or a stated reason it has none);
  - every selector matches at least one pod outside the host network: each policy's
    endpointSelector, and each fromEndpoints and toEndpoints selector, in the policy's
    own namespace unless the selector names another (a cluster-wide policy's selector
    without a namespace matches any). Pods that an operator, Talos, a hand-applied test
    or a branch not yet merged creates are not rendered, so they are listed in
    RUNTIME_PODS with the reason. A selector that matches nothing is most often a
    mistyped label, which would leave a policy selecting nothing or a rule allowing
    nothing;
  - a rule with toFQDNs has no other destination selector, which Cilium refuses
    ("cannot contain any other L3 rules, such as toEndpoints"), and the same policy
    allows DNS to kube-dns with a DNS rule, without which Cilium never learns the
    names' addresses;
  - every egress rule to kube-dns (k8s-app kube-dns in kube-system) on port 53 carries
    a DNS rule, so that every lookup goes through Cilium's DNS proxy and shows in Hubble
    (spec 6.3's goal);
  - a CiliumClusterwideNetworkPolicy is named network-policies-<purpose> (naming
    standard, "Network policies").

Usage: tools/check_network_policies.py [--rendered DIR]
"""
import argparse
import sys
from pathlib import Path

import yaml

WORKLOAD_KINDS = {'Deployment', 'StatefulSet', 'DaemonSet', 'Job', 'ReplicaSet'}
L3_DESTINATIONS = ('toEndpoints', 'toEntities', 'toCIDR', 'toCIDRSet', 'toServices', 'toGroups', 'toNodes')
PEER_FIELDS = ('fromEndpoints', 'toEndpoints')
NAMESPACE_KEY = 'io.kubernetes.pod.namespace'

# Namespaces and workloads whose pods have no policy of their own, with the reason.
UNCOVERED = {
    # Host-network pods only: endpoint policies do not govern them (spec 6.3, "Facts
    # checked by the verifier"); host policies would need Cilium's host firewall, which
    # step 2.2's decision 5 leaves off.
    ('monitoring-host', None): 'host-network pods only (node-exporter, the control-plane agent)',
    ('logging-host', None): 'host-network pods only (Alloy)',
}

# Pods that no rendered manifest holds, as (namespace, labels, reason): a selector may
# match one of these instead of a rendered pod. The labels are the ones the pods carry.
RUNTIME_PODS = [
    ('wordpress', {'app.kubernetes.io/name': 'mariadb', 'app.kubernetes.io/instance': 'mariadb'},
     'the MariaDB members, created by MariaDB Operator'),
    ('wordpress', {'app.kubernetes.io/name': 'exporter', 'app.kubernetes.io/instance': 'mariadb-metrics'},
     'mysqld_exporter, created by MariaDB Operator'),
    ('wordpress', {'app.kubernetes.io/name': 'mariadb-backup'},
     "the backup Job's pods, created by MariaDB Operator's CronJob (platform/mariadb/base/backup.yaml)"),
    ('wordpress', {'app.kubernetes.io/name': 'wordpress'}, 'WordPress, from step 5.2, not yet on main'),
    ('wordpress', {'app.kubernetes.io/name': 'mariadb-client-test'},
     "the acceptance tests' client pod, applied by hand (platform/mariadb/tests/)"),
    ('wordpress', {'app.kubernetes.io/name': 'valkey-client-test'},
     "the acceptance tests' client pod, applied by hand (platform/valkey/tests/)"),
    ('monitoring', {'app.kubernetes.io/name': 'prometheus',
                    'operator.prometheus.io/name': 'monitoring-kube-prometheus-prometheus'},
     'Prometheus, created by the Prometheus operator (its Service has the same selector)'),
    ('monitoring', {'app.kubernetes.io/name': 'alertmanager',
                    'alertmanager': 'monitoring-kube-prometheus-alertmanager'},
     'Alertmanager, created by the Prometheus operator (its Service has the same selector)'),
    ('logging', {'app.kubernetes.io/name': 'loki', 'app.kubernetes.io/instance': 'logging',
                 'app.kubernetes.io/component': 'gateway'},
     "Loki's gateway, on the branch prep-6.3-loki-gateway, not yet on main"),
    ('kube-system', {'k8s-app': 'kube-dns'}, "CoreDNS, from Talos's own manifests"),
    ('kube-system', {'app.kubernetes.io/name': 'metrics-server', 'app.kubernetes.io/instance': 'metrics-server'},
     "metrics-server, from Talos's inline manifests (russetleaf-infra)"),
    ('kubelet-serving-cert-approver', {'app.kubernetes.io/name': 'kubelet-serving-cert-approver'},
     "the approver, from Talos's inline manifests (russetleaf-infra)"),
]


class Loader(yaml.SafeLoader):
    """PyYAML's safe loader, reading YAML 1.1's value tag (a bare `=`, which some CRDs'
    enums hold) as the string it is."""


Loader.add_constructor('tag:yaml.org,2002:value', lambda loader, node: loader.construct_scalar(node))


def documents(folder):
    """Every document of the rendered files, with the Application (file name) it came from."""
    for path in sorted(Path(folder).glob('*.yaml')):
        for doc in yaml.load_all(path.read_text(), Loader=Loader):  # noqa: S506 (a SafeLoader subclass)
            if isinstance(doc, dict) and doc.get('kind'):
                yield path.stem, doc


def destinations(docs):
    """Each Application's destination namespace, for objects rendered without one."""
    return {doc['metadata']['name']: doc['spec']['destination'].get('namespace')
            for _, doc in docs if doc['kind'] == 'Application'}


def is_helm_test(doc):
    hook = doc.get('metadata', {}).get('annotations', {}).get('helm.sh/hook', '')
    return 'test' in hook.split(',')


def pod_templates(docs, default_namespace):
    """(namespace, workload name, pod labels, host network) for every pod Argo CD creates."""
    pods = []
    for app, doc in docs:
        kind = doc['kind']
        if kind in WORKLOAD_KINDS:
            template = doc['spec']['template']
        elif kind == 'CronJob':
            template = doc['spec']['jobTemplate']['spec']['template']
        elif kind == 'Pod' and not is_helm_test(doc):
            template = doc
        else:
            continue
        namespace = doc['metadata'].get('namespace') or default_namespace.get(app)
        labels = template.get('metadata', {}).get('labels', {}) or {}
        host = bool(template.get('spec', {}).get('hostNetwork'))
        pods.append((namespace, doc['metadata']['name'], labels, host))
    return pods


def strip_source(key):
    """A Cilium label key without its source prefix (k8s:app → app)."""
    return key.split(':', 1)[1] if key.startswith('k8s:') else key


def selects(selector, namespace, labels, default_namespace):
    """Whether a Cilium endpoint selector matches a pod with these labels in this namespace.

    A selector that names a namespace (io.kubernetes.pod.namespace) matches only there;
    one that does not matches only in default_namespace (the policy's own), or anywhere
    when default_namespace is None (a cluster-wide policy)."""
    selector = selector or {}
    named = None
    for key, value in (selector.get('matchLabels') or {}).items():
        key = strip_source(key)
        if key == NAMESPACE_KEY:
            named = value
        elif labels.get(key) != value:
            return False
    for expression in selector.get('matchExpressions') or []:
        key, operator = strip_source(expression['key']), expression['operator']
        values = expression.get('values') or []
        if key.startswith('reserved:'):
            return False
        present = key in labels
        if operator == 'Exists' and not present:
            return False
        if operator == 'DoesNotExist' and present:
            return False
        if operator == 'In' and labels.get(key) not in values:
            return False
        if operator == 'NotIn' and present and labels[key] in values:
            return False
    wanted = named if named is not None else default_namespace
    return wanted is None or namespace == wanted


def rule_specs(policy):
    """A policy's rules: its spec and the entries of its specs list."""
    return [s for s in [policy.get('spec')] + list(policy.get('specs') or []) if s]


def is_kube_dns(rule):
    """Whether a rule goes to CoreDNS: k8s-app kube-dns in kube-system, in one selector."""
    for selector in rule.get('toEndpoints') or []:
        labels = {strip_source(k): v for k, v in (selector.get('matchLabels') or {}).items()}
        if labels.get('k8s-app') == 'kube-dns' and labels.get(NAMESPACE_KEY) == 'kube-system':
            return True
    return False


def port_53(rule):
    return any(str(port.get('port')) == '53' for item in rule.get('toPorts') or [] for port in item.get('ports') or [])


def has_dns_rule(rule):
    return any((item.get('rules') or {}).get('dns') for item in rule.get('toPorts') or [])


def check_rules(where, spec):
    problems = []
    egress = spec.get('egress') or []
    fqdn = [r for r in egress if r.get('toFQDNs')]
    for rule in fqdn:
        mixed = [field for field in L3_DESTINATIONS if rule.get(field)]
        if mixed:
            problems.append(f'{where}: a toFQDNs rule also has {", ".join(mixed)}, which Cilium refuses')
    dns_rules = [r for r in egress if is_kube_dns(r) and port_53(r)]
    for rule in dns_rules:
        if not has_dns_rule(rule):
            problems.append(f'{where}: egress to kube-dns on 53 has no DNS rule (rules.dns), so its lookups miss Hubble')
    if fqdn and not any(has_dns_rule(r) for r in dns_rules):
        problems.append(f'{where}: toFQDNs without a DNS rule to kube-dns, so Cilium never learns the addresses')
    return problems


def matches_a_pod(selector, pods, default_namespace):
    """Whether a selector matches a rendered pod outside the host network, or a listed one."""
    if any(selects(selector, ns, labels, default_namespace) for ns, _, labels, host in pods if not host):
        return True
    return any(selects(selector, ns, labels, default_namespace) for ns, labels, _ in RUNTIME_PODS)


def check_peers(where, spec, pods, default_namespace):
    """Every fromEndpoints and toEndpoints selector matches a pod."""
    problems = []
    for direction in ('ingress', 'egress'):
        for rule in spec.get(direction) or []:
            for field in PEER_FIELDS:
                for selector in rule.get(field) or []:
                    if not matches_a_pod(selector, pods, default_namespace):
                        problems.append(f'{where}: {field} {selector.get("matchLabels") or selector} matches no pod '
                                        '(a mistyped label, or add the pod to RUNTIME_PODS with the reason)')
    return problems


def check(docs):
    """Every problem found in the rendered documents, as messages."""
    docs = list(docs)
    pods = pod_templates(docs, destinations(docs))
    policies = [d for _, d in docs if d['kind'] == 'CiliumNetworkPolicy']
    cluster_policies = [d for _, d in docs if d['kind'] == 'CiliumClusterwideNetworkPolicy']
    problems = []
    for policy in policies + cluster_policies:
        name = policy['metadata']['name']
        namespace = policy['metadata'].get('namespace') if policy['kind'] == 'CiliumNetworkPolicy' else None
        where = f"{policy['kind']} {namespace + '/' if namespace else ''}{name}"
        for spec in rule_specs(policy):
            problems += check_rules(where, spec)
            problems += check_peers(where, spec, pods, namespace)
        if policy['kind'] == 'CiliumClusterwideNetworkPolicy':
            if not name.startswith('network-policies-'):
                problems.append(f'{where}: a cluster-wide policy is named network-policies-<purpose>')
            continue
        if not any(matches_a_pod(spec.get('endpointSelector'), pods, namespace) for spec in rule_specs(policy)):
            problems.append(f'{where}: selects no pod (a mistyped label, or add the pod to RUNTIME_PODS)')
    for namespace, workload, labels, host in pods:
        if host or (namespace, None) in UNCOVERED or (namespace, workload) in UNCOVERED:
            continue
        covered = any(selects(spec.get('endpointSelector'), namespace, labels, policy['metadata'].get('namespace'))
                      for policy in policies for spec in rule_specs(policy))
        if not covered:
            problems.append(f'{namespace}/{workload}: no CiliumNetworkPolicy selects its pods '
                            '(write one, or add it to UNCOVERED with the reason)')
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--rendered', default='rendered', type=Path)
    args = parser.parse_args(argv)
    problems = check(documents(args.rendered))
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f'{len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
