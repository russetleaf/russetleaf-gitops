# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/attack_map.py: reading the tags and writing the coverage map."""
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import attack_map as am  # noqa: E402

SIGMA = textwrap.dedent("""\
    title: KubeRBACChangedOutsideArgoCD
    tags:
      - attack.privilege-escalation
      - attack.persistence
      - attack.t1098.006
    logsource:
      product: kubernetes
      service: audit
    detection:
      selection:
        verb: create
      condition: selection
    """)

SIGMA_CORRELATION = textwrap.dedent("""\
    title: KubeAnonymousOrForbiddenSpike
    tags:
      - attack.discovery
      - attack.t1613
    correlation:
      type: event_count
      rules:
        - base
      timespan: 5m
      condition:
        gt: 20
    ---
    title: Base
    name: base
    tags:
      - attack.t9999
    logsource:
      product: kubernetes
    detection:
      selection:
        verb: get
      condition: selection
    """)

LOGQL = textwrap.dedent("""\
    alert: KubeAuditLogMissing
    expr: absent_over_time({job="kube-audit"}[15m])
    tags:
      - attack.defense-impairment
      - attack.t1685
    """)

FALCO = textwrap.dedent("""\
    - macro: spawned_process
      condition: evt.type = execve
    - rule: Terminal shell in container
      condition: spawned_process
      tags: [container, shell, mitre_execution, T1059]
    - list: shells
      items: [bash]
    """)

GUARDDUTY = textwrap.dedent("""\
    findings:
      - type: Discovery:Kubernetes/MaliciousIPCaller
        tags:
          - attack.discovery
          - attack.t1613
    """)


class Tags(unittest.TestCase):
    def test_sigma_technique_tags(self):
        self.assertEqual(am.techniques(['attack.t1098.006', 'attack.persistence', 'cve.2021-1']), ['T1098.006'])

    def test_falco_technique_tags(self):
        self.assertEqual(am.techniques(['T1059', 'mitre_execution', 'container']), ['T1059'])

    def test_sigma_and_falco_tactics(self):
        self.assertEqual(am.tactics(['attack.privilege-escalation', 'attack.t1098', 'attack.g0001']),
                         ['privilege-escalation'])
        self.assertEqual(am.tactics(['mitre_privilege_escalation', 'T1611']), ['privilege-escalation'])

    def test_technique_url(self):
        self.assertEqual(am.technique_url('T1098.006'), 'https://attack.mitre.org/techniques/T1098/006/')
        self.assertEqual(am.technique_url('T1609'), 'https://attack.mitre.org/techniques/T1609/')


def write_sources(root):
    (root / 'rules' / 'kube-audit').mkdir(parents=True)
    (root / 'rules' / 'kube-audit' / 'KubeRBACChangedOutsideArgoCD.yml').write_text(SIGMA)
    (root / 'rules' / 'kube-audit' / 'KubeAnonymousOrForbiddenSpike.yml').write_text(SIGMA_CORRELATION)
    (root / 'logql').mkdir()
    (root / 'logql' / 'KubeAuditLogMissing.yaml').write_text(LOGQL)
    (root / 'falco.yaml').write_text(FALCO)
    (root / 'guardduty.yaml').write_text(GUARDDUTY)


class Collect(unittest.TestCase):
    def test_collects_every_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_sources(root)
            entries = am.collect(root / 'rules', root / 'logql', [root / 'falco.yaml'], root / 'guardduty.yaml')
        found = {(e.technique, e.detection, e.source) for e in entries}
        self.assertIn(('T1098.006', 'KubeRBACChangedOutsideArgoCD', 'Sigma'), found)
        self.assertIn(('T1613', 'KubeAnonymousOrForbiddenSpike', 'Sigma'), found)
        self.assertIn(('T1685', 'KubeAuditLogMissing', 'LogQL'), found)
        self.assertIn(('T1059', 'Terminal shell in container', 'Falco'), found)
        self.assertIn(('T1613', 'Discovery:Kubernetes/MaliciousIPCaller', 'GuardDuty'), found)
        # Only the correlation document of a correlation rule is the alert.
        self.assertNotIn('T9999', {e.technique for e in entries})

    def test_missing_optional_sources_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_sources(root)
            entries = am.collect(root / 'rules', root / 'logql', [], root / 'absent.yaml')
        self.assertEqual({e.source for e in entries}, {'Sigma', 'LogQL'})


class Render(unittest.TestCase):
    def test_renders_one_row_per_technique_sorted(self):
        entries = [
            am.Entry('T1613', ('discovery',), 'B', 'Sigma'),
            am.Entry('T1098.006', ('persistence', 'privilege-escalation'), 'A', 'Sigma'),
            am.Entry('T1613', ('discovery',), 'Discovery:Kubernetes/MaliciousIPCaller', 'GuardDuty'),
        ]
        text = am.render(entries)
        self.assertTrue(text.startswith('# ATT&CK coverage\n'))
        rows = [line for line in text.splitlines() if line.startswith('| [T')]
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0].startswith('| [T1098.006](https://attack.mitre.org/techniques/T1098/006/) |'))
        self.assertIn('B (Sigma)', rows[1])
        self.assertIn('`Discovery:Kubernetes/MaliciousIPCaller` (GuardDuty)', rows[1])
        self.assertTrue(text.endswith('\n'))
        self.assertNotIn('\n\n\n', text)

    def test_header_carries_mitre_notice_and_pending_decision(self):
        text = am.render([])
        # MITRE's terms of use: a copy reproduces the copyright designation and the license.
        self.assertIn(f'"© {am.MITRE_COPYRIGHT_YEAR} The MITRE Corporation. This work is reproduced '
                      'and distributed with the permission of The MITRE Corporation."', text)
        self.assertIn('hereby grants you a non-exclusive, royalty-free license to use ATT&CK® '
                      'for research, development, and commercial purposes.', text)
        self.assertIn("reproduce MITRE's copyright designation and this license in any such copy.", text)
        self.assertIn('step 7.15 decision 12', text)


class Main(unittest.TestCase):
    def test_check_fails_when_the_map_differs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_sources(root)
            out = root / 'map.md'
            out.write_text('old\n')
            args = ['--rules', str(root / 'rules'), '--logql', str(root / 'logql'),
                    '--falco', str(root / 'falco.yaml'), '--guardduty', str(root / 'guardduty.yaml'),
                    '--out', str(out)]
            self.assertEqual(am.main(args + ['--check']), 1)
            self.assertEqual(am.main(args), 0)
            self.assertEqual(am.main(args + ['--check']), 0)


if __name__ == '__main__':
    unittest.main()
