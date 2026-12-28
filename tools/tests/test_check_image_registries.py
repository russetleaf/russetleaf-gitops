# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_image_registries.py: the lists it reads and the images it refuses."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_image_registries as cir  # noqa: E402


class Lists(unittest.TestCase):
    def test_reads_both_policy_files(self):
        project = cir.allowed(cir.PROJECT_LIST)
        backstop = cir.allowed(cir.BACKSTOP_LIST)
        self.assertIn('ghcr.io/russetleaf/', project)
        self.assertIn('quay.io/cilium/', backstop)
        self.assertNotIn('quay.io/cilium/', project)

    def test_project_list_is_inside_the_backstop(self):
        backstop = cir.allowed(cir.BACKSTOP_LIST)
        self.assertEqual([e for e in cir.allowed(cir.PROJECT_LIST) if not cir.covered(e, backstop)], [])


class Covered(unittest.TestCase):
    def test_entry_under_a_backstop_prefix(self):
        self.assertTrue(cir.covered('registry.k8s.io/kube-state-metrics/', ['registry.k8s.io/']))
        self.assertFalse(cir.covered('docker.io/x/', ['registry.k8s.io/']))


class Permitted(unittest.TestCase):
    def test_prefix_with_slash_matches_by_start(self):
        self.assertTrue(cir.permitted('ghcr.io/russetleaf/x:1', ['ghcr.io/russetleaf/']))

    def test_repository_needs_tag_or_digest(self):
        self.assertTrue(cir.permitted('docker.io/valkey/valkey:8', ['docker.io/valkey/valkey']))
        self.assertTrue(cir.permitted('docker.io/valkey/valkey@sha256:aa', ['docker.io/valkey/valkey']))
        self.assertFalse(cir.permitted('docker.io/valkey/valkey-evil:8', ['docker.io/valkey/valkey']))


class Problems(unittest.TestCase):
    def test_reports_each_kind_of_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'cilium.yaml').write_text('    image: quay.io/cilium/cilium:v1\n')
            Path(tmp, 'wordpress.yaml').write_text(
                '  - image: "quay.io/cilium/cilium:v1"\n  - image: docker.io/evil/x:1\n'
                '  - image: ghcr.io/russetleaf/russetleaf-wordpress@sha256:aa\n')
            found = cir.problems(tmp, ['ghcr.io/russetleaf/', 'docker.io/only-here/'],
                                 ['ghcr.io/russetleaf/', 'quay.io/cilium/'])
        self.assertEqual(found, [
            'docker.io/only-here/: in restrict-image-registries but not in backstop-allowed-registries',
            'wordpress: docker.io/evil/x:1 is outside backstop-allowed-registries',
            'wordpress: quay.io/cilium/cilium:v1 is outside restrict-image-registries',
        ])

    def test_unseen_applications_need_only_the_backstop(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'argocd.yaml').write_text('    image: quay.io/argoproj/argocd:v3\n')
            self.assertEqual(cir.problems(tmp, ['ghcr.io/russetleaf/'],
                                         ['ghcr.io/russetleaf/', 'quay.io/argoproj/']), [])


if __name__ == '__main__':
    unittest.main()
