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

OCI_CHART = 'oci://ghcr.io/russetleaf/charts/russetleaf-wordpress'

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

    def test_native_oci_source_pinned_by_digest(self):
        digest = 'sha256:' + 'a' * 64
        oci = {'repoURL': OCI_CHART, 'path': '.', 'targetRevision': digest,
               'helm': {'releaseName': 'wordpress', 'valueFiles': ['$values/apps/wordpress/overlays/onprem/values.yaml']}}
        app = {'metadata': {'name': 'wordpress'}, 'spec': {
            'destination': {'namespace': 'wordpress'},
            'sources': [oci, {'repoURL': rm.REPO_URL, 'targetRevision': 'main', 'ref': 'values'}]}}
        command = rm.helm_command(app, oci, Path('/repo'), '1.36.8')
        self.assertEqual(command[:4], ['helm', 'template', 'wordpress', f'{OCI_CHART}@{digest}'])
        self.assertNotIn('--version', command)
        self.assertNotIn('--repo', command)
        self.assertEqual(command[command.index('--values') + 1], '/repo/apps/wordpress/overlays/onprem/values.yaml')

    def test_native_oci_source_pinned_by_tag(self):
        oci = {'repoURL': OCI_CHART, 'path': '.', 'targetRevision': 'v1.2.3'}
        app = {'metadata': {'name': 'wordpress'}, 'spec': {'destination': {'namespace': 'wordpress'}, 'source': oci}}
        command = rm.helm_command(app, oci, Path('/repo'), '1.36.8')
        self.assertEqual(command[3], OCI_CHART)
        self.assertEqual(command[command.index('--version') + 1], 'v1.2.3')

    def test_native_oci_source_needs_the_charts_root(self):
        oci = {'repoURL': OCI_CHART, 'path': 'sub', 'targetRevision': 'v1.2.3'}
        app = {'metadata': {'name': 'wordpress'}, 'spec': {'destination': {'namespace': 'wordpress'}, 'source': oci}}
        with self.assertRaises(ValueError):
            rm.helm_command(app, oci, Path('/repo'), '1.36.8')

    def test_native_oci_source_is_rendered_with_helm_not_as_a_path(self):
        oci = {'repoURL': OCI_CHART, 'path': '.', 'targetRevision': 'v1.2.3'}
        app = {'metadata': {'name': 'wordpress'}, 'spec': {'destination': {'namespace': 'wordpress'}, 'source': oci}}
        with mock.patch.object(rm, 'run', return_value='chart') as run, \
                mock.patch.object(rm, 'render_path') as path:
            self.assertEqual(rm.render(app, Path('/repo'), '1.36.8'), 'chart')
        path.assert_not_called()
        self.assertIn(OCI_CHART, run.call_args.args[0])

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


if __name__ == '__main__':
    unittest.main()
