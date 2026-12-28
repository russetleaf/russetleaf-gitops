# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/wordpress_promotion.py: reading, comparing and moving the references."""
import argparse
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wordpress_promotion as wp  # noqa: E402

A = 'sha256:' + 'a' * 64
B = 'sha256:' + 'b' * 64
C = 'sha256:' + 'c' * 64
D = 'sha256:' + 'd' * 64

PROD_VALUES = 'apps/wordpress/overlays/onprem/values.yaml'
STAGING_VALUES = 'apps/wordpress/overlays/onprem-staging/values.yaml'
PROD_APP = 'bootstrap/onprem/wordpress.yaml'


def values(digest, extra=''):
    return f'# a comment kept\nfullnameOverride: wordpress\nimage:\n  # the digest\n  digest: {digest}\n{extra}'


def application(digest, repo_url=wp.CHART_REPO_URL):
    return f"""# the Application
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: wordpress
spec:
  sources:
    - repoURL: {repo_url}
      path: .
      targetRevision: {digest}
    - repoURL: https://github.com/russetleaf/russetleaf-gitops.git
      targetRevision: main
      ref: values
"""


def fake_repo(revisions):
    """show and files functions over a dict of revision to {path: text}."""
    def show(revision, path):
        return revisions[revision].get(path)

    def files(revision):
        return sorted(path for path in revisions[revision]
                      if wp.VALUES_GLOB.match(path) or wp.APPLICATIONS.match(path))
    return show, files


class Changed(unittest.TestCase):
    def test_nothing_changed_lists_nothing(self):
        tree = {PROD_VALUES: values(A), PROD_APP: application(B)}
        show, files = fake_repo({'base': tree, 'head': dict(tree)})
        self.assertEqual(wp.changed('base', 'head', show, files), [])

    def test_a_new_image_and_chart_digest_are_listed(self):
        show, files = fake_repo({
            'base': {PROD_VALUES: values(A), PROD_APP: application(B)},
            'head': {PROD_VALUES: values(C), PROD_APP: application(D)},
        })
        self.assertEqual(wp.changed('base', 'head', show, files), [
            f'{wp.IMAGE_REPOSITORY}@{C}',
            f'ghcr.io/russetleaf/charts/russetleaf-wordpress@{D}',
        ])

    def test_a_digest_moved_from_staging_to_production_is_verified_again(self):
        show, files = fake_repo({
            'base': {PROD_VALUES: values(A), STAGING_VALUES: values(C)},
            'head': {PROD_VALUES: values(C), STAGING_VALUES: values(C)},
        })
        self.assertEqual(wp.changed('base', 'head', show, files), [f'{wp.IMAGE_REPOSITORY}@{C}'])

    def test_a_new_file_counts_every_reference(self):
        show, files = fake_repo({'base': {}, 'head': {STAGING_VALUES: values(C)}})
        self.assertEqual(wp.changed('base', 'head', show, files), [f'{wp.IMAGE_REPOSITORY}@{C}'])

    def test_a_placeholder_in_the_base_is_allowed(self):
        show, files = fake_repo({
            'base': {PROD_VALUES: values(wp.PLACEHOLDER)},
            'head': {PROD_VALUES: values(C)},
        })
        self.assertEqual(wp.changed('base', 'head', show, files), [f'{wp.IMAGE_REPOSITORY}@{C}'])

    def test_an_unchanged_placeholder_is_not_checked(self):
        tree = {PROD_VALUES: values(wp.PLACEHOLDER), PROD_APP: application(wp.PLACEHOLDER)}
        show, files = fake_repo({'base': tree, 'head': dict(tree)})
        self.assertEqual(wp.changed('base', 'head', show, files), [])

    def test_a_placeholder_in_the_head_fails(self):
        show, files = fake_repo({'base': {PROD_VALUES: values(A)}, 'head': {PROD_VALUES: values(wp.PLACEHOLDER)}})
        with self.assertRaisesRegex(wp.BadReference, 'placeholder'):
            wp.changed('base', 'head', show, files)

    def test_an_image_tag_fails(self):
        show, files = fake_repo({'base': {}, 'head': {PROD_VALUES: values(A, '  tag: v1.0.0\n')}})
        with self.assertRaisesRegex(wp.BadReference, 'image.tag'):
            wp.changed('base', 'head', show, files)

    def test_a_chart_by_version_fails(self):
        show, files = fake_repo({'base': {}, 'head': {PROD_APP: application('1.4.0')}})
        with self.assertRaisesRegex(wp.BadReference, 'not a digest'):
            wp.changed('base', 'head', show, files)

    def test_another_image_repository_is_listed_so_its_signature_is_checked(self):
        text = values(C).replace('image:\n', 'image:\n  repository: ghcr.io/someone/else\n')
        show, files = fake_repo({'base': {PROD_VALUES: values(C)}, 'head': {PROD_VALUES: text}})
        self.assertEqual(wp.changed('base', 'head', show, files), [f'ghcr.io/someone/else@{C}'])

    def test_another_oci_chart_is_listed_so_its_signature_is_checked(self):
        show, files = fake_repo({
            'base': {PROD_APP: application(B)},
            'head': {PROD_APP: application(B, 'oci://ghcr.io/someone/chart')},
        })
        self.assertEqual(wp.changed('base', 'head', show, files), [f'ghcr.io/someone/chart@{B}'])

    def test_files_outside_the_overlays_and_applications_are_ignored(self):
        show, files = fake_repo({'base': {}, 'head': {'apps/wordpress/base/values.yaml': values(C)}})
        self.assertEqual(wp.changed('base', 'head', show, files), [])


