# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/build_detections.py: the ruler rules it builds, without running sigma."""
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_detections as bd  # noqa: E402

PIPELINE = textwrap.dedent("""\
    name: test
    priority: 100
    transformations:
      - id: kube_audit_fields
        type: field_name_mapping
        mapping:
          user.username: user
          objectRef.namespace: namespace
    """)

RULE = textwrap.dedent("""\
    title: KubeExecIntoProdPod
    id: 4f1c2b7e-0000-4000-8000-000000000001
    status: test
    description: An interactive session into a production pod.
    summary: "{{ $labels.user }} ran exec in {{ $labels.namespace }}"
    author: RussetLeaf
    date: 2026-12-29
    tags:
      - attack.execution
      - attack.t1609
    logsource:
      product: kubernetes
      service: audit
    detection:
      selection:
        objectRef.subresource: exec
      condition: selection
    fields:
      - objectRef.namespace
      - user.username
    level: medium
    """)

CORRELATION = textwrap.dedent("""\
    title: KubeAnonymousOrForbiddenSpike
    id: 4f1c2b7e-0000-4000-8000-000000000002
    status: test
    description: A burst of refused requests.
    author: RussetLeaf
    date: 2026-12-29
    tags:
      - attack.discovery
      - attack.t1613
    correlation:
      type: event_count
      rules:
        - kube_refused_request
      group-by:
        - user.username
      timespan: 5m
      condition:
        gt: 20
    level: medium
    ---
    title: Refused request
    name: kube_refused_request
    id: 4f1c2b7e-0000-4000-8000-000000000003
    status: test
    logsource:
      product: kubernetes
      service: audit
    detection:
      selection:
        responseStatus.code: 403
      condition: selection
    """)

LOGQL = textwrap.dedent("""\
    alert: KubeAuditLogMissing
    expr: absent_over_time({job="kube-audit"}[15m])
    tags:
      - attack.defense-impairment
      - attack.t1685
    labels:
      severity: warning
      team: security
    annotations:
      summary: No audit events
      description: The audit log is broken.
      runbook_url: https://example.test/KubeAuditLogMissing.md
    """)


def write_tree(root, rules=None, logql=None):
    (root / 'pipelines').mkdir(parents=True)
    (root / 'pipelines' / 'loki.yml').write_text(PIPELINE)
    for rel, text in (rules or {}).items():
        path = root / 'rules' / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    for rel, text in (logql or {}).items():
        path = root / 'logql' / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class FieldMapping(unittest.TestCase):
    def test_reads_the_field_name_mappings_of_the_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'loki.yml'
            path.write_text(PIPELINE)
            self.assertEqual(bd.field_mapping(path), {'user.username': 'user', 'objectRef.namespace': 'namespace'})

    def test_unmapped_field_becomes_a_sanitized_label(self):
        self.assertEqual(bd.label_name('objectRef.resource', {}), 'objectRef_resource')
        self.assertEqual(bd.label_name('user.username', {'user.username': 'user'}), 'user')


class Severity(unittest.TestCase):
    def test_sigma_levels_map_to_the_alertmanager_severities(self):
        self.assertEqual(bd.severity('critical'), 'critical')
        self.assertEqual(bd.severity('high'), 'warning')
        self.assertEqual(bd.severity('medium'), 'warning')
        self.assertEqual(bd.severity('low'), 'info')
        self.assertEqual(bd.severity('informational'), 'info')

    def test_unknown_level_is_an_error(self):
        with self.assertRaises(bd.DetectionError):
            bd.severity('urgent')


class Wrap(unittest.TestCase):
    def test_log_query_is_counted_over_five_minutes_by_the_fields(self):
        self.assertEqual(bd.wrap('{job=`kube-audit`} | json', ['namespace', 'user']),
                         'sum by (namespace, user) (count_over_time({job=`kube-audit`} | json [5m])) > 0')

    def test_log_query_without_fields_is_summed(self):
        self.assertEqual(bd.wrap('{job=`x`}', []), 'sum(count_over_time({job=`x`} [5m])) > 0')

    def test_metric_query_from_a_correlation_is_kept(self):
        query = 'sum by (user) (count_over_time({job=`x`} [5m])) > 20'
        self.assertEqual(bd.wrap(query, ['user']), query)


class LoadSigma(unittest.TestCase):
    def test_single_rule_is_the_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'KubeExecIntoProdPod.yml'
            path.write_text(RULE)
            self.assertEqual(bd.load_sigma(path)['title'], 'KubeExecIntoProdPod')

    def test_correlation_document_is_the_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'KubeAnonymousOrForbiddenSpike.yml'
            path.write_text(CORRELATION)
            self.assertEqual(bd.load_sigma(path)['title'], 'KubeAnonymousOrForbiddenSpike')

    def test_title_must_match_the_file_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Other.yml'
            path.write_text(RULE)
            with self.assertRaisesRegex(bd.DetectionError, 'file name'):
                bd.load_sigma(path)

    def test_rule_without_an_attack_technique_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'KubeExecIntoProdPod.yml'
            path.write_text(RULE.replace('  - attack.t1609\n', ''))
            with self.assertRaisesRegex(bd.DetectionError, 'ATT&CK technique'):
                bd.load_sigma(path)


