# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/render_manifests.py: the commands it builds, without running them."""
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import render_manifests as rm  # noqa: E402

CHART_APP = {
    'metadata': {'name': 'cilium'},
    'spec': {
        'destination': {'namespace': 'kube-system'},
        'sources': [
            {'repoURL': 'https://helm.cilium.io', 'chart': 'cilium', 'targetRevision': '1.20.5',
             'helm': {'releaseName': 'cilium', 'valueFiles': ['$values/platform/cilium/overlays/onprem/values.yaml']}},
            {'repoURL': rm.REPO_URL, 'targetRevision': 'main', 'ref': 'values'},
        ],
    },
}


class HelmCommand(unittest.TestCase):
    def test_builds_helm_template_with_local_values(self):
        command = rm.helm_command(CHART_APP, CHART_APP['spec']['sources'][0], Path('/repo'), '1.36.8')
        self.assertEqual(command[:4], ['helm', 'template', 'cilium', 'cilium'])
        self.assertIn('--include-crds', command)
        self.assertEqual(command[command.index('--version') + 1], '1.20.5')
        self.assertEqual(command[command.index('--namespace') + 1], 'kube-system')
        self.assertEqual(command[command.index('--values') + 1], '/repo/platform/cilium/overlays/onprem/values.yaml')

    def test_https_repository_is_passed_with_repo(self):
        command = rm.helm_command(CHART_APP, CHART_APP['spec']['sources'][0], Path('/repo'), '1.36.8')
        self.assertEqual(command[command.index('--repo') + 1], 'https://helm.cilium.io')

    def test_repository_without_a_scheme_is_an_oci_chart(self):
        oci = {**CHART_APP['spec']['sources'][0], 'repoURL': 'quay.io/jetstack/charts', 'chart': 'cert-manager',
               'targetRevision': 'v1.21.3'}
        app = {**CHART_APP, 'spec': {**CHART_APP['spec'], 'sources': [oci, CHART_APP['spec']['sources'][1]]}}
        command = rm.helm_command(app, app['spec']['sources'][0], Path('/repo'), '1.36.8')
        self.assertEqual(command[3], 'oci://quay.io/jetstack/charts/cert-manager')
        self.assertNotIn('--repo', command)
        self.assertEqual(command[command.index('--version') + 1], 'v1.21.3')

    def test_refuses_values_from_another_repository(self):
        app = {**CHART_APP, 'spec': {**CHART_APP['spec'], 'sources': [
            CHART_APP['spec']['sources'][0],
            {'repoURL': 'https://example.com/other.git', 'ref': 'values'},
        ]}}
        with self.assertRaises(ValueError):
            rm.helm_command(app, app['spec']['sources'][0], Path('/repo'), '1.36.8')

    def test_renders_and_joins_every_chart_and_path_source(self):
        app = {**CHART_APP, 'spec': {**CHART_APP['spec'], 'sources': [
            CHART_APP['spec']['sources'][0],
            {**CHART_APP['spec']['sources'][0], 'chart': 'other'},
            {'repoURL': rm.REPO_URL, 'targetRevision': 'main', 'ref': 'values', 'path': 'platform/x'},
        ]}}
        with mock.patch.object(rm, 'run', side_effect=['one', 'two']) as run, \
                mock.patch.object(rm, 'render_path', return_value='three') as path:
            self.assertEqual(rm.render(app, Path('/repo'), '1.36.8'), 'one\n---\ntwo\n---\nthree')
        self.assertEqual(run.call_count, 2)
        path.assert_called_once()

    def test_single_chart_source_is_rendered(self):
        app = {'metadata': {'name': 'crds'}, 'spec': {
            'destination': {'namespace': 'kube-system'},
            'source': {'repoURL': 'https://example.com/charts', 'chart': 'crds', 'targetRevision': '1.0.0'}}}
        with mock.patch.object(rm, 'run', return_value='crds') as run:
            self.assertEqual(rm.render(app, Path('/repo'), '1.36.8'), 'crds')
        self.assertIn('crds', run.call_args.args[0])

    def test_refuses_an_application_with_nothing_to_render(self):
        app = {'metadata': {'name': 'empty'}, 'spec': {'sources': [{'repoURL': rm.REPO_URL, 'ref': 'values'}]}}
        with self.assertRaises(ValueError):
            rm.render(app, Path('/repo'), '1.36.8')


