# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for scripts/workspace-audit/workspace_audit.py, with Google, Loki and the API server faked."""
import datetime as dt
import importlib.util
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'workspace-audit' / 'workspace_audit.py'
SPEC = importlib.util.spec_from_file_location('workspace_audit', SCRIPT)
wa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wa)

NOW = dt.datetime(2026, 12, 29, 12, 0, 0, tzinfo=dt.timezone.utc)


def activity(app, time, qualifier, *events, region='US', email='operator@russetleaf.dev'):
    return {
        'kind': 'admin#reports#activity',
        'id': {'time': time, 'uniqueQualifier': qualifier, 'applicationName': app, 'customerId': 'C0'},
        'actor': {'email': email, 'profileId': '1'},
        'ipAddress': '192.0.2.10',
        'networkInfo': {'regionCode': region, 'subdivisionCode': f'{region}-VA'},
        'events': [{'type': t, 'name': n, 'parameters': p} for t, n, p in events],
    }


class FakeHttp:
    """Answers the token, Reports, Loki and ConfigMap calls; records every request."""

    def __init__(self, pages, state=None, token_status=200, loki_status=204):
        self.pages = pages
        self.cm = {'metadata': {'name': 'workspace-audit-state', 'resourceVersion': '7'},
                   'data': {'state.json': json.dumps(state)} if state is not None else {}}
        self.token_status = token_status
        self.loki_status = loki_status
        self.calls = []
        self.pushed = []

    def call(self, method, url, headers=None, body=None, context=None):
        self.calls.append((method, url, headers or {}, body))
        parts = urllib.parse.urlsplit(url)
        if url == wa.TOKEN_URL:
            if self.token_status != 200:
                return self.token_status, b'{"error": "invalid_grant"}'
            return 200, json.dumps({'access_token': 'ya29.test', 'expires_in': 3599}).encode()
        if url.startswith(wa.REPORTS_URL):
            app = parts.path.rsplit('/', 1)[1]
            page = urllib.parse.parse_qs(parts.query).get('pageToken', ['0'])[0]
            items, nxt = self.pages[app][int(page)]
            body = {'items': items}
            if nxt is not None:
                body['nextPageToken'] = str(nxt)
            return 200, json.dumps(body).encode()
        if parts.path.endswith('/loki/api/v1/push'):
            self.pushed.append((headers, json.loads(body)))
            return self.loki_status, b''
        if '/configmaps/' in parts.path:
            if method == 'GET':
                return 200, json.dumps(self.cm).encode()
            self.cm = json.loads(body)
            return 200, body
        raise AssertionError(f'unexpected call {method} {url}')


class FakeKube(wa.Kube):
    def _headers(self):
        return {'Authorization': 'Bearer sa', 'Content-Type': 'application/json'}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.token = Path(self.tmp.name) / 'token.json'
        self.token.write_text(json.dumps({'client_id': 'cid', 'client_secret': 'cs', 'refresh_token': 'rt'}))

    def tearDown(self):
        self.tmp.cleanup()

    def args(self, *extra):
        return wa.parse_args(['--token-file', str(self.token), *extra])

    def run_job(self, http, *extra):
        return wa.run(self.args(*extra), http, FakeKube(http, 'workspace-audit', 'workspace-audit-state'),
                      now=NOW, now_ns=1_000)


class Flatten(unittest.TestCase):
    def test_one_record_per_event_with_detection_fields_on_top(self):
        act = activity('admin', '2026-12-29T11:58:00.000Z', '42',
                       ('DELEGATED_ADMIN_SETTINGS', 'ASSIGN_ROLE',
                        [{'name': 'ROLE_NAME', 'value': 'reports-reader'}, {'name': 'USER_EMAIL', 'value': 'x@russetleaf.dev'}]),
                       ('USER_SETTINGS', 'GRANT_ADMIN_PRIVILEGE', [{'name': 'COUNT', 'intValue': '1'}]))
        records = wa.flatten(act)
        self.assertEqual([r['event_name'] for r in records], ['ASSIGN_ROLE', 'GRANT_ADMIN_PRIVILEGE'])
        first = records[0]
        self.assertEqual(first['application'], 'admin')
        self.assertEqual(first['event_type'], 'DELEGATED_ADMIN_SETTINGS')
        self.assertEqual(first['region_code'], 'US')
        self.assertEqual(first['unique_qualifier'], '42')
        self.assertEqual(first['parameters'], {'ROLE_NAME': 'reports-reader', 'USER_EMAIL': 'x@russetleaf.dev'})
        self.assertEqual(records[1]['parameters'], {'COUNT': '1'})

    def test_missing_network_info_gives_empty_fields(self):
        act = activity('login', '2026-12-29T11:58:00.000Z', '1', ('login', 'login_success', []))
        del act['networkInfo']
        self.assertEqual(wa.flatten(act)[0]['region_code'], '')


class Window(unittest.TestCase):
    def test_first_run_starts_one_lookback_back(self):
        start, end = wa.window({}, NOW, dt.timedelta(minutes=10), dt.timedelta(hours=1))
        self.assertEqual((start, end), (NOW - dt.timedelta(hours=1), NOW))

    def test_later_runs_overlap_the_last_end(self):
        start, _ = wa.window({'last_end': '2026-12-29T11:45:00.000Z'}, NOW, dt.timedelta(minutes=10), dt.timedelta(hours=1))
        self.assertEqual(start, dt.datetime(2026, 12, 29, 11, 35, tzinfo=dt.timezone.utc))

    def test_start_never_before_the_api_window(self):
        start, _ = wa.window({'last_end': '2026-01-01T00:00:00.000Z'}, NOW, dt.timedelta(minutes=10), dt.timedelta(hours=1))
        self.assertGreater(start, NOW - wa.MAX_AGE)

    def test_format_time_is_rfc3339_with_milliseconds(self):
        self.assertEqual(wa.format_time(dt.datetime(2026, 12, 29, 1, 2, 3, 456789, tzinfo=dt.timezone.utc)),
                         '2026-12-29T01:02:03.456Z')