class RulerRule(unittest.TestCase):
    def test_builds_the_alert_with_project_labels_and_annotations(self):
        doc = yaml.safe_load(RULE)
        rule = bd.ruler_rule(doc, '{job=`kube-audit`} | json', {'user.username': 'user',
                                                                 'objectRef.namespace': 'namespace'})
        self.assertEqual(list(rule), ['alert', 'expr', 'labels', 'annotations'])
        self.assertEqual(rule['alert'], 'KubeExecIntoProdPod')
        self.assertEqual(rule['expr'],
                         'sum by (namespace, user) (count_over_time({job=`kube-audit`} | json [5m])) > 0')
        self.assertEqual(rule['labels'], {'severity': 'warning', 'team': 'security'})
        self.assertEqual(rule['annotations']['summary'], '{{ $labels.user }} ran exec in {{ $labels.namespace }}')
        self.assertEqual(rule['annotations']['description'], 'An interactive session into a production pod.')
        self.assertEqual(rule['annotations']['runbook_url'], bd.RUNBOOK_BASE + 'KubeExecIntoProdPod.md')

    def test_summary_defaults_to_the_title(self):
        doc = yaml.safe_load(RULE)
        del doc['summary']
        self.assertEqual(bd.ruler_rule(doc, 'q', {})['annotations']['summary'], 'KubeExecIntoProdPod')


class LogqlRule(unittest.TestCase):
    def test_tags_are_dropped_and_keys_ordered(self):
        rule = bd.logql_rule(yaml.safe_load(LOGQL), 'KubeAuditLogMissing')
        self.assertEqual(list(rule), ['alert', 'expr', 'labels', 'annotations'])
        self.assertNotIn('tags', rule)

    def test_missing_key_is_an_error(self):
        doc = yaml.safe_load(LOGQL)
        del doc['annotations']
        with self.assertRaisesRegex(bd.DetectionError, 'annotations'):
            bd.logql_rule(doc, 'KubeAuditLogMissing')

    def test_alert_must_match_the_file_name(self):
        with self.assertRaisesRegex(bd.DetectionError, 'file name'):
            bd.logql_rule(yaml.safe_load(LOGQL), 'Other')


class Convert(unittest.TestCase):
    def test_runs_sigma_convert_with_the_pipeline(self):
        done = subprocess.CompletedProcess([], 0, stdout='{job=`kube-audit`} | json\n', stderr='')
        with mock.patch.object(bd.subprocess, 'run', return_value=done) as run:
            self.assertEqual(bd.convert(Path('r.yml'), Path('p.yml')), '{job=`kube-audit`} | json')
        command = run.call_args.args[0]
        self.assertEqual(command[:6], ['sigma', 'convert', '-t', 'loki', '-f', 'default'])
        self.assertEqual(command[command.index('-p') + 1], 'p.yml')
        self.assertIn('case_sensitive=true', command)
        self.assertEqual(command[-1], 'r.yml')

    def test_failed_conversion_is_an_error(self):
        done = subprocess.CompletedProcess([], 1, stdout='', stderr='bad rule')
        with mock.patch.object(bd.subprocess, 'run', return_value=done):
            with self.assertRaisesRegex(bd.DetectionError, 'bad rule'):
                bd.convert(Path('r.yml'), Path('p.yml'))

    def test_more_than_one_query_is_an_error(self):
        done = subprocess.CompletedProcess([], 0, stdout='a\nb\n', stderr='')
        with mock.patch.object(bd.subprocess, 'run', return_value=done):
            with self.assertRaisesRegex(bd.DetectionError, 'one query'):
                bd.convert(Path('r.yml'), Path('p.yml'))


class Build(unittest.TestCase):
    def test_builds_one_group_sorted_by_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_tree(root, rules={'kube-audit/KubeExecIntoProdPod.yml': RULE},
                       logql={'KubeAuditLogMissing.yaml': LOGQL})
            with mock.patch.object(bd, 'convert', return_value='{job=`kube-audit`} | json'):
                text = bd.build(root)
        self.assertTrue(text.startswith('# Generated by tools/build_detections.py'))
        groups = yaml.safe_load(text)['groups']
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['name'], 'security-detections')
        self.assertEqual(groups[0]['interval'], '1m')
        self.assertEqual([r['alert'] for r in groups[0]['rules']], ['KubeAuditLogMissing', 'KubeExecIntoProdPod'])

    def test_duplicate_alert_names_are_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_tree(root, rules={'kube-audit/KubeAuditLogMissing.yml': RULE.replace(
                'KubeExecIntoProdPod', 'KubeAuditLogMissing')}, logql={'KubeAuditLogMissing.yaml': LOGQL})
            with mock.patch.object(bd, 'convert', return_value='q'):
                with self.assertRaisesRegex(bd.DetectionError, 'twice'):
                    bd.build(root)


class Main(unittest.TestCase):
    def test_check_fails_when_the_generated_file_differs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_tree(root, rules={'kube-audit/KubeExecIntoProdPod.yml': RULE})
            (root / 'generated').mkdir()
            (root / 'generated' / bd.GENERATED_NAME).write_text('old\n')
            with mock.patch.object(bd, 'convert', return_value='q'):
                self.assertEqual(bd.main(['--root', str(root), '--check']), 1)
                self.assertEqual(bd.main(['--root', str(root)]), 0)
                self.assertEqual(bd.main(['--root', str(root), '--check']), 0)

    def test_conversion_error_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_tree(root, rules={'kube-audit/KubeExecIntoProdPod.yml': RULE})
            with mock.patch.object(bd, 'convert', side_effect=bd.DetectionError('broken')):
                self.assertEqual(bd.main(['--root', str(root)]), 1)


if __name__ == '__main__':
    unittest.main()
