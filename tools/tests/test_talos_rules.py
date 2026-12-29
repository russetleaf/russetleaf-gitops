# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for the Talos alerts in platform/logging/base/rules/talos.yaml (step 4.7).

Loki's ruler reads the rules from ConfigMaps, which promtool cannot test, so these tests
check what can be checked without a Loki: each rule sits in its tenant's folder, has its
labels and an existing runbook, and TalosAdminRoleUsed's line filter and client regexp
match apid's lines as Talos v1.14.8 writes them (the formats of
pkg/grpc/middleware/log/log.go, annotations.go and authz/injector.go and metadata.go),
and no others. Alloy's routing of apid's lines to the security tenant is checked in its
values. The rules' behavior in Loki is tested in the break-glass rehearsal
(russetleaf-docs, the lost-access runbook).
"""
import re
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
RULES = ROOT / 'platform/logging/base/rules/talos.yaml'
ALLOY = ROOT / 'platform/logging-host/overlays/onprem/values.yaml'
RUNBOOKS = ROOT / 'docs/runbooks'
RUNBOOK_URL = 'https://github.com/russetleaf/russetleaf-gitops/blob/main/docs/runbooks/'


def rules_by_folder():
    """Return {folder: {alert name: rule}} from the ConfigMaps in talos.yaml."""
    found = {}
    for doc in yaml.safe_load_all(RULES.read_text()):
        folder = doc['metadata']['annotations']['loki_rule_folder']
        assert doc['metadata']['labels'] == {'loki_rule': '1'}
        for text in doc['data'].values():
            for group in yaml.safe_load(text)['groups']:
                for rule in group['rules']:
                    found.setdefault(folder, {})[rule['alert']] = rule
    return found


def backtick_strings(expr):
    return re.findall(r'`([^`]*)`', expr)


def apid_line(orgs, roles, peer='10.10.0.1:52144', method='/machine.MachineService/Version',
              proxied_roles=None):
    """An apid request line as Talos writes it, inside its JSON log record."""
    annotation = (f"parsed peer's certificate orgs [{' '.join(orgs)}] as "
                  f"[{' '.join(roles)}] (unknownRoles = [])")
    if proxied_roles is not None:
        annotation += (f"; parsed metadata [{' '.join(proxied_roles)}] as "
                       f"[{' '.join(proxied_roles)}] (unknownRoles = [])")
    msg = (f'OK [{method}] 1.204ms unary Success {{{annotation}}} '
           f'(:authority=10.10.0.11:50000;content-type=application/grpc;peer={peer};'
           f'user-agent=grpc-go/1.79.1)')
    return ('{"msg":"' + msg + '","talos-level":"info","talos-service":"apid",'
            '"talos-time":"2026-12-29T17:00:00.000000Z"}')


class Folders(unittest.TestCase):
    def test_admin_rule_reads_security_and_missing_logs_reads_apps(self):
        found = rules_by_folder()
        self.assertEqual(set(found), {'security', 'apps'})
        self.assertEqual(set(found['security']), {'TalosAdminRoleUsed'})
        self.assertEqual(set(found['apps']), {'TalosLogsMissing'})

    def test_labels_and_runbooks(self):
        for rules in rules_by_folder().values():
            for name, rule in rules.items():
                with self.subTest(alert=name):
                    self.assertEqual(rule['labels'], {'severity': 'warning', 'team': 'security'})
                    url = rule['annotations']['runbook_url']
                    self.assertEqual(url, RUNBOOK_URL + name + '.md')
                    self.assertTrue((RUNBOOKS / f'{name}.md').is_file())


class AdminRoleUsed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        expr = rules_by_folder()['security']['TalosAdminRoleUsed']['expr']
        cls.expr = expr
        line_filter, client = backtick_strings(expr)
        cls.line_filter = re.compile(line_filter)
        cls.client = re.compile(client)

    def matches(self, line):
        return self.line_filter.search(line) is not None

    def test_reads_only_apid_lines(self):
        self.assertIn('{job="talos", app="apid"}', self.expr)
        self.assertIn('sum by (node, client)', self.expr)

    def test_admin_certificate_matches(self):
        self.assertTrue(self.matches(apid_line(['os:admin'], ['os:admin'])))

    def test_admin_among_other_roles_matches(self):
        self.assertTrue(self.matches(apid_line(['os:etcd:backup', 'os:admin'],
                                               ['os:admin', 'os:etcd:backup'])))

    def test_reader_and_operator_do_not_match(self):
        for role in ('os:reader', 'os:operator', 'os:etcd:backup'):
            with self.subTest(role=role):
                self.assertFalse(self.matches(apid_line([role], [role])))

    def test_proxied_request_does_not_count_twice(self):
        # The apid a request is proxied to sees the first apid's os:impersonator
        # certificate and logs the client's roles as "parsed metadata", not as orgs.
        line = apid_line(['os:impersonator'], ['os:impersonator'], peer='10.10.0.12:40122',
                         proxied_roles=['os:admin'])
        self.assertFalse(self.matches(line))

    def test_role_names_that_only_start_with_admin_do_not_match(self):
        self.assertFalse(self.matches(apid_line(['os:administrator'], [])))

    def test_client_address_extracted_without_port(self):
        for peer, address in (('10.10.0.1:52144', '10.10.0.1'),
                              ('[fd00::1]:50001', '[fd00::1]')):
            with self.subTest(peer=peer):
                found = self.client.search(apid_line(['os:admin'], ['os:admin'], peer=peer))
                self.assertIsNotNone(found)
                self.assertEqual(found.group('client'), address)


class LogsMissing(unittest.TestCase):
    def test_per_node_like_kube_audit_log_missing(self):
        expr = rules_by_folder()['apps']['TalosLogsMissing']['expr']
        self.assertIn('absent_over_time({job="talos"}[15m])', expr)
        self.assertIn('count(count by (node) (count_over_time({job="talos"} | node != "" [15m]))) < 3',
                      expr)


class AlloyRouting(unittest.TestCase):
    def test_apid_lines_go_to_security(self):
        values = yaml.safe_load(ALLOY.read_text())
        config = values['alloy']['configMap']['content']
        talos = config[config.index('loki.process "talos" {'):config.index('otelcol.receiver.otlp')]
        labels = talos.index('values = { app = "service" }')
        match = talos.index('selector = "{app=\\"apid\\"}"')
        self.assertLess(labels, match, 'the app label must be set before the match reads it')
        self.assertRegex(talos[match:], r'^selector = "\{app=\\"apid\\"\}"\s*stage\.tenant \{\s*value = "security"')


if __name__ == '__main__':
    unittest.main()
