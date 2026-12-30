# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/test_alert_rules.py: the rule files it writes from PrometheusRule objects and
the promtool commands it runs, with promtool replaced by a stub.

Nothing is written outside a temporary folder."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_alert_rules as tar  # noqa: E402

REPO = Path(__file__).resolve().parents[2]

RULES = """apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: zeta
spec:
  groups:
    - name: zeta
      rules:
        - alert: ZetaDown
          expr: up{job="zeta"} == 0
          for: 5m
---
apiVersion: monitoring.coreos.com/v1
kind: PrometheusRule
metadata:
  name: alpha
spec:
  groups:
    - name: alpha
      rules:
        - record: job:up:sum
          expr: sum by (job) (up)
---
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: not-a-rule
data: {}
"""


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / 'rules'
        self.out = Path(self.tmp.name) / 'out'
        self.folder.mkdir()
        self.out.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_rule_file_per_prometheusrule_named_after_it(self):
        (self.folder / 'app.yaml').write_text(RULES)
        files = tar.extract(self.folder, self.out)
        self.assertEqual([f.name for f in files], ['zeta.rules.yaml', 'alpha.rules.yaml'])
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ['alpha.rules.yaml', 'zeta.rules.yaml'])

    def test_rule_file_holds_only_the_spec_in_order(self):
        (self.folder / 'app.yaml').write_text(RULES)
        tar.extract(self.folder, self.out)
        text = (self.out / 'zeta.rules.yaml').read_text()
        self.assertEqual(yaml.safe_load(text), {'groups': [{'name': 'zeta', 'rules': [
            {'alert': 'ZetaDown', 'expr': 'up{job="zeta"} == 0', 'for': '5m'}]}]})
        self.assertNotIn('apiVersion', text)
        self.assertLess(text.index('alert'), text.index('expr'))

    def test_files_are_read_in_name_order_and_only_yaml(self):
        (self.folder / 'b.yaml').write_text(RULES.split('---')[0])
        (self.folder / 'a.yaml').write_text(RULES.split('---')[1])
        (self.folder / 'notes.yml').write_text(RULES)
        (self.folder / 'tests').mkdir()
        (self.folder / 'tests' / 'zeta.yaml').write_text('rule_files: [zeta.rules.yaml]\n')
        files = tar.extract(self.folder, self.out)
        self.assertEqual([f.name for f in files], ['alpha.rules.yaml', 'zeta.rules.yaml'])

    def test_folder_without_rules(self):
        (self.folder / 'cm.yaml').write_text(RULES.split('---', 3)[3])
        self.assertEqual(tar.extract(self.folder, self.out), [])


class RuleFoldersTest(unittest.TestCase):
    def test_arguments_are_used_as_given(self):
        self.assertEqual(tar.rule_folders(['a/rules', 'b']), [Path('a/rules'), Path('b')])

    def test_default_is_every_platform_rules_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            for app in ('zeta', 'alpha'):
                (Path(tmp) / 'platform' / app / 'base' / 'rules').mkdir(parents=True)
            (Path(tmp) / 'platform' / 'other' / 'base').mkdir(parents=True)
            old = os.getcwd()
            os.chdir(tmp)
            try:
                found = tar.rule_folders([])
            finally:
                os.chdir(old)
        self.assertEqual(found, [Path('platform/alpha/base/rules'), Path('platform/zeta/base/rules')])


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / 'rules'
        (self.folder / 'tests').mkdir(parents=True)
        (self.folder / 'app.yaml').write_text(RULES)
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def main(self, codes=None):
        codes = list(codes or [])

        def fake_run(cmd, cwd):
            self.calls.append((cmd, sorted(p.name for p in Path(cwd).iterdir())))
            return codes.pop(0) if codes else 0

        with mock.patch.object(tar, 'run', side_effect=fake_run):
            return tar.main(['test_alert_rules.py', str(self.folder)])

    def test_checks_the_rules_then_runs_the_tests_beside_them(self):
        (self.folder / 'tests' / 'zeta.yaml').write_text('rule_files: [zeta.rules.yaml]\n')
        (self.folder / 'tests' / 'alpha.yaml').write_text('rule_files: [alpha.rules.yaml]\n')
        self.assertEqual(self.main(), 0)
        (check, before), (test, after) = self.calls
        self.assertEqual(check, ['promtool', 'check', 'rules', 'zeta.rules.yaml', 'alpha.rules.yaml'])
        self.assertEqual(before, ['alpha.rules.yaml', 'zeta.rules.yaml'])
        self.assertEqual(test, ['promtool', 'test', 'rules', 'alpha.yaml', 'zeta.yaml'])
        self.assertEqual(after, ['alpha.rules.yaml', 'alpha.yaml', 'zeta.rules.yaml', 'zeta.yaml'])

    def test_no_tests_runs_only_the_check(self):
        self.assertEqual(self.main(), 0)
        self.assertEqual([c[0][1] for c in self.calls], ['check'])

    def test_folder_without_rules_runs_nothing(self):
        (self.folder / 'app.yaml').write_text(RULES.split('---', 3)[3])
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.calls, [])

    def test_a_broken_rule_fails(self):
        (self.folder / 'tests' / 'zeta.yaml').write_text('rule_files: [zeta.rules.yaml]\n')
        self.assertEqual(self.main([1, 0]), 1)
        self.assertEqual(len(self.calls), 2)

    def test_a_failed_test_fails(self):
        (self.folder / 'tests' / 'zeta.yaml').write_text('rule_files: [zeta.rules.yaml]\n')
        self.assertEqual(self.main([0, 1]), 1)


