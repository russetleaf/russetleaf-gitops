# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/verify_upstream_images.py: the images it finds and the commands it
builds, without running cosign."""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import verify_upstream_images as vu  # noqa: E402


class Repository(unittest.TestCase):
    def test_drops_tag_and_digest(self):
        self.assertEqual(vu.repository('quay.io/cilium/cilium:v1.20.5@sha256:aa'), 'quay.io/cilium/cilium')
        self.assertEqual(vu.repository('ghcr.io/kyverno/kyverno@sha256:aa'), 'ghcr.io/kyverno/kyverno')

    def test_keeps_a_registry_port(self):
        self.assertEqual(vu.repository('registry.example:5000/a/b:1'), 'registry.example:5000/a/b')


class Images(unittest.TestCase):
    def test_reads_quoted_and_list_image_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'cilium.yaml').write_text(
                'containers:\n  - image: "quay.io/cilium/cilium:v1"\n'
                '    name: a\n  - name: b\n    image: quay.io/cilium/hubble-relay:v1\n')
            self.assertEqual(vu.images(tmp, ['cilium']),
                             ['quay.io/cilium/cilium:v1', 'quay.io/cilium/hubble-relay:v1'])


class Command(unittest.TestCase):
    def test_pins_identity_and_workflow_repository(self):
        cmd, env = vu.command('quay.io/cilium/cilium:v1.20.5')
        self.assertEqual(cmd[:2], ['cosign', 'verify'])
        self.assertEqual(cmd[cmd.index('--certificate-github-workflow-repository') + 1], 'cilium/cilium')
        self.assertIn('build-images-releases', cmd[cmd.index('--certificate-identity-regexp') + 1])
        self.assertEqual(env, {})

    def test_kyverno_reads_its_signature_repository(self):
        _, env = vu.command('ghcr.io/kyverno/kyverno:v1.20.0')
        self.assertEqual(env, {'COSIGN_REPOSITORY': 'ghcr.io/kyverno/signatures'})

    def test_unknown_repository_has_no_command(self):
        self.assertIsNone(vu.command('docker.io/library/nginx:1'))

    def test_mirrored_copy_pins_the_mirror_workflow_on_main(self):
        cmd, env = vu.command('ghcr.io/russetleaf/hubble-ui:v0.13.6@sha256:aa')
        self.assertEqual(cmd[cmd.index('--certificate-github-workflow-repository') + 1],
                         'russetleaf/russetleaf-gitops')
        identity = cmd[cmd.index('--certificate-identity-regexp') + 1]
        self.assertTrue(identity.endswith(r'mirror-images\.yml@refs/heads/main$'))
        self.assertEqual(env, {})

    def test_mirrored_copy_checks_its_spdx_attestation(self):
        cmd, env = vu.attestation_command('ghcr.io/russetleaf/redis:8.6.4-alpine@sha256:aa')
        self.assertEqual(cmd[:4], ['cosign', 'verify-attestation', '--type', 'spdxjson'])
        self.assertEqual(cmd[cmd.index('--certificate-github-workflow-repository') + 1],
                         'russetleaf/russetleaf-gitops')
        self.assertTrue(cmd[cmd.index('--certificate-identity-regexp') + 1]
                        .endswith(r'mirror-images\.yml@refs/heads/main$'))
        self.assertEqual(env, {})

    def test_publisher_image_has_no_attestation_check(self):
        self.assertIsNone(vu.attestation_command('quay.io/cilium/cilium:v1.20.5'))

    def test_every_unsigned_image_has_a_copy_in_the_mirror_list(self):
        listed = Path(__file__).resolve().parents[2].joinpath('.github', 'mirror-images.txt').read_text()
        for upstream, (_, copy) in vu.UNSIGNED.items():
            # Active, or paused with the list's "# pending: " prefix.
            self.assertRegex(listed, rf'(?m)^(?:# pending: )?{re.escape(upstream)}:\S+@sha256:[0-9a-f]{{64}} '
                                     rf'{re.escape(copy)}$')


class Main(unittest.TestCase):
    def rendered(self, tmp, image):
        for name in vu.APPLICATIONS:
            Path(tmp, f'{name}.yaml').write_text('')
        Path(tmp, 'cilium.yaml').write_text(f'image: {image}\n')

    def test_fails_on_an_unknown_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'docker.io/library/nginx:1')
            self.assertEqual(vu.main(['--rendered', tmp]), 1)

    def test_reports_unsigned_images_without_failing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'quay.io/cilium/certgen:v0.4.14')
            self.assertEqual(vu.main(['--rendered', tmp]), 0)

    def test_fails_when_cosign_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'quay.io/cilium/cilium:v1.20.5')
            failed = mock.Mock(returncode=1, stderr='Error: no matching signatures\n')
            with mock.patch.object(vu.subprocess, 'run', return_value=failed):
                self.assertEqual(vu.main(['--rendered', tmp]), 1)

    def test_passes_when_cosign_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'quay.io/cilium/cilium:v1.20.5')
            verified = mock.Mock(returncode=0, stderr='')
            with mock.patch.object(vu.subprocess, 'run', return_value=verified):
                self.assertEqual(vu.main(['--rendered', tmp]), 0)

    def test_fails_when_cosign_fails_without_an_error_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'quay.io/cilium/cilium:v1.20.5')
            for stderr in ('', '\n', None):
                failed = mock.Mock(returncode=1, stderr=stderr)
                with mock.patch.object(vu.subprocess, 'run', return_value=failed):
                    self.assertEqual(vu.main(['--rendered', tmp]), 1, repr(stderr))

    def test_copy_fails_when_its_attestation_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'ghcr.io/russetleaf/certgen:v0.4.14@sha256:aa')
            signed = mock.Mock(returncode=0, stderr='')
            unattested = mock.Mock(returncode=1, stderr='Error: none of the attestations matched\n')
            with mock.patch.object(vu.subprocess, 'run', side_effect=[signed, unattested]) as run:
                self.assertEqual(vu.main(['--rendered', tmp]), 1)
            self.assertEqual([c.args[0][1] for c in run.call_args_list], ['verify', 'verify-attestation'])

    def test_copy_passes_with_signature_and_attestation(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.rendered(tmp, 'ghcr.io/russetleaf/certgen:v0.4.14@sha256:aa')
            verified = mock.Mock(returncode=0, stderr='')
            with mock.patch.object(vu.subprocess, 'run', return_value=verified) as run:
                self.assertEqual(vu.main(['--rendered', tmp]), 0)
            self.assertEqual(run.call_count, 2)


if __name__ == '__main__':
    unittest.main()