PLACEHOLDER_APP = {
    'metadata': {'name': 'wordpress'},
    'spec': {
        'destination': {'namespace': 'wordpress'},
        'sources': [
            {'repoURL': 'oci://ghcr.io/russetleaf/charts/russetleaf-wordpress', 'path': '.',
             'targetRevision': 'sha256:' + '0' * 64,
             'helm': {'valueFiles': ['$values/apps/wordpress/overlays/onprem/values.yaml']}},
            {'repoURL': rm.REPO_URL, 'targetRevision': 'main', 'ref': 'values'},
        ],
    },
}


class PlaceholderDigest(unittest.TestCase):
    def test_placeholder_source_is_skipped(self):
        with mock.patch.object(rm, 'run') as run, mock.patch.object(rm, 'render_path') as path:
            self.assertIsNone(rm.render(PLACEHOLDER_APP, Path('/repo'), '1.36.8'))
        run.assert_not_called()
        path.assert_not_called()

    def test_other_sources_are_rendered_beside_a_placeholder(self):
        app = {**PLACEHOLDER_APP, 'spec': {**PLACEHOLDER_APP['spec'], 'sources': [
            *PLACEHOLDER_APP['spec']['sources'], CHART_APP['spec']['sources'][0]]}}
        with mock.patch.object(rm, 'run', return_value='cilium') as run:
            self.assertEqual(rm.render(app, Path('/repo'), '1.36.8'), 'cilium')
        run.assert_called_once()

    def test_real_digest_is_rendered(self):
        digest = 'sha256:' + '0' * 63 + '1'
        chart = {**CHART_APP['spec']['sources'][0], 'targetRevision': digest}
        app = {**CHART_APP, 'spec': {**CHART_APP['spec'], 'sources': [chart, CHART_APP['spec']['sources'][1]]}}
        self.assertFalse(rm.placeholder_sources(app))
        with mock.patch.object(rm, 'run', return_value='cilium') as run:
            self.assertEqual(rm.render(app, Path('/repo'), '1.36.8'), 'cilium')
        command = run.call_args.args[0]
        self.assertEqual(command[command.index('--version') + 1], digest)

    def test_main_prints_the_skip_and_writes_no_file(self):
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(rm, 'applications', return_value={'wordpress': PLACEHOLDER_APP}), \
                mock.patch('sys.stdout', new_callable=io.StringIO) as stdout:
            self.assertEqual(rm.main(['--out', out]), 0)
            self.assertFalse(Path(out, 'wordpress.yaml').exists())
        self.assertIn('wordpress: skipped, placeholder digest', stdout.getvalue())

    def test_forbid_mode_fails_on_a_placeholder(self):
        apps = {'wordpress': PLACEHOLDER_APP, 'cilium': CHART_APP}
        with mock.patch.object(rm, 'applications', return_value=apps), \
                mock.patch.object(rm, 'run') as run, \
                mock.patch('sys.stderr', new_callable=io.StringIO) as stderr:
            self.assertEqual(rm.main(['--forbid-placeholders']), 1)
        run.assert_not_called()
        self.assertIn('wordpress:', stderr.getvalue())
        self.assertNotIn('cilium:', stderr.getvalue())

    def test_forbid_mode_passes_without_a_placeholder(self):
        with mock.patch.object(rm, 'applications', return_value={'cilium': CHART_APP}), \
                mock.patch.object(rm, 'run') as run, \
                mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(rm.main(['--forbid-placeholders']), 0)
        run.assert_not_called()


