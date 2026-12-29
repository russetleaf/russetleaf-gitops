#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Check and unit-test the alert rules in PrometheusRule objects with promtool.

promtool reads Prometheus' own rule files, while this repo keeps its rules as
PrometheusRule objects (platform/*/base/rules/*.yaml, apps/*/base/rules/*.yaml). For
each rules folder, this tool
writes every object's `spec` as a rule file named after the object
(`<metadata.name>.rules.yaml`) into a temporary folder, runs `promtool check rules` on
them, then copies the folder's `tests/*.yaml` beside them and runs `promtool test rules`,
so a test names its rule files as `<name>.rules.yaml` (step 4.4). It exits non-zero
when promtool reports a broken rule or a failed test, which fails CI.

Usage: tools/test_alert_rules.py [RULES_FOLDER ...]
  (default: every platform/*/base/rules and apps/*/base/rules folder)
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml


def rule_folders(args):
    if args:
        return [Path(a) for a in args]
    return sorted(Path('platform').glob('*/base/rules')) + sorted(Path('apps').glob('*/base/rules'))


def extract(folder, out):
    """Write each PrometheusRule's spec as a promtool rule file; return their paths."""
    files = []
    for path in sorted(folder.glob('*.yaml')):
        for doc in yaml.safe_load_all(path.read_text()):
            if not doc or doc.get('kind') != 'PrometheusRule':
                continue
            target = out / f"{doc['metadata']['name']}.rules.yaml"
            target.write_text(yaml.safe_dump(doc['spec'], sort_keys=False))
            files.append(target)
    return files


def run(cmd, cwd):
    print('$', ' '.join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, cwd=cwd, check=False).returncode


def main(argv):
    failed = False
    for folder in rule_folders(argv[1:]):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            files = extract(folder, out)
            if not files:
                continue
            failed |= run(['promtool', 'check', 'rules', *[f.name for f in files]], out) != 0
            tests = sorted((folder / 'tests').glob('*.yaml'))
            for test in tests:
                shutil.copy(test, out / test.name)
            if tests:
                failed |= run(['promtool', 'test', 'rules', *[t.name for t in tests]], out) != 0
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
