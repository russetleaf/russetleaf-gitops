#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Test every detection against its sample log lines in a running Loki (step 7.15).

For each alert in platform/detections/generated/security-detections.yaml, the folder
platform/detections/tests/<Alert>/ holds match.log, lines that must make the alert fire,
and nomatch.log, lines that must not (blank lines and lines starting with # are skipped,
so an absence rule's match.log can hold only a comment). A rule without both files, or a
test folder without a rule, fails.

Each file's lines are pushed to Loki in a tenant of their own (so samples never mix),
with the stream labels the alert's selector requires and timestamps just before now
(Loki refuses lines older than reject_old_samples_max_age), and the alert's expression
is then run as an instant query: a non-empty result means the alert fires. With
--ruler-tenant, the tool also checks that Loki's ruler loaded every alert from the
generated file for that tenant, so the file is one Loki accepts.

CI starts Loki in a container with platform/detections/tests/loki.yaml (the ci.yml job
detections). Locally, the same:
  docker run --rm -d --name rl-detections-loki -p 3100:3100 \\
    -v "$PWD/platform/detections/tests/loki.yaml:/etc/loki/config.yaml:ro" \\
    -v "$PWD/platform/detections/generated/security-detections.yaml:/etc/loki/rules/security/security-detections.yaml:ro" \\
    grafana/loki:<tag> -config.file=/etc/loki/config.yaml

Usage: tools/test_detections.py [--loki-url http://localhost:3100] [--root platform/detections]
                                [--ruler-tenant security]
"""
import argparse
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml

GENERATED = Path('generated') / 'security-detections.yaml'
SELECTOR = re.compile(r'\{([^{}]*)\}')
MATCHER = re.compile(r'(\w+)\s*(=~|!~|!=|=)\s*(?:`([^`]*)`|"((?:[^"\\]|\\.)*)")')
AGE = re.compile(r'(\d+)([smh])')
READY_TIMEOUT = 120


def stream_labels(expr):
    """The labels a stream needs to pass the expression's first selector (its equality matchers)."""
    found = SELECTOR.search(expr)
    if not found:
        raise ValueError(f'no stream selector in {expr!r}')
    labels = {}
    for name, op, raw, quoted in MATCHER.findall(found.group(1)):
        if op == '=':
            labels[name] = raw if raw or not quoted else quoted
    return labels


def read_samples(path):
    return [line for line in path.read_text().splitlines() if line.strip() and not line.startswith('#')]


def parse_sample(line):
    """A sample line's age in seconds, extra stream labels and text.

    A line may start with `@{"age": "30m", "labels": {"node": "a"}} `: the line is then
    pushed that long before now (s, m or h), in a stream with those labels added to the
    selector's, so a rule over several streams or a time window (an absence per node)
    can be tested. Other lines are pushed just before now, in the selector's stream.
    """
    if not line.startswith('@{'):
        return 0, {}, line
    meta, end = json.JSONDecoder().raw_decode(line[1:])
    unknown = set(meta) - {'age', 'labels'}
    if unknown:
        raise ValueError(f'unknown sample keys {sorted(unknown)} in {line!r}')
    age = AGE.fullmatch(str(meta.get('age', '0s')))
    if not age:
        raise ValueError(f'bad sample age in {line!r}')
    seconds = int(age.group(1)) * {'s': 1, 'm': 60, 'h': 3600}[age.group(2)]
    return seconds, dict(meta.get('labels', {})), line[1 + end:].lstrip()


def push_payload(labels, lines, now_ns):
    """A push request: each line a millisecond apart, 30 seconds plus its age before now."""
    streams = {}
    for i, raw in enumerate(lines):
        age, extra, text = parse_sample(raw)
        stamp = now_ns - 30_000_000_000 - age * 1_000_000_000 - (len(lines) - i) * 1_000_000
        stream = {**labels, **extra}
        streams.setdefault(tuple(sorted(stream.items())), (stream, []))[1].append([stamp, text])
    return {'streams': [{'stream': stream, 'values': [[str(t), text] for t, text in sorted(values)]}
                        for stream, values in streams.values()]}


def fires(response):
    if response.get('status') != 'success':
        raise RuntimeError(f'query failed: {response.get("error", response)}')
    return bool(response['data']['result'])


def tenant(alert, kind, run_id):
    return f'{alert.lower()}-{kind}-{run_id}'


def check_folders(alerts, tests):
    errors = []
    for alert in alerts:
        for name in ('match.log', 'nomatch.log'):
            if not (tests / alert / name).is_file():
                errors.append(f'{alert}: tests/{alert}/{name} is missing')
    for folder in sorted(p for p in tests.iterdir() if p.is_dir()):
        if folder.name not in alerts:
            errors.append(f'{folder.name}: a test folder with no rule')
    return errors


class Loki:
    def __init__(self, url):
        self.url = url.rstrip('/')

    def request(self, path, org, data=None, params=None):
        address = self.url + path + ('?' + urllib.parse.urlencode(params) if params else '')
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(address, data=body, headers={'X-Scope-OrgID': org})
        if body is not None:
            req.add_header('Content-Type', 'application/json')
        with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (a URL the operator gives)
            return resp.read().decode()

    def wait_ready(self):
        deadline = time.monotonic() + READY_TIMEOUT
        while True:
            try:
                with urllib.request.urlopen(self.url + '/ready', timeout=5) as resp:  # noqa: S310
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, ConnectionError):
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f'Loki at {self.url} not ready after {READY_TIMEOUT} seconds')
            time.sleep(2)

    def push(self, org, payload):
        if payload['streams']:
            self.request('/loki/api/v1/push', org, data=payload)

    def query(self, org, expr, now_ns):
        return json.loads(self.request('/loki/api/v1/query', org, params={'query': expr, 'time': str(now_ns)}))

    def ruler_alerts(self, org):
        deadline = time.monotonic() + READY_TIMEOUT
        while True:
            try:
                groups = yaml.safe_load(self.request('/loki/api/v1/rules', org)) or {}
            except urllib.error.HTTPError:
                groups = {}
            names = {r.get('alert') for gs in groups.values() for g in gs for r in g.get('rules', [])}
            if names or time.monotonic() > deadline:
                return names
            time.sleep(2)


