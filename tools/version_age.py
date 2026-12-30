#!/usr/bin/env python3
# This program is licensed under the terms of the GNU General Public License v3.0.
"""The version-age report (step 7.6): which components reach the end of support soon.

PENDING (the step 7.6 spec's decision 1, the operator's: Git or the cluster): this
reads the versions declared in Git, option A, while the brief recommends option B, the
running versions on a self-hosted runner in the cluster; option B would replace this
reading.

Reads the versions this repository declares (image tags, and charts' versions mapped to
their applications' versions with `helm show`), looks up each one's end of support in
the endoflife.date API v1 (`eolFrom`, with `eoasFrom` beside it), and works out Talos's
from its GitHub releases and Sidero Labs' support matrix, since endoflife.date has no
Talos entry. It prints the report on standard output.

Talos's and Kubernetes's versions come in as arguments, because where they are read
from (Git or the cluster) waits on the spec's decision 1; how the report reaches
`#rl-deploys` waits on decision 2, so this tool only prints it.

A product it cannot read fails the run (exit status 1) rather than printing a short
list. With --first-week-guard, it exits at once, with status 0, after the 7th of the
month, so a Monday schedule runs on the first Monday only.

Usage: tools/version_age.py --talos-version V --kubernetes-version V [--threshold-days N]
                            [--gitops-root DIR] [--today YYYY-MM-DD] [--first-week-guard]
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml

# PENDING (the step 7.6 spec's "Decision 3 of 3", the operator's): whether endoflife.date
# is accepted as a supplier, and at which criticality; its row in the supplier register
# is marked pending until it is answered, and an answer against it replaces this source.
EOL_API = 'https://endoflife.date/api/v1/products/'
TALOS_RELEASES = 'https://api.github.com/repos/siderolabs/talos/releases?per_page=100'
TALOS_MATRIX = 'https://docs.siderolabs.com/talos/v{minor}/getting-started/support-matrix'

# The next Talos minor's expected release, which ends the running minor's community
# support, from the support matrix of the version named (one page per Talos version).
# Checked by hand when the running minor changes; a running minor missing here fails.
TALOS_EXPECTED = {
    (1, 14): (datetime.date(2026, 12, 23), '1.15'),
    (1, 15): (datetime.date(2027, 4, 27), '1.15'),
}

# Components whose version is an image tag: (name, file, image repository or values
# key, endoflife.date product).
IMAGES = [
    ('MariaDB', 'platform/mariadb/base/mariadb.yaml', 'docker.io/library/mariadb', 'mariadb'),
    ('Valkey', 'platform/valkey/overlays/onprem/values.yaml', 'image.tag', 'valkey'),
]
# Charts whose version is the application's version.
SAME_VERSION_CHARTS = {'cilium': ('Cilium', 'cilium'), 'cert-manager': ('cert-manager', 'cert-manager')}
# Charts whose application version is the chart's appVersion.
APP_VERSION_CHARTS = {'argo-cd': ('Argo CD', 'argo-cd')}
# Charts read by their own code below, or covered by an image above.
OTHER_COVERED = {'kube-prometheus-stack', 'valkey'}
MONITORING_VALUES = 'platform/monitoring/overlays/onprem/values.yaml'
USER_AGENT = 'russetleaf-version-age'


class SourceError(Exception):
    """A version or an end-of-life date that cannot be read."""


@dataclass
class Component:
    name: str
    version: str
    product: str


@dataclass
class Entry:
    name: str
    version: str
    eol: datetime.date | None
    eoas: datetime.date | None
    days_left: int | None
    source: str
    note: str = ''


def in_first_week(day):
    """True on the 1st to the 7th of the month, when a Monday is the first Monday."""
    return day.day <= 7


def image_tag(ref):
    """The tag of an image reference, without its registry, repository or digest."""
    name = ref.split('@', 1)[0]
    last = name.rsplit('/', 1)[-1]
    if ':' in last:
        return last.split(':', 1)[1]
    if '/' not in name and re.match(r'^v?\d', name):
        return name  # a bare tag, as in a chart's `image.tag` value
    raise SourceError(f'no tag in image reference {ref}')


def image_in_manifest(text, repository):
    """The tag of the first `image:` line for the repository in a manifest."""
    pattern = re.compile(rf'^\s*image:\s*["\']?{re.escape(repository)}:(\S+?)["\']?\s*$', re.M)
    match = pattern.search(text)
    if not match:
        raise SourceError(f'no image {repository} found')
    return image_tag(match.group(1))


def lookup(data, dotted):
    """The value at a dotted key in nested dictionaries, or None."""
    for key in dotted.split('.'):
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def app_version(chart_text):
    """A chart's appVersion, from `helm show chart`."""
    version = (yaml.safe_load(chart_text) or {}).get('appVersion')
    if not version:
        raise SourceError('chart has no appVersion')
    return str(version)


def dependency(chart_text, name):
    """A chart dependency's (version, repository), from `helm show chart`."""
    for dep in (yaml.safe_load(chart_text) or {}).get('dependencies') or []:
        if dep.get('name') == name:
            return str(dep['version']), dep.get('repository', '')
    raise SourceError(f'chart has no dependency {name}')


