#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check Kubescape's RBAC findings on the rendered manifests against the accepted list.

CI's rbac-check job (Phase 1 step 6.1; ADR 1034) runs Kubescape's controls C-0035
(administrative roles) and C-0065 (no impersonation) on what Argo CD would apply
(tools/render_manifests.py), with JSON output, and this tool reads the result: every
failed control must be in docs/security/rbac-accepted.yaml, each entry with its reason, or
the job fails, so a chart upgrade that adds a risky permission needs a reviewed entry
first. An accepted entry no finding matches any more is reported, so the list does not
keep stale permissions.

Kubescape (v4.0.23) reports these controls on the subject that holds the permission: the
failed resource is a ServiceAccount, User or Group, with kind, namespace and name at the
top level of its object rather than under metadata, and the role and binding that grant
the permission in its relatedObjects. A finding is therefore the role (kind, namespace,
name) and the subject it is bound to, so binding an accepted role to another subject is a
new finding. A resource reported without a related role (a Role or ClusterRole itself) is
keyed on its own metadata, with no subject.

Usage: tools/rbac_check.py --results FILE [--accepted docs/security/rbac-accepted.yaml]
"""
import argparse
import json
import sys
from pathlib import Path

import yaml

CONTROLS = ('C-0035', 'C-0065')


ROLE_KINDS = ('Role', 'ClusterRole')


def subject_text(obj):
    """'<kind> <namespace>/<name>' for a subject Kubescape reports at the object's top level."""
    namespace = obj.get('namespace', '')
    return f"{obj.get('kind', '')} {namespace + '/' if namespace else ''}{obj.get('name', '')}"


def resource_key(obj):
    """(kind, namespace, name, subject) of the role a reported resource stands for."""
    roles = [r for r in obj.get('relatedObjects') or [] if r.get('kind') in ROLE_KINDS]
    if len(roles) > 1:
        raise ValueError(f'more than one related role on {subject_text(obj)}')
    if roles:
        role, subject = roles[0], subject_text(obj)
    else:
        role, subject = obj, ''
    meta = role.get('metadata') or {}
    key = (role.get('kind', ''), meta.get('namespace', ''), meta.get('name', ''), subject)
    if not key[0] or not key[2]:
        raise ValueError(f'a reported resource without a kind and name: {json.dumps(obj)[:300]}')
    return key


def resource_keys(report):
    """resourceID -> (kind, namespace, name, subject), from the report's resources."""
    return {r.get('resourceID'): resource_key(r.get('object') or {}) for r in report.get('resources', [])}


def findings(report):
    """(control, kind, namespace, name, subject) for every failed RBAC control, sorted."""
    keys = resource_keys(report)
    found = set()
    for result in report.get('results', []):
        key = keys.get(result.get('resourceID'))
        if key is None:
            continue
        for control in result.get('controls', []):
            status = (control.get('status') or {}).get('status')
            if control.get('controlID') in CONTROLS and status == 'failed':
                found.add((control['controlID'], *key))
    return sorted(found)


def accepted(path):
    """(control, kind, namespace, name, subject) -> reason, from the accepted list."""
    entries = yaml.safe_load(Path(path).read_text()) or {}
    result = {}
    for entry in entries.get('accepted', []):
        if not entry.get('reason'):
            raise ValueError(f'accepted entry without a reason: {entry}')
        key = (entry['control'], entry['kind'], entry.get('namespace', ''), entry['name'], entry.get('subject', ''))
        result[key] = entry['reason']
    return result


def describe(key):
    """'C-0035 ClusterRole name (bound to ServiceAccount ns/name)' for a finding or entry."""
    control, kind, namespace, name, subject = key
    text = f'{control} {kind} {namespace + "/" if namespace else ""}{name}'
    return f'{text} (bound to {subject})' if subject else text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--results', required=True, help="Kubescape's JSON output")
    parser.add_argument('--accepted', default='docs/security/rbac-accepted.yaml')
    args = parser.parse_args(argv)
    report = json.loads(Path(args.results).read_text())
    allowed = accepted(args.accepted)
    found = findings(report)
    new = [f for f in found if f not in allowed]
    for finding in found:
        state = 'accepted' if finding in allowed else 'NOT ACCEPTED'
        print(f'{state}: {describe(finding)}')
    for key in sorted(set(allowed) - set(found)):
        print(f'stale entry (no finding): {describe(key)}')
    if new:
        print(f'{len(new)} RBAC finding(s) not in {args.accepted}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
