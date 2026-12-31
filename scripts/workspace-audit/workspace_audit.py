#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Copy the Google Workspace audit events into Loki's tenant security (step 7.16).

Each run, every 15 minutes from the CronJob workspace-audit
(platform/workspace-audit/base/cronjob.yaml):

1. reads its state, the end of the last run's window and the events it has already
   sent, from the ConfigMap workspace-audit-state;
2. exchanges the reports mailbox's OAuth refresh token (step 7.16 decision 3 D) for an
   access token limited to the scope admin.reports.audit.readonly, so this job's access
   token cannot read the mailbox even though the refresh token was granted gmail.modify
   too;
3. lists the Reports API's activities for each application (login and admin) from 10
   minutes before the last window's end until now, since Google says admin and login
   events arrive in "Near real time (couple of minutes)"; events already sent (by
   applicationName, id.time and id.uniqueQualifier) are skipped;
4. pushes each event of each activity as one JSON line to Loki, in the stream
   {job="workspace-audit", application="<application>"}, at the time of the push (the
   event's own time is in the line), so a late or backfilled event is never refused as
   out of order;
5. saves the new state, only after Loki accepted every line, so a failed run is
   repeated by the next one.

It uses the standard library only, so it runs from a ConfigMap in the official Python
image, with no image of the project's own to build.

The first run, with no state, starts one hour back (--initial-lookback). The Reports API
keeps 180 days, so after an outage longer than that the start is moved to 180 days back.

Usage: workspace_audit.py [--token-file PATH] [--loki-url URL] [--tenant NAME]
                          [--namespace NAME] [--state-configmap NAME]
                          [--applications login,admin] [--overlap SECONDS]
                          [--initial-lookback SECONDS] [--dry-run]
"""
import argparse
import datetime as dt
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN_URL = 'https://oauth2.googleapis.com/token'
REPORTS_URL = 'https://admin.googleapis.com/admin/reports/v1/activity/users/all/applications/'
SCOPE = 'https://www.googleapis.com/auth/admin.reports.audit.readonly'
SA_DIR = '/var/run/secrets/kubernetes.io/serviceaccount'
MAX_AGE = dt.timedelta(days=180)
TIMEOUT = 60


class AuditError(Exception):
    """A step of the run failed; the run exits non-zero and saves nothing."""


def log(message, **fields):
    """One JSON log line on standard error, read in the tenant apps like any pod's."""
    print(json.dumps({'msg': message, **fields}, sort_keys=True), file=sys.stderr, flush=True)


def parse_time(text):
    """An RFC 3339 time from the Reports API or the state, as an aware UTC datetime."""
    return dt.datetime.fromisoformat(text.replace('Z', '+00:00')).astimezone(dt.timezone.utc)


def format_time(when):
    """The RFC 3339 form the Reports API's startTime and endTime take."""
    return when.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.') + f'{when.microsecond // 1000:03d}Z'


def event_key(activity):
    """What identifies an activity across overlapping windows."""
    ident = activity.get('id', {})
    return f"{ident.get('applicationName', '')}|{ident.get('time', '')}|{ident.get('uniqueQualifier', '')}"


def parameter_value(parameter):
    """A parameter's value, whichever of the API's value fields holds it."""
    for name in ('value', 'intValue', 'boolValue', 'multiValue', 'multiIntValue',
                 'messageValue', 'multiMessageValue'):
        if name in parameter:
            return parameter[name]
    return None


def flatten(activity):
    """One record per event of an activity, with the fields the detections read on top."""
    ident = activity.get('id', {})
    actor = activity.get('actor', {})
    network = activity.get('networkInfo', {})
    base = {
        'application': ident.get('applicationName', ''),
        'time': ident.get('time', ''),
        'unique_qualifier': ident.get('uniqueQualifier', ''),
        'actor_email': actor.get('email', ''),
        'actor_profile_id': actor.get('profileId', ''),
        'ip_address': activity.get('ipAddress', ''),
        'region_code': network.get('regionCode', ''),
        'subdivision_code': network.get('subdivisionCode', ''),
    }
    records = []
    for event in activity.get('events', []):
        parameters = {p['name']: parameter_value(p) for p in event.get('parameters', []) if 'name' in p}
        records.append({**base, 'event_type': event.get('type', ''), 'event_name': event.get('name', ''),
                        'parameters': parameters})
    return records


def window(state, now, overlap, initial_lookback):
    """The start and end of this run's query, from the state's last end."""
    last_end = state.get('last_end')
    start = parse_time(last_end) - overlap if last_end else now - initial_lookback
    return max(start, now - MAX_AGE + dt.timedelta(minutes=5)), now


def select_new(activities, seen):
    """The activities whose keys are not in `seen`, without duplicates within the batch."""
    fresh, keys = [], set(seen)
    for activity in activities:
        key = event_key(activity)
        if key not in keys:
            keys.add(key)
            fresh.append(activity)
    return fresh


def next_state(state, sent_keys, start, end, overlap):
    """The state after a successful run: its end, and the keys the next window can still see."""
    keep_from = end - overlap
    seen = set(state.get('seen', [])) | set(sent_keys)
    kept = sorted(k for k in seen if _key_time(k) is None or _key_time(k) >= keep_from - dt.timedelta(minutes=1))
    return {'last_end': format_time(end), 'seen': kept}


def _key_time(key):
    try:
        return parse_time(key.split('|')[1])
    except (IndexError, ValueError):
        return None


def push_payload(application, records, now_ns):
    """A Loki push request: the records as JSON lines, a nanosecond apart, in send order."""
    values = [[str(now_ns + i), json.dumps(r, sort_keys=True, separators=(',', ':'))]
              for i, r in enumerate(records)]
    return {'streams': [{'stream': {'job': 'workspace-audit', 'application': application}, 'values': values}]}


class Http:
    """The few HTTP calls the job makes, kept apart so the tests can replace them."""

    def __init__(self, context=None):
        self.context = context

    def call(self, method, url, headers=None, body=None, context=None):
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=context or self.context) as resp:  # noqa: S310
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            raise AuditError(f'{method} {urllib.parse.urlsplit(url).netloc}: {err}') from None


def access_token(http, token):
    """An access token for the Reports scope, from the refresh token; never logged."""
    body = urllib.parse.urlencode({
        'client_id': token['client_id'],
        'client_secret': token['client_secret'],
        'refresh_token': token['refresh_token'],
        'grant_type': 'refresh_token',
        'scope': SCOPE,
    }).encode()
    status, data = http.call('POST', TOKEN_URL, {'Content-Type': 'application/x-www-form-urlencoded'}, body)
    if status != 200:
        # Google's error code (invalid_grant for a revoked or expired token) is safe to log.
        try:
            error = json.loads(data).get('error', 'unknown')
        except ValueError:
            error = 'unreadable'
        raise AuditError(f'token refresh refused: HTTP {status}, {error}')
    return json.loads(data)['access_token']


def list_activities(http, bearer, application, start, end):
    """Every activity of one application in the window, following the pages."""
    activities, page = [], None
    while True:
        query = {'startTime': format_time(start), 'endTime': format_time(end), 'maxResults': '1000'}
        if page:
            query['pageToken'] = page
        url = REPORTS_URL + urllib.parse.quote(application) + '?' + urllib.parse.urlencode(query)
        status, data = http.call('GET', url, {'Authorization': f'Bearer {bearer}'})
        if status != 200:
            raise AuditError(f'activities.list for {application}: HTTP {status}')
        body = json.loads(data)
        activities.extend(body.get('items', []))
        page = body.get('nextPageToken')
        if not page:
            return activities


class Kube:
    """The ConfigMap that holds the state, through the API server with the pod's token."""

    def __init__(self, http, namespace, name):
        host = os.environ.get('KUBERNETES_SERVICE_HOST', 'kubernetes.default.svc')
        port = os.environ.get('KUBERNETES_SERVICE_PORT', '443')
        self.url = f'https://{host}:{port}/api/v1/namespaces/{namespace}/configmaps/{name}'
        self.http = http
        self.context = None
        self.token = None

    def _headers(self):
        if self.token is None:
            with open(f'{SA_DIR}/token', encoding='utf-8') as handle:
                self.token = handle.read().strip()
            self.context = ssl.create_default_context(cafile=f'{SA_DIR}/ca.crt')
        return {'Authorization': f'Bearer {self.token}', 'Content-Type': 'application/json'}

    def read(self):
        """The state and the ConfigMap's resourceVersion."""
        headers = self._headers()
        status, data = self.http.call('GET', self.url, headers, context=self.context)
        if status != 200:
            raise AuditError(f'reading the state: HTTP {status}')
        cm = json.loads(data)
        raw = (cm.get('data') or {}).get('state.json', '')
        return (json.loads(raw) if raw else {}), cm['metadata']['resourceVersion'], cm

    def write(self, cm, state):
        cm = {**cm, 'data': {**(cm.get('data') or {}), 'state.json': json.dumps(state, sort_keys=True)}}
        status, _ = self.http.call('PUT', self.url, self._headers(), json.dumps(cm).encode(), context=self.context)
        if status != 200:
            raise AuditError(f'saving the state: HTTP {status}')


def push(http, loki_url, tenant, payload):
    url = loki_url.rstrip('/') + '/loki/api/v1/push'
    headers = {'Content-Type': 'application/json', 'X-Scope-OrgID': tenant}
    status, data = http.call('POST', url, headers, json.dumps(payload).encode())
    if status not in (200, 204):
        raise AuditError(f'Loki push: HTTP {status}: {data[:200].decode(errors="replace")}')


def run(args, http, kube, now=None, now_ns=None):
    """One run; returns the number of events pushed."""
    now = now or dt.datetime.now(dt.timezone.utc)
    overlap = dt.timedelta(seconds=args.overlap)
    state, _, cm = kube.read()
    start, end = window(state, now, overlap, dt.timedelta(seconds=args.initial_lookback))
    with open(args.token_file, encoding='utf-8') as handle:
        token = json.load(handle)
    bearer = access_token(http, token)
    seen = state.get('seen', [])
    sent_keys, pushed = [], 0
    for application in args.applications:
        fresh = select_new(list_activities(http, bearer, application, start, end), seen)
        records = [r for a in fresh for r in flatten(a)]
        if records and not args.dry_run:
            push(http, args.loki_url, args.tenant, push_payload(application, records, now_ns or time.time_ns()))
        sent_keys += [event_key(a) for a in fresh]
        pushed += len(records)
        log('application done', application=application, activities=len(fresh), events=len(records))
    if not args.dry_run:
        kube.write(cm, next_state(state, sent_keys, start, end, overlap))
    log('run done', start=format_time(start), end=format_time(end), events=pushed, dry_run=args.dry_run)
    return pushed


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--token-file', default='/etc/workspace-audit/token.json')
    parser.add_argument('--loki-url', default='http://logging-loki.logging.svc:3100')
    parser.add_argument('--tenant', default='security')
    parser.add_argument('--namespace', default='workspace-audit')
    parser.add_argument('--state-configmap', default='workspace-audit-state')
    parser.add_argument('--applications', default='login,admin', type=lambda s: [a for a in s.split(',') if a])
    parser.add_argument('--overlap', default=600, type=int)
    parser.add_argument('--initial-lookback', default=3600, type=int)
    parser.add_argument('--dry-run', action='store_true', help='list and count, but push and save nothing')
    return parser.parse_args(argv)


def main(argv):
    args = parse_args(argv)
    http = Http()
    try:
        run(args, http, Kube(http, args.namespace, args.state_configmap))
    except (AuditError, OSError, KeyError, ValueError) as err:
        log('run failed', error=str(err))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