def prometheus_tag(chart_values_text, overrides):
    """Prometheus's image tag: the repository's override, else the chart's default."""
    key = 'prometheus.prometheusSpec.image.tag'
    tag = lookup(overrides, key) or lookup(yaml.safe_load(chart_values_text), key)
    if not tag:
        raise SourceError(f'no {key} in the chart values')
    return str(tag)


def helm_show_command(what, repo, chart, version):
    """`helm show chart|values` for a chart in an HTTP or an OCI repository.

    An Application's OCI repoURL has no scheme; a chart dependency's has `oci://`.
    """
    repo = repo.removeprefix('oci://')
    if '://' in repo:
        reference = [chart, '--repo', repo]
    else:
        reference = [f'oci://{repo}/{chart}']
    return ['helm', 'show', what, *reference, '--version', str(version)]


def run_helm(command):
    """Run a helm command and return its output; a failure is a SourceError."""
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise SourceError(f"{' '.join(command)}: {result.stderr.strip()}")
    return result.stdout


def chart_sources(root):
    """(chart, repoURL, version) for every Helm chart source of the Applications."""
    charts = []
    for path in sorted((root / 'bootstrap/onprem').glob('*.yaml')):
        for doc in yaml.safe_load_all(path.read_text()):
            if not doc or doc.get('kind') != 'Application':
                continue
            spec = doc.get('spec', {})
            for source in spec.get('sources') or [spec.get('source') or {}]:
                if 'chart' in source:
                    charts.append((source['chart'], source['repoURL'], str(source['targetRevision'])))
    return charts


def collect_gitops(root, helm=run_helm):
    """The components this repository declares, and the charts with no end-of-life source."""
    root = Path(root)
    components = []
    for name, file, where, product in IMAGES:
        text = (root / file).read_text()
        if where.startswith('image.'):
            tag = lookup(yaml.safe_load(text), where)
            if not tag:
                raise SourceError(f'{file}: no {where}')
            version = image_tag(str(tag))
        else:
            version = image_in_manifest(text, where)
        components.append(Component(name, version, product))

    charts = {chart: (repo, version) for chart, repo, version in chart_sources(root)}
    needed = set(SAME_VERSION_CHARTS) | set(APP_VERSION_CHARTS) | {'kube-prometheus-stack'}
    missing = sorted(needed - set(charts))
    if missing:
        raise SourceError(f"no Application uses the chart(s) {', '.join(missing)}")

    for chart, (name, product) in SAME_VERSION_CHARTS.items():
        components.append(Component(name, charts[chart][1], product))
    for chart, (name, product) in APP_VERSION_CHARTS.items():
        repo, version = charts[chart]
        components.append(Component(name, app_version(helm(helm_show_command('chart', repo, chart, version))), product))

    repo, version = charts['kube-prometheus-stack']
    overrides_path = root / MONITORING_VALUES
    overrides = yaml.safe_load(overrides_path.read_text()) if overrides_path.exists() else {}
    values = helm(helm_show_command('values', repo, 'kube-prometheus-stack', version))
    components.append(Component('Prometheus', prometheus_tag(values, overrides or {}), 'prometheus'))
    stack = helm(helm_show_command('chart', repo, 'kube-prometheus-stack', version))
    grafana_version, grafana_repo = dependency(stack, 'grafana')
    grafana = helm(helm_show_command('chart', grafana_repo, 'grafana', grafana_version))
    components.append(Component('Grafana', app_version(grafana), 'grafana'))

    covered = needed | OTHER_COVERED
    uncovered = sorted((chart, version) for chart, (_, version) in charts.items() if chart not in covered)
    return components, uncovered


def parse_version(version):
    """A version's numeric parts, without a leading `v` or any suffix: v1.36.8 -> (1, 36, 8)."""
    match = re.match(r'^v?(\d+(?:\.\d+)*)', version.strip())
    if not match:
        raise SourceError(f'not a version: {version}')
    return tuple(int(part) for part in match.group(1).split('.'))


def releases_of(payload, product):
    """The release cycles of an endoflife.date v1 product response."""
    releases = (payload.get('result') or {}).get('releases') if isinstance(payload, dict) else None
    if not isinstance(releases, list):
        raise SourceError(f'endoflife.date {product}: no result.releases in the response')
    return releases


def find_release(releases, version):
    """The release cycle a version belongs to: its major.minor, else its major."""
    parts = parse_version(version)
    names = {str(r.get('name')): r for r in releases}
    for size in (2, 1):
        if len(parts) >= size:
            key = '.'.join(str(p) for p in parts[:size])
            if key in names:
                return names[key]
    raise SourceError(f'no release cycle for version {version}')


def to_date(value):
    return datetime.date.fromisoformat(value) if value else None


def eol_entry(name, version, product, payload, today):
    """The report entry of a component from its endoflife.date response."""
    release = find_release(releases_of(payload, product), version)
    eol = to_date(release.get('eolFrom'))
    return Entry(name, version, eol, to_date(release.get('eoasFrom')),
                 (eol - today).days if eol else None,
                 f"endoflife.date {product} {release['name']}")


