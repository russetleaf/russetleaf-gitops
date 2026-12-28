# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/check_grafana_datasources.py, on manifests written to a temporary folder."""
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_grafana_datasources as cgd  # noqa: E402


def configmap(name, data, namespace='monitoring', labeled=True):
    labels = {'grafana_datasource': '1'} if labeled else {}
    return {'apiVersion': 'v1', 'kind': 'ConfigMap',
            'metadata': {'name': name, 'namespace': namespace, 'labels': labels}, 'data': data}


def deployment(value):
    annotations = {} if value is None else {'checksum/datasources': value}
    return {'apiVersion': 'apps/v1', 'kind': 'Deployment',
            'metadata': {'name': 'monitoring-grafana', 'namespace': 'monitoring'},
            'spec': {'template': {'metadata': {'annotations': annotations}}}}


LOKI = configmap('logging-grafana-datasource', {'loki.yaml': 'url: http://loki'})
PROM = configmap('monitoring-kube-prometheus-grafana-datasource', {'datasource.yaml': 'url: http://prom'})


class Checksum(unittest.TestCase):
    def test_does_not_depend_on_order(self):
        self.assertEqual(cgd.checksum([LOKI, PROM]), cgd.checksum([PROM, LOKI]))

    def test_changes_when_a_data_source_changes(self):
        changed = configmap('logging-grafana-datasource', {'loki.yaml': 'url: http://other'})
        self.assertNotEqual(cgd.checksum([LOKI, PROM]), cgd.checksum([changed, PROM]))

    def test_only_labeled_configmaps_in_monitoring_count(self):
        self.assertTrue(cgd.is_datasource(LOKI))
        self.assertFalse(cgd.is_datasource(configmap('x', {}, labeled=False)))
        self.assertFalse(cgd.is_datasource(configmap('x', {}, namespace='logging')))


class Main(unittest.TestCase):
    def run_main(self, docs):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'monitoring.yaml').write_text(yaml.safe_dump_all(docs))
            return cgd.main(['check', folder])

    def test_passes_when_the_annotation_matches(self):
        self.assertEqual(self.run_main([LOKI, PROM, deployment(cgd.checksum([LOKI, PROM]))]), 0)

    def test_fails_when_the_annotation_is_stale(self):
        self.assertEqual(self.run_main([LOKI, PROM, deployment('0' * 64)]), 1)

    def test_fails_without_the_annotation(self):
        self.assertEqual(self.run_main([LOKI, PROM, deployment(None)]), 1)

    def test_fails_without_data_sources(self):
        self.assertEqual(self.run_main([deployment('0' * 64)]), 1)


if __name__ == '__main__':
    unittest.main()
