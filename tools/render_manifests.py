#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Render what Argo CD would apply on each cluster, one file per Application.

Reads the Applications in each site's bootstrap folder (bootstrap/onprem/ for rl-onprem,
written to the output folder itself; bootstrap/aws/ for rl-use1, written to its aws/
subfolder, and skipped while the folder does not exist) and renders each source the way
Argo CD does, joining the sources of a multi-source Application in one file:
  - a Helm chart: `helm template` with the chart's repository, version and release
    name, and its value files, where `$<ref>/` points at this repository (the source
    with that `ref`); a repository URL without a scheme is an OCI registry, as Argo CD
    writes it (`quay.io/jetstack/charts`), so the chart is `oci://<repository>/<chart>`;
  - a path in this repository: `kustomize build` when the folder has a
    kustomization.yaml, otherwise the folder's YAML files, as Argo CD's directory source;
  - a source with only a `ref` contributes value files and renders nothing;
  - a source pinned at the placeholder digest (`sha256:` and 64 zeros, set until the
    chart's first release publishes it) renders nothing, and the tool prints
    `<app>: skipped, placeholder digest`.
The bootstrap folder's own files (the root Application, the AppProjects, the
Applications) are written as bootstrap.yaml. The output is for kubeconform and Checkov
in CI (step 3.1).

With --forbid-placeholders, the tool renders nothing and fails if any Application has
a source at the placeholder digest; CI runs it on every pull request that is not a
draft and on every push to main, so a placeholder is never merged (step 5.2 spec,
decision 9).

Usage: tools/render_manifests.py [--out DIR] [--kube-version VERSION]
       tools/render_manifests.py --forbid-placeholders
"""
import argparse
import subprocess
import sys
from pathlib import Path

import yaml

REPO_URL = 'https://github.com/russetleaf/russetleaf-gitops.git'
# Each site's bootstrap folder and its subfolder of the output folder. rl-onprem's files
# stay at the top of the output folder, where .checkov-manifests.baseline names them.
SITES = (
    (Path('bootstrap/onprem'), Path('.')),
    (Path('bootstrap/aws'), Path('aws')),
)
PLACEHOLDER_DIGEST = 'sha256:' + '0' * 64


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


def sources(app):
    """An Application's sources, whether it has one (`source`) or several (`sources`)."""
    return app['spec'].get('sources') or [app['spec']['source']]


def is_placeholder(source):
    """Whether a source is pinned at the placeholder digest, not yet a published one."""
    return str(source.get('targetRevision', '')) == PLACEHOLDER_DIGEST


def placeholder_sources(app):
    """An Application's sources pinned at the placeholder digest."""
    return [source for source in sources(app) if is_placeholder(source)]


def helm_command(app, chart, repo_root, kube_version):
    """The helm template command for one chart source of an Application."""
    refs = {s['ref']: s['repoURL'] for s in sources(app) if 'ref' in s}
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


def render_path(app, source, repo_root):
    """The manifests of a source that is a path in this repository."""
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
    """Every source of an Application, rendered and joined; sources at the placeholder
    digest are left out, and None is returned when nothing else is left to render."""
    parts = []
    for source in sources(app):
        if is_placeholder(source):
            continue
        if 'chart' in source:
            parts.append(run(helm_command(app, source, repo_root, kube_version)))
        elif 'path' in source:
            parts.append(render_path(app, source, repo_root))
    if not parts:
        if placeholder_sources(app):
            return None
        raise ValueError(f"{app['metadata']['name']}: no chart or path to render")
    return '\n---\n'.join(parts)


def render_site(folder, out, repo_root, kube_version):
    """Every Application of one bootstrap folder, and the folder's own files; False on a failure."""
    out.mkdir(parents=True, exist_ok=True)
    ok = True
    for name, app in applications(folder).items():
        if name == 'root':
            continue
        if placeholder_sources(app):
            print(f'{folder.name}/{name}: skipped, placeholder digest')
        try:
            manifests = render(app, repo_root, kube_version=kube_version)
            if manifests is not None:
                (out / f'{name}.yaml').write_text(manifests)
                print(f'rendered {folder.name}/{name}')
        except (ValueError, subprocess.CalledProcessError) as error:
            detail = error.stderr if isinstance(error, subprocess.CalledProcessError) else error
            print(f'{folder.name}/{name}: {detail}', file=sys.stderr)
            ok = False
    bootstrap = sorted(folder.glob('*.yaml'))
    (out / 'bootstrap.yaml').write_text('\n---\n'.join(p.read_text() for p in bootstrap))
    return ok


def forbid_placeholders(apps):
    """1, with each Application named, if any source is at the placeholder digest."""
    found = [name for name, app in apps.items() if placeholder_sources(app)]
    for name in found:
        print(f'{name}: a source is pinned at the placeholder digest {PLACEHOLDER_DIGEST}; '
              'set the published digest before this merges', file=sys.stderr)
    if not found:
        print('no placeholder digests')
    return 1 if found else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--out', default='rendered', type=Path)
    parser.add_argument('--kube-version', default='1.36.8')
    parser.add_argument('--forbid-placeholders', action='store_true',
                        help='render nothing; fail if any source is at the placeholder digest')
    args = parser.parse_args(argv)
    repo_root = Path.cwd()
    if args.forbid_placeholders:
        apps = {}
        for folder, _ in SITES:
            if (repo_root / folder).is_dir():
                apps.update({f'{folder.name}/{name}': app
                             for name, app in applications(repo_root / folder).items()})
        return forbid_placeholders(apps)
    failed = False
    for folder, subfolder in SITES:
        if not (repo_root / folder).is_dir():
            continue
        if not render_site(repo_root / folder, args.out / subfolder, repo_root, args.kube_version):
            failed = True
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
