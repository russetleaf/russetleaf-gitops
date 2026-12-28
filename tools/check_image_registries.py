#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check every rendered image against the two allowed-registry lists (step 6.1).

restrict-image-registries (base/project/) lists the registries for the namespaces Kyverno
sees, and backstop-allowed-registries (base/backstop/) a wider copy that also covers the
namespaces Kyverno never sees. Both are kept by hand, so CI's verify-upstream-images job
runs this tool on every pull request: it reads the `allowed` list from each policy file,
then every image reference in the rendered manifests (tools/render_manifests.py), and
fails when
  - an image is outside the backstop's list (it would be refused once the backstop leaves
    audit, with no Kyverno to bypass it);
  - an image of an Application Kyverno sees is outside restrict-image-registries' list;
  - an entry of restrict-image-registries' list is not covered by the backstop's (the
    same entry, or a backstop prefix ending in / that it starts with).
A chart upgrade that brings an image from a new registry therefore fails here until the
registry is added to both lists, with its reason.

Usage: tools/check_image_registries.py --rendered DIR
"""
import argparse
import re
import sys
from pathlib import Path

POLICIES = Path(__file__).resolve().parents[1] / 'platform' / 'kyverno-policies' / 'base'
PROJECT_LIST = POLICIES / 'project' / 'restrict-image-registries.yaml'
BACKSTOP_LIST = POLICIES / 'backstop' / 'backstop-allowed-registries.yaml'

# The Applications whose namespaces Kyverno never sees (its webhooks exclude kube-system,
# kyverno and argocd); only the backstop's list applies to them.
UNSEEN = {'argocd', 'cilium', 'kyverno', 'policy-reporter'}


def allowed(policy_file):
    """The entries of the `allowed` variable of one policy file, in order."""
    text = Path(policy_file).read_text()
    match = re.search(r'- name: allowed\s+expression: >-\s+\[(.*?)\]', text, re.S)
    if match is None:
        raise ValueError(f'{policy_file}: no allowed list found')
    return re.findall(r"'([^']+)'", match.group(1))


def permitted(image, prefixes):
    """True when the image matches an entry as the policies do: a prefix ending in /
    matches by start, any other entry must be followed by a tag or a digest."""
    return any(image.startswith(p) if p.endswith('/') else
               image.startswith(p + ':') or image.startswith(p + '@') for p in prefixes)


def covered(entry, backstop):
    """True when a project entry is in the backstop's list, or under one of its prefixes."""
    return entry in backstop or any(p.endswith('/') and entry.startswith(p) for p in backstop)


def images(path):
    """Every image reference in one rendered manifest file, sorted."""
    text = Path(path).read_text()
    return sorted({m.group(1) for m in re.finditer(
        r'^\s*(?:-\s+)?image:\s*"?([^"\s]+)"?\s*$', text, re.M)})


def problems(rendered, project, backstop):
    """The problems found, one line each."""
    found = [f'{entry}: in restrict-image-registries but not in backstop-allowed-registries'
             for entry in project if not covered(entry, backstop)]
    for path in sorted(Path(rendered).glob('*.yaml')):
        application = path.stem
        for image in images(path):
            if not permitted(image, backstop):
                found.append(f'{application}: {image} is outside backstop-allowed-registries')
            elif application not in UNSEEN and not permitted(image, project):
                found.append(f'{application}: {image} is outside restrict-image-registries')
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--rendered', required=True, help='the rendered manifests folder')
    args = parser.parse_args(argv)
    found = problems(args.rendered, allowed(PROJECT_LIST), allowed(BACKSTOP_LIST))
    for line in found:
        print(line)
    print(f'check_image_registries: {len(found)} problem(s)')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