class Bump(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.values = self.dir / 'values.yaml'
        self.app = self.dir / 'wordpress.yaml'
        self.values.write_text(values(A))
        self.app.write_text(application(B))

    def bump(self, image=f'{wp.IMAGE_REPOSITORY}@{C}',
             chart=f'ghcr.io/russetleaf/charts/russetleaf-wordpress@{D}'):
        return wp.bump(image, chart, str(self.values), str(self.app))

    def test_sets_both_digests_and_keeps_comments(self):
        self.assertTrue(self.bump())
        self.assertEqual(self.values.read_text(), values(C))
        self.assertEqual(self.app.read_text(), application(D))

    def test_a_second_bump_changes_nothing(self):
        self.bump()
        self.assertFalse(self.bump())

    def test_a_digest_written_twice_in_the_target_fails(self):
        self.values.write_text(values(A) + f'# old: {A}\n')
        with self.assertRaisesRegex(wp.BadReference, 'found it 2 times'):
            self.bump()

    def test_another_repository_is_refused(self):
        with self.assertRaisesRegex(wp.BadReference, 'not ghcr.io/someone/else'):
            self.bump(image=f'ghcr.io/someone/else@{C}')

    def test_a_reference_by_tag_is_refused(self):
        with self.assertRaisesRegex(wp.BadReference, 'not a digest'):
            self.bump(image=f'{wp.IMAGE_REPOSITORY}@v1.4.0')

    def test_read_gives_both_references(self):
        self.assertEqual(wp.read_pair(str(self.values), str(self.app)), {
            'image': f'{wp.IMAGE_REPOSITORY}@{A}',
            'chart': f'ghcr.io/russetleaf/charts/russetleaf-wordpress@{B}',
        })


class Body(unittest.TestCase):
    def args(self, schema=None):
        results = Path(tempfile.mkdtemp()) / 'summary.md'
        results.write_text('- Smoke tests: passed\n')
        return argparse.Namespace(
            version='v1.4.0', image='i@new', chart='c@new', old_image='i@old', old_chart='c@old',
            staging_run='https://example.invalid/run', results=str(results), schema_change=schema)

    def test_a_plain_promotion_is_a_medium_risk_normal_change(self):
        text = wp.body(self.args())
        self.assertIn('- **Type:** normal', text)
        self.assertIn('- **Risk:** medium', text)
        self.assertIn('- **Window:** when merged', text)
        self.assertIn('- Smoke tests: passed', text)
        self.assertIn('## Change', text)

    def test_a_schema_change_is_high_risk_with_a_window_and_the_restore_path(self):
        text = wp.body(self.args(['58975', '60421']))
        self.assertIn('- **Risk:** high', text)
        self.assertIn('58975 to 60421', text)
        self.assertIn('maintenance window', text)
        self.assertIn('wordpress-presync', text)


if __name__ == '__main__':
    unittest.main()