class State(unittest.TestCase):
    def test_keeps_only_keys_the_next_window_can_see(self):
        end = NOW
        state = {'seen': ['login|2026-12-29T10:00:00.000Z|1', 'login|2026-12-29T11:55:00.000Z|2']}
        new = wa.next_state(state, ['admin|2026-12-29T11:59:00.000Z|3'], NOW - dt.timedelta(minutes=25), end,
                            dt.timedelta(minutes=10))
        self.assertEqual(new['last_end'], '2026-12-29T12:00:00.000Z')
        self.assertEqual(new['seen'], ['admin|2026-12-29T11:59:00.000Z|3', 'login|2026-12-29T11:55:00.000Z|2'])

    def test_select_new_skips_seen_and_repeated(self):
        a = activity('login', '2026-12-29T11:55:00.000Z', '2', ('login', 'login_success', []))
        b = activity('login', '2026-12-29T11:56:00.000Z', '3', ('login', 'login_success', []))
        self.assertEqual(wa.select_new([a, b, b], [wa.event_key(a)]), [b])


class Run(Base):
    def pages(self):
        return {
            'login': [([activity('login', '2026-12-29T11:50:00.000Z', '1', ('login', 'login_success', []))], 1),
                      ([activity('login', '2026-12-29T11:51:00.000Z', '2', ('login', 'suspicious_login', []))], None)],
            'admin': [([], None)],
        }

    def test_pushes_new_events_and_saves_state(self):
        http = FakeHttp(self.pages(), state={'last_end': '2026-12-29T11:45:00.000Z', 'seen': []})
        self.assertEqual(self.run_job(http), 2)
        self.assertEqual(len(http.pushed), 1)
        headers, payload = http.pushed[0]
        self.assertEqual(headers['X-Scope-OrgID'], 'security')
        stream = payload['streams'][0]
        self.assertEqual(stream['stream'], {'job': 'workspace-audit', 'application': 'login'})
        self.assertEqual([json.loads(v[1])['event_name'] for v in stream['values']], ['login_success', 'suspicious_login'])
        self.assertEqual([v[0] for v in stream['values']], ['1000', '1001'])
        saved = json.loads(http.cm['data']['state.json'])
        self.assertEqual(saved['last_end'], '2026-12-29T12:00:00.000Z')
        self.assertIn('login|2026-12-29T11:51:00.000Z|2', saved['seen'])

    def test_token_refresh_asks_only_for_the_reports_scope(self):
        http = FakeHttp(self.pages(), state={})
        self.run_job(http)
        body = urllib.parse.parse_qs(http.calls[1][3].decode())
        self.assertEqual(body['scope'], [wa.SCOPE])
        self.assertEqual(body['grant_type'], ['refresh_token'])

    def test_reports_query_overlaps_by_ten_minutes(self):
        http = FakeHttp(self.pages(), state={'last_end': '2026-12-29T11:45:00.000Z'})
        self.run_job(http)
        first = next(c for c in http.calls if c[1].startswith(wa.REPORTS_URL))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(first[1]).query)
        self.assertEqual(query['startTime'], ['2026-12-29T11:35:00.000Z'])
        self.assertEqual(query['endTime'], ['2026-12-29T12:00:00.000Z'])
        self.assertEqual(first[2]['Authorization'], 'Bearer ya29.test')

    def test_already_sent_events_are_not_pushed_again(self):
        seen = ['login|2026-12-29T11:50:00.000Z|1', 'login|2026-12-29T11:51:00.000Z|2']
        http = FakeHttp(self.pages(), state={'last_end': '2026-12-29T11:55:00.000Z', 'seen': seen})
        self.assertEqual(self.run_job(http), 0)
        self.assertEqual(http.pushed, [])

    def test_refused_token_fails_and_saves_nothing(self):
        http = FakeHttp(self.pages(), state={'last_end': '2026-12-29T11:45:00.000Z'}, token_status=400)
        with self.assertRaisesRegex(wa.AuditError, 'invalid_grant'):
            self.run_job(http)
        self.assertEqual(json.loads(http.cm['data']['state.json']), {'last_end': '2026-12-29T11:45:00.000Z'})

    def test_refused_push_fails_and_saves_nothing(self):
        http = FakeHttp(self.pages(), state={'last_end': '2026-12-29T11:45:00.000Z'}, loki_status=500)
        with self.assertRaisesRegex(wa.AuditError, 'Loki push'):
            self.run_job(http)
        self.assertEqual(json.loads(http.cm['data']['state.json']), {'last_end': '2026-12-29T11:45:00.000Z'})

    def test_dry_run_pushes_and_saves_nothing(self):
        http = FakeHttp(self.pages(), state={})
        self.assertEqual(self.run_job(http, '--dry-run'), 2)
        self.assertEqual(http.pushed, [])
        self.assertEqual(http.cm['data'], {'state.json': '{}'})
        self.assertFalse(any(c[0] == 'PUT' for c in http.calls))

    def test_main_returns_one_on_failure(self):
        self.assertEqual(wa.main(['--token-file', '/nonexistent/token.json', '--namespace', 'none']), 1)


if __name__ == '__main__':
    unittest.main()
