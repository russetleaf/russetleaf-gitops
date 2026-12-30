# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/version_age.py: the sources, the lookups, the guard and the report.

Every network call and every `helm` run is replaced by a fixture from
fixtures/version_age/; nothing leaves the machine.
"""
import datetime
import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import version_age as va  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'version_age'
TODAY = datetime.date(2026, 12, 29)


def fixture(name):
    return (FIXTURES / name).read_text()


def fixture_json(name):
    return json.loads(fixture(name))


class FirstMondayGuard(unittest.TestCase):
    def test_runs_on_days_one_to_seven(self):
        self.assertTrue(va.in_first_week(datetime.date(2027, 1, 4)))
        self.assertTrue(va.in_first_week(datetime.date(2027, 2, 1)))
        self.assertTrue(va.in_first_week(datetime.date(2027, 3, 7)))

    def test_skips_later_days(self):
        self.assertFalse(va.in_first_week(datetime.date(2027, 1, 11)))
        self.assertFalse(va.in_first_week(datetime.date(2027, 3, 8)))

    def test_cli_guard_exits_quietly_after_day_seven(self):
        self.assertEqual(va.main(['--first-week-guard', '--today', '2027-01-11']), 0)


class ImageVersion(unittest.TestCase):
    def test_strips_registry_and_digest(self):
        ref = 'docker.io/library/mariadb:11.4.14@sha256:' + 'a' * 64
        self.assertEqual(va.image_tag(ref), '11.4.14')

    def test_registry_with_port(self):
        self.assertEqual(va.image_tag('registry.local:5000/valkey/valkey:9.2.2'), '9.2.2')

    def test_tag_with_digest_only(self):
        self.assertEqual(va.image_tag('9.2.2@sha256:' + 'b' * 64), '9.2.2')

    def test_no_tag_is_an_error(self):
        with self.assertRaises(va.SourceError):
            va.image_tag('docker.io/library/mariadb@sha256:' + 'a' * 64)

    def test_finds_the_image_in_a_manifest(self):
        text = textwrap.dedent("""\
            spec:
              # renovate: datasource=docker depName=docker.io/library/mariadb
              image: docker.io/library/mariadb:11.4.14@sha256:abc
              metrics:
                image: quay.io/prometheus/mysqld-exporter:v0.21.0@sha256:def
            """)
        self.assertEqual(va.image_in_manifest(text, 'docker.io/library/mariadb'), '11.4.14')

    def test_missing_image_is_an_error(self):
        with self.assertRaises(va.SourceError):
            va.image_in_manifest('spec: {}\n', 'docker.io/library/mariadb')


class ChartMetadata(unittest.TestCase):
    def test_app_version(self):
        self.assertEqual(va.app_version(fixture('argo-cd-chart.yaml')), 'v3.4.2')

    def test_dependency(self):
        self.assertEqual(
            va.dependency(fixture('kube-prometheus-stack-chart.yaml'), 'grafana'),
            ('11.4.2', 'https://grafana-community.github.io/helm-charts'))

    def test_missing_dependency_is_an_error(self):
        with self.assertRaises(va.SourceError):
            va.dependency(fixture('kube-prometheus-stack-chart.yaml'), 'loki')

    def test_prometheus_tag_from_chart_values(self):
        self.assertEqual(va.prometheus_tag(fixture('kube-prometheus-stack-values.yaml'), {}),
                         'v3.9.1')

    def test_prometheus_tag_override_wins(self):
        overrides = {'prometheus': {'prometheusSpec': {'image': {'tag': 'v3.10.0'}}}}
        self.assertEqual(
            va.prometheus_tag(fixture('kube-prometheus-stack-values.yaml'), overrides), 'v3.10.0')

    def test_prometheus_sha_only_override_keeps_chart_tag(self):
        overrides = {'prometheus': {'prometheusSpec': {'image': {'sha': 'abc'}}}}
        self.assertEqual(
            va.prometheus_tag(fixture('kube-prometheus-stack-values.yaml'), overrides), 'v3.9.1')


class HelmCommands(unittest.TestCase):
    def test_http_repository(self):
        self.assertEqual(
            va.helm_show_command('chart', 'https://argoproj.github.io/argo-helm', 'argo-cd',
                                 '10.20.12'),
            ['helm', 'show', 'chart', 'argo-cd', '--repo', 'https://argoproj.github.io/argo-helm',
             '--version', '10.20.12'])

    def test_oci_repository(self):
        self.assertEqual(
            va.helm_show_command('values', 'ghcr.io/mariadb-operator/charts', 'mariadb-operator',
                                 '26.10.2'),
            ['helm', 'show', 'values', 'oci://ghcr.io/mariadb-operator/charts/mariadb-operator',
             '--version', '26.10.2'])

    def test_oci_dependency_repository_with_scheme(self):
        self.assertEqual(
            va.helm_show_command('chart', 'oci://ghcr.io/grafana-community/helm-charts', 'grafana',
                                 '15.4.0'),
            ['helm', 'show', 'chart', 'oci://ghcr.io/grafana-community/helm-charts/grafana',
             '--version', '15.4.0'])


class Cycles(unittest.TestCase):
    def setUp(self):
        self.releases = fixture_json('eol-kubernetes.json')['result']['releases']

    def test_matches_major_minor(self):
        self.assertEqual(va.find_release(self.releases, '1.36.8')['name'], '1.36')

    def test_leading_v_is_ignored(self):
        self.assertEqual(va.find_release(self.releases, 'v1.35.2')['name'], '1.35')

    def test_falls_back_to_major(self):
        releases = [{'name': '12', 'eolFrom': None}, {'name': '11', 'eolFrom': '2026-01-01'}]
        self.assertEqual(va.find_release(releases, '11.4.2')['name'], '11')

    def test_unknown_cycle_is_an_error(self):
        with self.assertRaises(va.SourceError):
            va.find_release(self.releases, '1.20.0')

    def test_response_without_releases_is_an_error(self):
        with self.assertRaises(va.SourceError):
            va.releases_of({'result': {'name': 'kubernetes'}}, 'kubernetes')


class EndOfLife(unittest.TestCase):
    def setUp(self):
        self.payload = fixture_json('eol-kubernetes.json')

    def entry(self, version):
        return va.eol_entry('Kubernetes', version, 'kubernetes', self.payload, TODAY)

    def test_with_a_date(self):
        entry = self.entry('1.36.8')
        self.assertEqual(entry.eol, datetime.date(2027, 2, 28))
        self.assertEqual(entry.eoas, datetime.date(2027, 6, 28))
        self.assertEqual(entry.days_left, 61)
        self.assertEqual(entry.source, 'endoflife.date kubernetes 1.36')

    def test_null_means_no_date_yet(self):
        entry = self.entry('1.37.0')
        self.assertIsNone(entry.eol)
        self.assertIsNone(entry.days_left)


class Talos(unittest.TestCase):
    def setUp(self):
        self.releases = fixture_json('talos-releases.json')

    def test_newest_minor_skips_drafts_and_prereleases(self):
        # v1.14.9 was published last, but 1.15 is the newest minor; 1.16 and 1.17
        # are a pre-release and a draft.
        self.assertEqual(va.newest_talos_minor(self.releases), ((1, 15), datetime.date(2026, 12, 23)))

    def test_semantic_order_not_text_order(self):
        releases = [{'tag_name': 'v1.9.0', 'draft': False, 'prerelease': False,
                     'published_at': '2026-01-01T00:00:00Z'},
                    {'tag_name': 'v1.10.0', 'draft': False, 'prerelease': False,
                     'published_at': '2026-02-01T00:00:00Z'}]
        self.assertEqual(va.newest_talos_minor(releases)[0], (1, 10))

    def test_past_support_when_a_newer_minor_is_out(self):
        entry = va.talos_entry('v1.14.8', self.releases, TODAY)
        self.assertEqual(entry.eol, datetime.date(2026, 12, 23))
        self.assertEqual(entry.days_left, -6)
        self.assertIn('1.15.0', entry.note)

    def test_two_minors_behind_uses_the_next_minors_release(self):
        # Support for 1.13 ended when 1.14 came out (its first release in the list is
        # v1.14.8, 2026-12-01), not when 1.15 did.
        entry = va.talos_entry('v1.13.5', self.releases, TODAY)
        self.assertEqual(entry.eol, datetime.date(2026, 12, 1))
        self.assertEqual(entry.days_left, -28)
        self.assertIn('1.14.0', entry.note)

    def test_running_newest_minor_uses_the_expected_date(self):
        entry = va.talos_entry('v1.15.1', self.releases, TODAY)
        self.assertEqual(entry.eol, datetime.date(2027, 4, 27))
        self.assertIn('expected', entry.note)
        self.assertIn('v1.15', entry.source)

    def test_running_minor_without_an_expected_date_is_an_error(self):
        releases = [{'tag_name': 'v1.99.0', 'draft': False, 'prerelease': False,
                     'published_at': '2027-01-01T00:00:00Z'}]
        with self.assertRaises(va.SourceError):
            va.talos_entry('v1.99.0', releases, TODAY)


class Report(unittest.TestCase):
    def test_lists_within_threshold_no_date_and_no_source(self):
        entries = [
            va.Entry('Kubernetes', '1.36.8', datetime.date(2027, 2, 28), None, 61,
                     'endoflife.date kubernetes 1.36'),
            va.Entry('Cilium', '1.20.5', datetime.date(2027, 9, 1), None, 246,
                     'endoflife.date cilium 1.20'),
            va.Entry('Valkey', '9.2.2', None, None, None, 'endoflife.date valkey 9.2'),
        ]
        text = va.report(entries, [('external-secrets', '2.15.0')], 90, TODAY)
        lines = text.splitlines()
        self.assertIn('Kubernetes 1.36.8: end of support 2027-02-28, 61 days left', text)
        self.assertNotIn('Cilium 1.20.5', text)
        self.assertIn('Valkey 9.2.2', text.split('No date yet')[1])
        self.assertIn('external-secrets 2.15.0', text.split('No end-of-life source')[1])
        self.assertTrue(lines[0].startswith('Version-age report, 2026-12-29'))

    def test_past_dates_say_so(self):
        entry = va.Entry('Talos', 'v1.14.8', datetime.date(2026, 12, 23), None, -6,
                         'Sidero Labs support matrix', note='community support ended with 1.15.0')
        text = va.report([entry], [], 90, TODAY)
        self.assertIn('ended 6 days ago', text)
        self.assertIn('community support ended with 1.15.0', text)

    def test_nothing_within_threshold_says_so(self):
        entry = va.Entry('Cilium', '1.20.5', datetime.date(2027, 9, 1), None, 246,
                         'endoflife.date cilium 1.20')
        text = va.report([entry], [], 90, TODAY)
        self.assertIn('No component reaches the end of its support within 90 days.', text)

    def test_large_threshold_lists_every_dated_component(self):
        entry = va.Entry('Cilium', '1.20.5', datetime.date(2027, 9, 1), None, 246,
                         'endoflife.date cilium 1.20')
        self.assertIn('Cilium 1.20.5: end of support 2027-09-01, 246 days left',
                      va.report([entry], [], 3650, TODAY))


GITOPS_FILES = {
    'bootstrap/onprem/cilium.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: cilium}
        spec:
          sources:
            - {repoURL: https://helm.cilium.io, chart: cilium, targetRevision: 1.20.5}
            - {repoURL: https://github.com/russetleaf/russetleaf-gitops.git, ref: values}
        """,
    'bootstrap/onprem/cert-manager.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: cert-manager}
        spec:
          sources:
            - {repoURL: quay.io/jetstack/charts, chart: cert-manager, targetRevision: v1.21.3}
        """,
    'bootstrap/onprem/argocd.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: argocd}
        spec:
          sources:
            - {repoURL: https://argoproj.github.io/argo-helm, chart: argo-cd, targetRevision: 10.20.12}
        """,
    'bootstrap/onprem/monitoring.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: monitoring}
        spec:
          sources:
            - repoURL: https://prometheus-community.github.io/helm-charts
              chart: kube-prometheus-stack
              targetRevision: 96.7.0
            - repoURL: https://prometheus-community.github.io/helm-charts
              chart: prometheus-blackbox-exporter
              targetRevision: 12.1.1
        """,
    'bootstrap/onprem/valkey.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: valkey}
        spec:
          sources:
            - {repoURL: https://valkey.io/valkey-helm/, chart: valkey, targetRevision: 1.1.1}
        """,
    'bootstrap/onprem/external-secrets.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: external-secrets}
        spec:
          source: {repoURL: https://charts.external-secrets.io, chart: external-secrets, targetRevision: 2.15.0}
        """,
    'bootstrap/onprem/root.yaml': """\
        apiVersion: argoproj.io/v1alpha1
        kind: Application
        metadata: {name: root}
        spec:
          source: {repoURL: https://github.com/russetleaf/russetleaf-gitops.git, path: bootstrap/onprem}
        """,
    'platform/mariadb/base/mariadb.yaml': """\
        kind: MariaDB
        spec:
          image: docker.io/library/mariadb:11.4.14@sha256:abc
        """,
    'platform/valkey/overlays/onprem/values.yaml': """\
        image:
          registry: docker.io
          repository: valkey/valkey
          tag: "9.2.2@sha256:def"
        """,
    'platform/monitoring/overlays/onprem/values.yaml': """\
        prometheus:
          prometheusSpec:
            image:
              sha: 733d
        """,
}


class FakeHelm:
    """Answers `helm show` from the fixtures and records each command."""

    ANSWERS = {
        ('chart', 'argo-cd'): 'argo-cd-chart.yaml',
        ('chart', 'kube-prometheus-stack'): 'kube-prometheus-stack-chart.yaml',
        ('values', 'kube-prometheus-stack'): 'kube-prometheus-stack-values.yaml',
        ('chart', 'grafana'): 'grafana-chart.yaml',
    }

    def __init__(self):
        self.commands = []

    def __call__(self, command):
        self.commands.append(command)
        return fixture(self.ANSWERS[(command[2], command[3].rsplit('/', 1)[-1])])


class Collect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name, text in GITOPS_FILES.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text))

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_every_component_from_the_repository(self):
        helm = FakeHelm()
        components, uncovered = va.collect_gitops(self.root, helm)
        self.assertEqual({c.name: c.version for c in components}, {
            'MariaDB': '11.4.14',
            'Valkey': '9.2.2',
            'Cilium': '1.20.5',
            'Argo CD': 'v3.4.2',
            'cert-manager': 'v1.21.3',
            'Prometheus': 'v3.9.1',
            'Grafana': '12.3.1',
        })
        self.assertEqual(uncovered, [('external-secrets', '2.15.0'),
                                     ('prometheus-blackbox-exporter', '12.1.1')])
        self.assertIn(['helm', 'show', 'chart', 'grafana', '--repo',
                       'https://grafana-community.github.io/helm-charts', '--version', '11.4.2'],
                      helm.commands)

    def test_missing_chart_is_an_error(self):
        (self.root / 'bootstrap/onprem/cilium.yaml').unlink()
        with self.assertRaises(va.SourceError):
            va.collect_gitops(self.root, FakeHelm())


class EndToEnd(unittest.TestCase):
    def test_build_entries_looks_up_each_product(self):
        components = [va.Component('Kubernetes', '1.36.8', 'kubernetes')]
        asked = []

        def fetch(url):
            asked.append(url)
            if url.startswith(va.EOL_API):
                return fixture_json('eol-kubernetes.json')
            return fixture_json('talos-releases.json')

        entries = va.build_entries(components, 'v1.14.8', fetch, TODAY)
        self.assertEqual([e.name for e in entries], ['Talos', 'Kubernetes'])
        self.assertIn('https://endoflife.date/api/v1/products/kubernetes', asked)
        self.assertIn(va.TALOS_RELEASES, asked)


if __name__ == '__main__':
    unittest.main()
