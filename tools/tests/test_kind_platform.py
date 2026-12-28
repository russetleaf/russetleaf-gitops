# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/kind_platform.py: the plan from the real Applications, and the
commands it would run, with helm and kubectl replaced; no cluster is reached."""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import kind_platform as kp  # noqa: E402
import render_manifests as rm  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


class WithRepo(unittest.TestCase):
    """Runs each test from the repository's root, as the job does."""

    def setUp(self):
        self.cwd = os.getcwd()
        os.chdir(REPO_ROOT)
        self.apps = rm.applications(rm.BOOTSTRAP)

    def tearDown(self):
        os.chdir(self.cwd)


class Plan(WithRepo):
    def test_every_application_is_checked_or_has_a_reason(self):
        listed = set(kp.BASE) | set(kp.CHECKED) | set(kp.LEFT_OUT)
        self.assertEqual(sorted(set(self.apps) - listed), [])

    def test_a_values_change_checks_that_component(self):
        run, checked, lines = kp.plan(self.apps, ['platform/valkey/overlays/onprem/values.yaml'])
        self.assertTrue(run)
        self.assertEqual(checked, ['valkey'])
        self.assertIn('valkey: checked on the base layer', lines)

    def test_a_change_to_a_components_base_objects_checks_it(self):
        run, checked, _ = kp.plan(self.apps, ['platform/valkey/base/externalsecret.yaml'])
        self.assertTrue(run)
        self.assertEqual(checked, ['valkey'])

    def test_an_application_change_checks_that_component(self):
        run, checked, _ = kp.plan(self.apps, ['bootstrap/onprem/mariadb-operator.yaml'])
        self.assertTrue(run)
        self.assertEqual(checked, ['mariadb-operator'])

    def test_a_crds_change_checks_the_operator(self):
        run, checked, _ = kp.plan(self.apps, ['bootstrap/onprem/mariadb-operator-crds.yaml'])
        self.assertTrue(run)
        self.assertEqual(checked, ['mariadb-operator'])

    def test_a_base_layer_change_runs_with_nothing_on_top(self):
        run, checked, lines = kp.plan(self.apps, ['platform/cert-manager/overlays/onprem/values.yaml'])
        self.assertTrue(run)
        self.assertEqual(checked, [])
        self.assertIn('cert-manager: checked as part of the base layer', lines)

    def test_a_left_out_component_alone_creates_no_cluster(self):
        run, checked, lines = kp.plan(self.apps, ['platform/cloudflared/base/deployment.yaml'])
        self.assertFalse(run)
        self.assertEqual(checked, [])
        self.assertTrue(any(line.startswith('cloudflared: left out (') for line in lines))
        self.assertIn('No component that can be checked in kind changed: no cluster is created.', lines)

    def test_a_change_to_the_check_itself_checks_everything(self):
        run, checked, _ = kp.plan(self.apps, ['tools/kind_platform.py'])
        self.assertTrue(run)
        self.assertEqual(checked, list(kp.CHECKED))

    def test_a_change_outside_the_components_creates_no_cluster(self):
        run, _, _ = kp.plan(self.apps, ['README.md', 'docs/x.md'])
        self.assertFalse(run)

    def test_mariadb_is_not_taken_for_mariadb_operator(self):
        _, checked, lines = kp.plan(self.apps, ['platform/mariadb/base/mariadb.yaml'])
        self.assertEqual(checked, [])
        self.assertTrue(any(line.startswith('mariadb: left out (') for line in lines))


class Install(WithRepo):
    def run_install(self, checked):
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, stdout='', stderr='')

        with mock.patch.object(kp.subprocess, 'run', side_effect=fake_run), mock.patch.object(kp.time, 'sleep'), \
                contextlib.redirect_stdout(io.StringIO()):
            kp.install(self.apps, checked, kp.Cluster('kind-rl-ci'))
        return calls

    def test_every_call_names_the_kind_context(self):
        for command in self.run_install(list(kp.CHECKED)):
            self.assertTrue(command[1:3] in (['--context', 'kind-rl-ci'], ['--kube-context', 'kind-rl-ci']),
                            command)

    def test_the_base_layer_comes_first_then_the_component(self):
        helm = [c for c in self.run_install(['valkey']) if c[0] == 'helm']
        releases = [c[c.index('install') + 1] for c in helm]
        self.assertEqual(releases, ['prometheus-operator-crds', 'cert-manager', 'external-secrets', 'valkey'])

    def test_valkey_gets_its_generated_passwords_first(self):
        calls = self.run_install(['valkey'])
        apply = calls.index(['kubectl', '--context', 'kind-rl-ci', 'apply', '-k', 'platform/valkey/base'])
        valkey = next(i for i, c in enumerate(calls) if c[0] == 'helm' and 'valkey' in c)
        self.assertLess(apply, valkey)

    def test_mariadb_operator_has_one_replica_and_its_crds_first(self):
        helm = [c for c in self.run_install(['mariadb-operator']) if c[0] == 'helm']
        self.assertEqual(helm[-2][helm[-2].index('install') + 1], 'mariadb-operator-crds')
        operator = helm[-1]
        self.assertIn('ha.enabled=false', operator)
        self.assertIn('webhook.ha.enabled=false', operator)

    def test_charts_are_installed_with_production_values_and_wait(self):
        helm = [c for c in self.run_install(['trust-manager']) if c[0] == 'helm']
        trust = helm[-1]
        self.assertEqual(trust[trust.index('--values') + 1], 'platform/trust-manager/overlays/onprem/values.yaml')
        self.assertIn('--wait', trust)
        self.assertIn('oci://quay.io/jetstack/charts/trust-manager', trust)


class CheckLocal(unittest.TestCase):
    def test_a_remote_api_server_is_refused(self):
        result = subprocess.CompletedProcess([], 0, stdout='https://rl-onprem.example:6443\n', stderr='')
        with mock.patch.object(kp.subprocess, 'run', return_value=result), self.assertRaises(SystemExit):
            kp.Cluster('kind-rl-ci').check_local()

    def test_a_local_kind_api_server_is_accepted(self):
        result = subprocess.CompletedProcess([], 0, stdout='https://127.0.0.1:41234\n', stderr='')
        with mock.patch.object(kp.subprocess, 'run', return_value=result):
            kp.Cluster('kind-rl-ci').check_local()


if __name__ == '__main__':
    unittest.main()
