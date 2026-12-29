#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check that Grafana restarts when a data source changes.

From step 4.7, Grafana's basic authentication is off, so the data source sidecar
cannot call Grafana's reload API: the data sources are loaded once, by an init
container, when Grafana starts (russetleaf-docs spec 4.7, decision 6). A change to a
data source ConfigMap must therefore roll Grafana's Deployment, which it does through
the pod annotation `checksum/datasources` in platform/monitoring/overlays/onprem/
values.yaml.

This tool reads the manifests tools/render_manifests.py wrote, computes the checksum
of every ConfigMap in the namespace monitoring labeled `grafana_datasource`, and
compares it with that annotation on the Deployment `monitoring-grafana`. It exits
non-zero, printing the value to set, when they differ, which fails CI.

The checksum is SHA-256 over each ConfigMap's name and data, in name order, as
canonical JSON (sorted keys, no spaces), so it changes only when a data source does.

Usage: tools/check_grafana_datasources.py [RENDERED_DIR]   (default: rendered)
"""
import hashlib
import json
import sys
from pathlib import Path

import yaml

NAMESPACE = 'monitoring'
LABEL = 'grafana_datasource'
DEPLOYMENT = 'monitoring-grafana'
ANNOTATION = 'checksum/datasources'


class Loader(yaml.SafeLoader):
    """SafeLoader that reads a bare `=` (YAML 1.1's value tag, found in some CRDs) as text."""


Loader.add_constructor('tag:yaml.org,2002:value', lambda loader, node: loader.construct_scalar(node))


def documents(folder):
    """Every document in the rendered folder's YAML files."""
    for path in sorted(Path(folder).glob('*.yaml')):
        for doc in yaml.load_all(path.read_text(), Loader=Loader):  # noqa: S506 (a SafeLoader)
            if isinstance(doc, dict):
                yield doc


def is_datasource(doc):
    meta = doc.get('metadata') or {}
    return (doc.get('kind') == 'ConfigMap'
            and meta.get('namespace') == NAMESPACE
            and LABEL in (meta.get('labels') or {}))


def checksum(configmaps):
    """SHA-256 of the ConfigMaps' names and data, in name order, as canonical JSON."""
    items = sorted(([cm['metadata']['name'], cm.get('data') or {}] for cm in configmaps),
                   key=lambda item: item[0])
    canonical = json.dumps(items, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode()).hexdigest()


def annotation(docs):
    """The annotation on Grafana's Deployment's pod template, or None."""
    for doc in docs:
        meta = doc.get('metadata') or {}
        if doc.get('kind') == 'Deployment' and meta.get('name') == DEPLOYMENT \
                and meta.get('namespace', NAMESPACE) == NAMESPACE:
            template = (doc.get('spec') or {}).get('template') or {}
            return ((template.get('metadata') or {}).get('annotations') or {}).get(ANNOTATION)
    return None


def main(argv):
    folder = argv[1] if len(argv) > 1 else 'rendered'
    docs = list(documents(folder))
    configmaps = [doc for doc in docs if is_datasource(doc)]
    if not configmaps:
        print(f'No ConfigMap labeled {LABEL} in {NAMESPACE} under {folder}/')
        return 1
    expected = checksum(configmaps)
    found = annotation(docs)
    names = ', '.join(sorted(cm['metadata']['name'] for cm in configmaps))
    if found is None:
        print(f'The Deployment {DEPLOYMENT} has no annotation {ANNOTATION}')
        return 1
    if found != expected:
        print(f'{ANNOTATION} is {found}, but the data sources ({names}) give {expected}:')
        print('set grafana.podAnnotations in platform/monitoring/overlays/onprem/values.yaml to it')
        return 1
    print(f'{ANNOTATION} matches the data sources ({names})')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
