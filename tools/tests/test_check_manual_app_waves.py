# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_manual_app_waves.py: waves, the automated flag and the report."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_manual_app_waves as cw  # noqa: E402

ROOT = """apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: root
spec:
  source:
    path: bootstrap/onprem
  syncPolicy:
    automated:
      prune: true
"""


def app(name, wave=None, automated=True):
    annotations = f'  annotations:\n    argocd.argoproj.io/sync-wave: "{wave}"\n' if wave is not None else ''
    policy = '  syncPolicy:\n    automated: {}\n' if automated else '  syncPolicy:\n    syncOptions: []\n'
    return (f'apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: {name}\n'
            f'{annotations}spec:\n  project: platform\n{policy}')


class Repo:
    """A temporary repository with bootstrap/onprem/ files."""

    def __init__(self, files):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        folder = self.root / 'bootstrap' / 'onprem'
        folder.mkdir(parents=True)
        for name, text in files.items():
            (folder / name).write_text(text)

    def close(self):
        self.tmp.cleanup()


def run(argv, env=None):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with unittest.mock.patch.dict(os.environ, env or {}, clear=False):
            code = cw.main(argv)
    return code, out.getvalue(), err.getvalue()


class Check(unittest.TestCase):
    def setUp(self):
        self.repo = Repo({
            'root.yaml': ROOT,
            'cilium.yaml': app('cilium', -5, automated=False),
            'argocd.yaml': app('argocd', -4),
            'staging.yaml': app('staging', 4, automated=False),
            'late.yaml': app('late', 4),
            'projects.yaml': 'kind: AppProject\nmetadata:\n  name: platform\n  annotations:\n'
                             '    argocd.argoproj.io/sync-wave: "-10"\n---\n',
        })
        self.addCleanup(self.repo.close)

    def test_lists_every_application_with_wave_and_automated(self):
        rows, _ = cw.check(cw.read_resources(self.repo.root))
        self.assertEqual([(r[1], r[2], r[3]) for r in rows], [
            ('cilium', -5, False), ('argocd', -4, True), ('root', 0, True),
            ('late', 4, True), ('staging', 4, False)])
        self.assertTrue(all(r[0] == 'root' for r in rows))

    def test_reports_manual_below_highest_only(self):
        _, findings = cw.check(cw.read_resources(self.repo.root))
        self.assertEqual(findings, [('root', 'cilium', -5, 4, 'bootstrap/onprem/cilium.yaml')])

    def test_changed_files_limit_the_findings(self):
        folders = cw.read_resources(self.repo.root)
        self.assertEqual(cw.check(folders, {'bootstrap/onprem/argocd.yaml'})[1], [])
        self.assertEqual(len(cw.check(folders, {'bootstrap/onprem/cilium.yaml'})[1]), 1)

    def test_exit_codes(self):
        self.assertEqual(run(['--repo-root', str(self.repo.root)])[0], 1)
        code, _, err = run(['--repo-root', str(self.repo.root), '--warn-only'])
        self.assertEqual(code, 0)
        self.assertIn('cilium: manual sync at wave -5', err)

    def test_github_annotation_and_summary(self):
        with tempfile.NamedTemporaryFile('r', suffix='.md') as summary:
            code, out, _ = run(['--repo-root', str(self.repo.root), '--github', '--warn-only'],
                               env={'GITHUB_STEP_SUMMARY': summary.name})
            text = summary.read()
        self.assertEqual(code, 0)
        self.assertIn('::warning file=bootstrap/onprem/cilium.yaml,', out)
        self.assertIn('`cilium`', text)
        self.assertIn('| root | staging | 4 | no |', text)


class Waves(unittest.TestCase):
    def test_unset_wave_is_zero_and_manual_at_highest_is_fine(self):
        repo = Repo({'root.yaml': ROOT, 'a.yaml': app('a', automated=False)})
        self.addCleanup(repo.close)
        self.assertEqual(cw.check(cw.read_resources(repo.root))[1], [])

    def test_wave_that_is_not_an_integer_is_an_error(self):
        repo = Repo({'root.yaml': ROOT, 'a.yaml': app('a', 'soon')})
        self.addCleanup(repo.close)
        code, _, err = run(['--repo-root', str(repo.root)])
        self.assertEqual(code, 2)
        self.assertIn("sync wave 'soon' is not an integer", err)

    def test_multi_source_paths_name_the_root(self):
        self.assertEqual(cw.source_paths({'sources': [{'ref': 'values'}, {'path': 'x/y/'}]}),
                         ('x/y',))


class Base(unittest.TestCase):
    def test_base_reads_git_diff(self):
        repo = Repo({'root.yaml': ROOT, 'argocd.yaml': app('argocd', 2)})
        self.addCleanup(repo.close)
        git = ['git', '-C', str(repo.root), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
               '-c', 'commit.gpgsign=false']
        subprocess.run([*git, 'init', '-q'], check=True)
        subprocess.run([*git, 'add', '.'], check=True)
        subprocess.run([*git, 'commit', '-q', '-m', 'base'], check=True)
        subprocess.run([*git, 'branch', 'base'], check=True)
        (repo.root / 'bootstrap/onprem/cilium.yaml').write_text(app('cilium', -5, automated=False))
        subprocess.run([*git, 'add', '.'], check=True)
        subprocess.run([*git, 'commit', '-q', '-m', 'cilium'], check=True)
        code, _, err = run(['--repo-root', str(repo.root), '--base', 'base'])
        self.assertEqual(code, 1)
        self.assertIn('cilium', err)


if __name__ == '__main__':
    unittest.main()
