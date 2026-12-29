#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Verify the publishers' signatures on the images Kyverno never checks at admission.

Kyverno's webhooks exclude kube-system, kyverno and argocd (Phase 1 step 6.1), so the
images of Cilium, Kyverno and Policy Reporter, and Argo CD are never verified in the
cluster. CI's verify-upstream-images job runs this tool on every pull request: it reads
every image reference in those Applications' rendered manifests (tools/render_manifests.py)
and runs `cosign verify` on each against its publisher's own identity, from the table
below, with the workflow's repository pinned as well as its subject (decision 3A). An
image whose repository is not in the table fails, so a chart upgrade that brings a new
image needs its publisher's identity added here first.

The identities were read from the published images' signatures with cosign on
2026-12-28. Images whose publishers do not sign them are listed in UNSIGNED, with the
reason and the copy that .github/workflows/mirror-images.yml makes of each (decision 2A,
.github/mirror-images.txt); they are reported but do not fail the job until the charts'
values point at the copies, which are then verified against the mirror workflow's
identity on main, as any other entry in IDENTITIES, and for the mirror workflow's signed
SPDX SBOM attestation (`cosign verify-attestation --type spdxjson`), as images-mirrored.yaml
requires at admission.

Usage: tools/verify_upstream_images.py --rendered DIR [--dry-run]
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

# The Applications whose namespaces Kyverno never sees.
APPLICATIONS = ['argocd', 'cilium', 'kyverno', 'policy-reporter']

ISSUER = 'https://token.actions.githubusercontent.com'

# Image repository prefix -> (certificate identity regexp, workflow repository, signature
# repository or None).
IDENTITIES = {
    'quay.io/argoproj/argocd': (
        r'^https://github\.com/argoproj/argo-cd/\.github/workflows/image-reuse\.yaml@refs/tags/v.*$',
        'argoproj/argo-cd', None),
    'ghcr.io/dexidp/dex': (
        r'^https://github\.com/dexidp/dex/\.github/workflows/artifacts\.yaml@refs/tags/v.*$',
        'dexidp/dex', None),
    'quay.io/cilium/cilium': (
        r'^https://github\.com/cilium/cilium/\.github/workflows/build-images-releases\.yaml@refs/tags/v.*$',
        'cilium/cilium', None),
    'quay.io/cilium/operator-generic': (
        r'^https://github\.com/cilium/cilium/\.github/workflows/build-images-releases\.yaml@refs/tags/v.*$',
        'cilium/cilium', None),
    'quay.io/cilium/hubble-relay': (
        r'^https://github\.com/cilium/cilium/\.github/workflows/build-images-releases\.yaml@refs/tags/v.*$',
        'cilium/cilium', None),
    'quay.io/cilium/cilium-envoy': (
        r'^https://github\.com/cilium/proxy/\.github/workflows/build-envoy-images-release-base\.yaml@refs/heads/v.*$',
        'cilium/proxy', None),
    'ghcr.io/kyverno/kyverno': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/kyvernopre': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/background-controller': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/cleanup-controller': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/reports-controller': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/kyverno-cli': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/readiness-checker': (
        r'^https://github\.com/kyverno/kyverno/\.github/workflows/release-publish\.yaml@refs/tags/v.*$',
        'kyverno/kyverno', 'ghcr.io/kyverno/signatures'),
    'ghcr.io/kyverno/policy-reporter': (
        r'^https://github\.com/kyverno/policy-reporter/\.github/workflows/release-image\.yaml@refs/tags/v.*$',
        'kyverno/policy-reporter', None),
}

# The copies .github/workflows/mirror-images.yml makes and signs, by digest, on main only
# (decision 2A; platform/kyverno-policies/base/project/images-mirrored.yaml checks the same
# identity at admission elsewhere).
MIRROR_IDENTITY = (
    r'^https://github\.com/russetleaf/russetleaf-gitops/\.github/workflows/mirror-images\.yml@refs/heads/main$',
    'russetleaf/russetleaf-gitops', None)

