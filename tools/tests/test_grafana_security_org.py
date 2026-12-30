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


class EnsureDatasource(unittest.TestCase):
    def test_missing_datasource_is_created_in_the_organization(self):
        fake = FakeGrafana({('POST', '/api/datasources'): (200, {})})
        self.assertEqual(gso.ensure_datasource(client(fake), 4), 'created')
        method, _, body, headers = fake.requests[1]
        self.assertEqual(method, 'POST')
        self.assertEqual(headers['X-grafana-org-id'], '4')
        self.assertEqual(body['secureJsonData'], {'httpHeaderValue1': 'security'})

    def test_matching_datasource_is_left_alone(self):
        fake = FakeGrafana({('GET', '/api/datasources/uid/loki-security'): (200, SAME)})
        self.assertEqual(gso.ensure_datasource(client(fake), 4), 'present')
        self.assertEqual(len(fake.requests), 1)

    def test_differing_datasource_is_updated(self):
        changed = dict(SAME, url='http://elsewhere:3100')
        fake = FakeGrafana({('GET', '/api/datasources/uid/loki-security'): (200, changed),
                            ('PUT', '/api/datasources/uid/loki-security'): (200, {})})
        self.assertEqual(gso.ensure_datasource(client(fake), 4), 'updated')
        self.assertEqual(fake.methods()[1], ('PUT', '/api/datasources/uid/loki-security'))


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

    def test_unreachable_grafana_exits_1(self):
        Path(self.folder.name, 'admin-user').write_text('admin')
        Path(self.folder.name, 'admin-password').write_text('pw')
        env = {'GRAFANA_CREDENTIALS_DIR': self.folder.name, 'GRAFANA_URL': 'http://127.0.0.1:9'}
        with unittest.mock.patch.dict('os.environ', env, clear=True):
            self.assertEqual(gso.main(), 1)


if __name__ == '__main__':
    unittest.main()
