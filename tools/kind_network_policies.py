#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Test changed Cilium network policies in a kind cluster running Cilium.

The network-policies job (improvement I1-53; Phase 1 step 6.3; ADR 1033's "tested in
CI") runs this on every pull request:
  plan  finds the policies a change touches: a YAML file under apps/ or platform/ that
        holds a CiliumNetworkPolicy or a CiliumClusterwideNetworkPolicy, or its test
        file; and writes run=true to $GITHUB_OUTPUT when there is one, so that the job
        creates no cluster otherwise. A change to this tool, to ci/network-policies/ or
        to Cilium's Application (bootstrap/onprem/cilium.yaml, the chart version) tests
        every policy.
  run   installs Cilium into the kind cluster at the chart version Argo CD runs on
        rl-onprem (bootstrap/onprem/cilium.yaml), with the values of Cilium's kind guide
        (kind has no KubePrism and no Talos cgroup mount, so production's values file
        does not apply), then for each policy: starts the pods its test file names,
        applies the policy, checks that Cilium reports it valid (when Cilium sets the
        condition), and runs each connection in the test file: an allowed one must
        connect, a denied one must be dropped (TIMEOUT), or, for a DNS name, refused
        by Cilium's DNS proxy.

Every policy it tests needs a test file beside it, tests/<policy file name> (proposed:
which policies need one is step 6.3's decision 8, pending the operator):

  namespaces:              # optional: labels for namespaces the test creates
    logging:
      labels: {russetleaf.dev/example: "true"}
  pods:                    # the pods to start, each impersonating a component by labels
    loki:
      namespace: logging
      labels: {app.kubernetes.io/name: loki}
      ports: [3100]        # TCP ports it serves (optional)
      udp_ports: [53]      # UDP ports it serves (optional)
  cases:                   # at least one allow and one deny
    - {from: grafana, to: loki, port: 3100, expect: allow}
    - {from: intruder, to: loki, port: 3100, expect: deny}
    - {from: loki, host: api.cftunnel.com, port: 443, expect: allow}

`to` connects to the pod's IP, so the case tests the policy alone, not DNS; `host`
connects to a DNS name, which tests a toFQDNs rule and the DNS rule it needs (GitHub's
runners reach the internet). The pods run agnhost, the image Kubernetes' own network
policy end-to-end tests use (`agnhost porter` serves the ports, `agnhost connect` makes
each connection and prints TIMEOUT, REFUSED, DNS or OTHER when it fails), and each case
is tried up to ATTEMPTS times, as those tests retry, so a policy still being loaded does
not fail the run.

The cluster-wide policies in platform/network-policies/ (the baseline, step 6.3's
decision 4) are applied before any other policy is tested and stay applied, since every
policy runs under them on rl-onprem. Before them, the self-test (ci/network-policies/)
checks that the cluster enforces a policy at all. Policies are applied as written in
their files; an overlay's patch to a policy is not applied.

Not covered: agnhost reports a REFUSED and a SERVFAIL answer alike ("server
misbehaving", from Go's resolver), and cannot tell Cilium's DNS proxy's refusal from an
upstream server's, so a denied DNS name's case passes on either.

Every helm and kubectl call names the kind context, and run stops unless that context's
API server is on 127.0.0.1, where kind publishes it.

Usage: tools/kind_network_policies.py plan (--base SHA | --all) [--github-output FILE]
       tools/kind_network_policies.py run (--base SHA | --all) [--context kind-rl-ci]
"""
import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

POLICY_KINDS = ('CiliumNetworkPolicy', 'CiliumClusterwideNetworkPolicy')
SEARCH_DIRS = ('apps', 'platform')
BASELINE_DIR = Path('platform/network-policies')
CI_DIR = Path('ci/network-policies')
SELFTEST = CI_DIR / 'selftest.yaml'
CILIUM_APP = Path('bootstrap/onprem/cilium.yaml')
# A change to one of these tests every policy.
HARNESS = ('tools/kind_network_policies.py', f'{CI_DIR}/', str(CILIUM_APP))
# agnhost 2.68.0 from the Kubernetes project's registry, pinned by its index digest.
AGNHOST = ('registry.k8s.io/e2e-test-images/agnhost:2.68.0'
           '@sha256:bca0907778bb7505ffc553c3cc7ff58d0d532ba5529797546e080e931b25d062')
# The values of Cilium's kind guide (https://docs.cilium.io/en/stable/installation/kind/).
CILIUM_SET = ['image.pullPolicy=IfNotPresent', 'ipam.mode=kubernetes']
# Go's resolver's message for a REFUSED (or SERVFAIL) answer (net/dnsclient_unix.go).
DNS_REFUSED = 'server misbehaving'
ATTEMPTS = 5
CONNECT_TIMEOUT = '3s'
WAIT = '300s'
NAME = re.compile(r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$')
# Namespaces the cluster has from the start: a test may put pods in them, never delete them.
SYSTEM_NAMESPACES = {'default', 'kube-system', 'kube-public', 'kube-node-lease', 'local-path-storage'}


# --- Finding the policies -------------------------------------------------------------

def policy_docs(path):
    """The Cilium policy objects in a YAML file (none when it does not parse as YAML)."""
    try:
        docs = list(yaml.safe_load_all(Path(path).read_text()))
    except (OSError, yaml.YAMLError):
        return []
    return [d for d in docs if isinstance(d, dict) and d.get('kind') in POLICY_KINDS]


def policy_files(root=Path('.')):
    """Every YAML file under apps/ and platform/ that holds a Cilium policy."""
    found = []
    for folder in SEARCH_DIRS:
        for path in sorted((root / folder).rglob('*.yaml')):
            if 'tests' in path.relative_to(root).parts:
                continue
            if policy_docs(path):
                found.append(path.relative_to(root))
    return found


def test_file(policy):
    """The test file of a policy file: tests/<name> beside it."""
    return Path(policy).parent / 'tests' / Path(policy).name


def changed_files(base):
    out = subprocess.run(['git', 'diff', '--name-only', f'{base}...HEAD'],
                         check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def select(policies, changed):
    """The policies to test: (policy files, lines explaining the choice)."""
    if any(path == h or (h.endswith('/') and path.startswith(h)) for path in changed for h in HARNESS):
        return list(policies), ['The test itself or the Cilium version changed: every policy is tested.']
    changed = set(changed)
    chosen = [p for p in policies if str(p) in changed or str(test_file(p)) in changed]
    lines = [f'{p}: changed, tested' for p in chosen]
    if not chosen:
        lines.append('No Cilium policy changed: no cluster is created.')
    return chosen, lines


# --- Test files -------------------------------------------------------------------------

def check_cases(spec, where):
    """The errors in a test file's content; an empty list when it is usable."""
    errors = []
    if not isinstance(spec, dict):
        return [f'{where}: not a mapping']
    pods = spec.get('pods') or {}
    cases = spec.get('cases') or []
    if not pods or not cases:
        errors.append(f'{where}: needs pods and cases')
    for name, pod in pods.items():
        if not NAME.match(str(name)):
            errors.append(f'{where}: pod name {name!r} is not a valid Kubernetes name')
        if not isinstance(pod, dict) or not pod.get('namespace') or not isinstance(pod.get('labels'), dict):
            errors.append(f'{where}: pod {name} needs a namespace and labels')
            continue
        for key in ('ports', 'udp_ports'):
            if not all(isinstance(p, int) and 0 < p < 65536 for p in pod.get(key, [])):
                errors.append(f'{where}: pod {name} {key} must be port numbers')
    expects = set()
    for i, case in enumerate(cases, 1):
        label = f'{where}: case {i}'
        if not isinstance(case, dict):
            errors.append(f'{label}: not a mapping')
            continue
        expects.add(case.get('expect'))
        if case.get('expect') not in ('allow', 'deny'):
            errors.append(f'{label}: expect must be allow or deny')
        if case.get('from') not in pods:
            errors.append(f'{label}: from must name one of the pods')
        if not isinstance(case.get('port'), int):
            errors.append(f'{label}: port must be a number')
        protocol = case.get('protocol', 'tcp')
        if protocol not in ('tcp', 'udp'):
            errors.append(f'{label}: protocol must be tcp or udp')
        if ('to' in case) == ('host' in case):
            errors.append(f'{label}: give either to (a pod) or host (a DNS name)')
        elif 'to' in case:
            target = pods.get(case['to'])
            if not isinstance(target, dict):
                errors.append(f'{label}: to must name one of the pods')
            elif case.get('port') not in target.get('ports' if protocol == 'tcp' else 'udp_ports', []):
                # Otherwise the server itself would refuse it, and a deny case would pass
                # for the wrong reason.
                errors.append(f'{label}: pod {case["to"]} does not serve {protocol} port {case.get("port")}')
    if not {'allow', 'deny'} <= expects:
        errors.append(f'{where}: needs at least one allow case and one deny case')
    return errors


def load_cases(policy):
    path = test_file(policy)
    if not path.exists():
        return None, [f'{policy}: no test file {path}; every policy needs its connectivity cases']
    try:
        spec = yaml.safe_load(path.read_text())
    except yaml.YAMLError as err:
        return None, [f'{path}: {err}']
    return spec, check_cases(spec, str(path))


def pod_manifest(name, pod):
    """A Pod running agnhost: porter on its ports, or pause when it only connects."""
    env = [{'name': f'SERVE_PORT_{p}', 'value': 'ok'} for p in pod.get('ports', [])]
    env += [{'name': f'SERVE_UDP_PORT_{p}', 'value': 'ok'} for p in pod.get('udp_ports', [])]
    container = {'name': 'agnhost', 'image': AGNHOST, 'args': ['porter'] if env else ['pause']}
    if env:
        container['env'] = env
    return {
        'apiVersion': 'v1',
        'kind': 'Pod',
        'metadata': {'name': name, 'namespace': pod['namespace'], 'labels': pod['labels']},
        'spec': {'containers': [container], 'terminationGracePeriodSeconds': 1},
    }


def connect_command(case, address):
    return ['/agnhost', 'connect', f'{address}:{case["port"]}',
            f'--timeout={CONNECT_TIMEOUT}', f'--protocol={case.get("protocol", "tcp")}']


def judge(case, returncode, stderr):
    """Whether one attempt's result matches the case's expectation."""
    if case['expect'] == 'allow':
        return returncode == 0
    if returncode == 0:
        return False
    # Only Cilium's own denials count. A policy drop is silent, so the connection times
    # out (TIMEOUT); a server that refuses (REFUSED), no route (OTHER) or a name that does
    # not exist ("no such host") is not a policy result. For a DNS name, Cilium's DNS
    # proxy may instead answer REFUSED (dnsProxy.dnsRejectResponseCode, `refused` by
    # default), which Go's resolver in agnhost reports as "server misbehaving".
    verdict = stderr.strip()
    if verdict.startswith('TIMEOUT'):
        return True
    return 'host' in case and verdict.startswith('DNS:') and DNS_REFUSED in verdict


# --- The cluster --------------------------------------------------------------------------

class Cluster:
    def __init__(self, context):
        self.context = context

    def kubectl(self, *args, stdin=None, check=True):
        cmd = ['kubectl', '--context', self.context, *args]
        print('$', ' '.join(cmd), flush=True)
        result = subprocess.run(cmd, input=stdin, capture_output=True, text=True, check=False)
        if result.stdout.strip():
            print(result.stdout.rstrip(), flush=True)
        if check and result.returncode != 0:
            print(result.stderr.rstrip(), file=sys.stderr, flush=True)
            raise RuntimeError(f'kubectl {" ".join(args)} failed')
        return result

    def check_is_kind(self):
        server = subprocess.run(
            ['kubectl', 'config', 'view', '-o',
             f'jsonpath={{.clusters[?(@.name=="{self.context}")].cluster.server}}'],
            check=True, capture_output=True, text=True).stdout
        if not server.startswith('https://127.0.0.1:'):
            raise RuntimeError(f'context {self.context} is not a local kind cluster ({server or "not found"})')

    def install_cilium(self):
        repo, chart, version = cilium_chart()
        cmd = ['helm', 'upgrade', '--install', 'cilium', chart, '--repo', repo, '--version', version,
               '--namespace', 'kube-system', '--kube-context', self.context, '--wait', '--timeout', '10m']
        for value in CILIUM_SET:
            cmd += ['--set', value]
        print('$', ' '.join(cmd), flush=True)
        subprocess.run(cmd, check=True)
        self.kubectl('-n', 'kube-system', 'rollout', 'status', 'daemonset/cilium', f'--timeout={WAIT}')
        self.kubectl('wait', '--for=condition=Ready', 'nodes', '--all', f'--timeout={WAIT}')
        self.kubectl('-n', 'kube-system', 'rollout', 'status', 'deployment/coredns', f'--timeout={WAIT}')

    def apply(self, docs):
        if docs:
            self.kubectl('apply', '--server-side', '-f', '-',
                         stdin=json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': docs}))

    def delete(self, docs):
        if docs:
            self.kubectl('delete', '--ignore-not-found', '--wait', '-f', '-',
                         stdin=json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': docs}), check=False)

    def namespace_exists(self, name):
        return self.kubectl('get', 'namespace', name, check=False).returncode == 0

    def wait_valid(self, doc):
        """Fail when Cilium marks the policy invalid; go on when it reports nothing."""
        ref = [doc['kind'], doc['metadata']['name']]
        if doc['kind'] == 'CiliumNetworkPolicy':
            ref += ['-n', doc['metadata']['namespace']]
        for _ in range(15):
            result = self.kubectl('get', *ref, '-o', 'json', check=False)
            if result.returncode == 0:
                status = json.loads(result.stdout).get('status') or {}
                for cond in status.get('conditions') or []:
                    if cond.get('type') == 'Valid':
                        if cond.get('status') == 'True':
                            return
                        raise RuntimeError(f'{" ".join(ref)}: Cilium reports it invalid: {cond.get("message")}')
            time.sleep(1)
        print(f'note: {" ".join(ref)}: no Valid condition reported; judged by its cases only', flush=True)

    def pod_ip(self, namespace, name):
        return self.kubectl('get', 'pod', name, '-n', namespace, '-o', 'jsonpath={.status.podIP}').stdout.strip()

    def attempt(self, namespace, name, command):
        cmd = ['kubectl', '--context', self.context, 'exec', '-n', namespace, name, '--', *command]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return result.returncode, result.stderr


def cilium_chart(path=CILIUM_APP):
    """The Cilium chart's repository, name and version, from its Argo CD Application."""
    app = yaml.safe_load(Path(path).read_text())
    for source in app['spec'].get('sources', [app['spec'].get('source')]):
        if source and source.get('chart') == 'cilium':
            return source['repoURL'], source['chart'], str(source['targetRevision'])
    raise RuntimeError(f'{path} has no cilium chart source')


def run_set(cluster, label, docs, spec, apply_policy=True):
    """Start a test file's pods, apply its policy, run its cases; return failure lines."""
    pods = spec['pods']
    namespaces = {p['namespace'] for p in pods.values()}
    namespaces |= {d['metadata']['namespace'] for d in docs if d['kind'] == 'CiliumNetworkPolicy'}
    created = [ns for ns in sorted(namespaces) if ns not in SYSTEM_NAMESPACES and not cluster.namespace_exists(ns)]
    ns_labels = spec.get('namespaces') or {}
    manifests = [pod_manifest(name, pod) for name, pod in pods.items()]
    failures = []
    try:
        cluster.apply([{'apiVersion': 'v1', 'kind': 'Namespace',
                        'metadata': {'name': ns, 'labels': (ns_labels.get(ns) or {}).get('labels', {})}}
                       for ns in created])
        cluster.apply(manifests)
        for name, pod in pods.items():
            cluster.kubectl('wait', '--for=condition=Ready', f'pod/{name}', '-n', pod['namespace'], f'--timeout={WAIT}')
        if apply_policy:
            cluster.apply(docs)
        for doc in docs:
            cluster.wait_valid(doc)
        for i, case in enumerate(spec['cases'], 1):
            source = pods[case['from']]
            if 'to' in case:
                target = pods[case['to']]
                address = cluster.pod_ip(target['namespace'], case['to'])
                shown = f'{case["to"]} ({address})'
            else:
                address = shown = case['host']
            command = connect_command(case, address)
            ok, last = False, ''
            for _ in range(ATTEMPTS):
                code, stderr = cluster.attempt(source['namespace'], case['from'], command)
                # agnhost's verdict is the first line; kubectl adds its own after it.
                last = (stderr.strip().splitlines() or ['connected'])[0]
                if judge(case, code, stderr):
                    ok = True
                    break
                time.sleep(2)
            line = (f'{label} case {i}: {case["from"]} -> {shown}:{case["port"]}/{case.get("protocol", "tcp")} '
                    f'expect {case["expect"]}: {"pass" if ok else "FAIL"} ({last})')
            print(line, flush=True)
            if not ok:
                failures.append(line)
    finally:
        if apply_policy:
            cluster.delete(docs)
        cluster.delete(manifests)
        cluster.delete([{'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': ns}} for ns in created])
    return failures


def run(cluster, chosen):
    errors = []
    sets = []
    for policy in chosen:
        spec, problems = load_cases(policy)
        errors += problems
        if not problems:
            sets.append((policy, spec))
    selftest_spec, problems = load_cases(SELFTEST)
    errors += problems
    if errors:
        for error in errors:
            print(f'error: {error}', file=sys.stderr)
        return 1
    cluster.check_is_kind()
    cluster.install_cilium()
    failures = run_set(cluster, str(SELFTEST), policy_docs(SELFTEST), selftest_spec)
    if failures:
        print('The self-test failed: the cluster does not enforce policies as expected.', file=sys.stderr)
        return 1
    baseline = [p for p in policy_files() if BASELINE_DIR in p.parents]
    baseline_docs = [d for p in baseline for d in policy_docs(p)]
    if baseline_docs:
        cluster.apply(baseline_docs)
        for doc in baseline_docs:
            cluster.wait_valid(doc)
    for policy, spec in sets:
        failures += run_set(cluster, str(policy), policy_docs(policy), spec,
                            apply_policy=policy not in baseline)
    print(f'{len(sets)} policy file(s) tested, {len(failures)} case(s) failed.')
    for line in failures:
        print(line, file=sys.stderr)
    return 1 if failures else 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('command', choices=['plan', 'run'])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument('--base', help='the commit the change is compared with')
    which.add_argument('--all', action='store_true', help='test every policy')
    parser.add_argument('--github-output', help='file to append run=true or run=false to (plan)')
    parser.add_argument('--context', default='kind-rl-ci', help='the kind cluster\'s kubectl context (run)')
    args = parser.parse_args(argv[1:])

    policies = policy_files()
    if args.all:
        chosen, lines = policies, ['--all: every policy is tested.']
        run_job = True
    else:
        changed = changed_files(args.base)
        chosen, lines = select(policies, changed)
        run_job = bool(chosen) or lines[0].startswith('The test itself')
    if args.command == 'plan':
        for line in lines:
            print(line)
        if args.github_output:
            with open(args.github_output, 'a', encoding='utf-8') as out:
                out.write(f'run={"true" if run_job else "false"}\n')
        return 0
    if not run_job:
        print('\n'.join(lines))
        return 0
    try:
        return run(Cluster(args.context), chosen)
    except (RuntimeError, subprocess.CalledProcessError) as err:
        print(f'error: {err}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
