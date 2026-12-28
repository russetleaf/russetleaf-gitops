# This program is licensed under the terms of the GNU General Public License v3.0.
"""Tests for tools/crd_schemas.py: which CRDs it takes and the schemas it writes."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import crd_schemas as cs  # noqa: E402

CRD = """\
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: policyexceptions.policies.kyverno.io
spec:
  group: policies.kyverno.io
  names:
    kind: PolicyException
  versions:
    - name: v1
      served: true
      schema:
        openAPIV3Schema:
          type: object
          properties:
            spec:
              type: object
              properties:
                validations:
                  type: array
                open:
                  type: object
                  x-kubernetes-preserve-unknown-fields: true
                  properties:
                    a:
                      type: string
    - name: v1alpha1
      served: false
      schema:
        openAPIV3Schema:
          type: object
---
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: things.example.com
spec:
  group: example.com
  names:
    kind: Thing
  versions:
    - name: v1
      served: true
      schema:
        openAPIV3Schema:
          type: object
"""


class Schemas(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.rendered = Path(self.dir.name) / 'rendered'
        self.rendered.mkdir()
        (self.rendered / 'kyverno.yaml').write_text(CRD)

    def tearDown(self):
        self.dir.cleanup()

    def test_takes_only_the_named_groups_served_versions(self):
        found = [str(path) for path, _ in cs.schemas(self.rendered, {'policies.kyverno.io'})]
        self.assertEqual(found, ['policies.kyverno.io/policyexception_v1.json'])

    def test_refuses_unknown_fields_except_where_the_crd_keeps_them(self):
        _, schema = next(cs.schemas(self.rendered, {'policies.kyverno.io'}))
        spec = schema['properties']['spec']
        self.assertFalse(schema['additionalProperties'])
        self.assertFalse(spec['additionalProperties'])
        self.assertNotIn('additionalProperties', spec['properties']['open'])

    def test_writes_kubeconform_layout(self):
        out = Path(self.dir.name) / 'schemas'
        code = cs.main(['--rendered', str(self.rendered), '--out', str(out), '--group', 'policies.kyverno.io'])
        self.assertEqual(code, 0)
        written = json.loads((out / 'policies.kyverno.io' / 'policyexception_v1.json').read_text())
        self.assertIn('validations', written['properties']['spec']['properties'])

    def test_reads_a_bare_equals_sign_as_a_string(self):
        (self.rendered / 'other.yaml').write_text('kind: ConfigMap\ndata:\n  op:\n    - =\n')
        found = [str(path) for path, _ in cs.schemas(self.rendered, {'policies.kyverno.io'})]
        self.assertEqual(found, ['policies.kyverno.io/policyexception_v1.json'])

    def test_fails_when_no_crd_of_the_group_is_rendered(self):
        out = Path(self.dir.name) / 'schemas'
        self.assertEqual(cs.main(['--rendered', str(self.rendered), '--out', str(out), '--group', 'none.io']), 1)


if __name__ == '__main__':
    unittest.main()
