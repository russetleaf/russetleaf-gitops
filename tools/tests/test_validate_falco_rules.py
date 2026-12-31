# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/validate_falco_rules.py: the image and the command, without running them."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import validate_falco_rules as vf  # noqa: E402

DIGEST = 'sha256:' + '0' * 64


class Image(unittest.TestCase):
    def write(self, folder, tag):
        path = Path(folder) / 'values.yaml'
        path.write_text(f'image:\n  registry: docker.io\n  repository: falcosecurity/falco\n  tag: "{tag}"\n')
        return path

    def test_image_from_the_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, f'0.45.2@{DIGEST}')
            self.assertEqual(vf.image(path), f'docker.io/falcosecurity/falco:0.45.2@{DIGEST}')

    def test_a_tag_without_a_digest_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, '0.45.2')
            with self.assertRaises(ValueError):
                vf.image(path)


class Command(unittest.TestCase):
    def test_upstream_first_then_the_files_in_name_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('wordpress-shell.yaml', '00-workloads.yaml', 'allow-lists.yaml', 'notes.txt'):
                (Path(tmp) / name).write_text('[]\n')
            cmd = vf.command('falco:1', Path(tmp))
            checked = [cmd[i + 1] for i, part in enumerate(cmd) if part == '-V']
            self.assertEqual(checked, [vf.UPSTREAM, '/rules/00-workloads.yaml', '/rules/allow-lists.yaml',
                                       '/rules/wordpress-shell.yaml'])
            self.assertIn('none', cmd)
            self.assertIn(f'{Path(tmp).resolve()}:/rules:ro', cmd)

    def test_an_empty_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                vf.command('falco:1', Path(tmp))


if __name__ == '__main__':
    unittest.main()
