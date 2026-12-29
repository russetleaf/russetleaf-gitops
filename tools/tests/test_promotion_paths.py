# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/promotion_paths.py: what the App's pull requests may change."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import promotion_paths as pp  # noqa: E402

OLD = 'sha256:' + '0' * 64
NEW = 'sha256:' + 'a' * 64
VALUES_TEXT = (ROOT / pp.VALUES).read_text()
APP_TEXT = (ROOT / pp.APPLICATION).read_text()


def bumped(text, key):
    """The file with its one reference moved to NEW, as the release workflow does it."""
    lines, done = [], False
    in_image = False
    for line in text.splitlines(keepends=True):
        if line and not line[0].isspace() and not line.startswith('#'):
            in_image = line.startswith('image:')
        matches = pp.CHANGED_LINE.match(line.rstrip('\n'))
        if not done and matches and matches['key'] == key and (key != 'digest' or in_image):
            line = line.replace(line.split(': ', 1)[1].strip(), NEW)
            done = True
        lines.append(line)
    assert done, key
    return ''.join(lines)


def commit(sha='1' * 40, verified=True, author='operator', committer='web-flow'):
    return {'sha': sha, 'author': {'login': author}, 'committer': {'login': committer},
            'commit': {'verification': {'verified': verified}}}


def files(*names, status='modified'):
    return [{'filename': name, 'status': status} for name in names]


GOOD_CONTENTS = {
    pp.VALUES: (VALUES_TEXT, bumped(VALUES_TEXT, 'digest')),
    pp.APPLICATION: (APP_TEXT, bumped(APP_TEXT, 'targetRevision')),
}
BOT_COMMIT = commit(author=pp.BOT)


class TheRepositoryFiles(unittest.TestCase):
    def test_both_references_are_where_the_check_looks(self):
        self.assertEqual(pp.load(VALUES_TEXT)['image']['digest'][:7], 'sha256:')
        _, source = pp._chart_source(pp.load(APP_TEXT))
        self.assertEqual(source['targetRevision'][:7], 'sha256:')


class APromotion(unittest.TestCase):
    def test_passes(self):
        self.assertEqual(pp.check(pp.BOT, [BOT_COMMIT], files(pp.VALUES, pp.APPLICATION), GOOD_CONTENTS), [])

    def test_the_image_alone_passes(self):
        contents = {pp.VALUES: GOOD_CONTENTS[pp.VALUES]}
        self.assertEqual(pp.check(pp.BOT, [BOT_COMMIT], files(pp.VALUES), contents), [])

    def test_another_file_fails(self):
        problems = pp.check(pp.BOT, [BOT_COMMIT], files(pp.VALUES, 'apps/wordpress/base/externalsecrets.yaml'),
                            GOOD_CONTENTS)
        self.assertTrue(any('externalsecrets.yaml' in p for p in problems))

    def test_a_renamed_or_added_file_fails(self):
        self.assertTrue(pp.file_problems(files(pp.VALUES, status='renamed')))
        self.assertTrue(pp.file_problems([]))

    def test_the_exporter_digest_fails(self):
        before = VALUES_TEXT
        lines = before.splitlines(keepends=True)
        exporter = max(i for i, line in enumerate(lines) if line.strip().startswith('digest: sha256:'))
        lines[exporter] = lines[exporter].split('digest:')[0] + f'digest: {NEW}\n'
        problems = pp.yaml_problems(pp.VALUES, before, ''.join(lines))
        self.assertTrue(any('more than the reference' in p for p in problems))

    def test_another_value_fails(self):
        after = bumped(VALUES_TEXT, 'digest').replace('replicaCount: 2', 'replicaCount: 0')
        problems = pp.line_problems(pp.VALUES, VALUES_TEXT, after) + pp.yaml_problems(pp.VALUES, VALUES_TEXT, after)
        self.assertEqual(len([p for p in problems if 'replicaCount' in p or 'more than' in p]), 2)

    def test_a_tag_instead_of_a_digest_fails(self):
        after = VALUES_TEXT.replace(f'digest: {OLD}', 'digest: latest', 1)
        self.assertTrue(pp.line_problems(pp.VALUES, VALUES_TEXT, after))
        self.assertTrue(any('not a sha256 digest' in p for p in pp.yaml_problems(pp.VALUES, VALUES_TEXT, after)))

    def test_an_added_line_fails(self):
        after = bumped(APP_TEXT, 'targetRevision').replace('  project: apps\n', '  project: platform\n')
        self.assertTrue(pp.line_problems(pp.APPLICATION, APP_TEXT, after))
        after = bumped(APP_TEXT, 'targetRevision') + 'extra: true\n'
        self.assertTrue(pp.line_problems(pp.APPLICATION, APP_TEXT, after))

    def test_the_values_source_revision_fails(self):
        after = APP_TEXT.replace('targetRevision: main', f'targetRevision: {NEW}')
        problems = pp.line_problems(pp.APPLICATION, APP_TEXT, after) + pp.yaml_problems(pp.APPLICATION, APP_TEXT, after)
        self.assertTrue(problems)

    def test_a_duplicate_key_fails(self):
        after = bumped(VALUES_TEXT, 'digest').replace(f'  digest: {NEW}\n', f'  digest: {NEW}\n  digest: {OLD}\n', 1)
        self.assertTrue(any('duplicate key' in p for p in pp.yaml_problems(pp.VALUES, VALUES_TEXT, after)))

    def test_a_key_in_the_wrong_file_fails(self):
        after = VALUES_TEXT.replace(f'  digest: {OLD}', f'  targetRevision: {NEW}', 1)
        self.assertTrue(pp.line_problems(pp.VALUES, VALUES_TEXT, after))


class Commits(unittest.TestCase):
    def test_an_unverified_commit_fails_any_pull_request(self):
        self.assertTrue(pp.check('operator', [commit(verified=False)], [], {}))
        self.assertTrue(pp.check(pp.BOT, [commit(author=pp.BOT, verified=False)],
                                 files(pp.VALUES, pp.APPLICATION), GOOD_CONTENTS))

    def test_the_app_in_another_pull_request_fails(self):
        problems = pp.check('renovate-bot', [commit(), commit(sha='2' * 40, author=pp.BOT)], [], {})
        self.assertEqual(len(problems), 1)
        self.assertIn(pp.BOT, problems[0])

    def test_someone_elses_pull_request_passes_without_reading_files(self):
        self.assertEqual(pp.check('operator', [commit(), commit(author=None)], files('platform/x.yaml'), {}), [])


class TheBase(unittest.TestCase):
    def test_a_promotion_into_another_branch_fails(self):
        problems = pp.check(pp.BOT, [BOT_COMMIT], files(pp.VALUES, pp.APPLICATION), GOOD_CONTENTS,
                            base_ref='foo')
        self.assertEqual(len(problems), 1)
        self.assertIn('not main', problems[0])

    def test_any_pull_request_into_another_branch_fails(self):
        self.assertTrue(pp.check('operator', [commit()], [], {}, base_ref='release'))

    def test_main_is_the_default_base(self):
        self.assertEqual(pp.check(pp.BOT, [BOT_COMMIT], files(pp.VALUES, pp.APPLICATION), GOOD_CONTENTS), [])


class TheWorkflow(unittest.TestCase):
    def test_it_runs_again_when_the_base_changes(self):
        workflow = pp.load((ROOT / '.github/workflows/promotion-paths.yml').read_text())
        trigger = workflow.get('on', workflow.get(True))
        self.assertIn('edited', trigger['pull_request']['types'])


if __name__ == '__main__':
    unittest.main()
