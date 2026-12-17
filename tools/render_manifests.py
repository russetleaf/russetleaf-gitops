#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Render what Argo CD would apply on rl-onprem, one file per Application.

Reads the Applications in bootstrap/onprem/ and renders each the way Argo CD does:
  - a multi-source Application with a Helm chart: `helm template` with the chart's
    repository, version and release name, and its value files, where `$<ref>/` points at
    this repository (the source with that `ref`); a repository URL without a scheme is an
    OCI registry, as Argo CD writes it (`quay.io/jetstack/charts`), so the chart is
    `oci://<repository>/<chart>`;
  - an Application with a path: `kustomize build` when the folder has a
    kustomization.yaml, otherwise the folder's YAML files, as Argo CD's directory source.
The bootstrap folder's own files (the root Application, the AppProjects, the
Applications) are written as bootstrap.yaml. The output is for kubeconform and Checkov
in CI (step 3.1).

Usage: tools/render_manifests.py [--out DIR] [--kube-version VERSION]
"""
import argparse
import subprocess
import sys
from pathlib import Path

import yaml

REPO_URL = 'https://github.com/russetleaf/russetleaf-gitops.git'
BOOTSTRAP = Path('bootstrap/onprem')


def applications(folder):
    """The Application documents in the bootstrap folder, by name."""
    apps = {}
    for path in sorted(folder.glob('*.yaml')):
        for doc in yaml.safe_load_all(path.read_text()):
            if doc and doc.get('kind') == 'Application':
                apps[doc['metadata']['name']] = doc
    return apps


def value_file(path, refs, repo_root):
    """A value file path as a local path; `$<ref>/...` must refer to this repository."""
    if not path.startswith('$'):
        raise ValueError(f'value file {path} has no $<ref>/ prefix')
    ref, _, rest = path[1:].partition('/')
    if refs.get(ref) != REPO_URL:
        raise ValueError(f'value file {path} refers to {ref}, which is not this repository')
    return repo_root / rest


def helm_command(app, repo_root, kube_version):
    """The helm template command for a multi-source Application with a chart."""
    sources = app['spec']['sources']
    refs = {s['ref']: s['repoURL'] for s in sources if 'ref' in s}
    charts = [s for s in sources if 'chart' in s]
    if len(charts) != 1:
        raise ValueError(f"{app['metadata']['name']}: expected one chart source, found {len(charts)}")
    chart = charts[0]
    helm = chart.get('helm', {})
    if '://' in chart['repoURL']:
        reference = [chart['chart'], '--repo', chart['repoURL']]
    else:
        reference = [f"oci://{chart['repoURL']}/{chart['chart']}"]
    command = [
        'helm', 'template', helm.get('releaseName', app['metadata']['name']), *reference,
        '--version', str(chart['targetRevision']),
        '--namespace', app['spec']['destination']['namespace'],
        '--kube-version', kube_version, '--include-crds',
    ]
    for path in helm.get('valueFiles', []):
        command += ['--values', str(value_file(path, refs, repo_root))]
    return command


def render_path(app, repo_root):
    """The manifests for an Application with a single source and a path in this repository."""
    source = app['spec']['source']
    if source['repoURL'] != REPO_URL:
        raise ValueError(f"{app['metadata']['name']}: source is not this repository")
    folder = repo_root / source['path']
    if (folder / 'kustomization.yaml').exists():
        return run(['kustomize', 'build', str(folder)])
    excluded = source.get('directory', {}).get('exclude', '')
    files = [p for p in sorted(folder.glob('*.yaml')) if p.name != excluded]
    return '\n---\n'.join(p.read_text() for p in files)


def run(command):
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def render(app, repo_root, kube_version):
    if 'sources' in app['spec']:
        return run(helm_command(app, repo_root, kube_version))
    return render_path(app, repo_root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', default='rendered', type=Path)
    parser.add_argument('--kube-version', default='1.36.8')
    args = parser.parse_args(argv)
    repo_root = Path.cwd()
    args.out.mkdir(parents=True, exist_ok=True)
    failed = False
    for name, app in applications(repo_root / BOOTSTRAP).items():
        if name == 'root':
            continue
        try:
            (args.out / f'{name}.yaml').write_text(render(app, repo_root, kube_version=args.kube_version))
            print(f'rendered {name}')
        except (ValueError, subprocess.CalledProcessError) as error:
            detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else error
            print(f'{name}: {detail}', file=sys.stderr)
            failed = True
    bootstrap = sorted((repo_root / BOOTSTRAP).glob('*.yaml'))
    (args.out / 'bootstrap.yaml').write_text('\n---\n'.join(p.read_text() for p in bootstrap))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