def run(loki, rules, tests, run_id):
    failures = []
    for rule in rules:
        alert, expr = rule['alert'], rule['expr']
        for kind, expected in (('match', True), ('nomatch', False)):
            org = tenant(alert, kind, run_id)
            lines = read_samples(tests / alert / f'{kind}.log')
            loki.push(org, push_payload(stream_labels(expr), lines, time.time_ns()))
            result = fires(loki.query(org, expr, time.time_ns()))
            status = 'ok' if result == expected else 'FAIL'
            print(f'{status:4} {alert} {kind}.log ({len(lines)} lines): {"fires" if result else "silent"}')
            if result != expected:
                failures.append(f'{alert}: {kind}.log {"fired" if result else "did not fire"}')
    return failures


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--loki-url', default='http://localhost:3100')
    parser.add_argument('--root', default='platform/detections', type=Path)
    parser.add_argument('--ruler-tenant')
    args = parser.parse_args(argv)
    rules = yaml.safe_load((args.root / GENERATED).read_text())['groups'][0]['rules']
    tests = args.root / 'tests'
    errors = check_folders([r['alert'] for r in rules], tests)
    if errors:
        for error in errors:
            print(f'error: {error}', file=sys.stderr)
        return 1
    loki = Loki(args.loki_url)
    loki.wait_ready()
    failures = run(loki, rules, tests, secrets.token_hex(4))
    if args.ruler_tenant:
        loaded = loki.ruler_alerts(args.ruler_tenant)
        for rule in rules:
            if rule['alert'] not in loaded:
                failures.append(f'{rule["alert"]}: not loaded by the ruler for the tenant {args.ruler_tenant}')
    for failure in failures:
        print(f'error: {failure}', file=sys.stderr)
    print(f'{len(rules)} rules, {len(failures)} failure(s)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
