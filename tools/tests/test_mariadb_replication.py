# This program is licensed under the terms of the GNU General Public License v3.0.
"""Step 4.5's decided replication settings in platform/mariadb/base/, read from the files.

The values come from the step 4.5 spec (russetleaf-docs, docs/specs/phase-1/
4.5-database-and-cache.md, "Results of the failover test" and "The recovery build's open
points", the operator's decisions of 2026-12-27), so that a later edit cannot drop one
unnoticed.
"""
import unittest
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parents[2] / 'platform' / 'mariadb' / 'base'


def load(name, kind):
    """The one document of the given kind in a file of the base."""
    documents = [d for d in yaml.safe_load_all((BASE / name).read_text()) if d and d.get('kind') == kind]
    if len(documents) != 1:
        raise AssertionError(f'{name}: expected one {kind}, found {len(documents)}')
    return documents[0]


class ReplicaRecovery(unittest.TestCase):
    def setUp(self):
        self.replication = load('mariadb.yaml', 'MariaDB')['spec']['replication']

    def test_recovery_is_enabled_with_the_default_threshold(self):
        recovery = self.replication['replica']['recovery']
        self.assertTrue(recovery['enabled'])
        self.assertEqual(recovery['errorDurationThreshold'], '5m')

    def test_replicas_bootstrap_from_the_template(self):
        ref = self.replication['replica']['bootstrapFrom']['physicalBackupTemplateRef']
        self.assertEqual(ref['name'], 'mariadb-replica-bootstrap')

    def test_gtid_stays_current_pos(self):
        self.assertEqual(self.replication['replica']['gtid'], 'CurrentPos')

    def test_replicas_log_the_updates_they_apply(self):
        my_cnf = load('mariadb.yaml', 'MariaDB')['spec']['myCnf']
        self.assertIn('log_slave_updates=1', my_cnf.splitlines())

    def test_init_rpl_role_is_not_set(self):
        my_cnf = load('mariadb.yaml', 'MariaDB')['spec']['myCnf']
        self.assertNotIn('init_rpl_role', my_cnf)


class BootstrapTemplate(unittest.TestCase):
    def setUp(self):
        self.template = load('physicalbackup.yaml', 'PhysicalBackup')

    def test_name_follows_the_backup_template_rule(self):
        self.assertEqual(self.template['metadata']['name'], 'mariadb-replica-bootstrap')

    def test_never_runs_on_its_own(self):
        self.assertTrue(self.template['spec']['schedule']['suspend'])

    def test_prefers_a_replica(self):
        self.assertEqual(self.template['spec']['target'], 'PreferReplica')

    def test_writes_to_the_sibling_prefix_with_its_own_key(self):
        s3 = self.template['spec']['storage']['s3']
        self.assertEqual(s3['prefix'], 'mariadb-physical')
        self.assertEqual(s3['accessKeyIdSecretKeyRef']['name'], 'mariadb-physical-backup-s3')
        self.assertEqual(s3['secretAccessKeySecretKeyRef']['name'], 'mariadb-physical-backup-s3')
        self.assertTrue(s3['tls']['enabled'])

    def test_retention_outlasts_the_lifecycle_rule(self):
        self.assertEqual(self.template['spec']['maxRetention'], '1440h')


class PhysicalBackupKey(unittest.TestCase):
    def test_external_secret_reads_the_physical_backup_entry(self):
        documents = yaml.safe_load_all((BASE / 'externalsecrets.yaml').read_text())
        secret = next(d for d in documents if d and d['metadata']['name'] == 'mariadb-physical-backup-s3')
        keys = {item['remoteRef']['key'] for item in secret['spec']['data']}
        self.assertEqual(keys, {'rl/onprem/wordpress/db-physical-backup-access-key'})


if __name__ == '__main__':
    unittest.main()
