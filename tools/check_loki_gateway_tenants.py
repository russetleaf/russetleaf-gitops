#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Fail when Loki's gateway is enabled with an empty loki.tenants list (step 6.3, decision 7B).

The loki chart's nginx gateway sets X-Scope-OrgID from the Basic Auth user only when
loki.tenants is set: its map `map $remote_user $loki_gateway_orgid` defaults to
$remote_user with tenants and to $http_x_scope_orgid without them, and its default
gateway.nginxConfig.locationSnippet is rendered only `if .Values.loki.tenants`. The list
holds no passwords (the users file comes from gateway.basicAuth.existingSecret), so it
looks unused; removing it would silently let every client choose its tenant again.

Usage: tools/check_loki_gateway_tenants.py [VALUES_FILE ...]
With no argument it checks platform/logging/overlays/onprem/values.yaml.
"""
import sys
from pathlib import Path

import yaml

DEFAULT = Path(__file__).resolve().parents[1] / 'platform/logging/overlays/onprem/values.yaml'


def problems(values):
    """Return the problems with one values document, an empty list if there are none."""
    gateway = (values or {}).get('gateway') or {}
    if not gateway.get('enabled'):
        return []
    found = []
    tenants = ((values or {}).get('loki') or {}).get('tenants') or []
    names = [t.get('name') for t in tenants if isinstance(t, dict)]
    if not names or not all(names):
        found.append('gateway.enabled is true but loki.tenants is empty or has an entry '
                     'without a name: the gateway would pass the client\'s own X-Scope-OrgID')
    if not (gateway.get('basicAuth') or {}).get('enabled'):
        found.append('gateway.enabled is true but gateway.basicAuth.enabled is not: '
                     'no user name to take the tenant from')
    return found


def main(argv):
    files = [Path(a) for a in argv] or [DEFAULT]
    status = 0
    for path in files:
        for problem in problems(yaml.safe_load(path.read_text())):
            print(f'{path}: {problem}')
            status = 1
    if status == 0:
        print(f'Checked {len(files)} file(s): Loki\'s gateway takes each tenant from its user.')
    return status


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
