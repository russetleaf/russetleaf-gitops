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
  - every CiliumNetworkPolicy selects at least one rendered pod in its namespace, unless
    it is listed in RUNTIME_PODS, for pods that an operator or Talos creates (a
    selector that matches nothing is most often a mistyped label);
  - a rule with toFQDNs has no other destination selector, which Cilium refuses
    ("cannot contain any other L3 rules, such as toEndpoints"), and the same policy
    allows DNS to kube-dns with a DNS rule, without which Cilium never learns the
    names' addresses;
  - every egress rule to kube-dns on port 53 carries a DNS rule, so that every lookup
    goes through Cilium's DNS proxy and shows in Hubble (spec 6.3's goal);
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
NAMESPACE_KEY = 'io.kubernetes.pod.namespace'

# Namespaces and workloads whose pods have no policy of their own, with the reason.
UNCOVERED = {
    # Host-network pods only: endpoint policies do not govern them (spec 6.3, "Facts
    # checked by the verifier"); host policies would need Cilium's host firewall, which
    # step 2.2's decision 5 leaves off.
    ('monitoring-host', None): 'host-network pods only (node-exporter, the control-plane agent)',
    ('logging-host', None): 'host-network pods only (Alloy)',
}

# Policies whose pods are created at run time, so no rendered manifest holds them.
RUNTIME_PODS = {
    ('wordpress', 'mariadb'): 'the MariaDB members, created by MariaDB Operator',
    ('wordpress', 'mariadb-metrics'): 'mysqld_exporter, created by MariaDB Operator',
    ('wordpress', 'mariadb-backup'): "the backup Job's pods, created by MariaDB Operator's CronJob",
    ('monitoring', 'prometheus'): 'Prometheus, created by the Prometheus operator (its Service has the same selector)',
    ('monitoring', 'alertmanager'): 'Alertmanager, created by the Prometheus operator (its Service has the same selector)',
    ('kube-system', 'coredns'): "CoreDNS, from Talos's own manifests",
    ('kube-system', 'metrics-server'): "metrics-server, from Talos's inline manifests (russetleaf-infra)",
    ('kubelet-serving-cert-approver', 'kubelet-serving-cert-approver'):
        "the approver, from Talos's inline manifests (russetleaf-infra)",
}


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


def selects(selector, namespace, labels, policy_namespace):
    """Whether a Cilium endpoint selector matches a pod with these labels."""
    selector = selector or {}
    for key, value in (selector.get('matchLabels') or {}).items():
        key = strip_source(key)
        if key == NAMESPACE_KEY:
            if value != namespace:
                return False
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
    return policy_namespace is None or namespace == policy_namespace


def rule_specs(policy):
    """A policy's rules: its spec and the entries of its specs list."""
    return [s for s in [policy.get('spec')] + list(policy.get('specs') or []) if s]


def is_kube_dns(rule):
    for selector in rule.get('toEndpoints') or []:
        labels = {strip_source(k): v for k, v in (selector.get('matchLabels') or {}).items()}
        if labels.get('k8s-app') == 'kube-dns':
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


def check(docs):
    """Every problem found in the rendered documents, as messages."""
    docs = list(docs)
    pods = pod_templates(docs, destinations(docs))
    policies = [d for _, d in docs if d['kind'] == 'CiliumNetworkPolicy']
    cluster_policies = [d for _, d in docs if d['kind'] == 'CiliumClusterwideNetworkPolicy']
    problems = []
    for policy in policies + cluster_policies:
        name = policy['metadata']['name']
        namespace = policy['metadata'].get('namespace')
        where = f"{policy['kind']} {namespace + '/' if namespace else ''}{name}"
        for spec in rule_specs(policy):
            problems += check_rules(where, spec)
        if policy['kind'] == 'CiliumClusterwideNetworkPolicy':
            if not name.startswith('network-policies-'):
                problems.append(f'{where}: a cluster-wide policy is named network-policies-<purpose>')
            continue
        matched = any(selects(spec.get('endpointSelector'), ns, labels, namespace)
                      for spec in rule_specs(policy) for ns, _, labels, host in pods if not host)
        if not matched and (namespace, name) not in RUNTIME_PODS:
            problems.append(f'{where}: selects no rendered pod (a mistyped label, or add it to RUNTIME_PODS)')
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
