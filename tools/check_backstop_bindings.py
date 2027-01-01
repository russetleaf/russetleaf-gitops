#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check that the backstop's policies and bindings cover what they must (step 6.1, I1-132).

The backstop (platform/kyverno-policies/base/backstop/) is three ValidatingAdmissionPolicy
objects and their bindings. `kyverno test` cannot catch a narrowed binding: the Kyverno CLI
1.20 counts a resource a binding's matchResources leaves out as a passed test even where
"fail" is expected (platform/kyverno-policies/tests/backstop/kyverno-test.yaml). This tool
reads the rendered manifests (tools/render_manifests.py), so a patch in an overlay counts
too, and fails when, for a policy in EXPECTED:
  - the policy is missing, or appears more than once;
  - its matchConstraints do not cover every rule EXPECTED lists for it (API group,
    version, operation and resource, with Kubernetes' wildcards), or narrow them with a
    namespace or object selector, excludeResourceRules, resourceNames, a scope other
    than "*", or matchPolicy Exact;
  - it does not have exactly one binding, named as the policy (naming standard:
    backstop-<rule>), whose validationActions hold Audit or Deny;
  - the binding's matchResources narrows the policy in any of those ways (an unset
    matchResources, or unset resourceRules, matches everything the policy matches).
It also fails on a backstop-* policy or binding EXPECTED does not list, so a new rule is
added here in the pull request that adds it. A change that narrows a backstop on purpose
changes EXPECTED in the same pull request, where the review sees it.

Usage: tools/check_backstop_bindings.py --rendered DIR
"""
import argparse
import re
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
BACKSTOP = REPO / 'platform' / 'kyverno-policies' / 'base' / 'backstop'
PREFIX = 'backstop-'
ACTIONS = {'Audit', 'Deny'}
ALL_OPERATIONS = ['CREATE', 'UPDATE']


def rule(group, version, resources, operations=None):
    """One rule a backstop must match: (group, version, operation, resource) tuples."""
    return [(group, version, op, res) for op in operations or ALL_OPERATIONS for res in resources]


# What each backstop rule must match: every request its validation is about.
EXPECTED = {
    # Every Pod, in every namespace (spec 6.1: "The registry policy's binding has no
    # namespace exclusion"), and ephemeral containers added to a running Pod.
    'backstop-allowed-registries': rule('', 'v1', ['pods', 'pods/ephemeralcontainers']),
    # Both kinds of binding, in every namespace.
    'backstop-cluster-admin-bindings': rule('rbac.authorization.k8s.io', 'v1',
                                            ['rolebindings', 'clusterrolebindings']),
    # Every Secret, in every namespace.
    'backstop-token-secrets': rule('', 'v1', ['secrets']),
}

KIND = re.compile(r'^kind:\s*["\']?(ValidatingAdmissionPolicy|ValidatingAdmissionPolicyBinding)'
                  r'["\']?\s*$', re.M)


def objects(paths):
    """(file, object) for every ValidatingAdmissionPolicy and binding in the files."""
    found = []
    for path in paths:
        for doc in re.split(r'^---[ \t]*$', Path(path).read_text(), flags=re.M):
            if KIND.search(doc):
                obj = yaml.safe_load(doc)
                if isinstance(obj, dict):
                    found.append((Path(path).name, obj))
    return found


def matches(pattern, value):
    """True when a rule's entry (apiGroups, apiVersions, operations) covers a value."""
    return pattern in ('*', value)


def matches_resource(pattern, resource):
    """True when a rule's resource entry covers a resource, as the API server reads it:
    '*' all resources, '*/*' all resources and subresources, 'pods/*' every subresource
    of pods, '*/status' one subresource of every resource."""
    if pattern == resource or pattern == '*/*':
        return True
    name, _, sub = resource.partition('/')
    if pattern == '*':
        return not sub
    p_name, _, p_sub = pattern.partition('/')
    return bool(sub) and bool(p_sub) and matches(p_name, name) and matches(p_sub, sub)


