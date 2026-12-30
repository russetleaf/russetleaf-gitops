#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Render what Argo CD would apply on rl-onprem, one file per Application.

Reads the Applications in bootstrap/onprem/ and renders each source the way Argo CD
does, joining the sources of a multi-source Application in one file:
  - a Helm chart: `helm template` with the chart's repository, version and release
    name, and its value files, where `$<ref>/` points at this repository (the source
    with that `ref`); a repository URL without a scheme is an OCI registry, as Argo CD
    writes it (`quay.io/jetstack/charts`), so the chart is `oci://<repository>/<chart>`;
  - a path in this repository: `kustomize build` when the folder has a
    kustomization.yaml, otherwise the folder's YAML files, as Argo CD's directory source;
  - a source with only a `ref` contributes value files and renders nothing;
  - a chart from a repository in SIGNED_REPOSITORIES is rendered with `--verify`, so
    Helm checks the chart's provenance file against the publisher's public key, kept
    armored in tools/keys/ with its fingerprint pinned here; a chart whose signature
    does not verify, or a key file whose fingerprint differs, fails the render (I1-165);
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
import base64
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

REPO_URL = 'https://github.com/russetleaf/russetleaf-gitops.git'
BOOTSTRAP = Path('bootstrap/onprem')
PLACEHOLDER_DIGEST = 'sha256:' + '0' * 64
# Chart repositories whose charts are signed, as Argo CD writes them, with the armored
# public key and its fingerprint. Grafana's community charts: "All charts in this
# repository are signed", with the key at
# https://grafana-community.github.io/helm-charts/pubkey.gpg
# (https://github.com/grafana-community/helm-charts, README).
SIGNED_REPOSITORIES = {
    'ghcr.io/grafana-community/helm-charts': (
        Path('tools/keys/grafana-community-helm-charts.asc'),
        '84275654C470636BB88BDCD1C0EA64E52D7A0D41',
    ),
}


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


def dearmor(text):
    """The binary OpenPGP data of an ASCII-armored block (RFC 4880, section 6.2), which
    is the keyring format Helm 3 reads."""
    lines = text.strip().splitlines()
    if not lines or not lines[0].startswith('-----BEGIN PGP PUBLIC KEY BLOCK-----'):
        raise ValueError('not an armored public key block')
    body, in_body = [], False
    for line in lines[1:]:
        if line.startswith('-----END '):
            break
        if not in_body:
            in_body = line.strip() == ''
            continue
        if line.startswith('='):
            break
        body.append(line.strip())
    return base64.b64decode(''.join(body))


def primary_fingerprint(data):
    """The version 4 fingerprint (RFC 4880, section 12.2) of the first packet, which
    must be a public key."""
    first = data[0]
    if not first & 0x80:
        raise ValueError('not an OpenPGP packet')
    if first & 0x40:
        tag, octet = first & 0x3F, data[1]
        if octet < 192:
            length, start = octet, 2
        elif octet < 224:
            length, start = ((octet - 192) << 8) + data[2] + 192, 3
        elif octet == 255:
            length, start = int.from_bytes(data[2:6], 'big'), 6
        else:
            raise ValueError('partial packet length')
    else:
        tag, kind = (first >> 2) & 0x0F, first & 0x03
        size = {0: 1, 1: 2, 2: 4}.get(kind)
        if size is None:
            raise ValueError('indeterminate packet length')
        length, start = int.from_bytes(data[1:1 + size], 'big'), 1 + size
    body = data[start:start + length]
    if tag != 6 or not body or body[0] != 4:
        raise ValueError('first packet is not a version 4 public key')
    digest = hashlib.sha1(b'\x99' + len(body).to_bytes(2, 'big') + body)
    return digest.hexdigest().upper()


def keyring(repo_url, repo_root, keyring_dir):
    """A binary keyring for a signed repository, written to keyring_dir, once its
    fingerprint matches the one pinned in SIGNED_REPOSITORIES."""
    key_file, fingerprint = SIGNED_REPOSITORIES[repo_url]
    data = dearmor((repo_root / key_file).read_text())
    found = primary_fingerprint(data)
    if found != fingerprint:
        raise ValueError(f'{key_file}: fingerprint {found}, expected {fingerprint}')
    path = Path(keyring_dir) / (key_file.stem + '.gpg')
    path.write_bytes(data)
    return path


def helm_command(app, chart, repo_root, kube_version, keyring_dir=None):
    """The helm template command for one chart source of an Application; a chart from
    a signed repository is verified against its keyring, written to keyring_dir."""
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
    if chart['repoURL'] in SIGNED_REPOSITORIES:
        if keyring_dir is None:
            raise ValueError(f"{app['metadata']['name']}: {chart['repoURL']} is signed; no keyring folder")
        command += ['--verify', '--keyring', str(keyring(chart['repoURL'], repo_root, keyring_dir))]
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


def render(app, repo_root, kube_version, keyring_dir=None):
    """Every source of an Application, rendered and joined; sources at the placeholder
    digest are left out, and None is returned when nothing else is left to render."""
    parts = []
    for source in sources(app):
        if is_placeholder(source):
            continue
        if 'chart' in source:
            parts.append(run(helm_command(app, source, repo_root, kube_version, keyring_dir)))
        elif 'path' in source:
            parts.append(render_path(app, source, repo_root))
    if not parts:
        if placeholder_sources(app):
            return None
        raise ValueError(f"{app['metadata']['name']}: no chart or path to render")
    return '\n---\n'.join(parts)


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
    apps = applications(repo_root / BOOTSTRAP)
    if args.forbid_placeholders:
        return forbid_placeholders(apps)
    args.out.mkdir(parents=True, exist_ok=True)
    failed = False
    with tempfile.TemporaryDirectory() as keyring_dir:
        for name, app in apps.items():
            if name == 'root':
                continue
            if placeholder_sources(app):
                print(f'{name}: skipped, placeholder digest')
            try:
                manifests = render(app, repo_root, args.kube_version, keyring_dir)
                if manifests is not None:
                    (args.out / f'{name}.yaml').write_text(manifests)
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
