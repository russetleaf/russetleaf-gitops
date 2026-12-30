#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Hand objects applied by Talos over to Argo CD (step 3.1), Talos's documented procedure.

`talosctl upgrade-k8s` prunes objects that have left the inline manifests, unless they
are removed from its inventory first. Once the manifests are out of the machine config
and Argo CD manages the objects, this tool takes the output of
`talosctl upgrade-k8s --dry-run` and, for every object it marks `< Pruned`:
  - removes the object's entry from the ConfigMap
    kube-system/talos-bootstrap-manifests-inventory;
  - removes the annotation config.k8s.io/owning-inventory from the object.
Without --apply it only lists what it would do.

The dry run's output holds the full content of the objects it would prune, Secrets
included: keep it in /dev/shm, never print it, and delete it afterwards. This tool reads
only its `< Pruned Kind/[namespace/]name` lines.

Usage: tools/talos_handover.py DRY_RUN_OUTPUT [--apply]
"""
import argparse
import json
import re
import subprocess
import sys

INVENTORY = ('kube-system', 'talos-bootstrap-manifests-inventory')
ANNOTATION = 'config.k8s.io/owning-inventory'
PRUNED = re.compile(r'^\s*< Pruned (?P<kind>[^/\s]+)/(?P<rest>\S+)\s*$')


def pruned_objects(lines):
    """(namespace, name, kind) for each `< Pruned` line; namespace is '' when cluster-wide."""
    objects = set()
    for line in lines:
        match = PRUNED.match(line)
        if match:
            namespace, _, name = match.group('rest').rpartition('/')
            objects.add((namespace, name, match.group('kind')))
    return objects


RBAC_KINDS = {'Role', 'ClusterRole', 'RoleBinding', 'ClusterRoleBinding'}


def parse_key(key):
    """An inventory key, `<namespace>_<name>_<group>_<Kind>`, as (namespace, name, group, kind).

    Parsed as cli-utils' ParseObjMetadata does: the namespace is everything before the first
    `_`, the kind everything after the last, the group the field before the kind, and the rest
    the name. cli-utils writes a colon in an RBAC object's name as `__` ("Transform colons in
    the RBAC resource names to double underscore"), so `system__coredns` is `system:coredns`.
    """
    namespace, sep, rest = key.partition('_')
    rest, sep2, kind = rest.rpartition('_')
    name, sep3, group = rest.rpartition('_')
    if not (sep and sep2 and sep3) or not name or not kind:
        raise ValueError(f'unexpected inventory key: {key}')
    if group == 'rbac.authorization.k8s.io' and kind in RBAC_KINDS:
        name = name.replace('__', ':')
    if '_' in name:
        # cli-utils refuses this too ("too many fields within"): an underscore left after
        # the RBAC replacement means the key was not written by cli-utils' String().
        raise ValueError(f'unexpected inventory key: {key}')
    return namespace, name, group, kind


def plan(objects, inventory_keys):
    """The inventory keys to remove and the objects to annotate; and objects with no key."""
    by_object = {}
    for key in inventory_keys:
        namespace, name, group, kind = parse_key(key)
        by_object[(namespace, name, kind)] = (key, group)
    keys, targets, missing = [], [], []
    for obj in sorted(objects):
        if obj in by_object:
            key, group = by_object[obj]
            keys.append(key)
            targets.append((obj[0], obj[1], group, obj[2]))
        else:
            missing.append(obj)
    return keys, targets, missing


def resource(group, kind, name):
    return f'{kind}.{group}/{name}' if group else f'{kind}/{name}'


def kubectl(*args):
    return subprocess.run(['kubectl', *args], capture_output=True, text=True, check=True).stdout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('dry_run_output')
    parser.add_argument('--apply', action='store_true', help='make the changes (default: list them)')
    args = parser.parse_args(argv)
    with open(args.dry_run_output) as output:
        objects = pruned_objects(output)
    inventory = json.loads(kubectl('-n', INVENTORY[0], 'get', 'configmap', INVENTORY[1], '-o', 'json'))
    keys, targets, missing = plan(objects, inventory.get('data', {}))
    for namespace, name, kind in missing:
        print(f'not in the inventory, left alone: {kind}/{namespace}/{name}'.replace('//', '/'))
    print(f'{len(objects)} objects to prune in the dry run; {len(keys)} inventory entries to remove')
    if not args.apply:
        for namespace, name, group, kind in targets:
            print(f'would hand over: {resource(group, kind, name)}' + (f' -n {namespace}' if namespace else ''))
        return 0
    if keys:
        patch = [{'op': 'remove', 'path': '/data/' + k.replace('~', '~0').replace('/', '~1')} for k in keys]
        kubectl('-n', INVENTORY[0], 'patch', 'configmap', INVENTORY[1], '--type=json', '-p', json.dumps(patch))
    failed = 0
    for namespace, name, group, kind in targets:
        command = ['annotate', resource(group, kind, name), f'{ANNOTATION}-'] + (['-n', namespace] if namespace else [])
        try:
            kubectl(*command)
        except subprocess.CalledProcessError as error:
            failed += 1
            print(f'could not remove the annotation from {resource(group, kind, name)}: {error.stderr.strip()}',
                  file=sys.stderr)
    print(f'removed {len(keys)} inventory entries and {len(targets) - failed} annotations')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
