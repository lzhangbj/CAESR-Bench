import json
from pathlib import Path
import tempfile
import unittest
from caesrbench.tasks.d3_construction.contract import contract
from caesrbench.tasks.d3_construction.case_audit import audit_public


class PublicAuditTests(unittest.TestCase):
    def test_private_numeric_solution_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);c=contract('D3.3');c['evidence']=[dict(path='diagram.svg',role='joint_diagram')]
            (p/'scene_contract.json').write_text(json.dumps(c));(p/'TASK.md').write_text('Build robot')
            (p/'diagram.svg').write_text('<svg/>')
            self.assertTrue(audit_public(p)['passed'])
            (p/'oops.json').write_text(json.dumps({'vertices':[[0,0,0]]}))
            self.assertFalse(audit_public(p)['passed'])
            (p/'oops.json').unlink();(p/'g1.xml').write_text('<mujoco/>')
            self.assertFalse(audit_public(p)['passed'])

    def test_d35_requires_explicit_rest_asset_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'scene_contract.json').write_text(json.dumps(contract('D3.5')))
            self.assertIn('missing_unrigged_model',audit_public(p)['problems'])

    def test_declaring_geometry_does_not_override_static_task_boundary(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);c=contract('D3.2');c['evidence']=[dict(path='plan.svg',role='plan')]
            (p/'plan.svg').write_text('<svg/>');(p/'TASK.md').write_text('Build building')
            (p/'building.blend').write_bytes(b'private geometry')
            c['supplied_assets']=[dict(path='building.blend',sha256=hashlib.sha256(b'private geometry').hexdigest(),purpose='Declared answer')]
            (p/'scene_contract.json').write_text(json.dumps(c))
            self.assertFalse(audit_public(p)['passed'])

if __name__=='__main__':unittest.main()