class PathSource(unittest.TestCase):
    def test_kustomize_folder_runs_kustomize_build(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root, 'apps/smoke/overlays/onprem')
            folder.mkdir(parents=True)
            (folder / 'kustomization.yaml').write_text('resources: []\n')
            app = {'metadata': {'name': 'smoke'},
                   'spec': {'source': {'repoURL': rm.REPO_URL, 'path': 'apps/smoke/overlays/onprem'}}}
            with mock.patch.object(rm, 'run', return_value='rendered') as run:
                self.assertEqual(rm.render_path(app, app['spec']['source'], Path(root)), 'rendered')
            run.assert_called_once_with(['kustomize', 'build', str(folder)])

    def test_plain_folder_joins_its_yaml_files_but_the_excluded_one(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root, 'plain')
            folder.mkdir()
            (folder / 'a.yaml').write_text('a: 1\n')
            (folder / 'b.yaml').write_text('b: 2\n')
            app = {'metadata': {'name': 'plain'},
                   'spec': {'source': {'repoURL': rm.REPO_URL, 'path': 'plain', 'directory': {'exclude': 'b.yaml'}}}}
            self.assertEqual(rm.render_path(app, app['spec']['source'], Path(root)), 'a: 1\n')


REPO_ROOT = Path(__file__).resolve().parents[2]
SIGNED = 'ghcr.io/grafana-community/helm-charts'
LOKI_APP = {
    'metadata': {'name': 'logging'},
    'spec': {
        'destination': {'namespace': 'logging'},
        'sources': [
            {'repoURL': SIGNED, 'chart': 'loki', 'targetRevision': '22.8.0', 'helm': {'releaseName': 'logging'}},
            {'repoURL': rm.REPO_URL, 'targetRevision': 'main', 'ref': 'values'},
        ],
    },
}


class SignedCharts(unittest.TestCase):
    def test_signed_repository_chart_is_verified_against_its_keyring(self):
        with tempfile.TemporaryDirectory() as keyrings:
            command = rm.helm_command(LOKI_APP, LOKI_APP['spec']['sources'][0], REPO_ROOT, '1.36.8', keyrings)
            self.assertEqual(command[3], 'oci://ghcr.io/grafana-community/helm-charts/loki')
            self.assertIn('--verify', command)
            ring = Path(command[command.index('--keyring') + 1])
            self.assertEqual(ring.parent, Path(keyrings))
            self.assertEqual(rm.primary_fingerprint(ring.read_bytes()), rm.SIGNED_REPOSITORIES[SIGNED][1])

    def test_unsigned_repository_chart_is_not_verified(self):
        with tempfile.TemporaryDirectory() as keyrings:
            command = rm.helm_command(CHART_APP, CHART_APP['spec']['sources'][0], Path('/repo'), '1.36.8', keyrings)
        self.assertNotIn('--verify', command)
        self.assertNotIn('--keyring', command)

    def test_signed_repository_without_a_keyring_folder_is_refused(self):
        with self.assertRaises(ValueError):
            rm.helm_command(LOKI_APP, LOKI_APP['spec']['sources'][0], REPO_ROOT, '1.36.8')

    def test_key_file_with_another_fingerprint_is_refused(self):
        with tempfile.TemporaryDirectory() as keyrings, \
                mock.patch.dict(rm.SIGNED_REPOSITORIES, {SIGNED: (rm.SIGNED_REPOSITORIES[SIGNED][0], 'F' * 40)}):
            with self.assertRaisesRegex(ValueError, 'fingerprint'):
                rm.keyring(SIGNED, REPO_ROOT, keyrings)

    def test_pinned_fingerprint_matches_the_key_file(self):
        key_file, fingerprint = rm.SIGNED_REPOSITORIES[SIGNED]
        data = rm.dearmor((REPO_ROOT / key_file).read_text())
        self.assertEqual(rm.primary_fingerprint(data), fingerprint)

    def test_dearmor_refuses_text_that_is_not_a_key_block(self):
        with self.assertRaises(ValueError):
            rm.dearmor('not a key')

    def test_main_passes_a_keyring_folder_to_render(self):
        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(rm, 'applications', return_value={'logging': LOKI_APP}), \
                mock.patch.object(rm, 'render', return_value='loki') as render, \
                mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(rm.main(['--out', out]), 0)
        self.assertIsNotNone(render.call_args.args[3])


if __name__ == '__main__':
    unittest.main()
