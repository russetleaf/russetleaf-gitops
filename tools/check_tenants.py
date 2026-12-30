#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check every tenant listed in platform/tenants/overlays/onprem (Phase 1 step 8.4).

For each tenant <t> (a folder platform/tenants/<t>/ listed in the overlay), rendered with
`kustomize build`, the tenant must have:
  - the namespaces <t> and <t>-staging, each labeled russetleaf.dev/tenant: <t> and
    russetleaf.dev/own-quota: "true", with a russetleaf.dev/image-repository annotation;
  - a ResourceQuota and a LimitRange in each namespace;
  - the AppProject <t>: destinations exactly its two namespaces, no cluster-scoped kinds,
    and a namespaceResourceBlacklist covering ResourceQuota, LimitRange, Role,
    RoleBinding and every kind of kyverno.io and policies.kyverno.io;
  - RoleBindings naming only the group oidc:russetleaf-<t>-developer@russetleaf.dev;
and bootstrap/onprem/projects.yaml must give the AppProject staging the deny destination
!<t>-staging, so the staging project cannot write into the tenant's staging namespace
(spec 8.4, "The tenant's staging copy stays out of the project staging"). Kustomize
cannot patch the staging project from the tenant's folder, so this check is what keeps a
new tenant from being forgotten.

Usage: tools/check_tenants.py [--repo-root DIR]
Exits 1 and lists the problems when any check fails.
"""
import argparse
import subprocess
import sys
from pathlib import Path

import yaml

OVERLAY = Path('platform/tenants/overlays/onprem')
PROJECTS = Path('bootstrap/onprem/projects.yaml')
BLACKLIST = {
    ('', 'ResourceQuota'),
    ('', 'LimitRange'),
    ('rbac.authorization.k8s.io', 'Role'),
    ('rbac.authorization.k8s.io', 'RoleBinding'),
    ('kyverno.io', '*'),
    ('policies.kyverno.io', '*'),
}


def tenant_names(overlay):
    """The tenant folders the overlay lists, by name."""
    doc = yaml.safe_load((overlay / 'kustomization.yaml').read_text()) or {}
    return [Path(entry).name for entry in doc.get('resources') or []]


def staging_denies(projects_text):
    """The deny destinations (without the !) of the AppProject staging."""
    for doc in yaml.safe_load_all(projects_text):
        if doc and doc.get('kind') == 'AppProject' and doc['metadata']['name'] == 'staging':
            return {d.get('namespace', '')[1:] for d in doc['spec'].get('destinations', [])
                    if d.get('namespace', '').startswith('!')}
    return set()


def check_tenant(name, docs, denies):
    """The problems with one tenant's rendered objects."""
    problems = []
    namespaces = {name, f'{name}-staging'}
    found = {d['metadata']['name']: d for d in docs if d.get('kind') == 'Namespace'}
    for ns in sorted(namespaces):
        meta = found.get(ns, {}).get('metadata')
        if meta is None:
            problems.append(f'{name}: namespace {ns} missing')
            continue
        labels = meta.get('labels') or {}
        if labels.get('russetleaf.dev/tenant') != name:
            problems.append(f'{name}: namespace {ns} lacks russetleaf.dev/tenant: {name}')
        if labels.get('russetleaf.dev/own-quota') != 'true':
            problems.append(f'{name}: namespace {ns} lacks russetleaf.dev/own-quota: "true"')
        if not (meta.get('annotations') or {}).get('russetleaf.dev/image-repository'):
            problems.append(f'{name}: namespace {ns} lacks russetleaf.dev/image-repository')
        for kind in ('ResourceQuota', 'LimitRange'):
            if not any(d.get('kind') == kind and d['metadata'].get('namespace') == ns
                       for d in docs):
                problems.append(f'{name}: no {kind} in {ns}')
    extra = set(found) - namespaces
    if extra:
        problems.append(f'{name}: namespaces outside the tenant: {sorted(extra)}')
    projects = [d for d in docs if d.get('kind') == 'AppProject']
    if [p['metadata']['name'] for p in projects] != [name]:
        problems.append(f'{name}: expected exactly the AppProject {name}')
    for project in projects:
        spec = project['spec']
        if {d.get('namespace') for d in spec.get('destinations', [])} != namespaces:
            problems.append(f'{name}: AppProject destinations are not exactly {sorted(namespaces)}')
        if spec.get('clusterResourceWhitelist'):
            problems.append(f'{name}: AppProject allows cluster-scoped kinds')
        listed = {(b.get('group', ''), b.get('kind')) for b in spec.get('namespaceResourceBlacklist', [])}
        missing = BLACKLIST - listed
        if missing:
            problems.append(f'{name}: AppProject blacklist lacks {sorted(missing)}')
    group = f'oidc:russetleaf-{name}-developer@russetleaf.dev'
    for binding in (d for d in docs if d.get('kind') == 'RoleBinding'):
        for subject in binding.get('subjects', []):
            if subject.get('name') != group:
                problems.append(f'{name}: RoleBinding {binding["metadata"]["name"]} in '
                                f'{binding["metadata"].get("namespace")} names {subject.get("name")}')
    if f'{name}-staging' not in denies:
        problems.append(f'{name}: AppProject staging lacks the destination !{name}-staging')
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--repo-root', type=Path, default=Path('.'))
    args = parser.parse_args()
    root = args.repo_root
    denies = staging_denies((root / PROJECTS).read_text())
    problems = []
    for name in tenant_names(root / OVERLAY):
        rendered = subprocess.run(['kustomize', 'build', str(root / 'platform/tenants' / name)],
                                  check=True, capture_output=True, text=True).stdout
        problems += check_tenant(name, [d for d in yaml.safe_load_all(rendered) if d], denies)
    for problem in problems:
        print(problem)
    print(f'{len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
