# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/test_detections.py: the parts that do not need a running Loki."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_detections as td  # noqa: E402


class StreamLabels(unittest.TestCase):
    def test_reads_the_equality_matchers_of_the_first_selector(self):
        expr = 'sum by (user) (count_over_time({job=`kube-audit`, env="prod"} | json [5m])) > 0'
        self.assertEqual(td.stream_labels(expr), {'job': 'kube-audit', 'env': 'prod'})

    def test_regex_and_negative_matchers_are_skipped(self):
        self.assertEqual(td.stream_labels('absent_over_time({job="kube-audit", node=~"cp.+", a!="b"}[15m])'),
                         {'job': 'kube-audit'})

    def test_expression_without_a_selector_is_an_error(self):
        with self.assertRaises(ValueError):
            td.stream_labels('vector(1)')


class ReadSamples(unittest.TestCase):
    def test_blank_lines_and_comments_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'match.log'
            path.write_text('# a comment\n{"a":1}\n\n{"b":2}\n')
            self.assertEqual(td.read_samples(path), ['{"a":1}', '{"b":2}'])


class PushPayload(unittest.TestCase):
    def test_lines_get_increasing_timestamps_before_now(self):
        payload = td.push_payload({'job': 'x'}, ['a', 'b'], now_ns=10_000_000_000)
        stream = payload['streams'][0]
        self.assertEqual(stream['stream'], {'job': 'x'})
        times = [int(t) for t, _ in stream['values']]
        self.assertEqual([line for _, line in stream['values']], ['a', 'b'])
        self.assertLess(times[0], times[1])
        self.assertLess(times[1], 10_000_000_000)

    def test_no_lines_is_no_stream(self):
        self.assertEqual(td.push_payload({'job': 'x'}, [], now_ns=1)['streams'], [])


class Fires(unittest.TestCase):
    def test_a_non_empty_vector_fires(self):
        self.assertTrue(td.fires({'status': 'success', 'data': {'resultType': 'vector', 'result': [{'value': [1, '2']}]}}))

    def test_an_empty_vector_does_not_fire(self):
        self.assertFalse(td.fires({'status': 'success', 'data': {'resultType': 'vector', 'result': []}}))

    def test_a_failed_query_is_an_error(self):
        with self.assertRaises(RuntimeError):
            td.fires({'status': 'error', 'error': 'parse error'})


class TenantName(unittest.TestCase):
    def test_tenant_is_lower_case_and_unique_per_run(self):
        self.assertEqual(td.tenant('KubeExecIntoProdPod', 'match', 'abc'), 'kubeexecintoprodpod-match-abc')


class CheckFolders(unittest.TestCase):
    def test_reports_missing_samples_and_orphan_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp)
            (tests / 'A').mkdir()
            (tests / 'A' / 'match.log').write_text('x\n')
            (tests / 'A' / 'nomatch.log').write_text('y\n')
            (tests / 'B').mkdir()
            (tests / 'B' / 'match.log').write_text('x\n')
            (tests / 'Orphan').mkdir()
            errors = td.check_folders(['A', 'B', 'C'], tests)
        self.assertIn('B: tests/B/nomatch.log is missing', errors)
        self.assertIn('C: tests/C/match.log is missing', errors)
        self.assertIn('C: tests/C/nomatch.log is missing', errors)
        self.assertIn('Orphan: a test folder with no rule', errors)
        self.assertFalse([e for e in errors if e.startswith('A:')])

    def test_files_that_are_not_folders_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp)
            (tests / 'loki.yaml').write_text('x\n')
            self.assertEqual(td.check_folders([], tests), [])


if __name__ == '__main__':
    unittest.main()
