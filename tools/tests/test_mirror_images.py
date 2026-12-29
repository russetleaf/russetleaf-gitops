# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for the mirror list (.github/mirror-images.txt), its workflow
(.github/workflows/mirror-images.yml) and its image policy (images-mirrored.yaml): every
entry on the list, paused or active, has its glob pair in the policy and its name on the
workflow's MIRRORED allow-list, and the reverse, so a copy is never published that
Kyverno does not check, nor admitted by name without an entry."""
import json
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / '.github' / 'mirror-images.txt'
WORKFLOW = ROOT / '.github' / 'workflows' / 'mirror-images.yml'
POLICY = ROOT / 'platform' / 'kyverno-policies' / 'base' / 'project' / 'images-mirrored.yaml'
RENOVATE = ROOT / 'renovate.json'

# An entry, active or paused with the list's "# pending: " prefix.
ENTRY = re.compile(r'^(?P<paused># pending: )?(?P<source>[a-z0-9.-]+(?:/[a-z0-9._-]+)+:[A-Za-z0-9._-]+'
                   r'@sha256:[0-9a-f]{64}) ghcr\.io/russetleaf/(?P<name>[a-z0-9-]+)$')


def entries():
    """(name, paused) for every entry on the list, in order."""
    found = []
    for line in LIST.read_text().splitlines():
        match = ENTRY.match(line)
        if match:
            found.append((match['name'], bool(match['paused'])))
    return found


def policy_names():
    """The repository names in images-mirrored.yaml, from its glob pairs."""
    policy = yaml.safe_load(POLICY.read_text())
    globs = [ref['glob'] for ref in policy['spec']['matchImageReferences']]
    names = {}
    for glob in globs:
        match = re.fullmatch(r'ghcr\.io/russetleaf/([a-z0-9-]+)([:@])\*', glob)
        if match is None:
            raise AssertionError(f'not a ghcr.io/russetleaf/<name>:* or @* glob: {glob}')
        names.setdefault(match[1], set()).add(match[2])
    return names


def workflow():
    return yaml.safe_load(WORKFLOW.read_text())


class MirrorList(unittest.TestCase):
    def test_every_list_line_that_is_not_a_comment_is_an_entry(self):
        for line in LIST.read_text().splitlines():
            if line and not line.startswith('#'):
                self.assertRegex(line, ENTRY)

    def test_every_paused_line_is_an_entry(self):
        # A mistyped paused entry would otherwise be skipped as a comment by this test, the
        # workflow and Renovate alike.
        for line in LIST.read_text().splitlines():
            if line.startswith('# pending'):
                self.assertRegex(line, ENTRY)

    def test_renovate_reads_every_entry_paused_or_active(self):
        manager = next(m for m in json.loads(RENOVATE.read_text())['customManagers']
                       if '/^\\.github/mirror-images\\.txt$/' in m['managerFilePatterns'])
        self.assertEqual(len(manager['matchStrings']), 1)
        # Renovate's matchStrings use JavaScript's named groups, (?<name>...).
        pattern = re.compile(manager['matchStrings'][0].replace('(?<', '(?P<'))
        found = [m['depName'] for m in pattern.finditer(LIST.read_text())]
        sources = [ENTRY.match(line)['source'].split(':', 1)[0]
                   for line in LIST.read_text().splitlines() if ENTRY.match(line)]
        self.assertEqual(found, sources)

    def test_no_name_twice(self):
        names = [name for name, _ in entries()]
        self.assertEqual(len(names), len(set(names)))

    def test_list_and_policy_name_the_same_repositories(self):
        self.assertEqual({name for name, _ in entries()}, set(policy_names()))

    def test_each_policy_repository_has_a_tag_and_a_digest_glob(self):
        for name, kinds in policy_names().items():
            self.assertEqual(kinds, {':', '@'}, name)

    def test_allow_list_names_the_same_repositories(self):
        allowed = set(workflow()['env']['MIRRORED'].split())
        self.assertEqual(allowed, {name for name, _ in entries()})
        self.assertEqual(allowed, set(policy_names()))

    def test_allow_list_never_names_a_project_image(self):
        allowed = set(workflow()['env']['MIRRORED'].split())
        for project in ('rl-secret-rotation', 'russetleaf-wordpress'):
            self.assertNotIn(project, allowed)


class Workflow(unittest.TestCase):
    def steps(self, job):
        return workflow()['jobs'][job]['steps']

    def test_every_job_reads_the_list_with_the_same_step(self):
        runs = [step['run'] for job in ('list', 'sbom', 'copy', 'sign')
                for step in self.steps(job) if step.get('name') == 'Read and check the list']
        self.assertEqual(len(runs), 4)
        self.assertEqual(len(set(runs)), 1)

    def test_only_the_sbom_job_runs_syft(self):
        for name, job in workflow()['jobs'].items():
            text = yaml.safe_dump(job)
            if name == 'sbom':
                self.assertIn('syft', text)
            else:
                self.assertNotIn('syft', text, name)

    def test_the_sbom_job_cannot_write(self):
        self.assertEqual(workflow()['jobs']['sbom']['permissions'], {'contents': 'read'})

    def test_publishing_jobs_wait_for_an_active_entry(self):
        for name in ('sbom', 'copy', 'sign'):
            self.assertIn("needs.list.outputs.count != '0'", workflow()['jobs'][name]['if'], name)

    def test_cosign_copy_never_forces(self):
        # Without -f, cosign copy leaves a destination with the source's digest and refuses
        # one with any other, so a changed copy fails the job instead of being replaced.
        commands = [line for step in self.steps('copy') for line in step.get('run', '').splitlines()
                    if 'cosign copy' in line]
        self.assertEqual(len(commands), 1)
        self.assertNotRegex(commands[0], r'\s(-f|--force)(\s|=|$)')
        self.assertFalse(commands[0].rstrip().endswith('\\'), 'continued on the next line')

    def test_ghcr_sign_in_comes_before_any_read_of_ghcr(self):
        # A new package in GHCR is private, so reading a copy needs the sign-in first.
        for job in ('copy', 'sign'):
            names = [step.get('name', '') for step in self.steps(job)]
            sign_in = names.index('Sign in to GHCR')
            for index, step in enumerate(self.steps(job)):
                run = step.get('run', '')
                if '${target}' in run and ('imagetools inspect' in run or 'cosign ' in run):
                    self.assertLess(sign_in, index, f'{job}: {step.get("name")}')


if __name__ == '__main__':
    unittest.main()
