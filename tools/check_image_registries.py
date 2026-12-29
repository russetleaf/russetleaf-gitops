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
  - an image in a namespace Kyverno sees is outside restrict-image-registries' list;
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

REPO = Path(__file__).resolve().parents[1]
POLICIES = REPO / 'platform' / 'kyverno-policies' / 'base'
APPLICATIONS = REPO / 'bootstrap' / 'onprem'
PROJECT_LIST = POLICIES / 'project' / 'restrict-image-registries.yaml'
BACKSTOP_LIST = POLICIES / 'backstop' / 'backstop-allowed-registries.yaml'

# The namespaces Kyverno never sees: its webhooks exclude them
# (platform/kyverno/overlays/onprem/values.yaml, config.webhooks' namespaceSelector, and each
# policy's patch). Only the backstop's list applies to images there. The check keys on the
# namespace each object lands in, not on the Application, so a workload moved out of these
# namespaces (Policy Reporter under spec 6.1 decision 9 B) is checked against both lists.
UNSEEN = {'kube-system', 'kyverno', 'argocd'}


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


IMAGE = re.compile(r'^\s*(?:-\s+)?image:\s*"?([^"\s]+)"?\s*$', re.M)


def images(path):
    """Every image reference in one rendered manifest file, sorted."""
    return sorted({m.group(1) for m in IMAGE.finditer(Path(path).read_text())})


def documents(text):
    """The YAML documents of a rendered file."""
    return [d for d in re.split(r'^---\s*$', text, flags=re.M) if d.strip()]


def metadata_namespace(doc):
    """The object's own metadata.namespace, or None when it does not set one."""
    block = re.search(r'^metadata:[ \t]*\n((?:[ \t]+.*(?:\n|$)|[ \t]*\n)*)', doc, re.M)
    if block is None:
        return None
    found = re.search(r'^  namespace:\s*"?([\w.-]+)"?\s*$', block.group(1), re.M)
    return found.group(1) if found else None


def destinations(folder=APPLICATIONS):
    """Each Application's destination namespace, read from its manifest in bootstrap/onprem."""
    found = {}
    for path in sorted(Path(folder).glob('*.yaml')):
        for doc in documents(path.read_text()):
            if not re.search(r'^kind:\s*Application\s*$', doc, re.M):
                continue
            name = re.search(r'^metadata:[ \t]*\n(?:[ \t]+.*\n)*?  name:\s*"?([\w.-]+)', doc, re.M)
            dest = re.search(r'^  destination:[ \t]*\n((?:    .*\n?)+)', doc, re.M)
            namespace = dest and re.search(r'^    namespace:\s*"?([\w.-]+)', dest.group(1), re.M)
            if name and namespace:
                found[name.group(1)] = namespace.group(1)
    return found


def namespaced_images(path, default_namespace):
    """(namespace, image) for every image in a rendered file: each object's own namespace,
    or the Application's destination when the chart leaves it unset (helm template does)."""
    pairs = set()
    for doc in documents(Path(path).read_text()):
        namespace = metadata_namespace(doc) or default_namespace
        pairs.update((namespace, m.group(1)) for m in IMAGE.finditer(doc))
    return sorted(pairs)


def problems(rendered, project, backstop, apps=None):
    """The problems found, one line each. `apps` maps each Application to its destination
    namespace (read from bootstrap/onprem when not given)."""
    apps = destinations() if apps is None else apps
    found = [f'{entry}: in restrict-image-registries but not in backstop-allowed-registries'
             for entry in project if not covered(entry, backstop)]
    for path in sorted(Path(rendered).glob('*.yaml')):
        application = path.stem
        seen_report = set()
        for namespace, image in namespaced_images(path, apps.get(application)):
            if not permitted(image, backstop):
                line = f'{application}: {image} is outside backstop-allowed-registries'
            elif namespace not in UNSEEN and not permitted(image, project):
                line = f'{application}: {image} is outside restrict-image-registries'
            else:
                continue
            if line not in seen_report:
                seen_report.add(line)
                found.append(line)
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