# Image repositories whose publishers do not sign them (cosign found no signature,
# 2026-12-28) -> (reason, the copy mirror-images.yml makes). Reported, without failing,
# until the charts' values point at the copies.
UNSIGNED = {
    'quay.io/cilium/certgen': ('no signature published (Hubble certificate Job)', 'ghcr.io/russetleaf/certgen'),
    'quay.io/cilium/hubble-ui': ('no signature published', 'ghcr.io/russetleaf/hubble-ui'),
    'quay.io/cilium/hubble-ui-backend': ('no signature published', 'ghcr.io/russetleaf/hubble-ui-backend'),
    'ecr-public.aws.com/docker/library/redis': ('Docker Official Image, not signed with cosign',
                                                'ghcr.io/russetleaf/redis'),
}

IDENTITIES.update({copy: MIRROR_IDENTITY for _, copy in UNSIGNED.values()})


def repository(image):
    """An image reference without its tag and digest."""
    name = image.split('@', 1)[0]
    last = name.rsplit('/', 1)
    if ':' in last[-1]:
        name = name.rsplit(':', 1)[0]
    return name


def images(rendered, applications):
    """Every image reference in the named Applications' rendered manifests, sorted."""
    found = set()
    for name in applications:
        path = Path(rendered) / f'{name}.yaml'
        text = path.read_text()
        found.update(m.group(1) for m in re.finditer(r'^\s*(?:-\s+)?image:\s*"?([^"\s]+)"?\s*$', text, re.M))
    return sorted(found)


def command(image):
    """The cosign verify command for one image, and the environment it needs, or None."""
    entry = IDENTITIES.get(repository(image))
    if entry is None:
        return None
    identity, workflow_repository, signatures = entry
    env = {'COSIGN_REPOSITORY': signatures} if signatures else {}
    return ['cosign', 'verify', '--certificate-oidc-issuer', ISSUER,
            '--certificate-identity-regexp', identity,
            '--certificate-github-workflow-repository', workflow_repository, image], env


def attestation_command(image):
    """The cosign verify-attestation command for a mirrored copy's SPDX SBOM, or None.

    The copies carry the mirror workflow's signed SPDX SBOM attestation, which
    images-mirrored.yaml requires at admission elsewhere; the publishers' own images are
    checked for their signature only.
    """
    if IDENTITIES.get(repository(image)) is not MIRROR_IDENTITY:
        return None
    identity, workflow_repository, _ = MIRROR_IDENTITY
    return ['cosign', 'verify-attestation', '--type', 'spdxjson', '--certificate-oidc-issuer', ISSUER,
            '--certificate-identity-regexp', identity,
            '--certificate-github-workflow-repository', workflow_repository, image], {}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--rendered', required=True, help='the rendered manifests folder')
    parser.add_argument('--dry-run', action='store_true', help='print the commands only')
    args = parser.parse_args(argv)
    failed = []
    for image in images(args.rendered, APPLICATIONS):
        if repository(image) in UNSIGNED:
            reason, copy = UNSIGNED[repository(image)]
            print(f'UNSIGNED {image}: {reason} (mirrored as {copy} by mirror-images.yml, decision 2A; '
                  'the chart\'s values move to the copy once it is published)')
            continue
        built = command(image)
        if built is None:
            print(f'UNKNOWN {image}: no publisher identity in tools/verify_upstream_images.py')
            failed.append(image)
            continue
        checks = [built] + [a for a in [attestation_command(image)] if a is not None]
        if args.dry_run:
            for cmd, env in checks:
                print(' '.join(f'{k}={v}' for k, v in env.items()), ' '.join(cmd))
            continue
        for cmd, env in checks:
            result = subprocess.run(cmd, env={**os.environ, **env}, capture_output=True, text=True)
            if result.returncode != 0:
                # The last line of cosign's error, or nothing when it printed none.
                last = (result.stderr or '').strip().splitlines()[-1:]
                print(f'FAILED {image} ({cmd[1]}): {"".join(last)}')
                failed.append(image)
                break
        else:
            print(f'VERIFIED {image}')
    if failed:
        print(f'{len(failed)} image(s) failed verification', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
