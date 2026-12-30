# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for platform/logging/base/grafana-security-org/grafana_security_org.py.

A fake Grafana answers the requests from a dictionary, so nothing reaches a real one.
"""
import io
import json
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'platform/logging/base/grafana-security-org'))
import grafana_security_org as gso  # noqa: E402


class FakeResponse(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode())
        self.status = status


class FakeGrafana:
    """Records each request and answers from `routes`: (method, path) -> (status, body)."""

    def __init__(self, routes):
        self.routes = routes
        self.requests = []

    def __call__(self, request, timeout):
        body = json.loads(request.data) if request.data else None
        self.requests.append((request.get_method(), request.full_url, body,
                              dict(request.header_items())))
        path = request.full_url.removeprefix('http://grafana')
        status, answer = self.routes.get((request.get_method(), path), (404, {}))
        if status == 404:
            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)
        return FakeResponse(status, answer)

    def methods(self):
        return [(method, url.removeprefix('http://grafana')) for method, url, _, _ in self.requests]


def client(fake):
    return gso.Grafana('http://grafana', 'admin', 'pw', opener=fake)


SAME = {field: gso.DATASOURCE[field] for field in gso.COMPARED}


class EnsureOrg(unittest.TestCase):
    def test_present_organization_is_not_created(self):
        fake = FakeGrafana({('GET', '/api/orgs/name/Security'): (200, {'id': 4})})
        self.assertEqual(gso.ensure_org(client(fake)), 4)
        self.assertEqual(fake.methods(), [('GET', '/api/orgs/name/Security')])

    def test_missing_organization_is_created(self):
        fake = FakeGrafana({('POST', '/api/orgs'): (200, {'orgId': 7})})
        self.assertEqual(gso.ensure_org(client(fake)), 7)
        self.assertEqual(fake.requests[1][2], {'name': 'Security'})

    def test_requests_sign_in_as_the_admin(self):
        fake = FakeGrafana({('GET', '/api/orgs/name/Security'): (200, {'id': 4})})
        gso.ensure_org(client(fake))
        self.assertEqual(fake.requests[0][3]['Authorization'], 'Basic YWRtaW46cHc=')


DS = '/api/datasources/uid/loki-security'


class EnsureDatasource(unittest.TestCase):
    def test_missing_datasource_is_created_in_the_organization(self):
        fake = FakeGrafana({('POST', '/api/datasources'): (200, {})})
        self.assertEqual(gso.ensure_datasource(client(fake), 4, 'lokipw'), 'created')
        method, _, body, headers = fake.requests[1]
        self.assertEqual(method, 'POST')
        self.assertEqual(headers['X-grafana-org-id'], '4')
        self.assertEqual(body['secureJsonData'], {'basicAuthPassword': 'lokipw'})

    def test_datasource_goes_through_the_gateway_as_security(self):
        self.assertEqual(gso.DATASOURCE['url'], 'http://logging-loki-gateway.logging.svc')
        self.assertIs(gso.DATASOURCE['basicAuth'], True)
        self.assertEqual(gso.DATASOURCE['basicAuthUser'], 'security')
        self.assertNotIn('httpHeaderName1', gso.DATASOURCE['jsonData'])
        self.assertNotIn('secureJsonData', gso.DATASOURCE)

    def test_matching_healthy_datasource_is_left_alone(self):
        fake = FakeGrafana({('GET', DS): (200, SAME),
                            ('GET', DS + '/health'): (200, {'status': 'OK'})})
        self.assertEqual(gso.ensure_datasource(client(fake), 4, 'lokipw'), 'present')
        self.assertEqual(fake.methods(), [('GET', DS), ('GET', DS + '/health')])

    def test_matching_datasource_failing_its_health_check_gets_the_password(self):
        fake = FakeGrafana({('GET', DS): (200, SAME),
                            ('GET', DS + '/health'): (200, {'status': 'ERROR'}),
                            ('PUT', DS): (200, {})})
        self.assertEqual(gso.ensure_datasource(client(fake), 4, 'lokipw'), 'updated')
        self.assertEqual(fake.requests[2][2]['secureJsonData'], {'basicAuthPassword': 'lokipw'})

    def test_health_check_http_error_counts_as_failing(self):
        fake = FakeGrafana({('GET', DS): (200, SAME), ('PUT', DS): (200, {})})
        original = fake.__call__

        def opener(request, timeout):
            if request.full_url.endswith('/health'):
                raise urllib.error.HTTPError(request.full_url, 400, 'Bad Request', {}, None)
            return original(request, timeout)
        grafana = gso.Grafana('http://grafana', 'admin', 'pw', opener=opener)
        self.assertEqual(gso.ensure_datasource(grafana, 4, 'lokipw'), 'updated')

    def test_differing_datasource_is_updated(self):
        changed = dict(SAME, url='http://logging-loki.logging.svc:3100')
        fake = FakeGrafana({('GET', DS): (200, changed), ('PUT', DS): (200, {})})
        self.assertEqual(gso.ensure_datasource(client(fake), 4, 'lokipw'), 'updated')
        self.assertEqual(fake.methods()[1], ('PUT', DS))


class Main(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def test_credentials_come_from_the_secrets_files(self):
        Path(self.folder.name, 'admin-user').write_text('admin\n')
        Path(self.folder.name, 'admin-password').write_text('pw')
        self.assertEqual(gso.read_credentials(self.folder.name), ('admin', 'pw'))

    def test_missing_credentials_exit_64(self):
        with unittest.mock.patch.dict('os.environ', {'GRAFANA_CREDENTIALS_DIR': self.folder.name},
                                      clear=True):
            self.assertEqual(gso.main(), 64)

    def test_missing_gateway_password_keeps_the_organization_and_exits_64(self):
        Path(self.folder.name, 'admin-user').write_text('admin')
        Path(self.folder.name, 'admin-password').write_text('pw')
        loki = tempfile.TemporaryDirectory()
        self.addCleanup(loki.cleanup)
        env = {'GRAFANA_CREDENTIALS_DIR': self.folder.name, 'LOKI_CREDENTIALS_DIR': loki.name}
        with unittest.mock.patch.dict('os.environ', env, clear=True), \
                unittest.mock.patch.object(gso, 'ensure_org', return_value=4) as ensure_org, \
                unittest.mock.patch.object(gso, 'ensure_datasource') as ensure_datasource:
            self.assertEqual(gso.main(), 64)
        ensure_org.assert_called_once()
        ensure_datasource.assert_not_called()

    def test_gateway_password_comes_from_its_secrets_file(self):
        Path(self.folder.name, 'security').write_text('lokipw\n')
        self.assertEqual(gso.read_loki_password(self.folder.name), 'lokipw')

    def test_unreachable_grafana_exits_1(self):
        Path(self.folder.name, 'admin-user').write_text('admin')
        Path(self.folder.name, 'admin-password').write_text('pw')
        env = {'GRAFANA_CREDENTIALS_DIR': self.folder.name, 'GRAFANA_URL': 'http://127.0.0.1:9'}
        with unittest.mock.patch.dict('os.environ', env, clear=True):
            self.assertEqual(gso.main(), 1)


if __name__ == '__main__':
    unittest.main()