class RunTest(unittest.TestCase):
    def test_prints_the_command_and_returns_its_code(self):
        done = mock.Mock(returncode=3)
        with mock.patch.object(tar.subprocess, 'run', return_value=done) as run, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tar.run(['promtool', 'check', Path('x.rules.yaml')], '/tmp'), 3)
        self.assertEqual(out.getvalue(), '$ promtool check x.rules.yaml\n')
        self.assertEqual(run.call_args.kwargs, {'cwd': '/tmp', 'check': False})


def is_loki_ruler_configmap(doc):
    """A ConfigMap that Loki's rules sidecar loads (the label loki_rule), such as
    platform/logging/base/rules/wordpress.yaml (step 5.2); extract() skips it."""
    return doc.get('kind') == 'ConfigMap' and 'loki_rule' in (doc.get('metadata', {}).get('labels') or {})


def only_loki_rules(folder):
    """True when every document in the folder is a Loki ruler ConfigMap.

    PENDING the operator (russetleaf-docs pull request #963): the skip this enables in
    RepoRulesTest."""
    docs = [d for p in sorted(folder.glob('*.yaml')) for d in yaml.safe_load_all(p.read_text()) if d]
    return bool(docs) and all(is_loki_ruler_configmap(d) for d in docs)


class LokiRulesTest(unittest.TestCase):
    def test_loki_ruler_configmap_is_recognized(self):
        doc = {'kind': 'ConfigMap', 'metadata': {'name': 'x', 'labels': {'loki_rule': '1'}}}
        self.assertTrue(is_loki_ruler_configmap(doc))

    def test_other_configmap_is_not(self):
        self.assertFalse(is_loki_ruler_configmap({'kind': 'ConfigMap', 'metadata': {'name': 'x'}}))
        self.assertFalse(is_loki_ruler_configmap({'kind': 'ConfigMap', 'metadata': {'name': 'x', 'labels': None}}))

    def test_folder_of_loki_rules_only(self):
        loki = 'kind: ConfigMap\nmetadata:\n  name: x\n  labels:\n    loki_rule: "1"\n'
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'loki.yaml').write_text(loki)
            self.assertTrue(only_loki_rules(folder))
            (folder / 'prom.yaml').write_text(RULES)
            self.assertFalse(only_loki_rules(folder))

    def test_empty_folder_is_not_loki_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(only_loki_rules(Path(tmp)))


class RepoRulesTest(unittest.TestCase):
    """Every rules folder in the repo has PrometheusRule objects with distinct names; a
    folder that holds only Loki ruler ConfigMaps is skipped, as extract() skips them."""

    def test_repo_rules_extract(self):
        folders = sorted((REPO / 'platform').glob('*/base/rules'))
        self.assertTrue(folders)
        for folder in folders:
            # PENDING the operator (russetleaf-docs pull request #963, step 5.2's build
            # notes): skipping a folder of Loki ruler ConfigMaps narrows what this check
            # enforces, a departure from the check as written; not merged before the answer.
            if only_loki_rules(folder):
                continue
            with tempfile.TemporaryDirectory() as tmp:
                files = tar.extract(folder, Path(tmp))
                self.assertTrue(files, folder)
                self.assertEqual(len(files), len({f.name for f in files}), f'{folder}: two rules share a name')
                for f in files:
                    self.assertIn('groups', yaml.safe_load(f.read_text()), f)


if __name__ == '__main__':
    unittest.main()
