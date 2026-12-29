#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Validate the custom Falco rules with the Falco the cluster runs (step 7.1).

Runs `falco -V` in the Falco image that platform/falco/overlays/onprem/values.yaml
pins (image.registry, image.repository and image.tag, the tag carrying the digest),
so the rules are checked by the same Falco, and against the same upstream rules file
(/etc/falco/falco_rules.yaml in the image), that the cluster loads; a Renovate pull
request that moves the image is checked with the new one. The upstream file is
validated first, then platform/falco/base/falco-rules/*.yaml in name order, the order
Falco loads its rules.d folder in, so the custom rules may use the upstream macros and
each other's. The container has no network and mounts the rules read-only. It exits
non-zero when Falco reports an error in any file, which fails CI; warnings are printed
and do not fail.

Usage: tools/validate_falco_rules.py [--values FILE] [--rules DIR]
"""
import argparse
import subprocess
import sys
from pathlib import Path

import yaml

VALUES = Path('platform/falco/overlays/onprem/values.yaml')
RULES = Path('platform/falco/base/falco-rules')
UPSTREAM = '/etc/falco/falco_rules.yaml'


def image(values_path):
    """The Falco image the values pin, as registry/repository:tag@digest."""
    values = yaml.safe_load(values_path.read_text())
    pinned = values['image']
    if '@sha256:' not in str(pinned['tag']):
        raise ValueError(f'{values_path}: image.tag {pinned["tag"]} is not pinned by digest')
    return f"{pinned['registry']}/{pinned['repository']}:{pinned['tag']}"


def command(falco_image, rules_dir):
    """The docker command that validates the upstream rules, then each custom file."""
    files = sorted(rules_dir.glob('*.yaml'))
    if not files:
        raise ValueError(f'{rules_dir}: no rules files')
    cmd = [
        'docker', 'run', '--rm', '--network', 'none', '--entrypoint', '/usr/bin/falco',
        '--volume', f'{rules_dir.resolve()}:/rules:ro', falco_image, '-V', UPSTREAM,
    ]
    for path in files:
        cmd += ['-V', f'/rules/{path.name}']
    return cmd


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--values', default=VALUES, type=Path)
    parser.add_argument('--rules', default=RULES, type=Path)
    args = parser.parse_args(argv)
    try:
        cmd = command(image(args.values), args.rules)
    except (ValueError, KeyError) as error:
        print(f'validate_falco_rules: {error}', file=sys.stderr)
        return 1
    print('$', ' '.join(cmd), flush=True)
    return subprocess.run(cmd, check=False).returncode


if __name__ == '__main__':
    sys.exit(main())
