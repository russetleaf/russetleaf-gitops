# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/error_budget.py: the budgets it computes from Prometheus' answers,
with a fake Prometheus, so no network is used."""
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import error_budget as eb  # noqa: E402

SPEC = """\
apiVersion: sloth.slok.dev/v1
kind: PrometheusServiceLevel
metadata:
  name: site
  namespace: monitoring
spec:
  service: site
  slos:
    - name: availability
      objective: 99.5
      sli:
        events:
          errorQuery: sum(rate(errors_total[{{.window}}]))
          totalQuery: sum(rate(requests_total[{{.window}}]))
      alerting:
        name: SiteAvailabilityBudgetBurn
"""

PLUGIN_SPEC = """\
apiVersion: sloth.slok.dev/v1
kind: PrometheusServiceLevel
metadata:
  name: kube-api
spec:
  service: kube-api
  slos:
    - name: availability
      objective: 99.9
      sli:
        plugin:
          id: sloth-common/kubernetes/apiserver/availability
      alerting:
        name: KubeAPIAvailabilityBudgetBurn
"""

# 2026-12-29 12:00:00 UTC, a multiple of the 5-minute step.
NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
END = int(NOW.timestamp())
STEP = 300


def matrix(points):
    """A query_range answer with one series of (timestamp, value) points."""
    return {'status': 'success',
            'data': {'resultType': 'matrix',
                     'result': [{'metric': {}, 'values': [[t, str(v)] for t, v in points]}] if points else []}}


class FakePrometheus:
    """Answers query_range by query text; records the parameters of each request."""

    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    def __call__(self, url):
        parsed = urlparse(url)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        self.requests.append((parsed.path, params))
        return self.answers[params['query']]


def steady(rate, start, end):
    """Points every step from start to end (inclusive) with a constant per-second rate."""
    return [(t, rate) for t in range(start, end + 1, STEP)]


class Workspace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.specs = self.root / 'specs'
        self.specs.mkdir()
        (self.specs / 'site.yaml').write_text(SPEC)
        self.exclusions = self.root / 'exclusions.yaml'
        self.exclusions.write_text('exclusions: []\n')

    def tearDown(self):
        self.tmp.cleanup()


class LoadSlos(Workspace):
    def test_reads_events_slos_with_the_window_set_to_the_step(self):
        slos = eb.load_slos(self.specs)
        self.assertEqual(len(slos), 1)
        slo = slos[0]
        self.assertEqual(slo.id, 'site-availability')
        self.assertAlmostEqual(slo.objective, 0.995)
        self.assertEqual(slo.error_query, 'sum(rate(errors_total[5m]))')
        self.assertEqual(slo.total_query, 'sum(rate(requests_total[5m]))')

    def test_a_plugin_sli_is_refused_by_name(self):
        (self.specs / 'kube-api.yaml').write_text(PLUGIN_SPEC)
        with self.assertRaisesRegex(eb.BudgetError, 'kube-api-availability'):
            eb.load_slos(self.specs)

    def test_no_specs_is_an_error(self):
        (self.specs / 'site.yaml').unlink()
        with self.assertRaises(eb.BudgetError):
            eb.load_slos(self.specs)


class LoadExclusions(Workspace):
    def test_reads_windows_in_utc(self):
        self.exclusions.write_text(
            'exclusions:\n'
            '  - slo: site-availability\n'
            '    start: "2026-12-20T10:00:00Z"\n'
            '    end: "2026-12-20T11:00:00Z"\n'
            '    incident: https://github.com/russetleaf/russetleaf-docs/issues/1\n')
        (window,) = eb.load_exclusions(self.exclusions)
        self.assertEqual(window.slo, 'site-availability')
        self.assertEqual(window.start, int(datetime(2026, 12, 20, 10, tzinfo=timezone.utc).timestamp()))
        self.assertEqual(window.end - window.start, 3600)

    def test_an_end_before_its_start_is_an_error(self):
        self.exclusions.write_text(
            'exclusions:\n'
            '  - slo: site-availability\n'
            '    start: "2026-12-20T11:00:00Z"\n'
            '    end: "2026-12-20T10:00:00Z"\n'
            '    incident: https://example.org/1\n')
        with self.assertRaises(eb.BudgetError):
            eb.load_exclusions(self.exclusions)

    def test_a_time_without_a_utc_offset_is_an_error(self):
        self.exclusions.write_text(
            'exclusions:\n'
            '  - slo: site-availability\n'
            '    start: "2026-12-20T10:00:00"\n'
            '    end: "2026-12-20T11:00:00Z"\n'
            '    incident: https://example.org/1\n')
        with self.assertRaises(eb.BudgetError):
            eb.load_exclusions(self.exclusions)

    def test_a_missing_incident_link_is_an_error(self):
        self.exclusions.write_text(
            'exclusions:\n'
            '  - slo: site-availability\n'
            '    start: "2026-12-20T10:00:00Z"\n'
            '    end: "2026-12-20T11:00:00Z"\n')
        with self.assertRaises(eb.BudgetError):
            eb.load_exclusions(self.exclusions)

    def test_an_empty_file_has_no_exclusions(self):
        self.exclusions.write_text('')
        self.assertEqual(eb.load_exclusions(self.exclusions), [])


class Compute(Workspace):
    def budgets(self, errors, total, exclusions=()):
        slo = eb.load_slos(self.specs)[0]
        fake = FakePrometheus({slo.error_query: matrix(errors), slo.total_query: matrix(total)})
        result = eb.compute(slo, 'http://prometheus:9090', NOW, 28, list(exclusions), fake)
        return result, fake

    def test_queries_28_days_at_a_5_minute_step(self):
        _, fake = self.budgets([], steady(1.0, END - 3600, END))
        path, params = fake.requests[0]
        self.assertEqual(path, '/api/v1/query_range')
        self.assertEqual(int(params['end']), END)
        self.assertEqual(int(params['start']), END - 28 * 86400 + STEP)
        self.assertEqual(params['step'], '300')

    def test_remaining_budget_from_the_counts(self):
        # 0.25% errors against a 0.5% budget: half the budget remains.
        start = END - 28 * 86400 + STEP
        result, _ = self.budgets(steady(0.0025, start, END), steady(1.0, start, END))
        self.assertAlmostEqual(result.error_ratio, 0.0025)
        self.assertAlmostEqual(result.remaining, 0.5)
        self.assertEqual(result.status, 'ok')

    def test_a_budget_below_zero_is_exhausted(self):
        start = END - 28 * 86400 + STEP
        result, _ = self.budgets(steady(0.006, start, END), steady(1.0, start, END))
        self.assertLess(result.remaining, 0)
        self.assertEqual(result.status, 'exhausted')

    def test_a_budget_at_exactly_zero_is_not_exhausted(self):
        start = END - 28 * 86400 + STEP
        result, _ = self.budgets(steady(0.005, start, END), steady(1.0, start, END))
        self.assertAlmostEqual(result.remaining, 0.0)
        self.assertEqual(result.status, 'ok')

    def test_no_error_series_means_no_errors(self):
        start = END - 86400
        result, _ = self.budgets([], steady(1.0, start, END))
        self.assertEqual(result.error_ratio, 0.0)
        self.assertAlmostEqual(result.remaining, 1.0)

    def test_no_traffic_is_no_data(self):
        result, _ = self.budgets([], [])
        self.assertEqual(result.status, 'no-data')
        self.assertIsNone(result.remaining)

    def test_nan_points_are_skipped(self):
        start = END - 3600
        total = steady(1.0, start, END) + [(END - 30 * STEP, 'NaN')]
        errors = steady(0.0025, start, END) + [(END - 30 * STEP, 'NaN')]
        result, _ = self.budgets(errors, total)
        self.assertAlmostEqual(result.error_ratio, 0.0025)

    def test_an_excluded_window_leaves_out_its_errors_and_requests(self):
        start = END - 28 * 86400 + STEP
        total = steady(1.0, start, END)
        # One bad hour, all errors, ending 10 hours before the reading.
        bad_end = END - 10 * 3600
        bad_start = bad_end - 3600
        errors = [(t, 1.0 if bad_start < t <= bad_end else 0.0) for t, _ in total]
        without, _ = self.budgets(errors, total)
        window = eb.Exclusion('site-availability', bad_start, bad_end, 'https://example.org/1')
        excluded, _ = self.budgets(errors, total, [window])
        # The hour's 3,600 failed requests spend about 30% of the budget.
        self.assertAlmostEqual(without.errors, 3600)
        self.assertLess(without.remaining, 0.71)
        self.assertAlmostEqual(excluded.errors, 0.0)
        self.assertAlmostEqual(excluded.error_ratio, 0.0)
        self.assertAlmostEqual(excluded.remaining, 1.0)
        self.assertEqual(excluded.excluded_seconds, 3600)

    def test_an_exclusion_for_another_slo_changes_nothing(self):
        start = END - 86400
        total = steady(1.0, start, END)
        errors = steady(0.001, start, END)
        window = eb.Exclusion('site-latency', start, END, 'https://example.org/1')
        excluded, _ = self.budgets(errors, total, [window])
        self.assertAlmostEqual(excluded.error_ratio, 0.001)
        self.assertEqual(excluded.excluded_seconds, 0)

    def test_a_prometheus_error_is_raised(self):
        slo = eb.load_slos(self.specs)[0]
        fake = FakePrometheus({slo.error_query: {'status': 'error', 'error': 'bad query'},
                               slo.total_query: matrix([])})
        with self.assertRaisesRegex(eb.BudgetError, 'bad query'):
            eb.compute(slo, 'http://prometheus:9090', NOW, 28, [], fake)


class Main(Workspace):
    def run_main(self, errors_rate, extra_args=()):
        slo = eb.load_slos(self.specs)[0]
        start = END - 28 * 86400 + STEP
        answers = {slo.error_query: matrix(steady(errors_rate, start, END)),
                   slo.total_query: matrix(steady(1.0, start, END))}
        out = io.StringIO()
        code = eb.main(['--prometheus-url', 'http://prometheus:9090', '--specs', str(self.specs),
                        '--exclusions', str(self.exclusions), '--now', '2026-12-29T12:00:00Z', *extra_args],
                       http_get=FakePrometheus(answers), out=out, env={})
        return code, out.getvalue()

    def test_within_budget_exits_0_with_a_markdown_table(self):
        code, text = self.run_main(0.0025)
        self.assertEqual(code, 0)
        self.assertIn('| site-availability | 99.5% |', text)
        self.assertIn('50.0%', text)
        self.assertIn('2026-12-29T12:00:00Z', text)

    def test_an_exhausted_budget_exits_1(self):
        code, text = self.run_main(0.01)
        self.assertEqual(code, 1)
        self.assertIn('exhausted', text)

    def test_json_output(self):
        code, text = self.run_main(0.0025, ['--format', 'json'])
        self.assertEqual(code, 0)
        data = json.loads(text)
        self.assertEqual(data['read_at'], '2026-12-29T12:00:00Z')
        self.assertEqual(data['window_days'], 28)
        self.assertEqual(data['slos'][0]['id'], 'site-availability')
        self.assertAlmostEqual(data['slos'][0]['remaining'], 0.5)

    def test_no_prometheus_address_exits_2(self):
        out = io.StringIO()
        code = eb.main(['--specs', str(self.specs), '--exclusions', str(self.exclusions)],
                       http_get=FakePrometheus({}), out=out, env={})
        self.assertEqual(code, 2)

    def test_no_data_exits_2(self):
        slo = eb.load_slos(self.specs)[0]
        out = io.StringIO()
        code = eb.main(['--specs', str(self.specs), '--exclusions', str(self.exclusions),
                        '--now', '2026-12-29T12:00:00Z'],
                       http_get=FakePrometheus({slo.error_query: matrix([]), slo.total_query: matrix([])}),
                       out=out, env={'PROMETHEUS_URL': 'http://prometheus:9090'})
        self.assertEqual(code, 2)
        self.assertIn('no-data', out.getvalue())


if __name__ == '__main__':
    unittest.main()
