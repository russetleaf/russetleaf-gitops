#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Keep Grafana's organization Security and its Loki data source (step 4.6, decision 2).

Grafana cannot provision an organization from a file, and on rl-onprem it keeps its
database in the pod (no persistent volume, step 4.4), so the organization is lost when
Grafana restarts. The CronJob monitoring-grafana-security-org runs this every 5
minutes: it creates the organization Security when it is missing, and the data source
Loki in it (UID loki-security) when that is missing or differs. It never deletes
anything.

The data source reads Loki through its gateway with Basic Auth as the user security,
which the gateway maps to the tenant security (spec 6.3, decision 7B). Grafana never
returns a stored password, so a data source whose fields match is checked with
Grafana's health check, and given the password again when the check fails (after a
rotation of the password, for example). The password is read from the file security
in LOKI_CREDENTIALS_DIR (the Secret monitoring-grafana-security-org-loki, mounted;
PENDING the operator: P1 6.3 spec, pending decisions (docs PR on
agent/p1-6.3-loki-gateway-docs), since that Secret needs the key security in the
Secrets Manager entry rl/onprem/monitoring/loki-gateway-credentials).

Grafana's admin account signs in, its name and password read from the files admin-user
and admin-password in GRAFANA_CREDENTIALS_DIR (the Secret monitoring-grafana-admin,
mounted); the account that creates an organization becomes its admin,
and it is the only member until step 4.7 maps Dex's platform-admin group to it.

Usage: grafana_security_org.py  (settings from the environment: GRAFANA_URL, default
http://monitoring-grafana.monitoring.svc; GRAFANA_CREDENTIALS_DIR, default
/etc/grafana-admin; LOKI_CREDENTIALS_DIR, default /etc/loki-gateway)
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ORG_NAME = 'Security'
DATASOURCE = {
    'name': 'Loki',
    'type': 'loki',
    'uid': 'loki-security',
    'access': 'proxy',
    # Plain HTTP inside the cluster: Basic Auth over it is PENDING the operator (P1
    # 6.3 spec, decision 12).
    'url': 'http://logging-loki-gateway.logging.svc',
    'basicAuth': True,
    'basicAuthUser': 'security',
    'jsonData': {'maxLines': 1000},
}
# The fields compared with what Grafana returns (it never returns secureJsonData).
COMPARED = ('name', 'type', 'url', 'access', 'basicAuth', 'basicAuthUser', 'jsonData')


class Grafana:
    """A minimal client for Grafana's HTTP API, signed in with basic authentication."""

    def __init__(self, url, user, password, opener=urllib.request.urlopen):
        self.url = url.rstrip('/')
        token = base64.b64encode(f'{user}:{password}'.encode()).decode()
        self.auth = f'Basic {token}'
        self.opener = opener

    def call(self, method, path, body=None, org_id=None):
        """Return (status, decoded JSON body) for one request; 404 is not an error."""
        headers = {'Authorization': self.auth, 'Accept': 'application/json'}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers['Content-Type'] = 'application/json'
        if org_id is not None:
            headers['X-Grafana-Org-Id'] = str(org_id)
        request = urllib.request.Request(self.url + path, data=data, headers=headers,
                                         method=method)
        try:
            with self.opener(request, timeout=30) as response:
                return response.status, json.loads(response.read() or b'{}')
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return 404, {}
            raise


def ensure_org(grafana):
    """The Security organization's ID, creating it when missing."""
    status, body = grafana.call('GET', f'/api/orgs/name/{ORG_NAME}')
    if status == 200:
        print(f'organization {ORG_NAME}: present (id {body["id"]})')
        return body['id']
    _, body = grafana.call('POST', '/api/orgs', {'name': ORG_NAME})
    print(f'organization {ORG_NAME}: created (id {body["orgId"]})')
    return body['orgId']


def healthy(grafana, uid, org_id):
    """Whether Grafana's health check of the data source passes."""
    try:
        status, body = grafana.call('GET', f'/api/datasources/uid/{uid}/health',
                                    org_id=org_id)
    except urllib.error.HTTPError as error:
        print(f'data source {uid}: health check failed (HTTP {error.code})')
        return False
    return status == 200 and body.get('status') == 'OK'


def ensure_datasource(grafana, org_id, password):
    """Create the data source in the organization, or update it when it differs or fails."""
    uid = DATASOURCE['uid']
    payload = dict(DATASOURCE, secureJsonData={'basicAuthPassword': password})
    status, body = grafana.call('GET', f'/api/datasources/uid/{uid}', org_id=org_id)
    if status == 404:
        grafana.call('POST', '/api/datasources', payload, org_id=org_id)
        print(f'data source {DATASOURCE["name"]} ({uid}): created')
        return 'created'
    if (all(body.get(field) == DATASOURCE[field] for field in COMPARED)
            and healthy(grafana, uid, org_id)):
        print(f'data source {DATASOURCE["name"]} ({uid}): present')
        return 'present'
    grafana.call('PUT', f'/api/datasources/uid/{uid}', payload, org_id=org_id)
    print(f'data source {DATASOURCE["name"]} ({uid}): updated')
    return 'updated'


def read_credentials(folder):
    """The admin account's name and password from the Secret's files."""
    folder = Path(folder)
    return ((folder / 'admin-user').read_text().strip(),
            (folder / 'admin-password').read_text().strip())


def read_loki_password(folder):
    """The gateway password of the user security from the Secret's file."""
    return (Path(folder) / 'security').read_text().strip()


def main():
    try:
        user, password = read_credentials(os.environ.get('GRAFANA_CREDENTIALS_DIR',
                                                         '/etc/grafana-admin'))
    except OSError as error:
        print(f'error: cannot read the admin credentials: {error.strerror}: {error.filename}',
              file=sys.stderr)
        return 64
    grafana = Grafana(os.environ.get('GRAFANA_URL', 'http://monitoring-grafana.monitoring.svc'),
                      user, password)
    try:
        org_id = ensure_org(grafana)
    except (urllib.error.URLError, OSError, KeyError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    # The organization is kept even without the gateway password, whose Secret is
    # optional in the CronJob; the run fails so the missing password shows.
    try:
        loki_password = read_loki_password(os.environ.get('LOKI_CREDENTIALS_DIR',
                                                          '/etc/loki-gateway'))
    except OSError as error:
        print(f'error: cannot read the gateway password: {error.strerror}: {error.filename}',
              file=sys.stderr)
        return 64
    try:
        ensure_datasource(grafana, org_id, loki_password)
    except (urllib.error.URLError, OSError, KeyError, ValueError) as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
