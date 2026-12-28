#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check Kubescape's RBAC findings on the rendered manifests against the accepted list.

CI's rbac-check job (Phase 1 step 6.1; ADR 1034) runs Kubescape's controls C-0035
(administrative roles) and C-0065 (no impersonation) on what Argo CD would apply
(tools/render_manifests.py), with JSON output, and this tool reads the result: every
failed control on a resource must be in docs/security/rbac-accepted.yaml, each entry with
its reason, or the job fails, so a chart upgrade that adds a risky permission needs a
reviewed entry first. An accepted entry no finding matches any more is reported, so the
list does not keep stale permissions.

Usage: tools/rbac_check.py --results FILE [--accepted docs/security/rbac-accepted.yaml]
"""
import argparse
import json
import sys
from pathlib import Path

import yaml

CONTROLS = ('C-0035', 'C-0065')


def resource_keys(report):
    """resourceID -> (kind, namespace, name), from the report's resources."""
    keys = {}
    for resource in report.get('resources', []):
        obj = resource.get('object') or {}
        meta = obj.get('metadata') or {}
        keys[resource.get('resourceID')] = (obj.get('kind', ''), meta.get('namespace', ''), meta.get('name', ''))
    return keys


def findings(report):
    """(control, kind, namespace, name) for every failed RBAC control, sorted."""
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
    """(control, kind, namespace, name) -> reason, from the accepted list."""
    entries = yaml.safe_load(Path(path).read_text()) or {}
    result = {}
    for entry in entries.get('accepted', []):
        if not entry.get('reason'):
            raise ValueError(f'accepted entry without a reason: {entry}')
        key = (entry['control'], entry['kind'], entry.get('namespace', ''), entry['name'])
        result[key] = entry['reason']
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--results', required=True, help="Kubescape's JSON output")
    parser.add_argument('--accepted', default='docs/security/rbac-accepted.yaml')
    args = parser.parse_args(argv)
    report = json.loads(Path(args.results).read_text())
    allowed = accepted(args.accepted)
    found = findings(report)
    new = [f for f in found if f not in allowed]
    for control, kind, namespace, name in found:
        state = 'accepted' if (control, kind, namespace, name) in allowed else 'NOT ACCEPTED'
        print(f'{state}: {control} {kind} {namespace + "/" if namespace else ""}{name}')
    for key in sorted(set(allowed) - set(found)):
        print(f'stale entry (no finding): {" ".join(k for k in key if k)}')
    if new:
        print(f'{len(new)} RBAC finding(s) not in {args.accepted}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
