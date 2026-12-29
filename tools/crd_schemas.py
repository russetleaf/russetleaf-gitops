#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Write JSON schemas for kubeconform from the CRDs in rendered manifests.

CI's kubeconform check reads the schemas of custom resources from the CRDs catalog at a
fixed commit, which can lag behind a chart: Kyverno v1.20's PolicyException has fields
(spec.validations) that the catalog's Kyverno 1.19 schema refuses. For each API group
named with --group, this tool takes the CRDs the charts themselves render (the
--include-crds output of tools/render_manifests.py) and writes each served version's
openAPIV3Schema to OUT/<group>/<kind>_<version>.json, the layout of kubeconform's
-schema-location template '{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'.
CI puts that location before the catalog, so those groups are checked against the
version the cluster runs. Objects that are not open-ended (no
x-kubernetes-preserve-unknown-fields, no additionalProperties) refuse unknown fields, as
the API server's pruning would drop them.

Usage: tools/crd_schemas.py --rendered DIR --out DIR --group GROUP [--group GROUP ...]
"""
import argparse
import json
import sys
from pathlib import Path

import yaml


def strict(schema):
    """The schema with unknown fields refused wherever the CRD lists the properties."""
    if isinstance(schema, dict):
        result = {key: strict(value) for key, value in schema.items()}
        if (result.get('type') == 'object' and 'properties' in result
                and 'additionalProperties' not in result
                and not result.get('x-kubernetes-preserve-unknown-fields')):
            result['additionalProperties'] = False
        return result
    if isinstance(schema, list):
        return [strict(value) for value in schema]
    return schema


class Loader(yaml.SafeLoader):
    """PyYAML's safe loader, reading a bare = as the string it is in Kubernetes (some
    charts render one, which PyYAML would read as YAML 1.1's value tag)."""


Loader.add_constructor('tag:yaml.org,2002:value', lambda loader, node: loader.construct_scalar(node))


def crds(rendered):
    """Every CustomResourceDefinition in the rendered manifests."""
    for path in sorted(Path(rendered).glob('*.yaml')):
        for doc in yaml.load_all(path.read_text(), Loader=Loader):  # noqa: S506 (a SafeLoader)
            if isinstance(doc, dict) and doc.get('kind') == 'CustomResourceDefinition':
                yield doc


def schemas(rendered, groups):
    """(relative path, schema) for each served version of the named groups' CRDs."""
    for crd in crds(rendered):
        spec = crd['spec']
        if spec['group'] not in groups:
            continue
        kind = spec['names']['kind'].lower()
        for version in spec['versions']:
            schema = version.get('schema', {}).get('openAPIV3Schema')
            if version.get('served', True) and schema:
                yield Path(spec['group']) / f"{kind}_{version['name']}.json", strict(schema)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--rendered', required=True, help='the rendered manifests folder')
    parser.add_argument('--out', required=True, help='where to write the schemas')
    parser.add_argument('--group', action='append', required=True, help='an API group to take')
    args = parser.parse_args(argv)
    written = 0
    for relative, schema in schemas(args.rendered, set(args.group)):
        target = Path(args.out) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(schema, indent=1))
        written += 1
    if written == 0:
        print(f'no CRD of {", ".join(args.group)} in {args.rendered}', file=sys.stderr)
        return 1
    print(f'wrote {written} schemas to {args.out}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