def covers(rules, wanted):
    """True when any rule matches one (group, version, operation, resource) tuple."""
    group, version, operation, resource = wanted
    return any(any(matches(g, group) for g in r.get('apiGroups') or [])
               and any(matches(v, version) for v in r.get('apiVersions') or [])
               and any(matches(o, operation) for o in r.get('operations') or [])
               and any(matches_resource(x, resource) for x in r.get('resources') or [])
               for r in rules)


def narrowing(where, match, expected, rules_required):
    """The ways one matchConstraints or matchResources block narrows what it matches."""
    found = []
    match = match or {}
    for field in ('namespaceSelector', 'objectSelector'):
        if match.get(field):
            found.append(f'{where}: {field} is set ({match[field]}), which leaves objects out')
    if match.get('excludeResourceRules'):
        found.append(f'{where}: excludeResourceRules is set, which leaves resources out')
    if match.get('matchPolicy', 'Equivalent') != 'Equivalent':
        found.append(f'{where}: matchPolicy is {match["matchPolicy"]}, not Equivalent')
    rules = match.get('resourceRules')
    if rules is None:
        if rules_required:
            found.append(f'{where}: no resourceRules')
        return found
    for r in rules:
        if r.get('resourceNames'):
            found.append(f'{where}: resourceNames {r["resourceNames"]} leaves other names out')
        if r.get('scope', '*') != '*':
            found.append(f'{where}: scope is {r["scope"]}, not "*"')
    for wanted in expected:
        if not covers(rules, wanted):
            group, version, operation, resource = wanted
            api = f'{group}/{version}' if group else version
            found.append(f'{where}: does not match {operation} {resource} ({api})')
    return found


def problems(paths, expected=None):
    """The problems found in the files, one line each."""
    expected = EXPECTED if expected is None else expected
    policies, bindings = {}, {}
    for source, obj in objects(paths):
        name = (obj.get('metadata') or {}).get('name', '')
        target = policies if obj.get('kind') == 'ValidatingAdmissionPolicy' else bindings
        target.setdefault(name, []).append((source, obj))
    found = []
    for name in sorted(n for n in policies if n.startswith(PREFIX) and n not in expected):
        found.append(f'{name}: a backstop policy the check does not list (add it to EXPECTED)')
    for name in sorted(n for n in bindings if n.startswith(PREFIX) and n not in expected):
        found.append(f'{name}: a backstop binding the check does not list (add it to EXPECTED)')
    for name, wanted in expected.items():
        copies = policies.get(name, [])
        if len(copies) != 1:
            found.append(f'{name}: {len(copies)} ValidatingAdmissionPolicy objects, not 1')
        for source, policy in copies:
            spec = policy.get('spec') or {}
            found += narrowing(f'{name} ({source}) matchConstraints', spec.get('matchConstraints'),
                               wanted, rules_required=True)
        refs = [(n, s, b) for n, items in bindings.items() for s, b in items
                if (b.get('spec') or {}).get('policyName') == name]
        if len(refs) != 1 or refs[0][0] != name:
            named = ', '.join(sorted(n for n, _, _ in refs)) or 'none'
            found.append(f'{name}: needs exactly one binding named {name}; found: {named}')
        for binding_name, source, binding in refs:
            spec = binding.get('spec') or {}
            where = f'{binding_name} ({source}) binding'
            if not ACTIONS & set(spec.get('validationActions') or []):
                found.append(f'{where}: validationActions {spec.get("validationActions")} '
                             'hold neither Audit nor Deny')
            found += narrowing(f'{where} matchResources', spec.get('matchResources'),
                               wanted, rules_required=False)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--rendered', required=True, type=Path,
                        help='the rendered manifests folder')
    args = parser.parse_args(argv)
    found = problems(sorted(args.rendered.glob('*.yaml')))
    for line in found:
        print(line)
    print(f'check_backstop_bindings: {len(found)} problem(s)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
