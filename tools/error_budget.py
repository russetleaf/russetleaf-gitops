#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""Compute each SLO's remaining error budget over the last 28 days, for the
error-budget check on production pull requests (step 8.1).

The budget is computed from the raw counters, not from Sloth's recorded series, so it
is right from the day the rules are created and leaves out the windows listed in
docs/slos/exclusions.yaml (documented external incidents). The SLOs are read from
Sloth's specs (platform/sloth/specs), so the check and the alerts share one definition:
each SLO's errorQuery and totalQuery, with Sloth's `{{.window}}` set to 5m, are asked
of Prometheus' query_range API over the window at a 5-minute step; each point is the
per-second rate over the 5 minutes before it, so the counts are the rates times 300
seconds, and a point whose 5 minutes overlap an excluded window is left out of both.

    remaining = 1 - (errors / requests) / (1 - objective)

A budget is exhausted only below zero. Exit status: 0 when every budget is within its
SLO, 1 when one is exhausted, 2 when one has no data or the tool cannot read
Prometheus, the specs or the exclusions. Whether the error-budget check blocks a
promotion on 2 (fails closed) or lets it through is the step 8.1 spec's decision 5
(proposed in russetleaf-docs #657, pending); the tool only reports the status.

Where the tool runs, and so the Prometheus address it is given, is the step 8.1 spec's
decision 1, pending the operator: the address comes from --prometheus-url or the
PROMETHEUS_URL environment variable, set by whatever runs it.

Usage: tools/error_budget.py [--prometheus-url URL] [--specs DIR] [--exclusions FILE]
                             [--days N] [--now ISO-8601] [--format markdown|json]
"""
import argparse
import json
import math
import os
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml

STEP = 300
WINDOW = '5m'
DEFAULT_SPECS = Path('platform/sloth/specs')
DEFAULT_EXCLUSIONS = Path('docs/slos/exclusions.yaml')


class BudgetError(Exception):
    """A spec, an exclusion or Prometheus' answer that the tool cannot use."""


@dataclass
class Slo:
    id: str
    objective: float
    error_query: str
    total_query: str


@dataclass
class Exclusion:
    slo: str
    start: int
    end: int
    incident: str


@dataclass
class Budget:
    slo: Slo
    errors: float
    requests: float
    excluded_seconds: int

    @property
    def error_ratio(self):
        return self.errors / self.requests if self.requests > 0 else None

    @property
    def remaining(self):
        if self.requests <= 0:
            return None
        return 1 - self.error_ratio / (1 - self.slo.objective)

    @property
    def status(self):
        if self.remaining is None:
            return 'no-data'
        # Rounded, so a budget spent to exactly zero is not lost to float error.
        return 'exhausted' if round(self.remaining, 9) < 0 else 'ok'


def load_slos(specs_dir):
    """Every SLO in the Sloth Kubernetes specs in specs_dir, in file order."""
    slos = []
    for path in sorted(Path(specs_dir).glob('*.yaml')):
        for doc in yaml.safe_load_all(path.read_text()):
            if not doc or doc.get('kind') != 'PrometheusServiceLevel':
                continue
            service = doc['spec']['service']
            for entry in doc['spec']['slos']:
                slo_id = f"{service}-{entry['name']}"
                events = entry.get('sli', {}).get('events')
                if not events:
                    raise BudgetError(f'{path}: SLO {slo_id} has no events SLI (errorQuery and totalQuery);'
                                      ' only event SLIs can be counted from the raw counters')
                slos.append(Slo(
                    id=slo_id,
                    objective=float(entry['objective']) / 100,
                    error_query=events['errorQuery'].replace('{{.window}}', WINDOW).strip(),
                    total_query=events['totalQuery'].replace('{{.window}}', WINDOW).strip(),
                ))
    if not slos:
        raise BudgetError(f'no SLO specs found in {specs_dir}')
    return slos


def parse_utc(value, where):
    """A timestamp in ISO 8601 with an explicit UTC offset, as Unix seconds."""
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError as err:
        raise BudgetError(f'{where}: {value!r} is not an ISO 8601 time') from err
    if moment.tzinfo is None:
        raise BudgetError(f'{where}: {value!r} has no UTC offset (write it in UTC, ending in Z)')
    return int(moment.timestamp())


def load_exclusions(path):
    """The excluded windows in path (`exclusions:` list of slo, start, end, incident)."""
    data = yaml.safe_load(Path(path).read_text()) or {}
    windows = []
    for number, entry in enumerate(data.get('exclusions') or [], start=1):
        where = f'{path}: exclusion {number}'
        missing = [key for key in ('slo', 'start', 'end', 'incident') if not entry.get(key)]
        if missing:
            raise BudgetError(f"{where}: missing {', '.join(missing)}")
        start = parse_utc(entry['start'], where)
        end = parse_utc(entry['end'], where)
        if end <= start:
            raise BudgetError(f'{where}: its end is not after its start')
        windows.append(Exclusion(entry['slo'], start, end, entry['incident']))
    return windows


def fetch_json(url):
    """GET url and decode its JSON (the default http_get)."""
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310 - the address is the operator's
        return json.load(response)


def query_range(http_get, prometheus_url, query, start, end):
    """{timestamp: value} for one query, summed over the series it returns."""
    params = urllib.parse.urlencode({'query': query, 'start': start, 'end': end, 'step': STEP})
    answer = http_get(f"{prometheus_url.rstrip('/')}/api/v1/query_range?{params}")
    if answer.get('status') != 'success':
        raise BudgetError(f"Prometheus refused {query!r}: {answer.get('error', answer)}")
    points = {}
    for series in answer['data']['result']:
        for timestamp, value in series['values']:
            number = float(value)
            if math.isnan(number) or math.isinf(number):
                continue
            points[int(float(timestamp))] = points.get(int(float(timestamp)), 0.0) + number
    return points


def excluded(timestamp, windows):
    """Whether the step ending at timestamp overlaps one of windows."""
    return any(timestamp > w.start and timestamp - STEP < w.end for w in windows)


def compute(slo, prometheus_url, now, days, exclusions, http_get=fetch_json):
    """The SLO's budget over the `days` days that end at now (rounded down to the step)."""
    end = int(now.timestamp()) // STEP * STEP
    start = end - days * 86400 + STEP
    windows = [w for w in exclusions if w.slo == slo.id]
    errors = query_range(http_get, prometheus_url, slo.error_query, start, end)
    totals = query_range(http_get, prometheus_url, slo.total_query, start, end)
    error_count = request_count = 0.0
    skipped = 0
    for timestamp, rate in totals.items():
        if excluded(timestamp, windows):
            skipped += 1
            continue
        request_count += rate * STEP
        error_count += errors.get(timestamp, 0.0) * STEP
    return Budget(slo, error_count, request_count, skipped * STEP)


def iso(now):
    return now.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def percent(value, digits):
    return 'none' if value is None else f'{value * 100:.{digits}f}%'


def markdown(budgets, now, days):
    lines = [
        f'Error budgets over the last {days} days, read at {iso(now)}:',
        '',
        '| SLO | Objective | Error ratio | Budget remaining | Excluded | Status |',
        '|---|---|---|---|---|---|',
    ]
    for b in budgets:
        lines.append(f'| {b.slo.id} | {b.slo.objective * 100:g}% | {percent(b.error_ratio, 3)} '
                     f'| {percent(b.remaining, 1)} | {b.excluded_seconds // 60} min | {b.status} |')
    return '\n'.join(lines) + '\n'


def as_json(budgets, now, days):
    return json.dumps({
        'read_at': iso(now),
        'window_days': days,
        'slos': [{'id': b.slo.id, 'objective': b.slo.objective, 'error_ratio': b.error_ratio,
                  'remaining': b.remaining, 'excluded_seconds': b.excluded_seconds, 'status': b.status}
                 for b in budgets],
    }, indent=2) + '\n'


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--prometheus-url', help='Prometheus address (default: $PROMETHEUS_URL)')
    parser.add_argument('--specs', type=Path, default=DEFAULT_SPECS)
    parser.add_argument('--exclusions', type=Path, default=DEFAULT_EXCLUSIONS)
    parser.add_argument('--days', type=int, default=28)
    parser.add_argument('--now', help='the reading time in ISO 8601 UTC (default: now)')
    parser.add_argument('--format', choices=('markdown', 'json'), default='markdown')
    return parser.parse_args(argv)


def main(argv, http_get=fetch_json, out=sys.stdout, env=None):
    args = parse_args(argv)
    env = os.environ if env is None else env
    prometheus_url = args.prometheus_url or env.get('PROMETHEUS_URL')
    try:
        if not prometheus_url:
            raise BudgetError('no Prometheus address: pass --prometheus-url or set PROMETHEUS_URL')
        now = (datetime.fromtimestamp(parse_utc(args.now, '--now'), timezone.utc) if args.now
               else datetime.now(timezone.utc))
        slos = load_slos(args.specs)
        exclusions = load_exclusions(args.exclusions)
        budgets = [compute(slo, prometheus_url, now, args.days, exclusions, http_get) for slo in slos]
    except (BudgetError, OSError, KeyError, ValueError) as err:
        print(f'error_budget: {err}', file=sys.stderr)
        return 2
    out.write(as_json(budgets, now, args.days) if args.format == 'json' else markdown(budgets, now, args.days))
    statuses = {b.status for b in budgets}
    if 'exhausted' in statuses:
        return 1
    return 2 if 'no-data' in statuses else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