def talos_minors(releases):
    """Each released Talos minor and the date its x.y.0 (or first listed release) came out."""
    minors = {}
    for release in releases:
        if release.get('draft') or release.get('prerelease') or not release.get('published_at'):
            continue
        parts = parse_version(release['tag_name'])
        minor = parts[:2]
        published = datetime.date.fromisoformat(release['published_at'][:10])
        if minor not in minors or published < minors[minor]:
            minors[minor] = published
    if not minors:
        raise SourceError('no released Talos version in the GitHub releases')
    return minors


def newest_talos_minor(releases):
    """The highest released Talos minor and the date it came out."""
    minors = talos_minors(releases)
    newest = max(minors)
    return newest, minors[newest]


def talos_entry(version, releases, today):
    """Talos's entry: past community support once a newer minor is out, else the expected date.

    A minor's community support ends at the next minor's release, so a version two or
    more minors behind takes the release date of the minor right after it.
    """
    running = parse_version(version)[:2]
    minors = talos_minors(releases)
    newer = sorted(minor for minor in minors if minor > running)
    if newer:
        successor = (running[0], running[1] + 1)
        if successor not in minors:
            successor = newer[0]
        released = minors[successor]
        label = '.'.join(map(str, successor))
        return Entry('Talos', version, released, None, (released - today).days,
                     'GitHub releases of siderolabs/talos',
                     note=f'community support ended with the {label}.0 release')
    if running not in TALOS_EXPECTED:
        raise SourceError(f'no expected end of support for Talos {running[0]}.{running[1]}: '
                          'add it to TALOS_EXPECTED from the support matrix')
    expected, page = TALOS_EXPECTED[running]
    nxt = f'{running[0]}.{running[1] + 1}'
    return Entry('Talos', version, expected, None, (expected - today).days,
                 TALOS_MATRIX.format(minor=page),
                 note=f'expected, at the {nxt}.0 release')


def fetch_json(url):
    """GET a JSON document over HTTPS."""
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT,
                                                   'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (fixed HTTPS URLs)
            return json.load(response)
    except (OSError, ValueError) as error:
        raise SourceError(f'{url}: {error}') from error


def build_entries(components, talos_version, fetch, today):
    """Talos's entry, then one per component, from the sources."""
    entries = [talos_entry(talos_version, fetch(TALOS_RELEASES), today)]
    for component in components:
        payload = fetch(EOL_API + component.product)
        entries.append(eol_entry(component.name, component.version, component.product, payload, today))
    return entries


def describe(entry):
    if entry.days_left < 0:
        when = f'ended {-entry.days_left} days ago'
    else:
        when = f'{entry.days_left} days left'
    line = f'- {entry.name} {entry.version}: end of support {entry.eol.isoformat()}, {when}'
    if entry.note:
        line += f' ({entry.note})'
    if entry.eoas:
        line += f'; active support until {entry.eoas.isoformat()}'
    return f'{line} [{entry.source}]'


def report(entries, uncovered, threshold, today):
    """The report's text: within the threshold, then no date yet, then no source."""
    lines = [f'Version-age report, {today.isoformat()}, threshold {threshold} days']
    due = sorted((e for e in entries if e.days_left is not None and e.days_left <= threshold),
                 key=lambda e: e.days_left)
    if due:
        lines.append(f'Within {threshold} days:')
        lines += [describe(e) for e in due]
    else:
        lines.append(f'No component reaches the end of its support within {threshold} days.')
    undated = [e for e in entries if e.eol is None]
    if undated:
        lines.append('No date yet:')
        lines += [f'- {e.name} {e.version} [{e.source}]' for e in undated]
    if uncovered:
        lines.append('No end-of-life source:')
        lines += [f'- {chart} {version}' for chart, version in uncovered]
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--talos-version')
    parser.add_argument('--kubernetes-version')
    parser.add_argument('--threshold-days', type=int, default=90)
    parser.add_argument('--gitops-root', default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument('--today', type=datetime.date.fromisoformat,
                        default=datetime.datetime.now(datetime.UTC).date())
    parser.add_argument('--first-week-guard', action='store_true',
                        help='exit at once after the 7th of the month')
    args = parser.parse_args(argv)
    if args.first_week_guard and not in_first_week(args.today):
        print(f'{args.today.isoformat()} is after the 7th: not the first Monday, nothing to do')
        return 0
    if not args.talos_version or not args.kubernetes_version:
        parser.error('--talos-version and --kubernetes-version are required')
    try:
        components, uncovered = collect_gitops(Path(args.gitops_root))
        components.insert(0, Component('Kubernetes', args.kubernetes_version, 'kubernetes'))
        entries = build_entries(components, args.talos_version, fetch_json, args.today)
    except (SourceError, OSError, yaml.YAMLError) as error:
        print(f'version_age: {error}', file=sys.stderr)
        return 1
    print(report(entries, uncovered, args.threshold_days, args.today))
    return 0


if __name__ == '__main__':
    sys.exit(main())
